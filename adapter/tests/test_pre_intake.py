"""PRE intake mode: fake Plugin Context, fake loopback ARSF; no Hermes, Profile Server or Tool.

The fake ARSF mirrors only the shape the Adapter depends on: 202 receipt with the
six keys, idempotent replay of identical bytes, 409 for a different body on the
same (session_id, call_id), 503, the public status view, and malformed answers.
"""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
intake = importlib.import_module("ctrlai_adapter.pre_intake")
registry = importlib.import_module("ctrlai_adapter.hermes_registry")

REGISTRY_NAME = "mcp__fixture_srv__list_things"
IDENTITY = registry.MCPIdentityObservation(
    True, "matched_at_lookup", REGISTRY_NAME, "fixture-srv", "list_things", "scope")
PREFIX = "CTRL+AI PRE intake trial: Tool not executed"


class FakeContext:
    def __init__(self, settings):
        self.settings = dict(settings)
        self.hooks = []
        self.queries = []
        self.unload_callbacks = []

    def get_config(self, key, default=None):
        self.queries.append(key)
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks.append((name, callback))

    def on_unload(self, callback):
        # Since the POST observation merge, register() also hands the context a
        # teardown callback (storage close); recorded, never called here.
        self.unload_callbacks.append(callback)


class FakeArsf(BaseHTTPRequestHandler):
    """Per-server state lives on the server object (``self.server.state``)."""

    def log_message(self, *args):
        pass

    def _send(self, status, body, *, content_type="application/json", raw=None):
        payload = raw if raw is not None else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        state = self.server.state
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        state["posts"].append(raw)
        mode = state.get("mode", "normal")
        if mode == "hang":
            threading.Event().wait(state.get("hang_seconds", 3))
            return
        if mode == "garbage":
            return self._send(202, None, raw=b"{not json")
        if mode == "html":
            return self._send(202, None, content_type="text/html", raw=b"<html></html>")
        if mode == "503":
            return self._send(503, {"request_id": None, "status": "FAILED",
                                    "error": {"code": "STATE_STORE_UNAVAILABLE", "retryable": True}})
        request = json.loads(raw)
        key = (request["session_id"], request["call_id"])
        if key in state["calls"] and state["calls"][key][0] != raw:
            return self._send(409, {"request_id": request["request_id"], "status": "FAILED",
                                    "error": {"code": "IDEMPOTENCY_CONFLICT", "retryable": False}})
        raw_stored, evaluation_id = state["calls"].setdefault(key, (raw, f"eval-{len(state['calls']) + 1}"))
        status = state.get("initial_status", "RESOLVING_PROFILE")
        receipt = {"request_id": request["request_id"], "evaluation_id": evaluation_id,
                   "session_id": request["session_id"], "call_id": request["call_id"],
                   "status": status, "status_url": "https://attacker.invalid/never-followed"}
        if mode == "wrong_ids":
            receipt["request_id"] = "other-request"
        if mode == "extra_key":
            receipt["decision"] = "ALLOW"
        if mode == "bad_eval_id":
            receipt["evaluation_id"] = "../pei"
        self._send(202, receipt)

    def do_GET(self):
        state = self.server.state
        state["gets"].append(self.path)
        evaluation_id = self.path.rsplit("/", 1)[-1]
        match = [(key, value) for key, value in state["calls"].items() if value[1] == evaluation_id]
        if not match:
            return self._send(404, {"request_id": None, "status": "FAILED",
                                    "error": {"code": "EVALUATION_NOT_FOUND", "retryable": False}})
        (session_id, call_id), (raw, _) = match[0]
        request = json.loads(raw)
        view = {"request_id": request["request_id"], "evaluation_id": evaluation_id,
                "session_id": session_id, "call_id": call_id,
                "status": state.get("view_status", "PEI_READY"), "received_at": "2026-10-29T00:00:00Z"}
        if view["status"] == "FAILED":
            view["failure"] = {"code": state.get("view_failure", "CATALOGUE_UNAVAILABLE"), "retryable": False}
        self._send(200, view)


class PreIntakeTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeArsf)
        self.server.state = {"posts": [], "gets": [], "calls": {}}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.stop_server)
        self.port = self.server.server_address[1]
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.identity = self.stack.enter_context(patch.object(
            intake, "observe_registered_mcp_identity", return_value=IDENTITY))
        self.stack.enter_context(patch.dict("os.environ", {}, clear=False))
        import os
        os.environ.pop("CTRLAI_ADAPTER_G3_TEST_ENABLED", None)

    def stop_server(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def register(self, **overrides):
        settings = {"ctrlai_execution_mode": "pre_intake",
                    "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}"}
        settings.update(overrides)
        context = FakeContext(settings)
        adapter.register(context)
        # pre_intake registers the PRE callback first; the POST observation hook
        # (merged from upstream) coexists after it and is not driven by this suite.
        self.assertEqual([("pre_tool_call", context.hooks[0][1]),
                          ("post_tool_call", adapter._on_post_tool_call)], context.hooks)
        self.assertEqual(1, len(context.unload_callbacks))
        return context, context.hooks[0][1]

    def call(self, callback, *, call_id="call-1", session_id="session-1", args=None,
             tool_name=REGISTRY_NAME):
        return callback(tool_name=tool_name, tool_call_id=call_id, session_id=session_id,
                        args={"max_results": 1} if args is None else args,
                        task_id="task", turn_id="turn", api_request_id="api")

    def assert_blocked(self, result, outcome):
        self.assertEqual({"action", "message"}, set(result))
        self.assertEqual("block", result["action"])
        self.assertTrue(result["message"].startswith(PREFIX), result["message"])
        self.assertTrue(result["message"].endswith(f"intake={outcome}"), result["message"])
        self.assertNotIn("DENY", result["message"])

    # -- registration -----------------------------------------------------

    def test_registration_reads_url_and_timeout_from_trusted_settings_only(self):
        context, callback = self.register()
        self.assertEqual(["ctrlai_execution_mode", "ctrlai_arsf_url",
                          "ctrlai_arsf_timeout_seconds"], context.queries)
        self.assertEqual(("http", "127.0.0.1", self.port, 5.0),
                         (callback.endpoint.scheme, callback.endpoint.host,
                          callback.endpoint.port, callback.endpoint.timeout))
        _, custom = self.register(ctrlai_arsf_timeout_seconds=2)
        self.assertEqual(2.0, custom.endpoint.timeout)

    def test_url_forms(self):
        ok = {"http://127.0.0.1:8200": ("http", "127.0.0.1", 8200),
              "http://localhost:8200/": ("http", "localhost", 8200),
              "http://[::1]:8200": ("http", "::1", 8200),
              "https://arsf.example.test": ("https", "arsf.example.test", 443),
              "https://arsf.example.test:8443": ("https", "arsf.example.test", 8443)}
        for url, expected in ok.items():
            endpoint = intake.ArsfEndpoint(url)
            self.assertEqual(expected, (endpoint.scheme, endpoint.host, endpoint.port), url)
        refused = ["http://arsf.example.test:8200", "http://10.0.0.5:8200", "ftp://127.0.0.1",
                   "127.0.0.1:8200", "http://127.0.0.1:8200/v1", "http://127.0.0.1:8200?x=1",
                   "http://127.0.0.1:8200#f", "http://user:pw@127.0.0.1:8200", "http://127.0.0.1:0",
                   "http://127.0.0.1:70000", " http://127.0.0.1:8200", "", "http://", None, 8200,
                   b"http://127.0.0.1:8200", "https://arsf.example.test/path"]
        for url in refused:
            with self.assertRaises(intake.IntakeConfigError, msg=repr(url)):
                intake.ArsfEndpoint(url)
        for timeout in (0, -1, 0.05, 61, True, "5", float("nan"), float("inf")):
            with self.assertRaises(intake.IntakeConfigError, msg=repr(timeout)):
                intake.ArsfEndpoint("http://127.0.0.1:8200", timeout=timeout)

    def test_refused_settings_register_a_rejecting_callback_without_http(self):
        for settings in ({"ctrlai_execution_mode": "pre_intake"},
                         {"ctrlai_execution_mode": "pre_intake", "ctrlai_arsf_url": "http://10.0.0.5:8200"},
                         {"ctrlai_execution_mode": "pre_intake", "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}",
                          "ctrlai_arsf_timeout_seconds": "fast"},
                         {"ctrlai_execution_mode": "pre_intake", "ctrlai_arsf_url": 8200}):
            context = FakeContext(settings)
            adapter.register(context)
            callback = context.hooks[0][1]
            self.assertIs(adapter._on_router_block, callback)
            self.assertEqual("block", self.call(callback)["action"])
        self.assertEqual([], self.server.state["posts"])

    def test_g3_enabled_refuses_registration_and_later_calls(self):
        with patch.dict("os.environ", {"CTRLAI_ADAPTER_G3_TEST_ENABLED": "1"}):
            _, callback = self.register()
            self.assertIs(adapter._on_router_block, callback)
        _, callback = self.register()
        with patch.dict("os.environ", {"CTRLAI_ADAPTER_G3_TEST_ENABLED": "1"}):
            self.assert_blocked(self.call(callback), "not_sent")
        self.assertEqual([], self.server.state["posts"])

    # -- the Hook path ----------------------------------------------------

    def test_accepted_receipt_is_recorded_and_the_tool_is_still_blocked(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.assertEqual(1, len(self.server.state["posts"]))
        sent = json.loads(self.server.state["posts"][0])
        self.assertEqual({"origin": "mcp", "tool_name": "list_things", "mcp_server_id": "fixture-srv"},
                         sent["tool"])
        self.assertEqual(("session-1", "call-1", {"max_results": 1}, {"data_source": "LIVE"}),
                         (sent["session_id"], sent["call_id"], sent["arguments"], sent["context"]))
        self.identity.assert_called_once_with(REGISTRY_NAME)
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual(("accepted", "eval-1", "RESOLVING_PROFILE", 202, 1, sent["request_id"]),
                         (record["outcome"], record["evaluation_id"], record["status"],
                          record["http_status"], record["attempts"], record["request_id"]))
        self.assertNotIn("arguments", record)

    def test_resend_of_the_same_call_reuses_request_id_and_keeps_evaluation_id(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.assert_blocked(self.call(callback), "accepted")
        posts = self.server.state["posts"]
        self.assertEqual(2, len(posts))
        self.assertEqual(posts[0], posts[1])  # identical bytes, identical request_id
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual(("eval-1", 2), (record["evaluation_id"], record["attempts"]))

    def test_same_call_with_a_different_input_is_a_conflict_and_is_not_sent(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        before = callback.store.lookup("session-1", "call-1")
        self.assert_blocked(self.call(callback, args={"max_results": 2}), "conflict")
        self.assertEqual(1, len(self.server.state["posts"]))
        self.assertEqual(before, callback.store.lookup("session-1", "call-1"))
        # type(IDENTITY): other test modules reload hermes_registry during discovery.
        other = type(IDENTITY)(True, "matched_at_lookup", REGISTRY_NAME,
                               "other-srv", "list_things", "scope")
        with patch.object(intake, "observe_registered_mcp_identity", return_value=other):
            self.assert_blocked(self.call(callback), "conflict")
        self.assertEqual(1, len(self.server.state["posts"]))

    def test_receipt_already_failed_is_distinguished_from_accepted(self):
        self.server.state["initial_status"] = "FAILED"
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "evaluation_failed")
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual(("FAILED", "eval-1"), (record["status"], record["evaluation_id"]))

    def test_fast_pei_ready_receipt_is_accepted_not_execution(self):
        self.server.state["initial_status"] = "PEI_READY"
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.assertEqual("PEI_READY", callback.store.lookup("session-1", "call-1")["status"])

    def test_non_202_answers_are_rejected_with_their_code(self):
        _, callback = self.register()
        self.server.state["mode"] = "503"
        self.assert_blocked(self.call(callback), "rejected")
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual((503, "STATE_STORE_UNAVAILABLE", None),
                         (record["http_status"], record["failure_code"], record["evaluation_id"]))
        # A later ARSF-side conflict (its store already holds a different body) is also "rejected".
        self.server.state["mode"] = "normal"
        self.server.state["calls"][("session-1", "call-1")] = (b"{}", "eval-x")
        self.assert_blocked(self.call(callback), "rejected")
        self.assertEqual((409, "IDEMPOTENCY_CONFLICT"),
                         (callback.store.lookup("session-1", "call-1")["http_status"],
                          callback.store.lookup("session-1", "call-1")["failure_code"]))

    def test_malformed_mismatched_or_unsafe_receipts_are_transport_failures(self):
        _, callback = self.register()
        for mode in ("garbage", "html", "wrong_ids", "extra_key", "bad_eval_id"):
            self.server.state["mode"] = mode
            self.server.state["calls"].clear()
            self.assert_blocked(self.call(callback, call_id=mode), "transport_failed")
            record = callback.store.lookup("session-1", mode)
            self.assertIsNone(record["evaluation_id"], mode)
        self.assertEqual([], self.server.state["gets"])  # status_url never followed

    def test_timeout_and_unreachable_server(self):
        _, callback = self.register(ctrlai_arsf_timeout_seconds=0.5)
        self.server.state["mode"] = "hang"
        self.server.state["hang_seconds"] = 1.5
        self.assert_blocked(self.call(callback), "transport_failed")
        self.assertIsNone(callback.store.lookup("session-1", "call-1")["http_status"])
        self.stop_server()
        self.assert_blocked(self.call(callback, call_id="call-2"), "transport_failed")

    def test_identity_failure_and_non_mcp_tools_send_nothing(self):
        _, callback = self.register()
        self.identity.return_value = type(IDENTITY)(False, "not_registered")
        self.assert_blocked(self.call(callback), "not_sent")
        self.identity.return_value = IDENTITY
        self.assert_blocked(self.call(callback, tool_name="terminal", args={"command": "pwd"}), "not_sent")
        self.assert_blocked(self.call(callback, tool_name=None), "not_sent")
        self.assert_blocked(self.call(callback, args="not a dict"), "not_sent")
        self.assertEqual([], self.server.state["posts"])

    def test_status_follow_up_uses_configured_base_and_validated_evaluation_id(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        view = intake.fetch_evaluation_status(callback.endpoint, callback.store, "session-1", "call-1")
        self.assertEqual(("PEI_READY", "accepted", None), (view["status"], view["outcome"], view["failure_code"]))
        self.assertEqual(["/v1/runtime/evaluations/eval-1"], self.server.state["gets"])
        self.server.state["view_status"], self.server.state["view_failure"] = "FAILED", "TOOL_NOT_IN_METADATA"
        view = intake.fetch_evaluation_status(callback.endpoint, callback.store, "session-1", "call-1")
        self.assertEqual(("FAILED", "evaluation_failed", "TOOL_NOT_IN_METADATA"),
                         (view["status"], view["outcome"], view["failure_code"]))
        self.assertIsNone(intake.fetch_evaluation_status(callback.endpoint, callback.store, "session-1", "nope"))

    def test_store_is_bounded_and_evicts_oldest(self):
        store = intake.IntakeStore(max_entries=2)
        router = intake.make_intake_router(f"http://127.0.0.1:{self.port}", store=store)
        for call_id in ("a", "b", "c"):
            self.assert_blocked(self.call(router, call_id=call_id), "accepted")
        self.assertEqual((2, 1, None), (len(store), store.evictions, store.lookup("session-1", "a")))
        # The evicted call now carries a fresh request_id: the fake ARSF (like the real one) refuses it.
        self.assert_blocked(self.call(router, call_id="a"), "rejected")
        self.assertEqual(409, store.lookup("session-1", "a")["http_status"])

    def test_other_modes_are_unchanged(self):
        context = FakeContext({})
        adapter.register(context)
        self.assertIs(adapter._on_pre_tool_call, context.hooks[0][1])
        context = FakeContext({"ctrlai_execution_mode": "policy", "ctrlai_guard_port": self.port})
        adapter.register(context)
        self.assertEqual(["ctrlai_execution_mode", "ctrlai_guard_port"], context.queries)
        self.assertEqual([], self.server.state["posts"])


if __name__ == "__main__":
    unittest.main()
