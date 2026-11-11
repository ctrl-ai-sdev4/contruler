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
        new = key not in state["calls"]
        raw_stored, evaluation_id = state["calls"].setdefault(key, (raw, f"eval-{len(state['calls']) + 1}"))
        status = state.get("initial_status", "RESOLVING_PROFILE")
        receipt = {"request_id": request["request_id"], "evaluation_id": evaluation_id,
                   "session_id": request["session_id"], "call_id": request["call_id"],
                   "status": status, "status_url": "https://attacker.invalid/never-followed",
                   "state_epoch": state["epoch"]}
        failure = continuity_check(state, request) if new else state.get("receipts", {}).get(key)
        if mode == "failed_supply" and failure is None:   # FAILED at receipt for a non-continuity reason
            failure = {"code": "PROFILE_SUPPLY_UNCONFIGURED", "retryable": False}
        if new:
            state.setdefault("receipts", {})[key] = failure
            if failure is None and status != "FAILED":
                state.setdefault("started", {})[key] = id(raw)     # the session now exists server-side
        if failure is not None:
            receipt["status"], receipt["failure"] = "FAILED", failure
        if mode == "no_epoch":
            del receipt["state_epoch"]
        if mode == "other_epoch_accepted":          # a non-conforming server: accepts, other generation
            receipt["state_epoch"] = "x" * 32
            receipt.pop("failure", None); receipt["status"] = status
        if mode == "failure_on_ok":
            receipt["failure"] = {"code": "X", "retryable": False}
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



def continuity_check(state, request):
    """What the real ARSF does at receipt (2026-11-05): compare the PRE's continuity
    declaration with the sessions this (fake) generation holds. Returns a FAILED
    receipt failure or None. `state["epoch"]` is the fake server's state_epoch and
    `state["sessions"]` the sessions it holds (added when a start is accepted)."""
    continuity = request["context"].get("continuity") or {}
    # Held sessions follow the stored calls: a test that clears `calls` (a fresh
    # server) thereby forgets its sessions too.
    started = state.setdefault("started", {})           # key -> id(raw) of the call that started it
    sessions = {key[0] for key, (raw, _) in state["calls"].items() if started.get(key) == id(raw)}
    if continuity.get("session_start") is True:
        if request["session_id"] in sessions:
            return {"code": "SESSION_CONTINUITY_REQUIRED", "retryable": False}
        return None
    if request["session_id"] not in sessions or continuity.get("state_epoch") != state["epoch"]:
        return {"code": "SESSION_CONTINUITY_LOST", "retryable": False}
    return None


class PreIntakeTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeArsf)
        self.server.state = {"posts": [], "gets": [], "calls": {}, "epoch": "e" * 32}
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
        self.assertEqual(("session-1", "call-1", {"max_results": 1},
                          {"data_source": "LIVE", "continuity": {"session_start": True}}),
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


class ContinuityTests(PreIntakeTests):
    """Session continuity (2026-11-05): what this side declares, binds and refuses."""

    def sent(self, index):
        return json.loads(self.server.state["posts"][index])

    def restart_server(self):
        """What an ARSF restart leaves behind: a new generation, no sessions, no evaluations."""
        self.server.state["calls"].clear()
        self.server.state["epoch"] = "n" * 32

    def test_first_call_declares_a_start_later_calls_declare_the_bound_epoch(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.assertEqual({"session_start": True}, self.sent(0)["context"]["continuity"])
        self.assertEqual("e" * 32, callback.store.lookup("session-1", "call-1")["receipt_epoch"])
        self.assertEqual({"session_id": "session-1", "state_epoch": "e" * 32, "lost": None},
                         callback.store.bindings.view("session-1"))
        self.assert_blocked(self.call(callback, call_id="call-2"), "accepted")
        self.assertEqual({"state_epoch": "e" * 32}, self.sent(1)["context"]["continuity"])
        # Another session is independent: its own start, its own binding.
        self.assert_blocked(self.call(callback, session_id="session-2"), "accepted")
        self.assertEqual({"session_start": True}, self.sent(2)["context"]["continuity"])
        self.assertEqual(2, len(callback.store.bindings))

    def test_a_repeat_of_the_first_call_resends_its_original_start_declaration(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.assert_blocked(self.call(callback, call_id="call-2"), "accepted")   # the session is bound now
        self.assert_blocked(self.call(callback), "accepted")                     # repeat of call-1
        posts = self.server.state["posts"]
        self.assertEqual(posts[0], posts[2])     # same bytes: continuity is not part of the call's input
        self.assertEqual({"session_start": True}, self.sent(2)["context"]["continuity"])
        self.assertEqual({"session_start": True}, callback.store.lookup("session-1", "call-1")["continuity"])

    def test_after_a_server_restart_the_session_is_refused_and_nothing_more_is_sent(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.restart_server()
        self.assert_blocked(self.call(callback, call_id="call-2"), "continuity_lost")
        record = callback.store.lookup("session-1", "call-2")
        self.assertEqual(("FAILED", "SESSION_CONTINUITY_LOST", "continuity_lost", "n" * 32),
                         (record["status"], record["failure_code"], record["outcome"], record["receipt_epoch"]))
        self.assertEqual({"state_epoch": "e" * 32}, self.sent(1)["context"]["continuity"])   # the old binding
        # Marked lost, bound epoch kept (never refreshed to the new generation's):
        self.assertEqual({"session_id": "session-1", "state_epoch": "e" * 32, "lost": "SESSION_CONTINUITY_LOST"},
                         callback.store.bindings.view("session-1"))
        self.assert_blocked(self.call(callback, call_id="call-3"), "continuity_lost")
        self.assertEqual(2, len(self.server.state["posts"]))                 # call-3 was not sent
        self.assertIsNone(callback.store.lookup("session-1", "call-3"))      # no record, no new ids
        # A NEW session on the restarted server works (an explicit new session_id).
        self.assert_blocked(self.call(callback, session_id="session-2"), "accepted")
        self.assertEqual({"session_start": True}, self.sent(2)["context"]["continuity"])
        self.assertEqual("n" * 32, callback.store.bindings.view("session-2")["state_epoch"])

    def test_after_an_adapter_restart_an_existing_session_is_refused_not_resumed(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        _, reloaded = self.register()                 # new store, new bindings: the server keeps the session
        self.assert_blocked(self.call(reloaded, call_id="call-2"), "continuity_lost")
        self.assertEqual({"session_start": True}, self.sent(1)["context"]["continuity"])
        record = reloaded.store.lookup("session-1", "call-2")
        self.assertEqual("SESSION_CONTINUITY_REQUIRED", record["failure_code"])
        self.assertEqual({"session_id": "session-1", "state_epoch": None, "lost": "SESSION_CONTINUITY_REQUIRED"},
                         reloaded.store.bindings.view("session-1"))
        self.assert_blocked(self.call(reloaded, call_id="call-3"), "continuity_lost")
        self.assertEqual(2, len(self.server.state["posts"]))

    def test_an_accepted_receipt_from_another_generation_is_not_followed(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "accepted")
        self.server.state["mode"] = "other_epoch_accepted"
        self.assert_blocked(self.call(callback, call_id="call-2"), "continuity_lost")
        record = callback.store.lookup("session-1", "call-2")
        self.assertEqual(("RESOLVING_PROFILE", None, "x" * 32), (record["status"], record["failure_code"],
                                                                 record["receipt_epoch"]))
        self.assertEqual({"session_id": "session-1", "state_epoch": "e" * 32, "lost": "EPOCH_MISMATCH"},
                         callback.store.bindings.view("session-1"))
        self.server.state["mode"] = "normal"
        self.assert_blocked(self.call(callback, call_id="call-3"), "continuity_lost")
        self.assertEqual(2, len(self.server.state["posts"]))

    def test_a_receipt_without_the_epoch_or_with_a_failure_on_a_live_status_is_refused(self):
        _, callback = self.register()
        for mode in ("no_epoch", "failure_on_ok"):
            with self.subTest(mode=mode):
                self.server.state["mode"] = mode
                self.assert_blocked(self.call(callback, session_id=mode), "transport_failed")
                self.assertEqual({"session_id": mode, "state_epoch": None, "lost": None},
                                 callback.store.bindings.view(mode))            # nothing bound, nothing lost
        self.server.state["mode"] = "normal"
        # Not bound, so the next call of such a session is a start again; the (real or fake) server
        # that DID create the session then refuses it -- fail-closed, never a silent rebind.
        self.assert_blocked(self.call(callback, session_id="no_epoch", call_id="later"), "continuity_lost")
        self.assertEqual({"session_start": True}, self.sent(2)["context"]["continuity"])
        self.assertEqual("SESSION_CONTINUITY_REQUIRED", callback.store.lookup("no_epoch", "later")["failure_code"])

    def test_a_failed_receipt_for_another_reason_is_not_a_continuity_refusal_and_binds_nothing(self):
        self.server.state["mode"] = "failed_supply"
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "evaluation_failed")
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual("PROFILE_SUPPLY_UNCONFIGURED", record["failure_code"])
        self.assertEqual({"session_id": "session-1", "state_epoch": None, "lost": None},
                         callback.store.bindings.view("session-1"))
        self.server.state["mode"] = "normal"
        self.assert_blocked(self.call(callback, call_id="call-2"), "accepted")
        self.assertEqual({"session_start": True}, self.sent(1)["context"]["continuity"])

    def test_bindings_are_made_once_lost_for_good_and_bounded(self):
        b = intake.SessionBindings(max_entries=2)
        self.assertTrue(b.bind("s1", "e1"))
        self.assertFalse(b.bind("s1", "e2"))                  # never rebound
        self.assertEqual(("e1", None), b.lookup("s1"))
        b.mark_lost("s1", "SESSION_CONTINUITY_LOST")
        b.mark_lost("s1", "OTHER")                            # first reason kept
        self.assertEqual(("e1", "SESSION_CONTINUITY_LOST"), b.lookup("s1"))
        self.assertFalse(b.bind("s1", "e3"))                  # lost stays lost
        b.bind("s2", "e1"); b.bind("s3", "e1")                # s1 evicted (oldest)
        self.assertEqual((None, None), b.lookup("s1"))
        self.assertEqual((1, 1, 2), (b.evictions, b.lost_count, len(b)))
        self.assertNotIn("arguments", json.dumps(b.view("s2")))


if __name__ == "__main__":
    unittest.main()
