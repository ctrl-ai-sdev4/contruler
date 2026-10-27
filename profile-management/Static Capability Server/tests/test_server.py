import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import http.client
import json
import logging
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from capability_server.api import ENDPOINT, create_http_server
from capability_server.classifier import StaticClassifier
from capability_server.models import ResolveRequest
from capability_server.profiles import digest, schema_hash
from capability_server.repository import JsonProfileRepository
from capability_server.service import build_service
from capability_server.settings import Settings

SELECTED = ("send_gmail_message", "search_gmail_messages", "create_calendar")


class CountingClassifier:
    def __init__(self, delegate):
        self.delegate = delegate
        self.corpus_sizes = []

    def __getattr__(self, key):
        return getattr(self.delegate, key)

    def classify_corpus(self, tools):
        self.corpus_sizes.append(len(tools))
        return self.delegate.classify_corpus(tools)


class ResolveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.defaults = Settings(catalogue_mode=False, )
        raw = json.loads(cls.defaults.metadata_path.read_text(encoding="utf-8-sig"))
        cls.tools = raw["tools"] if isinstance(raw, dict) else raw
        fixture = json.loads((Path(__file__).parent / "fixtures" / "reference_profiles.json").read_text(encoding="utf-8"))
        cls.direct = {(entry["server"], entry["tool"]): entry for entry in fixture["profiles"]}
        cls.metadata_by_name = {tool["name"]: tool for tool in cls.tools}
        logging.disable(logging.CRITICAL)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="capability-contract-tests-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.metadata = self.base / "metadata.json"
        self.metadata.write_text(json.dumps(self.tools), encoding="utf-8")
        self.repo = self.base / "profiles.json"
        self.settings = Settings(catalogue_mode=False, metadata_path=self.metadata, repository_path=self.repo, repository_backend="json-fixture")
        self.service = build_service(self.settings)
        self.counter = CountingClassifier(self.service.classifier)
        self.service.classifier = self.counter
        self.httpd = create_http_server(self.service, port=0)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def payload(self, tool=SELECTED[0], server="google_workspace", request_id="profile-test-001"):
        return {"request_id": request_id, "tool": {"mcp_server_id": server, "tool_name": tool},
                "client": {"arsf_version": "test", "profile_schema_versions_supported": ["1.0"]}}

    def http(self, method, path, body=None, content_type="application/json"):
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=30)
        try:
            raw = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
            connection.request(method, path, raw, {"Content-Type": content_type})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def request(self, tool=SELECTED[0], *, body=None, server="google_workspace"):
        return self.http("POST", ENDPOINT, self.payload(tool, server) if body is None else body)

    def stored(self):
        return json.loads(self.repo.read_text(encoding="utf-8"))

    def write_stored(self, doc):
        self.repo.write_text(json.dumps(doc), encoding="utf-8")

    def error(self, result, status, code, cause=None):
        self.assertEqual((result[0], result[1]["error"]["code"]), (status, code))
        self.assertEqual(result[1]["status"], code)
        if cause:
            self.assertEqual(result[1]["error"]["cause_code"], cause)
        self.assertNotIn("profile", result[1])

    def test_01_empty_repository_generates_full_corpus_saves_and_returns(self):
        self.write_stored({"format_version": 2, "profiles": []})
        status, body = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "PROFILE_FOUND")
        self.assertEqual(body["request_id"], "profile-test-001")
        self.assertEqual(body["source"], "generated")
        self.assertEqual(body["profile"]["core_result"], self.direct[("google_workspace", SELECTED[0])])
        self.assertEqual(self.stored()["profiles"], [{"profile": body["profile"], "integrity": body["integrity"]}])
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_02_second_request_has_same_profile_version_digest_without_classification(self):
        first = self.request()[1]
        body = self.payload(request_id="different-correlation")
        status, second = self.request(body=body)
        self.assertEqual(status, 200)
        self.assertEqual(second["request_id"], "different-correlation")
        self.assertEqual(second["source"], "repository")
        self.assertEqual(second["profile"], first["profile"])
        self.assertEqual(second["integrity"], first["integrity"])
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_03_unknown_tool_not_found_and_not_safe(self):
        result = self.request("does_not_exist")
        self.error(result, 404, "PROFILE_NOT_FOUND")
        self.assertFalse(result[1]["error"]["retryable"])
        self.assertEqual(self.counter.corpus_sizes, [])
        self.assertFalse(self.repo.exists())

    def test_04_missing_repository_starts_and_creates_on_demand(self):
        self.assertFalse(self.repo.exists())
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.stored()["format_version"], 2)

    def test_05_missing_metadata_explicit_source_error(self):
        self.metadata.unlink()
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "METADATA_SOURCE_ERROR")
        self.assertFalse(self.repo.exists())

    def test_06_three_tools_match_original_core_and_all_evidence(self):
        for name in SELECTED:
            with self.subTest(tool=name):
                status, body = self.request(name)
                self.assertEqual(status, 200)
                raw = self.direct[("google_workspace", name)]
                self.assertEqual(body["profile"]["core_result"], raw)
                self.assertEqual(len(body["profile"]["capability"]), 8)
                for axis, detail in raw["detail"].items():
                    emitted = body["profile"]["capability"][axis]
                    self.assertEqual({key: emitted[key] for key in detail}, detail)
                    self.assertEqual(emitted["state"], raw["fill_state"][axis])
        self.assertEqual(self.counter.corpus_sizes, [123, 123, 123])

    def test_07_fresh_service_cache_without_core_or_metadata(self):
        first = self.request()[1]
        self.metadata.unlink()
        restarted = build_service(Settings(catalogue_mode=False, metadata_path=self.metadata, repository_path=self.repo, repository_backend="json-fixture"))
        second = restarted.resolve(ResolveRequest.from_request(self.payload()))
        self.assertEqual(second["source"], "repository")
        self.assertEqual(second["profile"], first["profile"])

    def test_08_bad_metadata_json_is_source_error(self):
        self.metadata.write_text("{bad", encoding="utf-8")
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "METADATA_SOURCE_ERROR")

    def test_09_metadata_permission_error_is_distinct(self):
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path == self.metadata:
                raise PermissionError("simulated metadata read denial")
            return original(path, *args, **kwargs)
        with patch.object(Path, "read_text", read):
            self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "METADATA_SOURCE_ERROR")
        self.assertFalse(self.repo.exists())

    def test_10_missing_bundled_config_is_classification_error(self):
        with patch("capability_server.static_classifier.loader.load_config", side_effect=FileNotFoundError("missing bundled config")):
            self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "CLASSIFICATION_ERROR")
        self.assertFalse(self.repo.exists())

    def test_11_failed_save_preserves_file_cleans_temp_and_retries(self):
        self.request()
        before = self.repo.read_bytes()
        with patch("capability_server.repository.os.replace", side_effect=PermissionError("simulated write denial")):
            self.error(self.request(SELECTED[1]), 503, "PROFILE_SERVICE_UNAVAILABLE", "REPOSITORY_ERROR")
        self.assertEqual(self.repo.read_bytes(), before)
        self.assertEqual(list(self.base.glob("profiles.json.*.tmp")), [])
        self.assertEqual(self.request(SELECTED[1])[0], 200)
        self.assertEqual(len(self.stored()["profiles"]), 2)

    def test_12_corrupt_repository_not_treated_as_empty(self):
        self.repo.write_text("", encoding="utf-8")
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "REPOSITORY_ERROR")
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_13_required_contract_fields_and_legacy_request_rejected(self):
        for body in ({}, {"tool_identity": {"server": "google_workspace", "tool": SELECTED[0]}},
                     {"request_id": "id", "tool": self.payload()["tool"]}):
            with self.subTest(body=body):
                self.error(self.request(body=body), 400, "INVALID_REQUEST")

    def test_14_other_server_does_not_fall_back_to_name(self):
        self.request()
        self.error(self.request(server="other"), 404, "PROFILE_NOT_FOUND")
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_15_concurrent_same_identity_classifies_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.request(), range(4)))
        self.assertTrue(all(status == 200 for status, _ in responses))
        self.assertEqual(sorted(body["source"] for _, body in responses), ["generated", "repository", "repository", "repository"])
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_16_duplicate_metadata_is_source_error(self):
        self.metadata.write_text(json.dumps(self.tools + [self.tools[0]]), encoding="utf-8")
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "METADATA_SOURCE_ERROR")

    def test_17_tools_envelope_accepted(self):
        self.metadata.write_text(json.dumps({"tools": self.tools}), encoding="utf-8")
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_18_invalid_identity_is_422_and_echoes_request_id(self):
        for value in ("", " ", 123):
            body = self.payload()
            body["tool"]["tool_name"] = value
            result = self.request(body=body)
            self.error(result, 422, "INVALID_TOOL_IDENTITY")
            self.assertEqual(result[1]["request_id"], body["request_id"])

    def test_19_malformed_or_duplicate_json_rejected(self):
        for raw in (b"{", b'{"request_id":"one","request_id":"two"}', b'{"x":NaN}'):
            self.error(self.http("POST", ENDPOINT, raw), 400, "INVALID_REQUEST")

    def test_20_metadata_repository_path_alias_rejected(self):
        with self.assertRaises(ValueError):
            Settings(catalogue_mode=False, metadata_path=self.repo, repository_path=self.repo)

    def test_21_digest_detects_content_corruption(self):
        self.request()
        doc = self.stored()
        doc["profiles"][0]["profile"]["issued_at"] = "2020-01-01T00:00:00Z"
        self.write_stored(doc)
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "REPOSITORY_ERROR")

    def test_22_repository_read_failure(self):
        self.repo.mkdir()
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "REPOSITORY_ERROR")

    def test_23_concurrent_different_tools_keep_all_profiles(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(pool.map(self.request, SELECTED))
        self.assertTrue(all(status == 200 for status, _ in responses))
        self.assertEqual({r["profile"]["tool"]["tool_name"] for r in self.stored()["profiles"]}, set(SELECTED))

    def test_24_wrong_snapshot_server_rejected(self):
        tools = copy.deepcopy(self.tools)
        tools[0]["_server"] = "other"
        self.metadata.write_text(json.dumps(tools), encoding="utf-8")
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "METADATA_SOURCE_ERROR")

    def test_25_core_execution_exception_not_saved(self):
        with patch("capability_server.static_classifier.classifier.classify_tools", side_effect=RuntimeError("simulated engine failure")) as classify:
            self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "CLASSIFICATION_ERROR")
        self.assertEqual(len(classify.call_args.args[0]), 123)
        self.assertFalse(self.repo.exists())

    def test_26_tool_schema_hash_matches_and_is_bound(self):
        body = self.payload()
        body["tool"]["tool_schema_hash"] = schema_hash(self.metadata_by_name[SELECTED[0]])
        status, result = self.request(body=body)
        self.assertEqual(status, 200)
        self.assertEqual(result["profile"]["tool"]["tool_schema_hash"], body["tool"]["tool_schema_hash"])

    def test_27_schema_mismatch_on_miss_and_hit(self):
        body = self.payload()
        body["tool"]["tool_schema_hash"] = "sha256:" + "0" * 64
        self.error(self.request(body=body), 409, "SCHEMA_MISMATCH")
        self.assertEqual(self.counter.corpus_sizes, [])
        self.request()
        self.error(self.request(body=body), 409, "SCHEMA_MISMATCH")
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_28_no_fabricated_mcp_version(self):
        body = self.payload()
        body["tool"]["mcp_server_version"] = "1.26.2"
        self.error(self.request(body=body), 422, "INVALID_TOOL_IDENTITY")
        self.assertFalse(self.repo.exists())
        self.service.server_version = "known-snapshot-version"
        body["tool"]["mcp_server_version"] = "known-snapshot-version"
        self.assertEqual(self.request(body=body)[1]["profile"]["tool"]["mcp_server_version"], "known-snapshot-version")

    def test_29_unsupported_profile_schema_does_not_classify(self):
        body = self.payload()
        body["client"]["profile_schema_versions_supported"] = ["2.0"]
        self.error(self.request(body=body), 422, "UNSUPPORTED_PROFILE_SCHEMA")
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_30_health_readiness_without_creating_profiles(self):
        self.assertEqual(self.http("GET", "/healthz"), (200, {"status": "UP"}))
        status, ready = self.http("GET", "/readyz")
        self.assertEqual(status, 200)
        self.assertEqual(ready, {"status": "READY", "dependencies": {"repository": "READY", "metadata_snapshot": "READY", "classifier": "READY"}})
        self.assertFalse(self.repo.exists())
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_31_readiness_failure_does_not_break_cache_hits(self):
        self.request()
        self.metadata.unlink()
        status, ready = self.http("GET", "/readyz")
        self.assertEqual(status, 503)
        self.assertEqual(ready["dependencies"]["metadata_snapshot"], "METADATA_SOURCE_ERROR")
        self.assertEqual(self.http("GET", "/healthz")[0], 200)
        self.assertEqual(self.request()[1]["source"], "repository")

    def test_32_expired_profile_rejected_without_regeneration(self):
        self.request()
        doc = self.stored()
        record = doc["profiles"][0]
        record["profile"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        record["integrity"]["profile_digest"] = digest(record["profile"])
        self.write_stored(doc)
        result = self.request()
        self.error(result, 410, "PROFILE_EXPIRED")
        self.assertTrue(result[1]["error"]["retryable"])
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_33_profile_digest_is_reproducible_and_unsigned(self):
        body = self.request()[1]
        self.assertEqual(body["integrity"]["profile_digest"], digest(body["profile"]))
        self.assertEqual(body["integrity"]["signature_status"], "NOT_CONFIGURED")
        self.assertNotIn("signature", body["integrity"])
        self.assertEqual(body["profile"]["metadata_hash"], digest(self.tools))
        self.assertIsNone(body["profile"]["expires_at"])

    def test_34_capability_cannot_discard_core_evidence(self):
        self.request()
        doc = self.stored()
        record = doc["profiles"][0]
        record["profile"]["capability"]["action"]["belief"] = {}
        record["integrity"]["profile_digest"] = digest(record["profile"])
        self.write_stored(doc)
        self.error(self.request(), 503, "PROFILE_SERVICE_UNAVAILABLE", "REPOSITORY_ERROR")

    def test_35_profile_record_not_overwritten(self):
        body = self.request()[1]
        record = {"profile": body["profile"], "integrity": body["integrity"]}
        before = self.repo.read_bytes()
        changed = copy.deepcopy(record)
        changed["profile"]["issued_at"] = "2020-01-01T00:00:00Z"
        changed["integrity"]["profile_digest"] = digest(changed["profile"])
        from capability_server.errors import RepositoryError
        with self.assertRaises(RepositoryError):
            self.service.repository.save(changed)
        self.assertEqual(self.repo.read_bytes(), before)

    def test_36_legacy_migration_backs_up_and_retains_original_core_results(self):
        from scripts.migrate_repository import migrate
        self.write_stored({"format_version": 1, "profiles": [self.direct[("google_workspace", SELECTED[0])]]})
        before = self.repo.read_bytes()
        report = migrate(self.settings)
        self.assertEqual(report["status"], "MIGRATED")
        self.assertEqual(Path(report["backup"]).read_bytes(), before)
        self.assertTrue(report["comparisons"][0]["legacy_core_result_equal"])
        status, body = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(body["source"], "repository")
        self.assertEqual(body["profile"]["core_result"], self.direct[("google_workspace", SELECTED[0])])
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_37_health_does_not_claim_unloadable_classifier_is_ready(self):
        with patch("capability_server.static_classifier.loader.load_config", side_effect=ImportError("bundled classifier load failure")):
            status, ready = self.http("GET", "/readyz")
        self.assertEqual(status, 503)
        self.assertEqual(ready["dependencies"]["classifier"], "CLASSIFICATION_ERROR")
        self.assertEqual(self.http("GET", "/healthz")[0], 200)

    def test_38_profile_id_and_version_stable_for_same_inputs(self):
        first = self.request()[1]
        self.repo.unlink()
        second = self.request()[1]
        for key in ("profile_id", "profile_version", "metadata_hash", "classifier"):
            self.assertEqual(first["profile"][key], second["profile"][key])
        self.assertEqual(self.counter.corpus_sizes, [123, 123])

    def test_39_bad_media_type_rejected(self):
        self.error(self.http("POST", ENDPOINT, b"{}", "text/plain"), 415, "UNSUPPORTED_MEDIA_TYPE")

    def test_40_required_client_versions_validated(self):
        for versions in ([], "1.0", [None]):
            body = self.payload()
            body["client"]["profile_schema_versions_supported"] = versions
            self.error(self.request(body=body), 400, "INVALID_REQUEST")


if __name__ == "__main__":
    unittest.main(verbosity=2)
