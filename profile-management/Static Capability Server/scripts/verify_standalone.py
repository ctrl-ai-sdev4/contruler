"""Exercise an isolated copy of the server with external reference access blocked."""
import argparse
import ast
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ("send_gmail_message", "search_gmail_messages", "create_calendar")

GUARDED_ENTRY = r"""
import os, runpy, sys
blocked_imports = {'profiler', 'arsf_paths', 'evaluation', 'runtime', 'policy'}
def reference_guard(event, arguments):
    if event == 'import' and arguments and str(arguments[0]).split('.')[0] in blocked_imports:
        print('REFERENCE_ACCESS_BLOCKED: import', arguments[0], flush=True)
        raise ImportError('External reference imports are forbidden in the standalone probe')
    if event in {'open', 'os.listdir', 'os.scandir', 'os.chdir'} and arguments:
        value = arguments[0]
        if isinstance(value, (str, bytes, os.PathLike)):
            path = os.fsdecode(value).replace('\\', '/').lower()
            if 'arsf-core' in path:
                print('REFERENCE_ACCESS_BLOCKED: filesystem', path, flush=True)
                raise PermissionError('External reference filesystem access is forbidden')
sys.addaudithook(reference_guard)
runpy.run_module('capability_server', run_name='__main__')
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(value):
    return "sha256:" + hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                                separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def audit_runtime_sources(source_root):
    checked = []
    for path in sorted((source_root / "capability_server").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                modules = [node.module or ""]
            else:
                modules = []
            if any(name.split(".")[0] in {"profiler", "arsf_paths", "evaluation", "runtime", "policy"} for name in modules):
                raise AssertionError(f"External reference import in {path}")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr == "path":
                raise AssertionError(f"Import path mutation in runtime: {path}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
                raise AssertionError(f"Dynamic import in runtime: {path}")
        checked.append(path.relative_to(source_root).as_posix())
    return checked


@contextmanager
def running_server(app_root, metadata, repository, log_path):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-B", "-s", "-c", GUARDED_ENTRY, "--port", "0",
                                    "--metadata", str(metadata), "--fixture-repository", str(repository), "--legacy-fixture"],
                                   cwd=app_root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                text = log_path.read_text(encoding="utf-8")
                match = re.search(r"Listening at http://127\.0\.0\.1:(\d+)/", text)
                if match:
                    yield f"http://127.0.0.1:{match.group(1)}"
                    break
                if process.poll() is not None:
                    raise RuntimeError(f"Server exited during isolated startup: {text}")
                time.sleep(0.05)
            else:
                raise TimeoutError("Isolated server did not start.")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    if "REFERENCE_ACCESS_BLOCKED" in log_path.read_text(encoding="utf-8"):
        raise AssertionError("Standalone runtime attempted to access the reference implementation.")


def http(base_url, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base_url + path, data=data, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def resolve(base_url, tool):
    return http(base_url, "/v1/capability-profiles/resolve", {
        "request_id": "standalone-" + tool,
        "tool": {"mcp_server_id": "google_workspace", "tool_name": tool},
        "client": {"arsf_version": "1.0", "profile_schema_versions_supported": ["1.0"]}})


def verify_isolated(output, source_root=ROOT):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    audited = audit_runtime_sources(source_root)
    fixture = json.loads((source_root / "tests" / "fixtures" / "reference_profiles.json").read_text(encoding="utf-8"))
    reference = {entry["tool"]: entry for entry in fixture["profiles"]}
    metadata_source = source_root / "google_workspace_tools.json"
    metadata_before = hashlib.sha256(metadata_source.read_bytes()).hexdigest()
    if metadata_before != fixture["metadata_file_sha256"]:
        raise AssertionError("Reference fixture does not match this metadata snapshot; recapture the fixture explicitly.")
    report = {"mode": "isolated-copy-with-reference-import-and-filesystem-guard", "passed": False,
              "runtime_python_files_audited": len(audited), "corpus_tool_count": fixture["tool_count"],
              "comparisons": [], "checks": {}}
    with tempfile.TemporaryDirectory(prefix="standalone-probe-", dir=output) as temporary:
        app = Path(temporary) / "app"
        app.mkdir()
        shutil.copytree(source_root / "capability_server", app / "capability_server",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        metadata = app / "google_workspace_tools.json"
        shutil.copyfile(metadata_source, metadata)
        repository = app / "data" / "static_capability_profiles.json"
        report["checks"]["no_reference_checkout_in_isolated_deployment"] = not (app.parent / "ARSF-core").exists()
        with running_server(app, metadata, repository, output / "server-first-run.log") as base:
            report["checks"]["startup_without_repository"] = not repository.exists()
            report["checks"]["healthz_up"] = http(base, "/healthz") == (200, {"status": "UP"})
            status, ready = http(base, "/readyz")
            report["checks"]["readyz_without_external_core"] = status == 200 and ready["status"] == "READY"
            report["checks"]["readiness_did_not_create_repository"] = not repository.exists()
            for name in TOOLS:
                status, body = resolve(base, name)
                if status != 200 or body.get("source") != "generated":
                    raise AssertionError((status, body))
                raw = body["profile"]["core_result"]
                if raw != reference[name]:
                    raise AssertionError(f"Original reference profile mismatch: {name}")
                for axis, detail in raw["detail"].items():
                    emitted = body["profile"]["capability"][axis]
                    if {key: emitted[key] for key in detail} != detail or emitted["state"] != detail["fill_state"]:
                        raise AssertionError(f"Evidence was changed: {name}.{axis}")
                if body["integrity"]["profile_digest"] != digest(body["profile"]):
                    raise AssertionError(f"Invalid envelope digest: {name}")
                write_json(output / f"{name}.response.json", body)
                status, hit = resolve(base, name)
                if status != 200 or hit["source"] != "repository" or hit["profile"] != body["profile"]:
                    raise AssertionError(f"Repository HIT mismatch: {name}")
                report["comparisons"].append({"tool": name, "full_profile_equal": True,
                    "all_axis_evidence_equal": True, "profile_digest_valid": True,
                    "direct_sha256": digest(reference[name]), "http_sha256": digest(raw),
                    "second_request_source": hit["source"]})
            status, error = resolve(base, "tool_not_in_snapshot")
            report["checks"]["unknown_tool_404"] = status == 404 and error["error"]["code"] == "PROFILE_NOT_FOUND"
            report["checks"]["repository_created"] = repository.is_file()
        shutil.copyfile(repository, output / "generated_profiles.json")
        metadata.unlink()
        with running_server(app, metadata, repository, output / "server-restarted.log") as base:
            status, hit = resolve(base, TOOLS[0])
            report["checks"]["restart_cache_hit_without_metadata_or_reference"] = (
                status == 200 and hit["source"] == "repository" and hit["profile"]["core_result"] == reference[TOOLS[0]])
            status, error = resolve(base, "list_calendars")
            report["checks"]["missing_metadata_distinct_error"] = (
                status == 503 and error["error"].get("reason_code") == "METADATA_NOT_FOUND")
    report["checks"]["no_reference_access_attempts"] = True
    report["checks"]["metadata_snapshot_unchanged"] = metadata_before == hashlib.sha256(metadata_source.read_bytes()).hexdigest()
    if not all(report["checks"].values()):
        raise AssertionError(report)
    report["passed"] = True
    write_json(output / "independence_report.json", report)
    write_json(output / "equivalence_report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "test_artifacts")
    args = parser.parse_args()
    print(json.dumps(verify_isolated(args.output), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
