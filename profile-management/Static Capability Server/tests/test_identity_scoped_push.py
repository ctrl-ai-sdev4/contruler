"""Real localhost PostgreSQL/HTTP contracts; never loads production DB settings."""
import copy
import json
import os
import sys
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from capability_server.api import create_http_server
from capability_server.errors import ServerError
from capability_server.postgres_scoped_push import PostgresScopedPushStore
from capability_server.scoped_service import IdentityCatalogueService
from capability_server.settings import ROOT
from psycopg import sql
from test_postgres_catalogues import BASE_SCHEMA, LocalSettings

TOKEN = "isolated-test-token-not-a-real-secret"
RAW = [{"name": "read_item", "description": "Read a file", "inputSchema": {"type": "object"}}]


@unittest.skipUnless(os.environ.get("CAPABILITY_TEST_PG_PORT"), "isolated localhost PostgreSQL not requested")
class IdentityPushTests(unittest.TestCase):
    def setUp(self):
        self.db = "identity_test_" + uuid.uuid4().hex
        with LocalSettings("postgres").connect() as c:
            c.autocommit = True
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.db)))
        self.settings = LocalSettings(self.db)
        with self.settings.connect() as c:
            c.execute(BASE_SCHEMA)
        for name in ("003_snapshot_catalogues.sql", "004_catalogue_1_1_contract.sql", "005_postgres_push.sql", "006_identity_scoped_push.sql", "006_identity_scoped_push.sql"):
            with self.settings.connect() as c:
                c.execute((ROOT / "migrations" / name).read_text(encoding="utf-8-sig"))
        self.owners = [{"company_id": "company", "user_id": "employee-a", "device_id": "install-a"},
                       {"company_id": "company", "user_id": "employee-b", "device_id": "install-b"}]
        self.reg = {"mode": "auto", "publishers": {"pub-a": {"publisher_epoch": "epoch"}, "pub-b": {"publisher_epoch": "epoch"}}}
        self.store = PostgresScopedPushStore(self.settings, self.reg, TOKEN)
        self.service = IdentityCatalogueService(self.store)

    def event(self, owner=0, seq=1, *, raw=None, status=None):
        event = {"delivery_schema_version": "1.1", "identity": self.owners[owner].copy(), "event_id": str(uuid.uuid4()),
                     "publisher_id": "pub-a" if owner == 0 else "pub-b", "publisher_epoch": "epoch",
                     "source_sequence": seq, "source": {"tool_origin": "MCP", "mcp_server_id": "notion", "source_version": None},
                     "trigger": "ISOLATED_TEST", "collected_at": datetime.now(UTC).isoformat()}
        if status:
            event.update(event_type="SOURCE_STATUS", status=status)
        else:
            tools = RAW if raw is None else raw
            event.update(event_type="TOOL_SNAPSHOT", snapshot_complete=True, normalizer_version="prototype-1", declared_tool_count=len(tools), raw_metadata=tools)
        return event

    def send(self, event, store=None):
        return (store or self.store).apply(event, event["event_type"])

    def active(self, owner=0):
        return self.service.for_identity(self.owners[owner]).active({"tool_origin": "MCP", "mcp_server_id": "notion"})

    def start_http(self):
        server = create_http_server(self.service, port=0, push=self.store)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def close():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.addCleanup(close)
        return "http://127.0.0.1:" + str(server.server_port)

    def test_two_employees_share_content_but_not_connection_or_status(self):
        a, b = self.send(self.event()), self.send(self.event(1))
        self.assertNotEqual(a["source_connection_id"], b["source_connection_id"])
        self.assertEqual(a["catalogue_id"], b["catalogue_id"])
        with self.settings.connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM public.capability_catalogues").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM public.metadata_source_connections").fetchone()[0], 2)
            # No global ACTIVE mutation for scoped content.
            self.assertEqual(c.execute("SELECT status FROM public.capability_catalogues").fetchone()[0], "READY")
        self.send(self.event(seq=2, status="DISCONNECTED"))
        with self.assertRaises(ServerError):
            self.active()
        self.assertTrue(self.active(1)["active"])
        self.send(self.event(seq=3))
        self.assertTrue(self.active()["active"])
        self.send(self.event(seq=4, raw=[]))
        with self.assertRaises(ServerError):
            self.active()
        self.assertTrue(self.active(1)["active"])

    def test_company_and_device_scope_and_pins_do_not_fallback(self):
        ack = self.send(self.event())
        owned = self.service.for_identity(self.owners[0]).catalogue(ack["catalogue_id"])
        record = owned["profiles"][0]["profile"]
        for field, value in (("company_id", "other-company"), ("device_id", "other-install"), ("user_id", "other-user")):
            other = dict(self.owners[0], **{field: value})
            bound = self.service.for_identity(other, ack["source_connection_id"])
            with self.assertRaises(ServerError):
                bound.catalogue(ack["catalogue_id"])
            with self.assertRaises(ServerError):
                bound.version(record["profile_id"], record["profile_version"])
        with self.assertRaises(ServerError):
            self.service.for_identity(None)

    def test_cross_instance_duplicate_and_changed_request_conflict(self):
        event = self.event()
        stores = [self.store, PostgresScopedPushStore(self.settings, self.reg, TOKEN)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda store: self.send(event, store), stores))
        self.assertEqual(replies[0], replies[1])
        restarted = PostgresScopedPushStore(self.settings, self.reg, TOKEN)
        self.assertEqual(self.send(event, restarted), replies[0])
        changed = copy.deepcopy(event)
        changed["trigger"] = "OTHER"
        with self.assertRaises(ServerError):
            self.send(changed)
        other = self.event(1)
        other["event_id"] = event["event_id"]  # Event ID uniqueness is scoped.
        self.assertNotEqual(self.send(other)["source_connection_id"], replies[0]["source_connection_id"])

    def test_sequence_owner_epoch_and_old_schema_rejected_atomically(self):
        event = self.event()
        ack = self.send(event)
        for field, value in (("publisher_id", "pub-b"), ("publisher_epoch", "other-epoch"), ("delivery_schema_version", "1.0")):
            changed = self.event(seq=2)
            changed[field] = value
            with self.assertRaises(ServerError):
                self.send(changed)
        with self.assertRaises(ServerError):
            self.send(self.event())
        malformed = self.event(1)
        malformed["identity"].pop("device_id")
        with self.assertRaises(ServerError):
            self.send(malformed)
        with self.settings.connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM public.metadata_source_connections").fetchone()[0], 1)
        self.assertEqual(self.active()["source_connection_id"], ack["source_connection_id"])

    def test_failure_rolls_back_connection_state_content_and_ack(self):
        with patch.object(self.store.repository, "save_catalogue", side_effect=RuntimeError("injected failure")), self.assertRaises(ServerError):
            self.send(self.event())
        with self.settings.connect() as c:
            for table in ("metadata_source_connections", "metadata_push_state_v2", "metadata_connection_catalogues", "capability_catalogues"):
                self.assertEqual(c.execute("SELECT count(*) FROM public." + table).fetchone()[0], 0)
        self.send(self.event())

    def test_different_connections_can_publish_concurrently(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(self.send, [self.event(), self.event(1, raw=[dict(RAW[0], description="Read another resource")])]))
        self.assertNotEqual(replies[0]["catalogue_id"], replies[1]["catalogue_id"])
        self.assertTrue(self.active()["active"])
        self.assertTrue(self.active(1)["active"])

    def test_http_push_lookup_batch_pins_state_and_missing_identity(self):
        base = self.start_http()
        ack = self.send(self.event())
        qs = urlencode(self.owners[0])
        path = "/v1/capability-profiles/catalogues/active?" + qs + "&tool_origin=MCP&mcp_server_id=notion"
        with urlopen(base + path, timeout=5) as response:
            self.assertEqual(json.load(response)["source_connection_id"], ack["source_connection_id"])
        body = {"request_id": "lookup", "identity": self.owners[0], "tool": {"mcp_server_id": "notion", "tool_name": "read_item"}, "client": {"profile_schema_versions_supported": ["1.1"]}}
        def post(path, body):
            req = Request(base+path, json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)
        reply = post("/v1/capability-profiles/resolve", body)
        self.assertEqual(reply["identity"], self.owners[0])
        batch = {"request_id": "batch", "identity": self.owners[0], "tools": [body["tool"]], "profile_schema_versions_supported": ["1.1"]}
        self.assertEqual(post("/v1/capability-profiles/batch-resolve", batch)["results"][0]["http_status"], 200)
        for path in ("/v1/capability-profiles/catalogues/"+ack["catalogue_id"],
                     "/v1/capability-profiles/"+reply["profile"]["profile_id"]+"/versions/"+reply["profile"]["profile_version"]):
            with urlopen(base+path+"?"+qs, timeout=5) as response:
                self.assertEqual(json.load(response)["identity"], self.owners[0])
            with self.assertRaises(HTTPError) as error:
                urlopen(base+path+"?"+urlencode(self.owners[1]), timeout=5)
            self.assertIn(error.exception.code, (404, 428))
        with self.assertRaises(HTTPError) as error:
            post("/v1/capability-profiles/resolve", {k:v for k,v in body.items() if k != "identity"})
        self.assertEqual(error.exception.code, 400)
        request = Request(base+"/v1/tool-metadata/state?"+urlencode(self.owners[1]), headers={"Authorization": "Bearer "+TOKEN})
        with urlopen(request, timeout=5) as response:
            self.assertEqual(json.load(response)["connections"], {})

    def test_module_real_http_delivery_and_restart(self):
        import tempfile
        from pathlib import Path
        module = str(ROOT.parent / "Metadata Module for Hermes")
        sys.path.insert(0, module)
        from metadata_bridge import Bridge
        from metadata_bridge.publisher import HttpPublisher
        base = self.start_http()
        with tempfile.TemporaryDirectory() as temp:
            bridge = Bridge(Path(temp), "pub-a", "epoch", identity=self.owners[0])
            bridge.enqueue_snapshot(self.event()["source"], RAW, snapshot_complete=True, collection_generation=1)
            bridge.deliver_once(HttpPublisher(base, TOKEN))
            row = bridge.inspect()["events"][0]
            self.assertEqual(row["state"], "ACKNOWLEDGED")
            restarted = Bridge(Path(temp), "pub-a", "epoch", identity=self.owners[0])
            self.assertEqual(restarted.inspect()["events"][0]["response"], row["response"])

    def test_builtin_sources_and_same_employee_second_device_are_independent(self):
        self.owners[1] = dict(self.owners[0], device_id="second-install")
        events = [self.event(), self.event(1)]
        for event in events:
            event["source"] = {"tool_origin": "HERMES_BUILTIN", "agent_id": "hermes", "source_version": "0.22.2"}
            event["raw_metadata"] = {"tools": [{"schema": {"name": "read_item", "description": "Read a file", "parameters": {"type": "object"}}}]}
        replies = [self.send(event) for event in events]
        self.assertNotEqual(replies[0]["source_connection_id"], replies[1]["source_connection_id"])
        self.assertEqual(replies[0]["catalogue_id"], replies[1]["catalogue_id"])
        for index in range(2):
            active = self.service.for_identity(self.owners[index]).active({"tool_origin": "HERMES_BUILTIN", "agent_id": "hermes", "agent_version": "0.22.2"})
            self.assertEqual(active["source_connection_id"], replies[index]["source_connection_id"])

    def test_old_unowned_catalogue_and_global_state_are_preserved_not_adopted(self):
        from capability_server.catalogue import prepare_catalogue
        from capability_server.classifier import StaticClassifier
        from capability_server.metadata_normalizer import normalize
        from capability_server.postgres_catalogue_repository import (
            PostgresCatalogueRepository,
        )
        old = PostgresCatalogueRepository(self.settings).save_catalogue(prepare_catalogue(normalize(RAW, "MCP", "notion"), StaticClassifier("notion")))
        with self.settings.connect() as c:
            before = c.execute("SELECT state FROM public.metadata_push_state").fetchone()[0]
            c.execute((ROOT/"migrations/006_identity_scoped_push.sql").read_text(encoding="utf-8"))
            self.assertEqual(c.execute("SELECT state FROM public.metadata_push_state").fetchone()[0], before)
            self.assertEqual(c.execute("SELECT count(*) FROM public.metadata_source_connections").fetchone()[0], 0)
        with self.assertRaises(ServerError):
            self.service.for_identity(self.owners[0]).catalogue(old["catalogue_id"])
        self.send(self.event())
        self.assertEqual(self.active()["catalogue_id"], old["catalogue_id"])
        with self.assertRaises(ServerError):
            self.active(1)

    def test_legacy_push_mode_refuses_scoped_delivery(self):
        import tempfile
        from pathlib import Path

        from capability_server.push import PushStore
        with tempfile.TemporaryDirectory() as temp:
            store = PushStore(Path(temp)/"state.json", self.reg, TOKEN)
            try:
                with self.assertRaises(ServerError) as caught:
                    store.apply(self.event(), "TOOL_SNAPSHOT")
                self.assertEqual(caught.exception.code, "SCOPED_MODE_REQUIRED")
            finally:
                store.close()


    def test_competing_publishers_for_one_owner_connection_have_one_winner(self):
        stores = [self.store, PostgresScopedPushStore(self.settings, self.reg, TOKEN)]
        events = [self.event(), self.event()]
        events[1]["publisher_id"] = "pub-b"
        def attempt(pair):
            store, event = pair
            try:
                self.send(event, store)
                return "ACCEPTED"
            except ServerError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, zip(stores, events)))
        self.assertCountEqual(results, ["ACCEPTED", "SOURCE_OWNER_CONFLICT"])
        with self.settings.connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM public.metadata_source_connections").fetchone()[0], 1)

    def test_failed_or_revoked_content_cannot_be_republished_or_pinned(self):
        ack = self.send(self.event())
        owned = self.service.for_identity(self.owners[0]).catalogue(ack["catalogue_id"])
        profile = owned["profiles"][0]["profile"]
        for status in ("FAILED", "REVOKED"):
            with self.settings.connect() as c:
                c.execute("UPDATE public.capability_catalogues SET status=%s WHERE catalogue_id=%s", (status, ack["catalogue_id"]))
            with self.assertRaises(ServerError):
                self.service.for_identity(self.owners[0]).catalogue(ack["catalogue_id"])
            with self.assertRaises(ServerError):
                self.service.for_identity(self.owners[0]).version(profile["profile_id"], profile["profile_version"])
            with self.assertRaises(ServerError):
                self.send(self.event(seq=2))
        with self.settings.connect() as c:
            self.assertEqual(len(c.execute("SELECT state FROM public.metadata_push_state_v2").fetchone()[0]["events"]), 1)
