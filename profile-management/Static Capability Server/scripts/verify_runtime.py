"""Verify real CLI startup, UTF-8 logs under CP949, and read-only RDS HIT."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def verify():
    log_path = ROOT / "test_artifacts" / "postgres-runtime-utf8.log"
    log_path.parent.mkdir(exist_ok=True)
    environment = dict(os.environ, PYTHONIOENCODING="cp949", PYTHONDONTWRITEBYTECODE="1")
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-B", "-m", "capability_server", "--port", "0"],
                                   cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                text = log_path.read_text(encoding="utf-8")
                match = re.search(r"Listening at http://127\.0\.0\.1:(\d+)/", text)
                if match:
                    base = "http://127.0.0.1:" + match.group(1)
                    break
                if process.poll() is not None:
                    raise RuntimeError("CLI startup failed; no raw diagnostics are printed")
                time.sleep(0.05)
            else:
                raise TimeoutError("CLI startup timeout")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(base + "/readyz", timeout=30) as response:
                ready = json.load(response)
            if ready["status"] != "READY":
                raise AssertionError("CLI readiness")
            payload = {"request_id": "cli-hit", "tool": {"mcp_server_id": "google_workspace", "tool_name": "send_gmail_message"},
                       "client": {"arsf_version": "test", "profile_schema_versions_supported": ["1.0"]}}
            req = urllib.request.Request(base + "/v1/capability-profiles/resolve",
                  data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
            with opener.open(req, timeout=30) as response:
                profile = json.load(response)
            if profile["source"] != "repository":
                raise AssertionError("CLI PostgreSQL HIT")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    text = log_path.read_text(encoding="utf-8")
    if str(ROOT) not in text or "repository: postgres" not in text:
        raise AssertionError("Unicode path and PostgreSQL backend log")
    from capability_server.classifier import StaticClassifier
    from capability_server.metadata import SnapshotMetadataProvider
    from capability_server.settings import Settings
    settings = Settings()
    tools = SnapshotMetadataProvider(settings.metadata_path, settings.server_id).load()
    actual = StaticClassifier(settings.server_id).classify_corpus(tools)
    fixture = json.loads((ROOT / "tests/fixtures/reference_profiles.json").read_text(encoding="utf-8"))
    if len(actual) != 123 or any(actual[(p["server"], p["tool"])] != p for p in fixture["profiles"]):
        raise AssertionError("123 Tool reference comparison")
    return {"cli_started": True, "readiness": "READY", "resolve_source": profile["source"],
            "unicode_project_path": True, "utf8_log_with_cp949_parent": True,
            "all_123_tools_match_reference": True, "passed": True}


if __name__ == "__main__":
    try:
        report = verify()
    except Exception as exc:
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        raise SystemExit(1) from None
    (ROOT / "test_artifacts/postgres_runtime_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
