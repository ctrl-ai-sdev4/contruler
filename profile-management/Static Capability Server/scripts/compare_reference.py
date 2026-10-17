"""Optional development-only comparison. Never imported by the server or normal tests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # Only this server project, never an external checkout.

from capability_server.classifier import StaticClassifier
from capability_server.metadata import SnapshotMetadataProvider
from capability_server.settings import Settings


def fingerprint(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for directory in ("core", "config") for p in sorted((root / directory).rglob("*"))
            if p.is_file() and p.suffix in (".py", ".json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-core", type=Path, required=True,
                        help="Explicit development-only reference checkout; never a server setting")
    parser.add_argument("--output", type=Path, default=ROOT / "test_artifacts")
    args = parser.parse_args()
    reference = args.reference_core.resolve()
    settings = Settings()
    before = fingerprint(reference)
    code = """
import json, sys
from pathlib import Path
from profiler.classifier import classify_tools
from profiler.loader import default_config
raw = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
tools = raw['tools'] if isinstance(raw,dict) else raw
print(json.dumps(classify_tools(tools, config=default_config(), server='google_workspace'), ensure_ascii=True))
"""
    # The reference lives only in this separate developer process. Its working
    # directory is its existing core/; the server process has no such dependency.
    result = subprocess.run([sys.executable, "-B", "-c", code, str(settings.metadata_path)],
                            cwd=reference / "core", capture_output=True, text=True, encoding="utf-8", check=True,
                            env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    original = json.loads(result.stdout)
    tools = SnapshotMetadataProvider(settings.metadata_path, settings.server_id).load()
    local = StaticClassifier(settings.server_id).classify_corpus(tools)
    mismatches = [p["tool"] for p in original if local.get((p["server"], p["tool"])) != p]
    manifest = json.loads((ROOT / "capability_server" / "static_classifier" / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
    copied_files_equal = all(hashlib.sha256((reference / item["source"]).read_bytes()).hexdigest() == item["source_sha256"]
                             and hashlib.sha256((ROOT / "capability_server" / "static_classifier" / item["target"]).read_bytes()).hexdigest() == item["bundled_sha256"]
                             for item in manifest["files"])
    report = {"mode": "optional-development-reference-comparison", "tool_count": len(original),
              "all_profiles_equal": len(local) == len(original) and not mismatches,
              "mismatches": mismatches, "copied_source_and_config_manifest_valid": copied_files_equal,
              "reference_source_and_config_unchanged": before == fingerprint(reference)}
    report["passed"] = all(report[key] for key in ("all_profiles_equal", "copied_source_and_config_manifest_valid", "reference_source_and_config_unchanged"))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "reference_comparison_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
