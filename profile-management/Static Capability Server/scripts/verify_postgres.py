"""Explicit live RDS test: inserts up to two missing real Tool Profiles; never deletes rows."""
import copy
from dataclasses import replace
import http.client
import json
import logging
from pathlib import Path
import sys
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from capability_server.api import ENDPOINT, create_http_server
from capability_server.db_config import DatabaseSettings
from capability_server.errors import RepositoryError
from capability_server.models import ToolIdentity
from capability_server.postgres_repository import PostgresProfileRepository
from capability_server.service import build_service
from capability_server.settings import Settings
from scripts.smoke_postgres import smoke


def check(value, label):
    if not value:
        raise AssertionError(label)


def verify():
    logging.disable(logging.CRITICAL)
    smoke_report = smoke()
    metadata_path = ROOT / "google_workspace_tools.json"
    json_path = ROOT / "data" / "static_capability_profiles.json"
    original_metadata = metadata_path.read_bytes()
    original_json = json_path.read_bytes() if json_path.exists() else None
    service = build_service(Settings())
    repository = service.repository
    check(isinstance(repository, PostgresProfileRepository), "default is PostgreSQL")
    original_classifier = service.classifier
    calls = []
    classify = original_classifier.classify_corpus

    def counting(tools):
        calls.append(len(tools))
        return classify(tools)

    original_classifier.classify_corpus = counting
    server = create_http_server(service, port=0)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()

    def request(name, mcp_server="google_workspace"):
        payload = {"request_id": "postgres-live-" + name,
                   "tool": {"mcp_server_id": mcp_server, "tool_name": name},
                   "client": {"arsf_version": "test", "profile_schema_versions_supported": ["1.0"]}}
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=40)
        try:
            connection.request("POST", ENDPOINT, json.dumps(payload), {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    report = {"smoke": {k: v for k, v in smoke_report.items() if k != "columns"}, "tools": [], "checks": {}}
    fixture = json.loads((ROOT / "tests" / "fixtures" / "reference_profiles.json").read_text(encoding="utf-8"))
    reference = {p["tool"]: p for p in fixture["profiles"]}
    records = []
    try:
        check(service.readiness()[0] == 200, "readiness")
        for name in ("send_gmail_message", "search_gmail_messages"):
            identity = ToolIdentity.from_dict({"mcp_server_id": "google_workspace", "tool_name": name})
            before = repository.get(identity)
            count_before = len(calls)
            status, first = request(name)
            expected = "generated" if before is None else "repository"
            check(status == 200 and first.get("source") == expected, "initial resolve")
            check(len(calls) == count_before + (before is None), "MISS classifier count")
            record = {key: first[key] for key in ("profile", "integrity")}
            stored = repository.get(identity)
            check(stored == record, "full Object round-trip")
            check(stored["profile"]["core_result"] == reference[name], "Core fixture equality")
            with DatabaseSettings.load().connect() as connection:
                row = connection.execute("""SELECT action, resource, data, scope, side_effect, privilege, egress, impact,
                      core_result, integrity_digest, count(*) OVER () FROM public.static_capability_profiles
                      WHERE profile_id = %s AND profile_version = %s""",
                      (record["profile"]["profile_id"], record["profile"]["profile_version"])).fetchone()
            axes = ("action", "resource", "data", "scope", "side_effect", "privilege", "egress", "impact")
            check(row is not None and row[-1] == 1, "persisted PK row")
            check(all(row[i] == record["profile"]["capability"][axis] for i, axis in enumerate(axes)), "eight JSONB axes")
            check(row[8] == record["profile"]["core_result"], "core_result JSONB")
            check(row[9] == record["integrity"]["profile_digest"], "integrity_digest TEXT")
            with patch.object(original_classifier, "classify_corpus", side_effect=AssertionError("HIT must not classify")):
                status, second = request(name)
            check(status == 200 and second["source"] == "repository", "HIT")
            check(all(second[key] == record[key] for key in record), "HIT unchanged")
            check(repository.save(record) == record, "idempotent immutable insert")
            report["tools"].append({"tool": name, "initial_source": expected, "row_verified": True,
                                    "hit_source": second["source"], "full_record_equal": True,
                                    "axes_equal": True, "core_equal": True, "digest_equal": True})
            records.append(record)
        check(records[0]["profile"]["profile_id"] != records[1]["profile"]["profile_id"], "distinct identities")
        foreign = ToolIdentity.from_dict({"mcp_server_id": "different-server", "tool_name": "send_gmail_message"})
        check(repository.get(foreign) is None, "SQL includes server and tool")
        status, absent = request("not_in_metadata_snapshot")
        check(status == 404 and absent["error"]["code"] == "PROFILE_NOT_FOUND", "unknown Tool")
        # A real failed connection, confined to this test service; AWS is untouched.
        broken = PostgresProfileRepository(replace(DatabaseSettings.load(), host="127.0.0.1", port=1))
        service.repository = broken
        with patch.object(original_classifier, "classify_corpus", side_effect=AssertionError("DB outage cannot classify")):
            status, error = request("send_gmail_message")
        check(status == 503 and error["error"]["cause_code"] == "REPOSITORY_ERROR", "outage != MISS")
        service.repository = repository
        # A second service instance must use persisted DB state without Metadata/Classifier.
        restarted = build_service(Settings())
        from capability_server.models import ResolveRequest
        with patch.object(restarted.classifier, "classify_corpus", side_effect=AssertionError("restart HIT")), \
             patch.object(restarted.metadata, "load", side_effect=AssertionError("restart HIT metadata")):
            response = restarted.resolve(ResolveRequest.from_request({"request_id": "restart-hit",
                "tool": {"mcp_server_id": "google_workspace", "tool_name": "send_gmail_message"},
                "client": {"profile_schema_versions_supported": ["1.0"], "arsf_version": "test"}}))
        check(response["source"] == "repository", "restart persistence")
        report["checks"].update(readiness=True, identity_isolation=True, unknown_tool_404=True,
                                outage_503_without_classification=True, restart_hit=True,
                                only_select_and_insert=True)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
    check(metadata_path.read_bytes() == original_metadata, "Metadata not changed")
    check((json_path.read_bytes() if json_path.exists() else None) == original_json, "JSON repository not changed")
    check(all(n == 123 for n in calls), "full corpus used")
    report["checks"].update(metadata_unchanged=True, json_repository_unchanged=True)
    report["classifier_corpus_sizes"] = calls
    report["passed"] = True
    return report


if __name__ == "__main__":
    try:
        report = verify()
    except Exception as exc:
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        raise SystemExit(1) from None
    destination = ROOT / "test_artifacts" / "postgres_integration_report.json"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
