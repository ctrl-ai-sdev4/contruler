"""guard_control mode: fake Plugin Context, fake loopback ARSF (PRE 202 + scripted control reads);
no Hermes, Profile Server, Decision Engine or Tool.

The fake ARSF mirrors only what the Adapter depends on: the 202 receipt (six keys,
idempotent replay of identical bytes, 409 on a different body) and the control
read `GET .../{evaluation_id}/control` (200 with the control body, schema 1.0
since 2026-11-02: {control_schema_version, evaluation_id, control_status, result,
failure}, in PENDING/READY/FAILED; 401/404/503 answers, malformed answers, the
earlier 9-key body). Every answer is scripted per test; nothing here decides
anything.
"""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
intake = importlib.import_module("ctrlai_adapter.pre_intake")
control = importlib.import_module("ctrlai_adapter.guard_control")
registry = importlib.import_module("ctrlai_adapter.hermes_registry")

REGISTRY_NAME = "mcp__fixture_srv__list_things"
IDENTITY = registry.MCPIdentityObservation(
    True, "matched_at_lookup", REGISTRY_NAME, "fixture-srv", "list_things", "scope")
PREFIX = "CTRL+AI guard control: Tool not executed"
TOKEN = "ctl-fixture-token"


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
        self.unload_callbacks.append(callback)


DIRECTIVES = {"ALLOW": "CONTINUE", "DENY": "BLOCK", "ESCALATE": "REQUEST_USER_DECISION",
              "TRANSFORM": "REQUEST_REVISION"}
MESSAGE = {"title": "Confirmation needed", "risks": ["Data could leave the workspace."], "unchecked": []}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "message_ids", "max": 50, "current": 150,
             "instruction": "Reduce message_ids to 50 or fewer and send the request again."}
DROP = object()


def normal_result(request, evaluation_id, decision="ALLOW", directive=None, **change):
    """EN's normal result for this call (schema 1.0 `result`)."""
    result = {"tool_call": {"request_id": request["request_id"], "session_id": request["session_id"],
                            "call_id": request["call_id"]},
              "decision_id": "dec-fixture-1", "evaluation_id": evaluation_id, "decision": decision,
              "directive": DIRECTIVES.get(decision) if directive is None else directive}
    if decision == "ESCALATE":
        result["message"] = json.loads(json.dumps(MESSAGE))
    if decision == "TRANSFORM":
        result["transform"] = json.loads(json.dumps(TRANSFORM))
    for key, value in change.items():
        if value is DROP:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def control_body(request, evaluation_id, status="READY", result=None, failure=None, version="1.0"):
    body = {"control_schema_version": version, "evaluation_id": evaluation_id,
            "control_status": status, "result": result, "failure": failure}
    if version is DROP:
        del body["control_schema_version"]
    return body


def legacy_9_key_body(request, evaluation_id, decision="ALLOW", directive="CONTINUE"):
    """The body ARSF served before control schema 1.0."""
    return {"request_id": request["request_id"], "evaluation_id": evaluation_id,
            "session_id": request["session_id"], "call_id": request["call_id"],
            "control_status": "READY", "decision": decision, "directive": directive,
            "block_reason": None, "failure": None}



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


class FakeArsf(BaseHTTPRequestHandler):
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
        if self.path.endswith("/result"):            # loop tests (2026-11-05): a minimal valid ACK
            cb = json.loads(raw)
            n = state["results"] = state.get("results", 0) + 1
            return self._send(200, {"request_id": cb["request_id"], "evaluation_id": self.path.rsplit("/", 2)[-2],
                                    "session_id": cb["session_id"], "call_id": cb["call_id"],
                                    "status": "RESULT_RECORDED", "execution": cb["execution"],
                                    "call_index": n - 1, "next_state_index": n,
                                    "result_summary": {"result_present": cb["result"] is not None}})
        state["posts"].append(raw)
        if state.get("intake_mode") == "drop_before":           # 2026-11-06: never reaches the store
            state["intake_mode"] = None
            self.close_connection = True
            return
        if state.get("intake_mode") == "502":
            state["intake_mode"] = None
            return self._send(502, {"status": "FAILED", "error": {"code": "BAD_GATEWAY", "retryable": True}})
        if state.get("intake_mode") == "503":
            return self._send(503, {"request_id": None, "status": "FAILED",
                                    "error": {"code": "STATE_STORE_UNAVAILABLE", "retryable": True}})
        request = json.loads(raw)
        key = (request["session_id"], request["call_id"])
        if key in state["calls"] and state["calls"][key][0] != raw:
            return self._send(409, {"request_id": request["request_id"], "status": "FAILED",
                                    "error": {"code": "IDEMPOTENCY_CONFLICT", "retryable": False}})
        new = key not in state["calls"]
        _, evaluation_id = state["calls"].setdefault(key, (raw, f"eval-{len(state['calls']) + 1}"))
        receipt = {"request_id": request["request_id"], "evaluation_id": evaluation_id,
                   "session_id": request["session_id"], "call_id": request["call_id"],
                   "status": state.get("initial_status", "RESOLVING_PROFILE"),
                   "status_url": f"/v1/runtime/evaluations/{evaluation_id}",
                   "state_epoch": state.setdefault("epoch", "c" * 32)}
        # Session continuity (2026-11-05), as the real ARSF does it at receipt.
        failure = continuity_check(state, request) if new else state.setdefault("receipts", {}).get(key)
        if new:
            state.setdefault("receipts", {})[key] = failure
            if failure is None and receipt["status"] != "FAILED":
                state.setdefault("started", {})[key] = id(raw)
        if failure is not None:
            receipt["status"], receipt["failure"] = "FAILED", failure
        drops = state.get("drop_receipts", 0)                   # 2026-11-06: stored, answer lost
        if drops:
            state["drop_receipts"] = drops - 1
            state["dropped"] = state.get("dropped", 0) + 1
            self.close_connection = True
            return
        self._send(202, receipt)

    def do_GET(self):
        state = self.server.state
        state["gets"].append((self.path, self.headers.get("Authorization")))
        if not self.path.endswith("/control"):
            return self._send(404, {"status": "FAILED", "error": {"code": "NOT_FOUND", "retryable": False}})
        evaluation_id = self.path.rsplit("/", 2)[-2]
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"status": "FAILED", "error": {"code": "UNAUTHORIZED", "retryable": False}})
        match = [(key, value) for key, value in state["calls"].items() if value[1] == evaluation_id]
        if not match:
            return self._send(404, {"status": "FAILED", "error": {"code": "EVALUATION_NOT_FOUND", "retryable": False}})
        (session_id, call_id), (raw, _) = match[0]
        request = json.loads(raw)
        script = state["script"]            # list of callables(request, evaluation_id) -> (status, body|raw)
        index = min(state["reads"], len(script) - 1)
        state["reads"] += 1
        status, body = script[index](request, evaluation_id)
        if isinstance(body, bytes):
            return self._send(status, None, raw=body)
        self._send(status, body)


def ready(decision="ALLOW", directive=None, **change):
    return lambda request, eid: (200, control_body(
        request, eid, "READY", normal_result(request, eid, decision, directive, **change)))


def pending():
    return lambda request, eid: (200, control_body(request, eid, "PENDING"))


def failed(code="DECISION_SOURCE_UNCONFIGURED", stage="decision", retryable=False):
    return lambda request, eid: (200, control_body(request, eid, "FAILED", failure={
        "code": code, "retryable": retryable, "stage": stage}))


class GuardControlTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeArsf)
        self.server.state = {"posts": [], "gets": [], "calls": {}, "reads": 0, "script": [ready()]}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.stop_server)
        self.port = self.server.server_address[1]
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.identity = self.stack.enter_context(patch.object(
            intake, "observe_registered_mcp_identity", return_value=IDENTITY))
        self.stack.enter_context(patch.dict("os.environ", {}, clear=False))
        os.environ.pop("CTRLAI_ADAPTER_G3_TEST_ENABLED", None)

    def stop_server(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def register(self, **overrides):
        settings = {"ctrlai_execution_mode": "guard_control",
                    "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}",
                    "ctrlai_control_token": TOKEN,
                    "ctrlai_control_deadline_seconds": 3,
                    "ctrlai_control_poll_seconds": 0.05}
        settings.update(overrides)
        context = FakeContext(settings)
        discovery = sys.modules.get("tools.local_tool_discovery")
        previous_guard = discovery.current_guard() if discovery is not None else None
        adapter.register(context)
        # Execute all registered cleanup even if a later assertion fails.
        for cleanup in context.unload_callbacks:
            self.addCleanup(cleanup)
        self.assertEqual([("pre_tool_call", context.hooks[0][1]),
                          ("post_tool_call", adapter._on_post_tool_call)], context.hooks)
        expected = [adapter._post_tool_observations.close]
        discovery = sys.modules.get("tools.local_tool_discovery")
        guard = discovery.current_guard() if discovery is not None else None
        if guard is not None and guard is not previous_guard:
            expected.append(guard.close)
        # Hermes-capable hosts also register a discovery guard. Check the exact
        # resources and release them rather than assuming one callback everywhere.
        self.assertCountEqual(expected, context.unload_callbacks)
        return context, context.hooks[0][1]

    def call(self, callback, *, call_id="call-1", session_id="session-1", args=None,
             tool_name=REGISTRY_NAME):
        return callback(tool_name=tool_name, tool_call_id=call_id, session_id=session_id,
                        args={"max_results": 1} if args is None else args,
                        task_id="task", turn_id="turn", api_request_id="api")

    def script(self, *steps):
        self.server.state["script"] = list(steps)
        self.server.state["reads"] = 0

    def assert_blocked(self, result, outcome):
        self.assertEqual({"action", "message"}, set(result))
        self.assertEqual("block", result["action"])
        if outcome == "revision_requested":
            self.assertEqual(TRANSFORM["instruction"], result["message"])
            return
        self.assertTrue(result["message"].startswith(PREFIX), result["message"])
        self.assertTrue(result["message"].endswith(f"control={outcome}"), result["message"])
        for secret in (TOKEN, "eval-", "session-1", "call-1", "DENY"):
            self.assertNotIn(secret, result["message"])

    # -- registration -----------------------------------------------------

    def test_registration_reads_only_trusted_settings_and_keeps_the_token_out_of_views(self):
        context, callback = self.register()
        self.assertEqual(["ctrlai_execution_mode", "ctrlai_arsf_url", "ctrlai_arsf_timeout_seconds",
                          "ctrlai_control_token", "ctrlai_control_deadline_seconds",
                          "ctrlai_control_poll_seconds",
                          # guard loop (2026-11-03): read; absent -> loop off, behaviour unchanged
                          "ctrlai_result_token", "ctrlai_result_deadline_seconds",
                          "ctrlai_unknown_settle_seconds", "ctrlai_use_profile_identity",
                          # 2026-11-12 receipts and built-in control: read; absent -> as before
                          "ctrlai_receipt_dir", "ctrlai_builtin_agent_id", "ctrlai_builtin_tools"],
                         context.queries)
        self.assertIsNone(callback.links)
        self.assertEqual((3.0, 0.05, 5.0), (callback.settings.deadline, callback.settings.poll,
                                            callback.settings.endpoint.timeout))
        self.assertNotIn(TOKEN, callback.settings.describe())

    def test_missing_or_invalid_settings_register_the_rejecting_callback(self):
        for overrides in ({"ctrlai_control_token": None}, {"ctrlai_control_token": ""},
                          {"ctrlai_control_token": "has space"}, {"ctrlai_control_token": 12},
                          {"ctrlai_arsf_url": "http://example.invalid:8200"},
                          {"ctrlai_control_deadline_seconds": 0}, {"ctrlai_control_deadline_seconds": 61},
                          {"ctrlai_control_deadline_seconds": True},
                          {"ctrlai_control_poll_seconds": 3},             # >= deadline
                          {"ctrlai_control_poll_seconds": 0.01}):
            with self.subTest(overrides=overrides):
                settings = {"ctrlai_execution_mode": "guard_control",
                            "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}",
                            "ctrlai_control_token": TOKEN, "ctrlai_control_deadline_seconds": 3,
                            "ctrlai_control_poll_seconds": 0.05, **overrides}
                context = FakeContext(settings)
                adapter.register(context)
                self.assertIs(adapter._on_router_block, context.hooks[0][1])
                result = self.call(adapter._on_router_block)
                self.assertEqual("block", result["action"])
                self.assertEqual([], self.server.state["posts"])

    def test_g3_trial_flag_conflicts_register_the_rejecting_callback(self):
        os.environ["CTRLAI_ADAPTER_G3_TEST_ENABLED"] = "1"
        context = FakeContext({"ctrlai_execution_mode": "guard_control",
                               "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}",
                               "ctrlai_control_token": TOKEN})
        adapter.register(context)
        self.assertIs(adapter._on_router_block, context.hooks[0][1])

    def test_pre_intake_mode_still_blocks_even_when_the_server_would_allow(self):
        """The existing mode is untouched: 202 accepted, no control read, block."""
        context = FakeContext({"ctrlai_execution_mode": "pre_intake",
                               "ctrlai_arsf_url": f"http://127.0.0.1:{self.port}"})
        adapter.register(context)
        result = self.call(context.hooks[0][1])
        self.assertEqual("block", result["action"])
        self.assertTrue(result["message"].endswith("intake=accepted"), result["message"])
        self.assertEqual(1, len(self.server.state["posts"]))
        self.assertEqual([], self.server.state["gets"])

    # -- the one way to continue -------------------------------------------

    def test_allow_continue_with_matching_ids_returns_continue(self):
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))
        self.assertEqual(1, len(self.server.state["posts"]))
        self.assertEqual(1, len(self.server.state["gets"]))
        path, auth = self.server.state["gets"][0]
        self.assertEqual("/v1/runtime/evaluations/eval-1/control", path)
        self.assertEqual(f"Bearer {TOKEN}", auth)
        view = callback.store.lookup("session-1", "call-1")
        self.assertEqual(("eval-1", "accepted"), (view["evaluation_id"], view["outcome"]))
        record = callback.store._records[("session-1", "call-1")]
        self.assertEqual(("1.0", "READY", "ALLOW", "CONTINUE", "dec-fixture-1", "allow"),
                         (record.control_schema_version, record.control_status, record.control_decision,
                          record.control_directive, record.control_decision_id, record.control_outcome))
        self.assertEqual({"control_schema_version", "control_status", "control_decision", "control_directive",
                          "control_decision_id", "control_message", "control_transform", "control_failure",
                          "control_outcome", "control_checked_at"},
                         set(record.control_view()) - set(record.view()))

    def test_pending_then_allow_continues_after_waiting(self):
        self.script(pending(), pending(), ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        started = time.monotonic()
        self.assertIsNone(self.call(callback))
        self.assertEqual(3, len(self.server.state["gets"]))
        self.assertGreaterEqual(time.monotonic() - started, 0.1)      # two poll pauses, no busy loop

    def test_a_repeated_identical_call_resends_the_same_bytes_and_reads_the_same_evaluation(self):
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))
        self.assertIsNone(self.call(callback))
        posts = self.server.state["posts"]
        self.assertEqual(2, len(posts))
        self.assertEqual(posts[0], posts[1])                               # same request_id, same body
        self.assertEqual(["/v1/runtime/evaluations/eval-1/control"] * 2,
                         [path for path, _ in self.server.state["gets"]])
        self.assertEqual(1, len(self.server.state["calls"]))

    # -- every other answer blocks -----------------------------------------

    def test_deny_block_blocks(self):
        self.script(ready("DENY", "BLOCK"))
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "deny")
        record = callback.store._records[("session-1", "call-1")]
        self.assertEqual(("DENY", "BLOCK"), (record.control_decision, record.control_directive))

    def test_escalate_and_transform_are_accepted_as_normal_results_and_not_executed(self):
        """Normal ESCALATE / TRANSFORM: accepted and kept (directive, trace ids, message /
        transform unchanged). TRANSFORM delivers the instruction through the same blocking
        Hook contract as policy; unsupported ESCALATE still withholds approval text."""
        for decision, outcome, key, data in (
                ("ESCALATE", "user_decision_unsupported", "control_message", MESSAGE),
                ("TRANSFORM", "revision_requested", "control_transform", TRANSFORM)):
            with self.subTest(decision=decision):
                self.server.state["calls"].clear()
                self.script(ready(decision))
                _, callback = self.register()
                posts = len(self.server.state["posts"])
                args = {"max_results": 1, "ids": [f"m{i}" for i in range(150)]}
                before = json.dumps(args, sort_keys=True)
                result = self.call(callback, args=args)
                self.assert_blocked(result, outcome)
                self.assertEqual(before, json.dumps(args, sort_keys=True))        # arguments untouched
                if decision == "TRANSFORM":
                    self.assertEqual(TRANSFORM["instruction"], result["message"])
                else:
                    for text in (MESSAGE["title"], TRANSFORM["instruction"], "waiting", "pending approval"):
                        self.assertNotIn(text, result["message"])
                    self.assertIn("no approval", result["message"])
                record = callback.store._records[("session-1", "call-1")]
                self.assertEqual((decision, DIRECTIVES[decision], "dec-fixture-1", outcome),
                                 (record.control_decision, record.control_directive,
                                  record.control_decision_id, record.control_outcome))
                self.assertEqual(data, getattr(record, key))
                other = "control_transform" if key == "control_message" else "control_message"
                self.assertIsNone(getattr(record, other))
                self.assertEqual(data, record.control_view()[key])
                record.control_view()[key]["mutated"] = True                     # a copy is handed out
                self.assertNotIn("mutated", getattr(record, key))
                self.assertEqual(posts + 1, len(self.server.state["posts"]))      # no new call was made

    def test_valid_edge_values_of_message_and_transform_are_accepted_unchanged(self):
        cases = [("TRANSFORM", {"transform": {**TRANSFORM, "target": None}}),
                 ("TRANSFORM", {"transform": {k: v for k, v in TRANSFORM.items() if k != "current"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "current": None, "max": 50.0}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "note": {"extra": True}}}),
                 ("ESCALATE", {"message": {"title": "t", "risks": [], "unchecked": ["u"], "x": 1}})]
        for decision, change in cases:
            with self.subTest(change=change):
                self.server.state["calls"].clear()
                self.script(ready(decision, **change))
                _, callback = self.register()
                outcome = "user_decision_unsupported" if decision == "ESCALATE" else "revision_requested"
                self.assert_blocked(self.call(callback), outcome)
                record = callback.store._records[("session-1", "call-1")]
                kept = record.control_message if decision == "ESCALATE" else record.control_transform
                self.assertEqual(next(iter(change.values())), kept)

    def test_unicode_transform_instruction_is_delivered_unchanged(self):
        for instruction in ("Reduce targets and retry.", "대상을 줄여 다시 요청하세요.",
                            '한국어 English 😀 "quotes" \\ slash ☃'):
            with self.subTest(instruction=instruction):
                self.server.state["calls"].clear()
                transform = {**TRANSFORM, "instruction": instruction}
                self.script(ready("TRANSFORM", transform=transform))
                _, callback = self.register()
                self.assertEqual({"action": "block", "message": instruction}, self.call(callback))
                record = callback.store._records[("session-1", "call-1")]
                self.assertEqual(("revision_requested", transform),
                                 (record.control_outcome, record.control_transform))

    def test_failed_keeps_the_failure_and_blocks(self):
        self.script(failed("DECISION_SERVICE_UNAVAILABLE", "decision", retryable=True))
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "failed")
        record = callback.store._records[("session-1", "call-1")]
        self.assertEqual({"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": True, "stage": "decision"},
                         record.control_failure)
        self.assertIsNone(record.control_decision)

    def test_failed_control_blocks(self):
        for code, stage in (("DECISION_SOURCE_UNCONFIGURED", "decision"), ("SESSION_BUSY", "evaluation"),
                            ("ENFORCEMENT_ERROR", "enforcement")):
            with self.subTest(code=code):
                self.server.state["calls"].clear()
                self.script(failed(code, stage))
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "failed")

    def test_pending_until_the_deadline_blocks_and_a_late_allow_is_never_used(self):
        self.script(pending())
        _, callback = self.register(ctrlai_control_deadline_seconds=0.6, ctrlai_control_poll_seconds=0.1)
        started = time.monotonic()
        self.assert_blocked(self.call(callback), "timeout")
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0)
        reads = len(self.server.state["gets"])
        self.assertGreaterEqual(reads, 3)
        self.assertLessEqual(reads, 8)                                     # paced by the poll interval
        # The server turns READY/ALLOW afterwards: nobody reads it, nothing runs.
        self.script(ready("ALLOW", "CONTINUE"))
        time.sleep(0.3)
        self.assertEqual(reads, len(self.server.state["gets"]))
        record = callback.store._records[("session-1", "call-1")]
        self.assertEqual(("timeout", "PENDING"), (record.control_outcome, record.control_status))

    def test_id_mismatches_block(self):
        def tampered(where, field, value):
            def answer(request, eid):
                body = control_body(request, eid, "READY", normal_result(request, eid))
                target = {"outer": body, "result": body["result"], "call": body["result"]["tool_call"]}[where]
                target[field] = value
                return 200, body
            return answer
        cases = [("call", "request_id", "other-request"), ("call", "session_id", "other-session"),
                 ("call", "call_id", "other-call"), ("call", "extra", "x"),
                 ("result", "evaluation_id", "eval-999"), ("outer", "evaluation_id", "eval-999"),
                 ("result", "decision_id", ""), ("result", "decision_id", "   "),
                 ("result", "decision_id", 7), ("result", "decision_id", None),
                 ("result", "evaluation_id", None), ("call", "call_id", 5)]
        for where, field, value in cases:
            with self.subTest(where=where, field=field, value=value):
                self.server.state["calls"].clear()
                self.script(tampered(where, field, value))
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "structure")

    def test_contradictory_or_partial_pairs_block(self):
        cases = [("ALLOW", "BLOCK"), ("DENY", "CONTINUE"), ("ESCALATE", "CONTINUE"), ("TRANSFORM", "CONTINUE"),
                 ("ESCALATE", "BLOCK"), ("TRANSFORM", "BLOCK"), ("ALLOW", "REQUEST_USER_DECISION"),
                 ("DENY", "REQUEST_REVISION"), ("allow", "CONTINUE"), ("MAYBE", "CONTINUE"), ("WARN", "CONTINUE"), ("ALLOW", "GO")]
        for decision, directive in cases:
            with self.subTest(pair=(decision, directive)):
                self.server.state["calls"].clear()
                self.script(ready(decision, directive))
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "structure")
        def changed(field, value):
            def answer(request, eid):
                result = normal_result(request, eid)
                if value is DROP:
                    del result[field]
                else:
                    result[field] = value
                return 200, control_body(request, eid, "READY", result)
            return answer
        for field, value in (("decision", None), ("directive", None), ("decision", DROP), ("directive", DROP)):
            with self.subTest(field=field, value=value):
                self.server.state["calls"].clear()
                self.script(changed(field, value))
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "structure")

    def test_status_and_result_must_agree(self):
        """PENDING / FAILED never carry a result; READY carries exactly one and no failure."""
        allow = lambda r, e: normal_result(r, e)                     # noqa: E731
        failure = {"code": "x", "retryable": False, "stage": "decision"}
        cases = [lambda r, e: (200, control_body(r, e, "PENDING", allow(r, e))),          # PENDING + ALLOW
                 lambda r, e: (200, control_body(r, e, "FAILED", allow(r, e), failure)),  # FAILED + result
                 lambda r, e: (200, control_body(r, e, "READY", allow(r, e), failure)),   # READY + failure
                 lambda r, e: (200, control_body(r, e, "READY", None)),                   # READY, no result
                 lambda r, e: (200, control_body(r, e, "PENDING", None, failure)),
                 lambda r, e: (200, control_body(r, e, "FAILED", None, None)),
                 lambda r, e: (200, control_body(r, e, "FAILED", None, {**failure, "retryable": "no"})),
                 lambda r, e: (200, control_body(r, e, "FAILED", None, {**failure, "stage": "other"})),
                 lambda r, e: (200, control_body(r, e, "FAILED", None, {**failure, "extra": 1})),
                 lambda r, e: (200, control_body(r, e, "DONE", allow(r, e))),
                 lambda r, e: (200, control_body(r, e, "READY", [allow(r, e)]))]
        for index, answer in enumerate(cases):
            with self.subTest(case=index):
                self.server.state["calls"].clear()
                self.script(answer)
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "structure")

    def test_invalid_message_or_transform_blocks_as_a_malformed_result(self):
        cases = [("ESCALATE", {"message": DROP}), ("ESCALATE", {"message": None}),
                 ("ESCALATE", {"message": {"title": "", "risks": ["r"], "unchecked": []}}),
                 ("ESCALATE", {"message": {"risks": ["r"], "unchecked": []}}),
                 ("ESCALATE", {"message": {"title": "t", "risks": "r", "unchecked": []}}),
                 ("ESCALATE", {"message": {"title": "t", "risks": [""], "unchecked": []}}),
                 ("ESCALATE", {"message": {"title": "t", "risks": [3], "unchecked": []}}),
                 ("ESCALATE", {"message": {"title": "t", "risks": [], "unchecked": []}}),
                 ("ESCALATE", {"transform": TRANSFORM}),                         # both objects
                 ("TRANSFORM", {"message": MESSAGE}),
                 ("TRANSFORM", {"transform": DROP}),
                 ("TRANSFORM", {"transform": {k: v for k, v in TRANSFORM.items() if k != "target"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "target": 4}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "max": -1}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "max": True}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "max": 1.5}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "max": "50"}}),
                 ("TRANSFORM", {"transform": {k: v for k, v in TRANSFORM.items() if k != "max"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "current": -1}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "current": False}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "instruction": ""}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "instruction": "\ud800"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "instruction": "\udfff"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "target": "\ud800"}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "note": {"extra": "\ud800"}}}),
                 ("TRANSFORM", {"transform": {**TRANSFORM, "operation": "LIMIT_REDUCE"}}),
                 ("ALLOW", {"message": MESSAGE}), ("DENY", {"transform": TRANSFORM}),
                 ("ALLOW", {"extra": 1})]
        for decision, change in cases:
            with self.subTest(decision=decision, change=change):
                self.server.state["calls"].clear()
                self.script(ready(decision, **change))
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "structure")
                record = callback.store._records[("session-1", "call-1")]
                self.assertEqual((None, None, None), (record.control_decision, record.control_message,
                                                      record.control_transform))

    def test_versions_other_than_1_0_block_including_the_earlier_9_key_body(self):
        cases = [lambda r, e: (200, legacy_9_key_body(r, e)),                       # old server
                 lambda r, e: (200, control_body(r, e, "READY", normal_result(r, e), version="2.0")),
                 lambda r, e: (200, control_body(r, e, "READY", normal_result(r, e), version=1.0)),
                 lambda r, e: (200, control_body(r, e, "READY", normal_result(r, e), version="1")),
                 lambda r, e: (200, control_body(r, e, "READY", normal_result(r, e), version=None)),
                 lambda r, e: (200, control_body(r, e, "READY", normal_result(r, e), version=DROP))]
        for index, answer in enumerate(cases):
            with self.subTest(case=index):
                self.server.state["calls"].clear()
                self.script(answer)
                _, callback = self.register()
                self.assert_blocked(self.call(callback), "unsupported_version")

    def test_unexpected_keys_malformed_json_and_other_statuses_block(self):
        def extra_key(request, eid):
            body = control_body(request, eid, "READY", normal_result(request, eid))
            body["verdict"] = "ALLOW"
            return 200, body

        def missing_key(request, eid):
            body = control_body(request, eid, "READY", normal_result(request, eid))
            del body["failure"]
            return 200, body

        def too_large(request, eid):
            big = {"title": "t", "risks": ["r" * 1000] * 20, "unchecked": []}      # > 16 KiB
            return 200, control_body(request, eid, "READY", normal_result(request, eid, "ESCALATE", message=big))
        cases = [("structure", extra_key), ("structure", missing_key),
                 ("transport_failed", lambda r, e: (200, b"{not json")),
                 ("transport_failed", lambda r, e: (200, b"[]")),
                 ("rejected", lambda r, e: (401, {"status": "FAILED", "error": {"code": "UNAUTHORIZED", "retryable": False}})),
                 ("rejected", lambda r, e: (404, {"status": "FAILED", "error": {"code": "EVALUATION_NOT_FOUND", "retryable": False}})),
                 ("rejected", lambda r, e: (503, {"status": "FAILED", "error": {"code": "CONTROL_ENDPOINT_DISABLED", "retryable": False}})),
                 ("rejected", lambda r, e: (202, control_body(r, e, "READY", normal_result(r, e)))),
                 ("rejected", lambda r, e: (302, {})),
                 ("transport_failed", lambda r, e: (200, b'{"control_schema_version": "1.0", "x": NaN}')),
                 ("transport_failed", lambda r, e: (200, b'{"a": 1, "a": 2}')),
                 ("transport_failed", too_large)]
        for outcome, answer in cases:
            with self.subTest(outcome=outcome, answer=answer):
                self.server.state["calls"].clear()
                self.script(answer)
                _, callback = self.register()
                self.assert_blocked(self.call(callback), outcome)

    def test_wrong_token_is_rejected_by_the_server_and_blocks(self):
        _, callback = self.register(ctrlai_control_token="not-the-token")
        self.assert_blocked(self.call(callback), "rejected")
        self.assertEqual("Bearer not-the-token", self.server.state["gets"][0][1])

    def test_intake_failures_block_without_any_control_read(self):
        self.server.state["intake_mode"] = "503"
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "intake_rejected")
        self.assertEqual([], self.server.state["gets"])
        self.server.state["intake_mode"] = None
        # same call, different input: local conflict, nothing sent, nothing read
        self.assert_blocked(self.call(callback, args={"max_results": 2}), "intake_conflict")
        self.assertEqual(1, len(self.server.state["posts"]))
        self.assertEqual([], self.server.state["gets"])

    def test_evaluation_failed_at_receipt_blocks_without_a_control_read(self):
        self.server.state["initial_status"] = "FAILED"
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "intake_evaluation_failed")
        self.assertEqual([], self.server.state["gets"])

    def test_a_replayed_receipt_with_a_recorded_result_blocks_without_a_control_read(self):
        """2026-11-05 (C10 review): the evaluation's one execution is already settled at ARSF."""
        self.server.state["initial_status"] = "RESULT_RECORDED"
        self.script(ready("ALLOW", "CONTINUE"))                          # the stored ALLOW is never read
        _, callback = self.register()
        self.assert_blocked(self.call(callback), "intake_already_settled")
        self.assertEqual([], self.server.state["gets"])

    def test_built_in_tools_and_unidentified_mcp_names_block_without_http(self):
        _, callback = self.register()
        self.assert_blocked(self.call(callback, tool_name="terminal"), "intake_not_sent")
        self.identity.return_value = None
        self.assert_blocked(self.call(callback, tool_name="mcp__x__y", call_id="call-2"), "intake_not_sent")
        self.assertEqual([], self.server.state["posts"])

    def test_the_control_read_is_a_separate_server_for_nobody_else(self):
        """A dead control endpoint (connection refused) blocks: no fallback, no local decision."""
        self.script(ready())
        _, callback = self.register()
        self.stop_server()
        self.assert_blocked(self.call(callback), "intake_transport_failed")

    # -- session continuity (2026-11-05, restart protection) ------------------

    def test_after_an_arsf_restart_the_session_is_refused_without_a_control_read(self):
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))                               # c1: S(0), ALLOW, continue
        self.server.state["calls"].clear(); self.server.state["epoch"] = "n" * 32   # ARSF restarted
        gets = len(self.server.state["gets"])
        result = self.call(callback, call_id="call-2")
        self.assert_blocked(result, "intake_continuity_lost")
        self.assertIn("NOT recovered", result["message"])
        self.assertNotIn("recovered.", result["message"].split("NOT recovered")[0])
        self.assertEqual(gets, len(self.server.state["gets"]))               # the old ALLOW is not re-read
        record = callback.store.lookup("session-1", "call-2")
        self.assertEqual(("FAILED", "SESSION_CONTINUITY_LOST"), (record["status"], record["failure_code"]))
        self.assertEqual("SESSION_CONTINUITY_LOST", callback.store.bindings.view("session-1")["lost"])
        posts = len(self.server.state["posts"])
        self.assert_blocked(self.call(callback, call_id="call-3"), "intake_continuity_lost")
        self.assertEqual(posts, len(self.server.state["posts"]))             # not sent, no new ids
        self.assertIsNone(self.call(callback, session_id="session-2"))       # a new session still works

    def test_after_an_adapter_restart_the_session_is_refused_not_resumed(self):
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))
        _, reloaded = self.register()                                        # unload + register: empty memory
        gets = len(self.server.state["gets"])
        self.assert_blocked(self.call(reloaded, call_id="call-2"), "intake_continuity_lost")
        self.assertEqual(gets, len(self.server.state["gets"]))
        self.assertEqual("SESSION_CONTINUITY_REQUIRED",
                         reloaded.store.lookup("session-1", "call-2")["failure_code"])

    def test_with_the_loop_on_a_refused_call_is_not_executed_and_needs_no_callback(self):
        self.script(ready("ALLOW", "CONTINUE"))
        callback = control.make_control_router(f"http://127.0.0.1:{self.port}", TOKEN, deadline=3, poll=0.05,
                                               result_token="result-" + TOKEN,
                                               loop={"callback_deadline": 2, "settle": 1})
        links = callback.links
        self.addCleanup(links.close)
        with patch.object(registry, "handler_gate", return_value=SimpleNamespace(registry_name=REGISTRY_NAME)):
            self.assertIsNone(self.call(callback))
        links.on_probe("enter", ("session-1", "call-1"), REGISTRY_NAME)
        links.on_probe("return", ("session-1", "call-1"), REGISTRY_NAME)
        links.on_post({"session_id": "session-1", "tool_call_id": "call-1", "status": "ok", "result": "x"})
        self.server.state["calls"].clear(); self.server.state["epoch"] = "n" * 32   # ARSF restarted
        self.assert_blocked(self.call(callback, call_id="call-2"), "intake_continuity_lost")
        links.on_post({"session_id": "session-1", "tool_call_id": "call-2", "status": "blocked"})
        view = links.lookup("session-1", "call-2")
        self.assertEqual(("NOT_EXECUTED", "ADAPTER_PRE_BLOCK", "NOT_REQUIRED", "EVALUATION_FAILED_AT_RECEIPT",
                          "intake_continuity_lost"),
                         (view["execution"], view["execution_basis"], view["callback_state"],
                          view["callback_reason"], view["control_outcome"]))
        self.assert_blocked(self.call(callback, call_id="call-3"), "intake_continuity_lost")
        links.on_post({"session_id": "session-1", "tool_call_id": "call-3", "status": "blocked"})
        view = links.lookup("session-1", "call-3")
        self.assertEqual(("NOT_EXECUTED", "NOT_REQUIRED", "NO_EVALUATION", None),
                         (view["execution"], view["callback_state"], view["callback_reason"], view["evaluation_id"]))


class ReceiptRecoveryTests(unittest.TestCase):
    """2026-11-06 (E6): a PRE whose 202 answer is lost is re-sent with the SAME bytes inside the Hook's
    deadline; when every attempt fails the call stays RECEIPT_UNRESOLVED and the session's next PRE
    recovers and settles it (NOT_EXECUTED) before it is sent itself."""
    setUp, stop_server, register, call = (GuardControlTests.setUp, GuardControlTests.stop_server,
                                          GuardControlTests.register, GuardControlTests.call)
    script, assert_blocked = GuardControlTests.script, GuardControlTests.assert_blocked

    def loop_router(self, deadline=3):
        callback = control.make_control_router(f"http://127.0.0.1:{self.port}", TOKEN, deadline=deadline, poll=0.05,
                                               result_token="result-" + TOKEN,
                                               loop={"callback_deadline": 2, "settle": 1})
        self.addCleanup(callback.links.close)
        return callback

    def test_a_lost_receipt_is_recovered_inside_the_hook_with_the_same_bytes(self):
        self.server.state["drop_receipts"] = 1
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))                                  # ALLOW after the recovery
        posts = self.server.state["posts"]
        self.assertEqual(2, len(posts))
        self.assertEqual(posts[0], posts[1])                                    # identical bytes, one request_id
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual((2, "eval-1", "accepted", True, "response_lost"),
                         (record["attempts"], record["evaluation_id"], record["outcome"],
                          record["receipt_uncertain"], None if record["transport_stage"] else "response_lost"))
        self.assertEqual(1, len(self.server.state["calls"]))                    # one evaluation at ARSF

    def test_a_send_dropped_before_the_store_is_re_sent_and_creates_one_evaluation(self):
        self.server.state["intake_mode"] = "drop_before"
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))
        self.assertEqual(2, len(self.server.state["posts"]))
        self.assertEqual(1, len(self.server.state["calls"]))
        record = callback.store.lookup("session-1", "call-1")
        # the connection closed after the send: this side cannot know the store was not reached
        self.assertEqual((2, True), (record["attempts"], record["receipt_uncertain"]))

    def test_a_connection_failure_is_re_sent_but_never_leaves_the_call_unresolved(self):
        callback = self.loop_router()
        self.stop_server()                                                      # nothing listens: connect_failed
        # Windows may spend ~1s refusing each loopback connection, consuming
        # the overall deadline before the retry-count bound. Isolate the retry
        # contract from OS socket timing while preserving the transport failure.
        with patch.object(intake, '_exchange', side_effect=intake.IntakeTransportError('connect_failed')):
            self.assert_blocked(self.call(callback), "intake_transport_failed")
        record = callback.store.lookup("session-1", "call-1")
        self.assertEqual((4, False, "connect_failed"),
                         (record["attempts"], record["receipt_uncertain"], record["transport_stage"]))
        callback.links.on_post({"session_id": "session-1", "tool_call_id": "call-1", "status": "blocked"})
        view = callback.links.lookup("session-1", "call-1")
        self.assertEqual(("NOT_REQUIRED", "NO_EVALUATION"), (view["callback_state"], view["callback_reason"]))

    def test_a_gateway_error_is_re_sent_but_an_explicit_refusal_is_not(self):
        self.server.state["intake_mode"] = "502"
        self.script(ready("ALLOW", "CONTINUE"))
        _, callback = self.register()
        self.assertIsNone(self.call(callback))
        self.assertEqual(2, len(self.server.state["posts"]))
        self.server.state["intake_mode"] = "503"
        self.assert_blocked(self.call(callback, call_id="call-2"), "intake_rejected")
        self.assertEqual(3, len(self.server.state["posts"]))                    # 503: one send, no retry

    def test_every_attempt_lost_blocks_and_the_next_pre_recovers_then_proceeds(self):
        self.server.state["drop_receipts"] = 99
        self.script(ready("ALLOW", "CONTINUE"))
        callback = self.loop_router()
        links = callback.links
        self.assert_blocked(self.call(callback), "intake_transport_failed")
        self.assertEqual(4, len(self.server.state["posts"]))                    # first send + 3 re-sends
        self.assertEqual(1, len({bytes(p) for p in self.server.state["posts"]}))
        links.on_post({"session_id": "session-1", "tool_call_id": "call-1", "status": "blocked"})
        view = links.lookup("session-1", "call-1")
        self.assertEqual(("NOT_EXECUTED", "RECEIPT_UNRESOLVED", "RECEIPT_RESPONSE_LOST", None),
                         (view["execution"], view["callback_state"], view["callback_reason"], view["evaluation_id"]))
        self.assertEqual([], self.server.state["gets"])                         # no control read at all
        # still unrecoverable: the next PRE re-sends (bounded), is refused, and is NOT sent itself
        self.assert_blocked(self.call(callback, call_id="call-2"), "loop_session_unresolved")
        self.assertEqual(7, len(self.server.state["posts"]))
        self.assertEqual("RECEIPT_UNRESOLVED", links.lookup("session-1", "call-1")["callback_state"])
        self.assertIsNone(callback.store.lookup("session-1", "call-2"))
        # the answer gets through: the next PRE recovers call-1 (same evaluation, NOT_EXECUTED, ACK) then runs
        self.server.state["drop_receipts"] = 0
        with patch.object(registry, "handler_gate", return_value=SimpleNamespace(registry_name=REGISTRY_NAME)):
            self.assertIsNone(self.call(callback, call_id="call-3"))
        view = links.lookup("session-1", "call-1")
        self.assertEqual(("eval-1", "NOT_EXECUTED", "ACKED", 4), (view["evaluation_id"], view["execution"],
                                                                   view["callback_state"], view["receipt_attempts"]))
        self.assertEqual(1, self.server.state["results"])                       # call-1's callback, applied once
        self.assertEqual(["session-1", "call-1"], [callback.store.lookup("session-1", "call-1")[k]
                                                  for k in ("session_id", "call_id")])
        reads = [path for path, _ in self.server.state["gets"]]
        self.assertEqual(1, len(reads))                                         # only call-3 read /control
        self.assertIn("eval-2", reads[0])
        self.assertEqual("c" * 32, callback.store.bindings.view("session-1")["state_epoch"])

    def test_an_answer_naming_another_call_blocks_the_session_without_retry(self):
        self.script(ready("ALLOW", "CONTINUE"))
        callback = self.loop_router()
        real_send = FakeArsf._send

        def tampered(handler, status, body, **kw):
            if status == 202 and isinstance(body, dict):
                body = dict(body, call_id=body["call_id"] + "-other")
            return real_send(handler, status, body, **kw)
        with patch.object(FakeArsf, "_send", tampered):
            self.assert_blocked(self.call(callback), "intake_transport_failed")
        self.assertEqual(1, len(self.server.state["posts"]))                    # permanent: no re-send
        callback.links.on_post({"session_id": "session-1", "tool_call_id": "call-1", "status": "blocked"})
        view = callback.links.lookup("session-1", "call-1")
        self.assertEqual(("FAILED", "RECEIPT_ID_MISMATCH"), (view["callback_state"], view["callback_reason"]))
        self.assert_blocked(self.call(callback, call_id="call-2"), "loop_session_blocked")
        self.assertEqual(1, len(self.server.state["posts"]))


if __name__ == "__main__":
    unittest.main()
