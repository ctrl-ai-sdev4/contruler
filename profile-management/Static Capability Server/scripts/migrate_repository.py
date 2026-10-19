"""One-time, explicit local migration of the earlier raw Core JSON repository."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from capability_server.classifier import StaticClassifier
from capability_server.metadata import SnapshotMetadataProvider
from capability_server.profiles import build_record
from capability_server.repository import JsonProfileRepository, validate_profile
from capability_server.settings import Settings


def migrate(settings):
    path = settings.repository_path
    if not path.exists():
        return {"status": "NO_REPOSITORY", "migrated": 0}
    original_bytes = path.read_bytes()
    original = json.loads(original_bytes.decode("utf-8-sig"))
    if original.get("format_version") == 2:
        JsonProfileRepository(path)._read()
        return {"status": "ALREADY_CURRENT", "migrated": 0}
    if original.get("format_version") != 1 or not isinstance(original.get("profiles"), list):
        raise ValueError("Not a valid legacy repository.")
    entries = original["profiles"]
    identities = set()
    for entry in entries:
        validate_profile(entry)
        key = (entry["server"], entry["tool"])
        if key[0] != settings.server_id or key in identities:
            raise ValueError("Legacy identity is duplicated or outside the configured snapshot.")
        identities.add(key)
    records, comparisons = [], []
    if entries:
        tools = SnapshotMetadataProvider(settings.metadata_path, settings.server_id).load()
        metadata = {tool["name"]: tool for tool in tools}
        classifier = StaticClassifier(settings.server_id)
        results = classifier.classify_corpus(tools)
        for entry in entries:
            key = (entry["server"], entry["tool"])
            if key not in results:
                raise ValueError(f"Legacy Tool Identity is not in the complete snapshot: {key}")
            records.append(build_record(results[key], metadata[key[1]], tools,
                                        classifier.last_classifier_info, settings.mcp_server_version))
            comparisons.append({"tool": entry["tool"], "legacy_core_result_equal": entry == results[key]})
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="profile-migration-", dir=path.parent) as temporary:
        candidate = Path(temporary) / "profiles.json"
        if records:
            repository = JsonProfileRepository(candidate)
            for record in records:
                repository.save(record)
        else:
            candidate.write_text('{"format_version": 2, "profiles": []}\n', encoding="utf-8")
        JsonProfileRepository(candidate)._read()
        if path.read_bytes() != original_bytes:
            raise RuntimeError("Repository changed during migration; stop all server processes first.")
        backup = path.with_name(path.stem + ".v1-backup-" + uuid.uuid4().hex[:12] + ".json")
        shutil.copy2(path, backup)
        os.replace(candidate, path)
    return {"status": "MIGRATED", "migrated": len(records), "backup": str(backup), "comparisons": comparisons}


def main():
    defaults = Settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=defaults.repository_path)
    parser.add_argument("--metadata", type=Path, default=defaults.metadata_path)
    parser.add_argument("--server-id", default=defaults.server_id)
    parser.add_argument("--mcp-server-version", default=None)
    args = parser.parse_args()
    result = migrate(Settings(metadata_path=args.metadata,
                              repository_path=args.repository, server_id=args.server_id,
                              mcp_server_version=args.mcp_server_version))
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
