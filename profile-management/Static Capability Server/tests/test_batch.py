"""P2 integration over real loopback HTTP with isolated JSON persistence.

These are server-side contracts, not tests of the external Core consumer.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import time
import unittest
from unittest.mock import patch

import test_server as support
from capability_server.api import BATCH_ENDPOINT
from capability_server.classifier import StaticClassifier
from capability_server.errors import ClassificationError, RepositoryError
from capability_server.models import MAX_BATCH_TOOLS
from capability_server.profiles import digest, schema_hash, validate_record
from capability_server.settings import ROOT


class BatchTests(unittest.TestCase):
    # Reuse only the HTTP fixture, not ResolveTests' forty test methods.
    @classmethod
    def setUpClass(cls):
        support.ResolveTests.setUpClass.__func__(cls)
        # Historical fixture pins three representative tools. All 123 HTTP
        # outputs are compared to a separate direct classification run; this
        # checks transport/storage parity, not an external Core integration.
        pinned = cls.direct
        cls.direct = StaticClassifier("google_workspace").classify_corpus(cls.tools)
        if any(cls.direct[key] != value for key, value in pinned.items()):
            raise AssertionError("Direct classifier no longer matches the pinned reference profiles")

    setUp = support.ResolveTests.setUp
    close_server = support.ResolveTests.close_server
    http = support.ResolveTests.http
    request = support.ResolveTests.request
    payload = support.ResolveTests.payload
    stored = support.ResolveTests.stored
    write_stored = support.ResolveTests.write_stored
    error = support.ResolveTests.error

    def batch_body(self, names=None):
        names = list(support.SELECTED) if names is None else names
        return {"request_id": "batch-test-001",
                "tools": [{"mcp_server_id": "google_workspace", "tool_name": name} for name in names],
                "profile_schema_versions_supported": ["1.0"]}

    def batch(self, body=None):
        return self.http("POST", BATCH_ENDPOINT, self.batch_body() if body is None else body)

    def assert_failure(self, item, status, code):
        self.assertEqual((item["http_status"], item["status"], item["error"]["code"]), (status, code, code))
        self.assertNotIn("profile", item)
        self.assertNotIn("integrity", item)

    def test_all_123_over_http_match_reference_and_p1(self):
        fixture = json.loads((ROOT / "tests/fixtures/reference_profiles.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256((ROOT / "google_workspace_tools.json").read_bytes()).hexdigest(),
                         fixture["metadata_file_sha256"])
        names = [tool["name"] for tool in self.tools]
        self.assertEqual(len(names), 123)
        body = self.batch_body(names)
        started = time.monotonic()
        status, cold = self.batch(body)
        cold_seconds = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertEqual(len(cold["results"]), len(names))
        self.assertEqual(self.counter.corpus_sizes, [123])
        for index, item in enumerate(cold["results"]):
            self.assertEqual(item["index"], index)
            self.assertEqual(item["tool"], body["tools"][index])
            self.assertEqual(item["status"], "PROFILE_FOUND")
            self.assertEqual(item["profile"]["core_result"], self.direct[("google_workspace", names[index])])
            self.assertEqual(len(item["profile"]["capability"]), 8)
            for axis, detail in item["profile"]["core_result"]["detail"].items():
                self.assertEqual(item["profile"]["capability"][axis],
                                 {**detail, "state": detail["fill_state"], "source": "metadata.classifier"})
            validate_record({"profile": item["profile"], "integrity": item["integrity"]})
        started = time.monotonic()
        status, warm = self.batch(body)
        warm_seconds = time.monotonic() - started
        self.assertEqual(status, 200)
        started = time.monotonic()
        for name, first, second in zip(names, cold["results"], warm["results"]):
            p1_status, p1 = self.request(name)
            self.assertEqual(p1_status, 200)
            self.assertEqual(second["source"], "repository")
            for field in ("profile", "integrity"):
                self.assertEqual(first[field], second[field])
                self.assertEqual(first[field], p1[field])
        p1_seconds = time.monotonic() - started
        self.assertEqual(len(self.stored()["profiles"]), 123)
        self.assertEqual(self.counter.corpus_sizes, [123])
        self.metrics = {"tool_count": 123, "cold_batch_seconds": cold_seconds,
                        "warm_batch_seconds": warm_seconds, "all_p1_hits_seconds": p1_seconds,
                        "classification_calls": len(self.counter.corpus_sizes)}

    def test_mixed_success_missing_invalid_schema_and_duplicate_preserve_order(self):
        body = self.batch_body([support.SELECTED[0], "does_not_exist", support.SELECTED[1], support.SELECTED[0]])
        body["tools"].insert(1, {"mcp_server_id": "google_workspace", "tool_name": " "})
        body["tools"].insert(2, None)
        body["tools"].append({"mcp_server_id": "google_workspace", "tool_name": support.SELECTED[2],
                              "tool_schema_hash": "sha256:" + "0" * 64})
        body["tools"].append({"mcp_server_id": "another_server", "tool_name": support.SELECTED[0]})
        status, result = self.batch(body)
        self.assertEqual(status, 200)
        rows = result["results"]
        self.assertEqual([r["index"] for r in rows], list(range(8)))
        self.assertEqual([r["tool"] for r in rows], body["tools"])
        self.assert_failure(rows[1], 422, "INVALID_TOOL_IDENTITY")
        self.assert_failure(rows[2], 400, "INVALID_REQUEST")
        self.assert_failure(rows[3], 404, "PROFILE_NOT_FOUND")
        self.assert_failure(rows[6], 409, "SCHEMA_MISMATCH")
        self.assert_failure(rows[7], 404, "PROFILE_NOT_FOUND")
        self.assertEqual(rows[0]["profile"], rows[5]["profile"])
        self.assertEqual(rows[0]["integrity"], rows[5]["integrity"])
        self.assertEqual(rows[4]["status"], "PROFILE_FOUND")
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_invalid_envelope_has_no_side_effects(self):
        bad_bodies = [None, {}, self.batch_body([]), self.batch_body(["x"] * (MAX_BATCH_TOOLS + 1))]
        for field, value in (("request_id", ""), ("tools", {}), ("profile_schema_versions_supported", []),
                             ("profile_schema_versions_supported", "1.0")):
            body = self.batch_body()
            body[field] = value
            bad_bodies.append(body)
        for body in bad_bodies:
            with self.subTest(body=body):
                self.error(self.http("POST", BATCH_ENDPOINT, body), 400, "INVALID_REQUEST")
        body = self.batch_body()
        body["profile_schema_versions_supported"] = ["999"]
        self.error(self.batch(body), 422, "UNSUPPORTED_PROFILE_SCHEMA")
        self.assertFalse(self.repo.exists())
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_existing_http_safeguards_apply_to_batch(self):
        self.error(self.http("POST", BATCH_ENDPOINT, '{"tools":[],"tools":[]}'), 400, "INVALID_REQUEST")
        self.error(self.http("POST", BATCH_ENDPOINT, self.batch_body(), "text/plain"), 415, "UNSUPPORTED_MEDIA_TYPE")
        # The server rejects oversized Content-Length before consuming a body.
        # Do not race a megabyte send against its deliberate connection close.
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            connection.putrequest("POST", BATCH_ENDPOINT)
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(1024 * 1024 + 1))
            connection.endheaders()
            response = connection.getresponse()
            self.error((response.status, json.loads(response.read())), 413, "REQUEST_TOO_LARGE")
        finally:
            connection.close()
        self.assertFalse(self.repo.exists())

    def test_maximum_batch_and_all_failed_items(self):
        status, body = self.batch(self.batch_body(["does_not_exist"] * MAX_BATCH_TOOLS))
        self.assertEqual(status, 200)
        self.assertEqual(len(body["results"]), MAX_BATCH_TOOLS)
        for index, row in enumerate(body["results"]):
            self.assertEqual(row["index"], index)
            self.assert_failure(row, 404, "PROFILE_NOT_FOUND")
        self.assertFalse(self.repo.exists())
        self.assertEqual(self.counter.corpus_sizes, [])

    def test_dependency_failure_on_miss_keeps_later_repository_hit(self):
        known = self.request(support.SELECTED[0])[1]
        self.metadata.unlink()
        status, body = self.batch(self.batch_body([support.SELECTED[1], support.SELECTED[0]]))
        self.assertEqual(status, 200)
        self.assert_failure(body["results"][0], 503, "PROFILE_SERVICE_UNAVAILABLE")
        self.assertEqual(body["results"][0]["error"]["cause_code"], "METADATA_SOURCE_ERROR")
        self.assertEqual(body["results"][1]["profile"], known["profile"])

    def test_classification_failure_is_once_and_does_not_hide_hits(self):
        known = self.request(support.SELECTED[0])[1]
        with patch.object(self.counter, "classify_corpus", side_effect=ClassificationError("unavailable")) as classify:
            _, body = self.batch(self.batch_body([support.SELECTED[1], support.SELECTED[2], support.SELECTED[0]]))
        self.assertEqual(classify.call_count, 1)
        for row in body["results"][:2]:
            self.assert_failure(row, 503, "PROFILE_SERVICE_UNAVAILABLE")
        self.assertEqual(body["results"][2]["profile"], known["profile"])

    def test_repository_failure_is_not_miss_and_later_items_survive(self):
        original = self.service.repository.get
        def lookup(identity):
            if identity.tool == support.SELECTED[0]:
                raise RepositoryError("simulated database failure")
            return original(identity)
        with patch.object(self.service.repository, "get", side_effect=lookup):
            _, body = self.batch()
        self.assert_failure(body["results"][0], 503, "PROFILE_SERVICE_UNAVAILABLE")
        self.assertEqual(body["results"][0]["error"]["cause_code"], "REPOSITORY_ERROR")
        self.assertEqual([r["status"] for r in body["results"][1:]], ["PROFILE_FOUND", "PROFILE_FOUND"])
        self.assertEqual(len(self.stored()["profiles"]), 2)

    def test_save_failure_does_not_return_unpersisted_profile(self):
        original = self.service.repository.save
        def save(record):
            if record["profile"]["tool"]["tool_name"] == support.SELECTED[0]:
                raise RepositoryError("simulated insert failure")
            return original(record)
        with patch.object(self.service.repository, "save", side_effect=save):
            _, body = self.batch()
        self.assert_failure(body["results"][0], 503, "PROFILE_SERVICE_UNAVAILABLE")
        self.assertEqual(body["results"][1]["status"], "PROFILE_FOUND")
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_expiry_and_schema_mismatch_preserve_other_results(self):
        self.batch()
        doc = self.stored()
        expired = next(r for r in doc["profiles"] if r["profile"]["tool"]["tool_name"] == support.SELECTED[0])
        expired["profile"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        expired["integrity"]["profile_digest"] = digest(expired["profile"])
        self.write_stored(doc)
        body = self.batch_body()
        body["tools"][1]["tool_schema_hash"] = "sha256:" + "0" * 64
        _, response = self.batch(body)
        self.assert_failure(response["results"][0], 410, "PROFILE_EXPIRED")
        self.assert_failure(response["results"][1], 409, "SCHEMA_MISMATCH")
        self.assertEqual(response["results"][2]["status"], "PROFILE_FOUND")
        self.assertEqual(self.counter.corpus_sizes, [123])

    def test_unexpected_item_failure_is_sanitized_and_does_not_abort_batch(self):
        original = self.service.repository.get
        def lookup(identity):
            if identity.tool == support.SELECTED[0]:
                raise RuntimeError("private-driver-details")
            return original(identity)
        with patch.object(self.service.repository, "get", side_effect=lookup):
            _, body = self.batch()
        self.assert_failure(body["results"][0], 500, "INTERNAL_ERROR")
        self.assertNotIn("private-driver-details", json.dumps(body))
        self.assertEqual(body["results"][1]["status"], "PROFILE_FOUND")

    def test_concurrent_batches_and_p1_preserve_issuance(self):
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(self.batch) for _ in range(3)]
            p1 = pool.submit(self.request, support.SELECTED[0])
            responses = [job.result() for job in jobs]
            p1_status, p1_body = p1.result()
        self.assertEqual(p1_status, 200)
        for status, body in responses:
            self.assertEqual(status, 200)
            self.assertTrue(all(row["status"] == "PROFILE_FOUND" for row in body["results"]))
            for field in ("profile", "integrity"):
                self.assertEqual(body["results"][0][field], p1_body[field])
                self.assertEqual([r[field] for r in body["results"]],
                                 [r[field] for r in responses[0][1]["results"]])
        self.assertEqual(len(self.stored()["profiles"]), 3)
        # If P1 wins the race, its one-item generation precedes one batch.
        self.assertLessEqual(len(self.counter.corpus_sizes), 2)
        self.metrics = {"concurrent_requests_seconds": time.monotonic() - started}

    def test_fixed_snapshot_policy_and_request_scoped_reuse(self):
        first = self.request(support.SELECTED[0])[1]
        changed = copy.deepcopy(self.tools)
        item = next(t for t in changed if t["name"] == support.SELECTED[0])
        item["inputSchema"] = {"type": "object", "properties": {"new_field": {"type": "string"}}}
        self.metadata.write_text(json.dumps(changed), encoding="utf-8")
        body = self.batch_body([support.SELECTED[0], support.SELECTED[1]])
        with patch.object(self.counter, "classify_corpus", wraps=self.counter.classify_corpus) as classify:
            _, response = self.batch(body)
        self.assertEqual(response["results"][0]["profile"], first["profile"])
        self.assertEqual(response["results"][1]["profile"]["metadata_hash"], digest(changed))
        self.assertEqual(classify.call_count, 1)
        self.assertEqual(classify.call_args.args[0], changed)
        body["tools"][0]["tool_schema_hash"] = schema_hash(item)
        _, response = self.batch(body)
        self.assert_failure(response["results"][0], 409, "SCHEMA_MISMATCH")

    def test_classifier_change_does_not_rewrite_existing_profile(self):
        first = self.request(support.SELECTED[0])[1]
        with patch.object(self.counter, "classify_corpus", side_effect=ClassificationError("changed classifier")) as classify:
            _, body = self.batch(self.batch_body([support.SELECTED[0], support.SELECTED[1]]))
        self.assertEqual(body["results"][0]["profile"], first["profile"])
        self.assert_failure(body["results"][1], 503, "PROFILE_SERVICE_UNAVAILABLE")
        self.assertEqual(classify.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
