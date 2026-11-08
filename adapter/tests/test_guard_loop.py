"""Guard loop unit tests (2026-11-03): LinkTable, execution decision, result callback, order.

Normal discovery, no Hermes code: a loopback FakeResultArsf implements ARSF's
existing /result contract (exactly-once, identical-body replay, conflict,
PEI_NOT_READY, EVALUATION_FAILED, 401) and can lose a response AFTER applying
it. Probe events are fed to LinkTable.on_probe the way HandlerProbe does; the
HandlerProbe class itself is exercised directly. The Hermes-source boundary
(real dispatch, real approval ContextVars, real POST) is in
test_guard_loop_hermes_dispatch.py.
"""
import asyncio
import hashlib
import importlib
import inspect
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
gl = importlib.import_module("ctrlai_adapter.guard_loop")
hr = importlib.import_module("ctrlai_adapter.hermes_registry")
pi = importlib.import_module("ctrlai_adapter.pre_intake")
ArsfEndpoint = pi.ArsfEndpoint

TOKEN = "result-write-token-unit"
CONTROL = "control-read-token-unit"


def canonical(body):
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class FakeResultArsf(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _fail(self, status, code, retryable=False, request_id=None):
        body = {"status": "FAILED", "error": {"code": code, "message": "m", "retryable": retryable}}
        if request_id:
            body["request_id"] = request_id
        self._send(status, body)

    def do_POST(self):
        st = self.server.state
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/v1/runtime/evaluations":          # 2026-11-06: PRE re-sends (receipt recovery)
            return self._pre(st, raw)
        with st["lock"]:
            st["raw"].append(raw)
            if self.headers.get("Authorization") != f"Bearer {st['token']}":
                return self._fail(401, "UNAUTHORIZED")
            eid = self.path.split("/")[-2]
            ev = st["evals"].get(eid)
            if ev is None:
                return self._fail(404, "EVALUATION_NOT_FOUND")
            body = json.loads(raw)
            if (body["session_id"], body["call_id"]) != (ev["session_id"], ev["call_id"]):
                return self._fail(409, "IDENTITY_MISMATCH", request_id=body["request_id"])
            if st["script"]:
                action = st["script"].pop(0)
                if action == "500":
                    return self._fail(500, "INTERNAL")
                if action == "not_ready":
                    return self._fail(409, "PEI_NOT_READY", True, body["request_id"])
                if action.startswith("status:"):              # 2026-11-06: "status:<http>:<code>"
                    _, http, code = action.split(":")
                    return self._fail(int(http), code, request_id=body["request_id"])
                if action == "not_json":                       # 200 with an unreadable body
                    raw = b"{not json"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if action == "missing_field":
                    st["tamper_missing"] = True
                if action == "ok":
                    pass
            if ev["status"] == "FAILED":
                return self._fail(409, "EVALUATION_FAILED", request_id=body["request_id"])
            fp = hashlib.sha256(canonical(body)).hexdigest()
            if ev.get("recorded"):
                if ev["recorded"][0] == fp:
                    st["replays"] += 1
                    return self._send(200, ev["recorded"][1])
                return self._fail(409, "STATE_CONFLICT", request_id=body["request_id"])
            response = {"request_id": body["request_id"], "evaluation_id": eid,
                        "session_id": ev["session_id"], "call_id": ev["call_id"],
                        "status": "RESULT_RECORDED", "execution": body["execution"],
                        "call_index": ev["index"], "next_state_index": ev["index"] + 1,
                        "result_summary": {"state_advanced_as_executed_fact": body["execution"] == "EXECUTED",
                                           "result_present": body["result"] is not None,
                                           "result_used_as_evidence": body["execution"] == "EXECUTED"
                                           and body["result"] is not None,
                                           "newly_held_count": 0}}
            ev["recorded"] = (fp, response)
            ev["body"] = body
            st["applied"] += 1
            if st.get("drop_next_response"):
                st["drop_next_response"] = False
                self.close_connection = True
                return          # applied, but the answer is lost
            if st.get("tamper"):
                response = dict(response, call_id="someone-else")
            if st.pop("tamper_missing", False):
                response = {k: v for k, v in response.items() if k != "next_state_index"}
            self._send(200, response)


    def _pre(self, st, raw):
        """Idempotent PRE: one evaluation per (session_id, call_id) and body; `pre_script` actions per send:
        'drop' (stored, answer lost), 'ok', 'recorded' (RESULT_RECORDED replay), 'failed' (FAILED receipt),
        '401' (explicit refusal), '502'."""
        body = json.loads(raw)
        key = (body["session_id"], body["call_id"])
        with st["lock"]:
            st["pre_raw"].append(raw)
            action = st["pre_script"].pop(0) if st["pre_script"] else "ok"
            if action == "401":
                return self._fail(401, "UNAUTHORIZED")
            if action == "502":
                return self._fail(502, "BAD_GATEWAY", True)
            eid = st["pre_evals"].get(key)
            if eid is None:
                eid = st["pre_evals"][key] = f"pre-{len(st['pre_evals']) + 1}"
                st["evals"][eid] = {"session_id": key[0], "call_id": key[1], "status": "PEI_READY", "index": 0}
            if action == "drop":
                self.close_connection = True
                return
            receipt = {"request_id": body["request_id"], "evaluation_id": eid, "session_id": key[0],
                       "call_id": key[1], "status": "PEI_READY", "status_url": f"/v1/runtime/evaluations/{eid}",
                       "state_epoch": "e" * 32}
            if action == "recorded":
                receipt["status"] = "RESULT_RECORDED"
            if action == "failed":
                receipt["status"] = "FAILED"
                receipt["failure"] = {"code": "PROFILE_SUPPLY_UNCONFIGURED", "retryable": False}
                st["evals"][eid]["status"] = "FAILED"
            return self._send(202, receipt)


class LoopTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeResultArsf)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    def setUp(self):
        self.server.state = {"lock": threading.Lock(), "raw": [], "evals": {}, "script": [],
                             "token": TOKEN, "applied": 0, "replays": 0,
                             "pre_raw": [], "pre_script": [], "pre_evals": {}}
        self.endpoint = ArsfEndpoint(self.url, timeout=2.0)
        self.links = self.table()
        self.n = 0

    def table(self, **kw):
        settings = gl.LoopSettings(TOKEN, control_token=CONTROL,
                                   **{"callback_deadline": 3.0, "settle": 1.0, **kw})
        return gl.LinkTable(self.endpoint, settings, **({"clock": self.clock} if hasattr(self, "clock") else {}))

    def call(self, links=None, session="s1", status="PEI_READY", name="mcp__gw__search"):
        links = self.links if links is None else links
        self.n += 1
        cid, eid = f"c{self.n}", f"e{self.n}"
        self.server.state["evals"][eid] = {"session_id": session, "call_id": cid,
                                           "status": status, "index": self.n - 1}
        rec, why = links.admit(session, cid, name, time.monotonic() + 2)
        self.assertIsNone(why)
        intake = SimpleNamespace(request_id=f"r{self.n}", evaluation_id=eid,
                                 outcome="accepted", status="RESOLVING_PROFILE")
        return rec, intake

    def run_allowed(self, rec, intake, *, result="Message ID: m-1", post_status="ok", links=None,
                    with_result=True):
        links = self.links if links is None else links
        links.permitted(rec, intake)
        links.on_probe("enter", (rec.session_id, rec.call_id), rec.registry_name)
        links.on_probe("return", (rec.session_id, rec.call_id), rec.registry_name)
        payload = {"session_id": rec.session_id, "tool_call_id": rec.call_id, "status": post_status}
        if with_result:
            payload["result"] = result
        links.on_post(payload)

    def sent(self, eid):
        return self.server.state["evals"][eid].get("body")


class DecisionAndCallbackTests(LoopTestBase):
    def test_executed_result_is_sent_verbatim_and_acked_then_the_session_is_free(self):
        rec, intake = self.call()
        result = json.dumps({"result": "Found:\n  1. Message ID: m-1\n"})
        self.run_allowed(rec, intake, result=result)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("EXECUTED", "ACKED", True), (view["execution"], view["callback_state"],
                                                       view["result_delivered"]))
        body = self.sent(intake.evaluation_id)
        self.assertEqual(result, body["result"])                     # exactly Hermes' value
        self.assertEqual({"request_id", "session_id", "call_id", "execution", "result"}, set(body))
        self.assertNotEqual(intake.request_id, body["request_id"])   # its own callback id
        self.assertEqual({"call_index": 0, "next_state_index": 1}, {k: view["ack"][k] for k in
                                                                    ("call_index", "next_state_index")})
        self.assertEqual(0, self.links.open_count())
        rec2, _ = self.call()
        self.assertIsNotNone(rec2)

    def test_dict_results_and_the_empty_string_are_delivered_and_differ_from_null(self):
        rec, intake = self.call()
        self.run_allowed(rec, intake, result="")
        self.assertEqual("", self.sent(intake.evaluation_id)["result"])
        rec, intake = self.call()
        self.run_allowed(rec, intake, result={"_multimodal": True, "content": [{"type": "text", "text": "x"}]})
        self.assertEqual({"_multimodal": True, "content": [{"type": "text", "text": "x"}]},
                         self.sent(intake.evaluation_id)["result"])
        rec, intake = self.call()
        self.run_allowed(rec, intake, with_result=False)
        self.assertIsNone(self.sent(intake.evaluation_id)["result"])
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("EXECUTED", False, "RESULT_NOT_PROVIDED"),
                         (view["execution"], view["result_delivered"], view["result_loss"]))

    def test_an_adapter_block_is_not_executed_and_is_resolved_at_the_blocked_post(self):
        rec, intake = self.call()
        self.links.control_blocked(rec, "deny", intake)
        self.assertEqual("READY", self.links.lookup("s1", rec.call_id)["callback_state"])
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked",
                            "error_type": "plugin_block", "result": '{"error": "x"}'})
        body = self.sent(intake.evaluation_id)
        self.assertEqual(("NOT_EXECUTED", None), (body["execution"], body["result"]))
        self.assertEqual("ADAPTER_PRE_BLOCK", self.links.lookup("s1", rec.call_id)["execution_basis"])

    def test_a_block_without_any_evaluation_needs_no_callback(self):
        rec, _ = self.call()
        self.links.control_blocked(rec, "intake_not_sent", None)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("NOT_EXECUTED", "NOT_REQUIRED", "NO_EVALUATION"),
                         (view["execution"], view["callback_state"], view["callback_reason"]))
        self.assertEqual([], self.server.state["raw"])

    def test_a_post_ok_without_a_probe_observation_is_unknown(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok",
                            "result": "Message ID: m-9"})
        body = self.sent(intake.evaluation_id)
        self.assertEqual(("EXECUTION_UNKNOWN", None), (body["execution"], body["result"]))

    def test_a_hermes_block_after_our_allow_is_not_executed(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked",
                            "error_type": "plugin_block", "result": "{}"})
        self.assertEqual("NOT_EXECUTED", self.sent(intake.evaluation_id)["execution"])
        self.assertEqual("POST_BLOCKED_NO_HANDLER_ENTRY",
                         self.links.lookup("s1", rec.call_id)["execution_basis"])

    def test_results_that_cannot_be_delivered_are_null_with_a_kept_reason(self):
        cases = [("x" * (gl.MAX_CALLBACK_BODY_BYTES + 1), "RESULT_TOO_LARGE"),
                 ({"a": {1, 2}}, "RESULT_NOT_SERIALIZABLE"),
                 ({"a": float("nan")}, "RESULT_NOT_SERIALIZABLE"),
                 ("\ud800", "RESULT_NOT_SERIALIZABLE")]
        deep = {}
        cur = deep
        for _ in range(70):
            cur["k"] = {}
            cur = cur["k"]
        cases.append((deep, "RESULT_TOO_DEEP"))
        cases.append((["list"], "RESULT_UNSUPPORTED_TYPE"))
        # a result just under the cap passes the result check but the envelope exceeds the body cap
        cases.append(("y" * (gl.MAX_CALLBACK_BODY_BYTES - 20), "RESULT_TOO_LARGE"))
        for value, reason in cases:
            rec, intake = self.call()
            self.run_allowed(rec, intake, result=value)
            body = self.sent(intake.evaluation_id)
            self.assertEqual(("EXECUTED", None), (body["execution"], body["result"]), reason)
            view = self.links.lookup("s1", rec.call_id)
            self.assertEqual((False, reason, "ACKED"),
                             (view["result_delivered"], view["result_loss"], view["callback_state"]))


class SettleAndRunningTests(LoopTestBase):
    def setUp(self):
        self.offset = 0.0
        self.clock = lambda: time.monotonic() + self.offset
        super().setUp()

    def test_a_running_handler_is_never_closed_early_and_blocks_the_next_pre(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "timeout",
                            "result": "Error executing tool: timed out"})
        self.offset += 1000                      # far past the settle window
        got, why = self.links.admit("s1", "next", "mcp__gw__search", self.clock() + 0.3)
        self.assertEqual((None, "session_order_timeout"), (got, why))
        self.assertIsNone(self.links.lookup("s1", rec.call_id)["execution"])
        self.links.on_probe("return", ("s1", rec.call_id), rec.registry_name)
        # the probe runs on the Tool's thread and never sends; the next PRE drives the callback
        self.assertIsNone(self.sent(intake.evaluation_id))
        got, why = self.links.admit("s1", "next", "mcp__gw__search", self.clock() + 2)
        self.assertIsNotNone(got)
        body = self.sent(intake.evaluation_id)
        self.assertEqual(("EXECUTED", None), (body["execution"], body["result"]))
        self.assertEqual("POST_STATUS_TIMEOUT", self.links.lookup("s1", rec.call_id)["result_loss"])

    def test_handler_returned_but_post_missing_becomes_executed_null_after_settle(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.links.on_probe("return", ("s1", rec.call_id), rec.registry_name)
        got, why = self.links.admit("s1", "next", "mcp__gw__search", self.clock() + 0.2)
        self.assertEqual("session_order_timeout", why)
        self.offset += 2
        got, why = self.links.admit("s1", "next", "mcp__gw__search", self.clock() + 2)
        self.assertIsNotNone(got)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("EXECUTED", "POST_NOT_RECEIVED", "ACKED"),
                         (view["execution"], view["result_loss"], view["callback_state"]))

    def test_timeout_without_entry_becomes_unknown_and_a_late_entry_blocks_the_session(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "timeout"})
        self.assertIsNone(self.links.lookup("s1", rec.call_id)["execution"])
        self.offset += 2
        got, why = self.links.admit("s1", "n2", "mcp__gw__search", self.clock() + 2)
        self.assertIsNotNone(got)
        self.assertEqual("EXECUTION_UNKNOWN", self.sent(intake.evaluation_id)["execution"])
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)    # late
        self.assertIn("HANDLER_ENTRY_NOT_PERMITTED_OR_LATE",
                      self.links.lookup("s1", rec.call_id)["anomalies"])
        self.assertEqual((None, "session_blocked"),
                         self.links.admit("s1", "n3", "mcp__gw__search", self.clock() + 1))


class CallbackFailureTests(LoopTestBase):
    def test_a_lost_response_after_apply_is_resent_identically_and_applied_once(self):
        rec, intake = self.call()
        self.server.state["drop_next_response"] = True
        self.run_allowed(rec, intake)
        raws = self.server.state["raw"]
        self.assertEqual(2, len(raws))
        self.assertEqual(raws[0], raws[1])                       # same bytes, same callback id
        self.assertEqual((1, 1), (self.server.state["applied"], self.server.state["replays"]))
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_transient_errors_retry_with_the_same_body(self):
        rec, intake = self.call()
        self.server.state["script"] = ["500", "not_ready", "not_ready"]
        self.run_allowed(rec, intake)
        raws = self.server.state["raw"]
        self.assertEqual(4, len(raws))
        self.assertEqual(1, len(set(raws)))
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_a_conflict_is_never_overwritten_and_blocks_the_session(self):
        rec, intake = self.call()
        ev = self.server.state["evals"][intake.evaluation_id]
        ev["recorded"] = ("other-fingerprint", {})
        self.run_allowed(rec, intake)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "HTTP_409_STATE_CONFLICT"), (view["callback_state"], view["callback_reason"]))
        self.assertEqual(1, len(self.server.state["raw"]))         # no new request_id "fix"
        self.assertEqual((None, "session_blocked"),
                         self.links.admit("s1", "next", "mcp__gw__x", time.monotonic() + 1))
        other, why = self.links.admit("s2", "c-other", "mcp__gw__x", time.monotonic() + 1)
        self.assertIsNotNone(other)                                 # sessions are independent

    def test_auth_failure_is_permanent_and_not_retried(self):
        self.server.state["token"] = "a-different-token"
        rec, intake = self.call()
        self.run_allowed(rec, intake)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "AUTH_401"), (view["callback_state"], view["callback_reason"]))
        self.assertEqual(1, len(self.server.state["raw"]))

    def test_an_invalid_ack_is_not_completion(self):
        rec, intake = self.call()
        self.server.state["tamper"] = True
        self.run_allowed(rec, intake)
        self.assertEqual("ACK_INVALID", self.links.lookup("s1", rec.call_id)["callback_reason"])
        self.assertEqual("session_blocked", self.links.admit("s1", "n", "x", time.monotonic() + 1)[1])

    def test_evaluation_failed_means_nothing_is_pending(self):
        rec, intake = self.call(status="FAILED")
        self.links.control_blocked(rec, "failed", intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked"})
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("NOT_REQUIRED", "EVALUATION_FAILED"), (view["callback_state"], view["callback_reason"]))
        self.assertEqual(0, self.links.open_count())

    def test_an_unreachable_server_keeps_the_call_open_and_the_next_pre_drives_the_resend(self):
        rec, intake = self.call()
        self.links.endpoint = ArsfEndpoint("http://127.0.0.1:9", timeout=0.3)   # discard port
        self.run_allowed(rec, intake)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual("RETRYABLE", view["callback_state"])
        self.assertTrue(view["callback_reason"].startswith("TRANSPORT_"))
        self.links.endpoint = self.endpoint
        got, why = self.links.admit("s1", "next", "mcp__gw__x", time.monotonic() + 3)
        self.assertIsNotNone(got, why)
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_attempts_are_bounded(self):
        links = self.table(max_attempts=3)
        rec, intake = self.call(links)
        self.server.state["script"] = ["500"] * 10
        self.run_allowed(rec, intake, links=links)
        view = links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "RETRY_EXHAUSTED", 3),
                         (view["callback_state"], view["callback_reason"], view["callback_attempts"]))


class LinkingTests(LoopTestBase):
    def test_posts_are_linked_only_by_exact_ids(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        for payload in ({"session_id": "s1", "tool_call_id": "other", "status": "ok", "result": "x"},
                        {"session_id": "s2", "tool_call_id": rec.call_id, "status": "ok", "result": "x"},
                        {"session_id": "s1", "status": "ok", "result": "x"},
                        {"session_id": "", "tool_call_id": rec.call_id, "status": "ok"}):
            self.links.on_post(payload)
        self.assertEqual(4, self.links.counts["post_unlinked"])
        self.assertFalse(self.links.lookup("s1", rec.call_id)["post_received"])
        self.links.on_probe("enter", ("s1", "other"), rec.registry_name)
        self.links.on_probe("enter", None, rec.registry_name)
        self.assertEqual(0, self.links.lookup("s1", rec.call_id)["entries"])

    def test_repeated_same_name_calls_stay_separate(self):
        a, ia = self.call()
        self.run_allowed(a, ia, result="Message ID: first")
        b, ib = self.call()
        self.run_allowed(b, ib, result="Message ID: second")
        self.assertEqual("Message ID: first", self.sent(ia.evaluation_id)["result"])
        self.assertEqual("Message ID: second", self.sent(ib.evaluation_id)["result"])

    def test_duplicate_and_late_posts_change_nothing(self):
        rec, intake = self.call()
        self.run_allowed(rec, intake, result="first")
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "second"})
        self.assertEqual(1, self.links.counts["post_duplicate"])
        self.assertEqual(1, self.server.state["applied"])
        self.assertEqual("first", self.sent(intake.evaluation_id)["result"])

    def test_a_duplicate_call_id_is_refused(self):
        rec, intake = self.call()
        self.run_allowed(rec, intake)
        self.assertEqual((None, "duplicate_call"),
                         self.links.admit("s1", rec.call_id, rec.registry_name, time.monotonic() + 1))

    def test_a_probe_tool_mismatch_blocks_the_session(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_probe("enter", ("s1", rec.call_id), "mcp__gw__another")
        self.assertIn("PROBE_TOOL_MISMATCH", self.links.lookup("s1", rec.call_id)["anomalies"])
        self.assertIsNotNone(self.links.session_blocked("s1"))


class OrderingTests(LoopTestBase):
    def test_same_session_pres_wait_for_the_ack_and_other_sessions_do_not(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        got = {}

        def waiter():
            got["b"] = self.links.admit("s1", "b", "mcp__gw__x", time.monotonic() + 5)

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.2)
        self.assertNotIn("b", got)
        other, why = self.links.admit("s2", "c", "mcp__gw__x", time.monotonic() + 1)
        self.assertIsNotNone(other)                                # independent
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.links.on_probe("return", ("s1", rec.call_id), rec.registry_name)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        t.join(5)
        self.assertIsNotNone(got["b"][0])
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_concurrent_same_session_pres_admit_exactly_one(self):
        results = []
        barrier = threading.Barrier(6)

        def worker(i):
            barrier.wait()
            results.append(self.links.admit("s9", f"p{i}", "mcp__gw__x", time.monotonic() + 0.5))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        admitted = [r for r, why in results if r is not None]
        self.assertEqual(1, len(admitted))
        self.assertEqual({"session_order_timeout"}, {why for r, why in results if r is None})

    def test_concurrent_drivers_send_at_most_one_at_a_time(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.links.on_probe("return", ("s1", rec.call_id), rec.registry_name)
        self.server.state["script"] = ["500"]
        threads = [threading.Thread(target=self.links.on_post,
                                    args=({"session_id": "s1", "tool_call_id": rec.call_id,
                                           "status": "ok", "result": "r"},))]
        threads += [threading.Thread(target=self.links.drive, args=(rec, time.monotonic() + 3))
                    for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(1, self.server.state["applied"])
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_capacity_is_explicit_and_settled_records_are_pruned(self):
        links = self.table(max_open=2, max_records=3)
        a, _ = links.admit("x1", "a", "t", time.monotonic() + 1)
        b, _ = links.admit("x2", "b", "t", time.monotonic() + 1)
        self.assertEqual((None, "link_capacity"), links.admit("x3", "c", "t", time.monotonic() + 1))
        for rec in (a, b):
            links.control_blocked(rec, "intake_not_sent", None)          # settled, no callback
        for i in range(4):
            r, why = links.admit(f"y{i}", "d", "t", time.monotonic() + 1)
            links.control_blocked(r, "intake_not_sent", None)
        self.assertLessEqual(len(links), 3)
        self.assertGreater(links.counts["pruned"], 0)

    def test_unload_ends_waits_and_ignores_late_events(self):
        rec, intake = self.call()
        self.links.permitted(rec, intake)
        got = {}
        t = threading.Thread(target=lambda: got.setdefault(
            "r", self.links.admit("s1", "b", "x", time.monotonic() + 5)))
        t.start()
        time.sleep(0.2)
        self.links.close()
        t.join(5)
        self.assertEqual((None, "unloaded"), got["r"])
        self.assertEqual(1, self.links.counts["unsent_at_unload"])
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.assertEqual([], self.server.state["raw"])
        self.assertIsNone(self.links.lookup("s1", rec.call_id))


class UnexpectedExceptionTests(LoopTestBase):
    """2026-11-04 (stage 4): an unexpected exception on the callback path is no longer silent."""

    def test_an_unexpected_exchange_exception_keeps_the_call_open_and_is_logged_by_type_only(self):
        rec, intake = self.call()
        real = gl._exchange

        def boom(*a, **k):
            raise RuntimeError("text-that-must-not-be-logged")
        gl._exchange = boom
        try:
            with self.assertLogs("ctrlai_adapter.guard_loop", level="INFO") as logs:
                with self.assertRaises(RuntimeError):         # propagates exactly as before
                    self.run_allowed(rec, intake)
        finally:
            gl._exchange = real
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("RETRYABLE", "INTERRUPTED"), (view["callback_state"], view["callback_reason"]))
        text = "\n".join(logs.output)
        self.assertIn("callback interrupted by RuntimeError, kept RETRYABLE", text)
        self.assertNotIn("text-that-must-not-be-logged", text)
        self.assertEqual([], self.server.state["raw"])                  # nothing reached the server
        got, why = self.links.admit("s1", "next", "mcp__gw__x", time.monotonic() + 3)
        self.assertIsNotNone(got, why)                                   # the next PRE drives the resend
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])
        self.assertEqual((1, 0), (self.server.state["applied"], self.server.state["replays"]))

    def test_a_failing_post_sink_is_logged_by_type_only_and_hermes_is_unaffected(self):
        adapter = importlib.import_module("ctrlai_adapter")

        def bad(payload):
            raise ValueError("payload-text-that-must-not-be-logged")
        adapter._add_post_sink(bad)
        self.addCleanup(adapter._remove_post_sink, bad)
        self.addCleanup(lambda: [None for _ in iter(adapter.take_post_tool_observation, None)])
        with self.assertLogs("ctrlai_adapter", level="INFO") as logs:
            self.assertIsNone(adapter._on_post_tool_call(session_id="s", tool_call_id="c",
                                                         status="ok", result="x"))
        text = "\n".join(logs.output)
        self.assertIn("POST sink failed (ValueError)", text)
        self.assertNotIn("payload-text-that-must-not-be-logged", text)


class ContradictionTests(LoopTestBase):
    """2026-11-05 (C10 review): evidence that the Tool ran for a call this Adapter blocked."""

    def test_a_blocked_call_whose_post_says_it_ran_never_delivers_not_executed(self):
        rec, intake = self.call()
        self.links.control_blocked(rec, "deny", intake)
        self.assertEqual("READY", self.links.lookup("s1", rec.call_id)["callback_state"])
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "ran"})
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("NOT_EXECUTED", "FAILED", "EXECUTION_CONTRADICTED_BY_POST"),
                         (view["execution"], view["callback_state"], view["callback_reason"]))
        self.assertIn("POST_NOT_BLOCKED_FOR_BLOCKED_CALL", view["anomalies"])
        self.assertEqual([], self.server.state["raw"])                  # nothing reached ARSF
        self.assertEqual("session_blocked", self.links.admit("s1", "n", "x", time.monotonic() + 1)[1])
        other, why = self.links.admit("s2", "c-other", "mcp__gw__x", time.monotonic() + 1)
        self.assertIsNotNone(other)                                      # other sessions unaffected

    def test_a_blocked_call_whose_handler_entered_never_delivers_not_executed(self):
        rec, intake = self.call()
        self.links.control_blocked(rec, "deny", intake)
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY"),
                         (view["callback_state"], view["callback_reason"]))
        self.assertIn("HANDLER_ENTRY_NOT_PERMITTED_OR_LATE", view["anomalies"])
        self.links.on_probe("return", ("s1", rec.call_id), rec.registry_name)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "ran"})
        self.assertEqual([], self.server.state["raw"])
        self.assertEqual("FAILED", self.links.lookup("s1", rec.call_id)["callback_state"])

    def test_an_entry_before_the_block_decision_also_withholds(self):
        rec, intake = self.call()
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)
        self.links.control_blocked(rec, "deny", intake)
        view = self.links.lookup("s1", rec.call_id)
        self.assertIn("HANDLER_ENTERED_BEFORE_BLOCK", view["anomalies"])
        self.assertEqual(("FAILED", "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY"),
                         (view["callback_state"], view["callback_reason"]))
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok"})
        self.assertEqual([], self.server.state["raw"])

    def test_a_delivered_callback_is_never_taken_back_by_late_evidence(self):
        rec, intake = self.call()
        self.links.control_blocked(rec, "deny", intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked"})
        self.assertEqual("ACKED", self.links.lookup("s1", rec.call_id)["callback_state"])
        sent = len(self.server.state["raw"])
        self.links.on_probe("enter", ("s1", rec.call_id), rec.registry_name)      # late evidence
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("ACKED", "NOT_EXECUTED"), (view["callback_state"], view["execution"]))
        self.assertIn("HANDLER_ENTRY_NOT_PERMITTED_OR_LATE", view["anomalies"])
        self.assertEqual(sent, len(self.server.state["raw"]))             # no second body, no retraction
        self.assertEqual("session_blocked", self.links.admit("s1", "n", "x", time.monotonic() + 1)[1])

    def test_a_replayed_receipt_with_a_recorded_result_needs_no_callback(self):
        rec, intake = self.call(status="RESULT_RECORDED")
        intake.status = "RESULT_RECORDED"                                # what the replayed 202 said
        self.links.control_blocked(rec, "intake_already_settled", intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked"})
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("NOT_EXECUTED", "NOT_REQUIRED", "EVALUATION_ALREADY_SETTLED"),
                         (view["execution"], view["callback_state"], view["callback_reason"]))
        self.assertEqual([], self.server.state["raw"])
        self.assertEqual(0, self.links.open_count())                     # the session goes on
        self.assertIsNone(self.links.session_blocked("s1"))


class FakeTime:
    """Injected monotonic clock + sleep for the retry-policy tests (no real waiting)."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


class CallbackRetryPolicyTests(LoopTestBase):
    """2026-11-06 (A2b): a transient /result failure leaves the callback RETRYABLE with a next_retry_at
    (backoff 0.2 s doubling to 10 s); a drive sends only inside its own budget and never fails the callback
    just because the budget ended; only real sends count; the overall bounds are max_attempts sends and
    callback_lifetime seconds; final refusals fail at once. Time is injected (FakeTime) unless noted."""

    def setUp(self):
        super().setUp()
        self.t = FakeTime()

    def timed_table(self, **kw):
        settings = gl.LoopSettings(TOKEN, control_token=CONTROL,
                                   **{"callback_deadline": 5.0, "settle": 1.0, **kw})
        return gl.LinkTable(self.endpoint, settings, clock=self.t.clock, sleep=self.t.sleep)

    def ready(self, links, session="s1"):
        rec, intake = self.call(links, session=session)
        links.permitted(rec, intake)
        links.on_probe("enter", (session, rec.call_id), rec.registry_name)
        links.on_probe("return", (session, rec.call_id), rec.registry_name)
        return rec, intake

    def fail_sends(self, n=99):
        self.server.state["script"] = ["500"] * n

    def test_fast_failures_back_off_and_the_drive_ends_retryable_not_failed(self):
        links = self.timed_table()
        rec, intake = self.ready(links)
        self.fail_sends()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        v = links.lookup("s1", rec.call_id)
        # sends at +0, +0.2, +0.6, +1.4, +3.0 (5 sends) -- the 6th would wait 3.2 s past the 5 s budget
        self.assertEqual(("RETRYABLE", "HTTP_500", 5), (v["callback_state"], v["callback_reason"], v["callback_attempts"]))
        self.assertEqual([0.2, 0.4, 0.8, 1.6], self.t.sleeps)
        self.assertEqual(v["last_send_ended_at"] + 3.2, v["next_retry_at"])
        self.assertEqual(5, len(v["send_log"]))
        self.assertTrue(all(e["outcome"] == "RETRYABLE" and e["http"] == 500 for e in v["send_log"]))
        self.assertIsNone(links.session_blocked("s1"))
        self.assertEqual(1, links.counts["retry_waits"])

    def test_a_drive_before_next_retry_at_sends_nothing_and_counts_nothing(self):
        links = self.timed_table()
        rec, intake = self.ready(links)
        self.fail_sends()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        before = links.lookup("s1", rec.call_id)
        self.server.state["script"] = []                       # the server is fine again ...
        # ... but the next PRE's budget (1 s) ends before next_retry_at (+3.2 s): refused, nothing sent
        got, why = links.admit("s1", "n1", "x", self.t.now + 1.0)
        self.assertEqual((None, "session_order_timeout"), (got, why))
        after = links.lookup("s1", rec.call_id)
        self.assertEqual((before["callback_attempts"], before["next_retry_at"], "RETRYABLE"),
                         (after["callback_attempts"], after["next_retry_at"], after["callback_state"]))
        self.assertEqual(0, self.server.state["applied"])
        # a PRE whose budget reaches next_retry_at waits for it, sends once, gets the ACK and is admitted
        got, why = links.admit("s1", "n2", "x", self.t.now + 8.0)
        self.assertIsNotNone(got, why)
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("ACKED", 6, 1), (v["callback_state"], v["callback_attempts"], self.server.state["applied"]))
        self.assertEqual(3.2, self.t.sleeps[-1])

    def test_the_overall_send_bound_fails_the_callback_and_blocks_the_session(self):
        links = self.timed_table(max_attempts=7)
        rec, intake = self.ready(links)
        self.fail_sends()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})   # 5 sends
        self.assertEqual("session_blocked", links.admit("s1", "n1", "x", self.t.now + 20)[1])      # waits 3.2, sends #6, #7
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "RETRY_EXHAUSTED", 7), (v["callback_state"], v["callback_reason"], v["callback_attempts"]))
        self.assertEqual("CALLBACK_RETRY_EXHAUSTED", links.session_blocked("s1"))

    def test_the_lifetime_bound_fails_the_callback_without_a_send(self):
        links = self.timed_table(callback_lifetime=30.0)
        rec, intake = self.ready(links)
        self.fail_sends()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        self.t.now += 40                                        # lifetime (30 s from ready_at) passed
        self.server.state["script"] = []
        sends = len(self.server.state["raw"])
        self.assertEqual("session_blocked", links.admit("s1", "n1", "x", self.t.now + 8)[1])
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "RETRY_LIFETIME_EXHAUSTED", 5, sends),
                         (v["callback_state"], v["callback_reason"], v["callback_attempts"], len(self.server.state["raw"])))
        self.assertEqual(1, links.counts["lifetime_exhausted"])

    def test_a_later_pre_does_not_reset_attempts_or_lifetime(self):
        links = self.timed_table()
        rec, intake = self.ready(links)
        self.fail_sends()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        ready_at = links.lookup("s1", rec.call_id)["ready_at"]
        self.assertEqual("session_order_timeout", links.admit("s1", "n1", "x", self.t.now + 8)[1])
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(ready_at, v["ready_at"])
        self.assertEqual(6, v["callback_attempts"])            # continued (#6 after the 3.2 s wait), not restarted
        self.assertEqual(6.4, round(v["next_retry_at"] - v["last_send_ended_at"], 3))    # 0.2 * 2^5; capped at 10 s later
        self.assertEqual("session_order_timeout", links.admit("s1", "n2", "x", self.t.now + 8)[1])
        v = links.lookup("s1", rec.call_id)
        self.assertEqual((7, 10.0), (v["callback_attempts"], round(v["next_retry_at"] - v["last_send_ended_at"], 3)))

    def test_final_statuses_fail_at_once_and_transient_statuses_retry(self):
        for action, expected in (("status:401:UNAUTHORIZED", "AUTH_401"), ("status:400:INVALID_REQUEST", "HTTP_400_INVALID_REQUEST"),
                                 ("status:404:EVALUATION_NOT_FOUND", "HTTP_404_EVALUATION_NOT_FOUND"),
                                 ("status:409:STATE_CONFLICT", "HTTP_409_STATE_CONFLICT"),
                                 ("status:409:IDENTITY_MISMATCH", "HTTP_409_IDENTITY_MISMATCH"),
                                 ("status:503:RESULT_ENDPOINT_DISABLED", "HTTP_503_RESULT_ENDPOINT_DISABLED"),
                                 ("missing_field", "ACK_INVALID")):
            with self.subTest(action=action):
                self.server.state.update({"raw": [], "evals": {}, "applied": 0, "replays": 0})
                links = self.timed_table()
                rec, intake = self.ready(links, session="s_" + action)
                self.server.state["script"] = [action]
                links.on_post({"session_id": rec.session_id, "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
                v = links.lookup(rec.session_id, rec.call_id)
                self.assertEqual(("FAILED", expected, 1), (v["callback_state"], v["callback_reason"], v["callback_attempts"]))
                self.assertEqual("CALLBACK_" + expected, links.session_blocked(rec.session_id))
        for action, expected in (("status:408:REQUEST_TIMEOUT", "HTTP_408"), ("status:429:TOO_MANY", "HTTP_429"),
                                 ("status:500:INTERNAL", "HTTP_500"), ("status:502:BAD_GATEWAY", "HTTP_502"),
                                 ("not_json", "TRANSPORT_RESPONSE_STRUCTURE"), ("not_ready", "PEI_NOT_READY")):
            with self.subTest(action=action):
                self.server.state.update({"raw": [], "evals": {}, "applied": 0, "replays": 0})
                links = self.timed_table()
                rec, intake = self.ready(links, session="t_" + action)
                self.server.state["script"] = [action]            # one transient answer, then ACK
                links.on_post({"session_id": rec.session_id, "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
                v = links.lookup(rec.session_id, rec.call_id)
                self.assertEqual(("ACKED", 2, [0.2]), (v["callback_state"], v["callback_attempts"], self.t.sleeps[-1:]))
                self.assertEqual(expected, v["send_log"][0]["reason"])
                self.assertEqual(1, self.server.state["applied"])
                self.t.sleeps.clear()

    def test_an_ack_lost_after_apply_is_replayed_on_the_next_send_and_applied_once(self):
        links = self.timed_table()
        rec, intake = self.ready(links)
        self.server.state["drop_next_response"] = True
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("ACKED", 2, 1, 1), (v["callback_state"], v["callback_attempts"],
                                               self.server.state["applied"], self.server.state["replays"]))
        self.assertEqual("TRANSPORT_RESPONSE_LOST", v["send_log"][0]["reason"])
        raws = self.server.state["raw"]
        self.assertEqual(2, len(raws))
        self.assertEqual(raws[0], raws[1])                      # identical bytes, same callback request_id

    def test_a_result_of_an_older_send_never_overwrites_a_settled_record(self):
        links = self.timed_table()
        rec, intake = self.ready(links)
        real = gl._exchange

        def settle_then_answer(*a, **k):
            with links._lock:                                   # the record is settled while the send is in flight
                links._settle(rec, gl.CB_FAILED, "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY")
            return real(*a, **k)                                # ... and the server answers a valid ACK
        gl._exchange = settle_then_answer
        try:
            links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        finally:
            gl._exchange = real
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("FAILED", "EXECUTION_CONTRADICTED_BY_HANDLER_ENTRY"), (v["callback_state"], v["callback_reason"]))
        self.assertIsNone(v["ack"])

    def test_real_clock_connection_refused_then_recovery_by_the_next_pre(self):
        """Real time, real sockets: the server is down for the POST drive, up again for the next PRE."""
        links = self.table()
        rec, intake = self.ready(links)
        port = self.server.server_address[1]
        links.endpoint = ArsfEndpoint(f"http://127.0.0.1:{port + 1}", timeout=1.0)   # nothing listens
        t0 = time.monotonic()
        links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "r"})
        v = links.lookup("s1", rec.call_id)
        self.assertEqual("RETRYABLE", v["callback_state"])
        self.assertEqual("TRANSPORT_CONNECT_FAILED", v["callback_reason"])
        self.assertLessEqual(v["callback_attempts"], 5)         # 0.2 / 0.4 / 0.8 / 1.6 pauses inside 3 s
        self.assertLess(time.monotonic() - t0, 3.5)
        links.endpoint = self.endpoint
        got, why = links.admit("s1", "n1", "x", time.monotonic() + 8)
        self.assertIsNotNone(got, why)
        v = links.lookup("s1", rec.call_id)
        self.assertEqual(("ACKED", 1), (v["callback_state"], self.server.state["applied"]))


class ReceiptRecoveryTests(LoopTestBase):
    """2026-11-06 (E6): a blocked call whose PRE answer was lost is held RECEIPT_UNRESOLVED; the session's
    next admit() re-sends the ORIGINAL bytes (bounded per Hook and overall), settles the recovered
    evaluation NOT_EXECUTED through the ordinary callback, and only then admits the next call."""

    def setUp(self):
        super().setUp()
        self.store = pi.IntakeStore()
        self.links = self.table()
        self.links.bindings = self.store.bindings

    def lost(self, session="s1", cid="c1", drops=99):
        """Send c1 once with the answer lost (as the Hook would), then block it: RECEIPT_UNRESOLVED."""
        self.server.state["pre_script"] = ["drop"] * drops
        request = pi.build_request(session_id=session, call_id=cid,
                                   tool={"origin": "mcp", "tool_name": "search", "mcp_server_id": "gw"},
                                   arguments={"q": "x"}, data_source="LIVE", continuity={"session_start": True})
        intake, _ = self.store.reserve(request)
        intake.continuity = dict(request["context"]["continuity"])
        self.assertEqual("transport_failed", pi.send_pre_request(self.endpoint, intake))
        self.assertTrue(intake.receipt_uncertain)
        rec, why = self.links.admit(session, cid, "mcp__gw__search", time.monotonic() + 2)
        self.assertIsNone(why)
        self.links.control_blocked(rec, "intake_transport_failed", intake)
        self.links.on_post({"session_id": session, "tool_call_id": cid, "status": "blocked"})
        v = self.links.lookup(session, cid)
        self.assertEqual(("NOT_EXECUTED", "RECEIPT_UNRESOLVED", "RECEIPT_RESPONSE_LOST", None),
                         (v["execution"], v["callback_state"], v["callback_reason"], v["evaluation_id"]))
        self.assertEqual(1, self.links.open_count())
        return rec, intake

    def test_the_next_pre_recovers_the_original_bytes_settles_not_executed_and_is_then_admitted(self):
        rec, intake = self.lost()
        self.server.state["pre_script"] = []                                   # answers get through now
        nxt, why = self.links.admit("s1", "c2", "mcp__gw__search", time.monotonic() + 3)
        self.assertIsNone(why)
        v = self.links.lookup("s1", "c1")
        self.assertEqual(("pre-1", "NOT_EXECUTED", "ACKED", 1), (v["evaluation_id"], v["execution"],
                                                                  v["callback_state"], v["receipt_attempts"]))
        pre = self.server.state["pre_raw"]
        self.assertEqual(2, len(pre))
        self.assertEqual(pre[0], pre[1])                                       # same bytes, same request_id
        self.assertEqual(1, self.server.state["applied"])
        self.assertEqual("NOT_EXECUTED", self.sent("pre-1")["execution"])
        self.assertIsNone(self.sent("pre-1")["result"])
        self.assertEqual("e" * 32, self.store.bindings.view("s1")["state_epoch"])   # bound from the replay
        self.assertEqual(1, self.links.counts["receipt_recovered"])

    def test_re_sends_are_bounded_per_admitting_hook_and_the_call_stays_unresolved(self):
        self.lost()
        self.server.state["pre_script"] = ["drop"] * 99
        nxt, why = self.links.admit("s1", "c2", "mcp__gw__search", time.monotonic() + 3)
        self.assertEqual((None, "session_unresolved"), (nxt, why))
        self.assertEqual(1 + gl.RECEIPT_RESENDS_PER_DRIVE, len(self.server.state["pre_raw"]))
        v = self.links.lookup("s1", "c1")
        self.assertEqual(("RECEIPT_UNRESOLVED", gl.RECEIPT_RESENDS_PER_DRIVE), (v["callback_state"], v["receipt_attempts"]))
        self.assertIsNone(self.links.session_blocked("s1"))                   # not blocked: recoverable later

    def test_the_overall_re_send_bound_blocks_the_session(self):
        self.links = self.table(max_receipt_resends=4)
        self.links.bindings = self.store.bindings
        self.lost()
        self.server.state["pre_script"] = ["drop"] * 99
        self.assertEqual("session_unresolved", self.links.admit("s1", "c2", "x", time.monotonic() + 3)[1])
        self.assertEqual("session_blocked", self.links.admit("s1", "c3", "x", time.monotonic() + 3)[1])  # 4th re-send hit the bound
        v = self.links.lookup("s1", "c1")
        self.assertEqual(("FAILED", "RECEIPT_RETRY_EXHAUSTED", 4), (v["callback_state"], v["callback_reason"],
                                                                    v["receipt_attempts"]))
        self.assertEqual("CALLBACK_RECEIPT_RETRY_EXHAUSTED", self.links.session_blocked("s1"))
        self.assertEqual("session_blocked", self.links.admit("s1", "c4", "x", time.monotonic() + 1)[1])

    def test_an_explicit_refusal_during_recovery_blocks_the_session(self):
        self.lost()
        self.server.state["pre_script"] = ["401"]
        self.assertEqual("session_blocked", self.links.admit("s1", "c2", "x", time.monotonic() + 3)[1])
        v = self.links.lookup("s1", "c1")
        self.assertEqual(("FAILED", "RECEIPT_REJECTED_HTTP_401"), (v["callback_state"], v["callback_reason"]))

    def test_a_recovered_failed_or_recorded_receipt_needs_no_callback(self):
        for action, reason in (("failed", "EVALUATION_FAILED_AT_RECEIPT"), ("recorded", "EVALUATION_ALREADY_SETTLED")):
            with self.subTest(action=action):
                self.server.state.update({"pre_raw": [], "pre_evals": {}, "evals": {}, "applied": 0})
                self.store = pi.IntakeStore()
                self.links = self.table()
                self.links.bindings = self.store.bindings
                self.lost()
                self.server.state["pre_script"] = [action]
                self.assertIsNone(self.links.admit("s1", "c2", "x", time.monotonic() + 3)[1])
                v = self.links.lookup("s1", "c1")
                self.assertEqual(("NOT_REQUIRED", reason, 0), (v["callback_state"], v["callback_reason"],
                                                               self.server.state["applied"]))

    def test_concurrent_next_pres_drive_one_recovery_and_admit_one_call(self):
        self.lost()
        self.server.state["pre_script"] = []
        results = []
        barrier = threading.Barrier(4)

        def worker(i):
            barrier.wait()
            results.append(self.links.admit("s1", f"n{i}", "x", time.monotonic() + 3))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(1, len([r for r, why in results if r is not None]))
        self.assertEqual(1, self.links.counts["receipt_resends"])            # exactly one re-send
        self.assertEqual("ACKED", self.links.lookup("s1", "c1")["callback_state"])

    def test_a_handler_entry_seen_for_the_blocked_call_blocks_the_session_and_sends_no_settlement(self):
        rec, intake = self.lost()
        self.links.on_probe("enter", ("s1", "c1"), "mcp__gw__search")          # contradiction: it ran anyway
        self.server.state["pre_script"] = []
        self.assertEqual("session_blocked", self.links.admit("s1", "c2", "x", time.monotonic() + 3)[1])
        v = self.links.lookup("s1", "c1")
        # no re-send, no NOT_EXECUTED callback invented for a call that was seen entering the Handler
        self.assertEqual(("RECEIPT_UNRESOLVED", ["HANDLER_ENTRY_NOT_PERMITTED_OR_LATE"], 1, 0),
                         (v["callback_state"], v["anomalies"], len(self.server.state["pre_raw"]),
                          self.server.state["applied"]))
        self.assertEqual("HANDLER_ENTRY_NOT_PERMITTED_OR_LATE", self.links.session_blocked("s1"))

    def test_a_session_marked_lost_sends_nothing_more(self):
        self.lost()
        self.store.bindings.mark_lost("s1", "SESSION_CONTINUITY_LOST")
        self.assertEqual("session_blocked", self.links.admit("s1", "c2", "x", time.monotonic() + 3)[1])
        self.assertEqual(1, len(self.server.state["pre_raw"]))                 # no re-send
        self.assertEqual("RECEIPT_CONTINUITY_LOST", self.links.lookup("s1", "c1")["callback_reason"])

    def test_unload_drops_an_unresolved_call_and_counts_it(self):
        self.lost()
        self.links.close()
        self.assertEqual(1, self.links.counts["unsent_at_unload"])
        self.assertIsNone(self.links.lookup("s1", "c1"))


class SettingsAndProbeTests(unittest.TestCase):
    def test_tokens_are_separate_and_checked(self):
        for bad in ("", " x", "x y", CONTROL, None, "é"):
            with self.assertRaises(gl.LoopConfigError):
                gl.LoopSettings(bad, control_token=CONTROL)
        for kw in ({"callback_deadline": 0.1}, {"callback_deadline": 30}, {"settle": 0.5},
                   {"max_open": 0}, {"max_records": 1, "max_open": 2}):
            with self.assertRaises(gl.LoopConfigError):
                gl.LoopSettings(TOKEN, control_token=CONTROL, **kw)
        self.assertNotIn(TOKEN, gl.LoopSettings(TOKEN, control_token=CONTROL).describe())

    # 2026-11-07: the probe is also the execution gate; these cases install a test gate
    def gate(self, verdict):
        calls = []

        def authority(ids, probe, args):
            calls.append((ids, probe, args))
            if isinstance(verdict, BaseException):
                raise verdict
            if verdict is None:
                checked = hr.canonical_arguments(args)
                return (checked[0], None) if checked else (None, "ARGS_UNSUPPORTED")
            return None, verdict
        hr.set_execution_gate(authority)
        self.addCleanup(hr.clear_execution_gate, authority)
        return calls

    def test_the_probe_passes_checked_arguments_results_exceptions_and_signature(self):
        seen, events = [], []
        consulted = self.gate(None)

        def original(args, *, task_id=None, session_id=None):
            seen.append((args, task_id, session_id))
            if args.get("boom"):
                raise ValueError("boom")
            return {"same": args}

        probe = hr.HandlerProbe(original, "mcp__gw__t")
        sink = lambda kind, ids, name: events.append((kind, ids, name))
        hr.add_probe_sink(sink)
        self.addCleanup(hr.remove_probe_sink, sink)
        self.assertEqual(inspect.signature(original), inspect.signature(probe))
        args = {"a": 1, "b": [1.0, True, None, "x"]}
        out = probe(args, task_id="t", session_id="s")
        self.assertEqual(args, seen[0][0])
        self.assertIsNot(args, seen[0][0])                           # the checked, detached copy
        self.assertEqual({"same": args}, out)
        with self.assertRaises(ValueError):
            probe({"boom": True})
        self.assertEqual(2, len(seen))                               # exactly once each
        self.assertEqual(2, len(consulted))                          # the gate first, every time
        self.assertEqual(["enter", "return", "enter", "raise"], [e[0] for e in events])
        self.assertTrue(all(e[1] is None for e in events))           # no Hermes ContextVars here
        self.assertIsNone(hr._probe_original(probe))                 # not installed by the module

    def test_the_async_probe_awaits_the_original_once(self):
        calls, events = [], []
        self.gate(None)

        async def original(args):
            calls.append(args)
            return "done"

        probe = hr.HandlerProbe(original, "mcp__gw__t", is_async=True)
        sink = lambda kind, ids, name: events.append(kind)
        hr.add_probe_sink(sink)
        self.addCleanup(hr.remove_probe_sink, sink)
        self.assertEqual("done", asyncio.run(probe({"x": 1})))
        self.assertEqual(([{"x": 1}], ["enter", "return"]), (calls, events))

    def test_a_failing_sink_never_changes_the_handler_outcome(self):
        self.gate(None)

        def bad(kind, ids, name):
            raise RuntimeError("sink")
        hr.add_probe_sink(bad)
        self.addCleanup(hr.remove_probe_sink, bad)
        self.assertEqual(3, hr.HandlerProbe(lambda a: 3, "t")({}))

    def test_the_probe_refuses_without_calling_the_original(self):
        calls, events = [], []
        sink = lambda kind, ids, name: events.append(kind)
        hr.add_probe_sink(sink)
        self.addCleanup(hr.remove_probe_sink, sink)

        def original(args):
            calls.append(args)
            return "ran"

        async def async_original(args):
            calls.append(args)
            return "ran"

        probe = hr.HandlerProbe(original, "mcp__gw__t")
        # no gate installed (never configured / unloaded)
        with self.assertRaises(hr.ExecutionNotPermitted) as caught:
            probe({"secret-arg": "v-123"})
        self.assertEqual("GATE_UNAVAILABLE", caught.exception.reason)
        for verdict, reason in (("NO_PERMIT_FOR_CALL", "NO_PERMIT_FOR_CALL"),
                                (RuntimeError("state read failed"), "GATE_CHECK_FAILED")):
            with self.subTest(verdict=reason):
                hr.clear_execution_gate(None)
                self.gate(verdict)
                with self.assertRaises(hr.ExecutionNotPermitted) as caught:
                    probe({"secret-arg": "v-123"})
                self.assertEqual(reason, caught.exception.reason)
                self.assertNotIn("v-123", str(caught.exception))     # reason code only, no argument
                with self.assertRaises(hr.ExecutionNotPermitted):    # async: refused synchronously,
                    hr.HandlerProbe(async_original, "mcp__gw__t", is_async=True)({"secret-arg": "v-123"})   # no coroutine
        self.assertEqual([], calls)
        self.assertEqual(["refused"] * 5, events)
        self.assertTrue(issubclass(hr.ExecutionNotPermitted, Exception))   # registry.dispatch's ordinary error path

    def test_canonical_arguments_are_exact_and_never_coerced(self):
        value = {"b": 1, "a": [1.0, True, None, {"k": "v"}]}
        copy, raw = hr.canonical_arguments(value)
        self.assertEqual(value, copy)
        self.assertIsNot(value["a"], copy["a"])
        self.assertEqual(["b", "a"], list(copy))                      # order kept in the copy
        self.assertEqual(raw, hr.canonical_arguments({"a": [1.0, True, None, {"k": "v"}], "b": 1})[1])
        distinct = [{"x": 1}, {"x": 1.0}, {"x": True}, {"x": "1"}, {"x": None}, {"x": [1]}]
        self.assertEqual(len(distinct), len({hr.canonical_arguments(v)[1] for v in distinct}))
        for bad in ({"x": (1,)}, {"x": float("nan")}, {1: "x"}, {"x": object()}, [1], None, "s",
                    {"x": "a" * (hr.MAX_ARGUMENT_BYTES + 1)}):
            self.assertIsNone(hr.canonical_arguments(bad))
        cyclic = {}
        cyclic["self"] = cyclic
        self.assertIsNone(hr.canonical_arguments(cyclic))
        class Sub(int):
            pass
        self.assertIsNone(hr.canonical_arguments({"x": Sub(1)}))     # subclasses are not JSON types here


class ExecutionPermitTests(LoopTestBase):
    """2026-11-07: LinkTable.permitted(..., gate=) issues ONE permit; authorize_entry consumes it."""

    def setUp(self):
        super().setUp()
        self.ft = FakeTime()
        self.bindings = pi.SessionBindings()
        self.links = gl.LinkTable(self.endpoint, gl.LoopSettings(TOKEN, control_token=CONTROL, settle=1.0),
                                  clock=self.ft.clock, sleep=self.ft.sleep, bindings=self.bindings)
        self.gate_obj = SimpleNamespace(registry_name="mcp__gw__search")

    def allowed(self, session="s1", args=None, deadline=None):
        rec, why = self.links.admit(session, f"c{self.n + 1}", "mcp__gw__search", self.ft.clock() + 8)
        self.assertIsNone(why)
        self.n += 1
        payload = json.dumps({"arguments": {"q": "x"} if args is None else args}).encode()
        intake = SimpleNamespace(request_id=f"r{self.n}", evaluation_id=f"e{self.n}", outcome="accepted",
                                 status="PEI_READY", session_id=session, call_id=rec.call_id,
                                 payload=payload, receipt_epoch="e" * 32)
        if self.bindings.lookup(session) == (None, None):
            self.bindings.bind(session, "e" * 32)
        self.links.permitted(rec, intake, gate=self.gate_obj,
                             deadline_at=self.ft.clock() + 8 if deadline is None else deadline)
        return rec

    def enter(self, rec, args=None, gate=None, ids=None):
        return self.links.authorize_entry(ids or (rec.session_id, rec.call_id), gate or self.gate_obj,
                                          {"q": "x"} if args is None else args)

    def test_one_permit_is_consumed_once(self):
        rec = self.allowed()
        out, reason = self.enter(rec)
        self.assertEqual(({"q": "x"}, None), (out, reason))
        self.assertEqual(("CONSUMED", 1, 1), (rec.permit_state, self.links.counts["permits_issued"],
                                              self.links.counts["permits_consumed"]))
        self.assertEqual((None, "PERMIT_CONSUMED"), self.enter(rec))
        self.assertEqual("GATE_PERMIT_CONSUMED", self.links.session_blocked("s1"))

    def test_binding_refusals(self):
        cases = [("ARGS_MISMATCH", dict(args={"q": "y"})), ("ARGS_MISMATCH", dict(args={"q": "x", "extra": 1})),
                 ("ARGS_UNSUPPORTED", dict(args={"q": ("x",)})), ("TOOL_MISMATCH", dict(gate=SimpleNamespace(
                     registry_name="mcp__gw__search")))]
        for n, (reason, kw) in enumerate(cases):
            with self.subTest(reason=reason, n=n):
                rec = self.allowed(session=f"b{n}")
                self.assertEqual((None, reason), self.enter(rec, **kw))
                self.assertEqual(("REVOKED", reason), (rec.permit_state, rec.permit_reason))
                self.assertEqual((None, "PERMIT_REVOKED"), self.enter(rec))      # never usable again
                self.assertEqual(("NOT_EXECUTED", "HANDLER_DISPATCH_REFUSED_BY_GATE"),
                                 (rec.execution, rec.execution_basis))
        # numbers are not coerced: 1 vs 1.0 vs true
        rec = self.allowed(session="n1", args={"n": 1})
        self.assertEqual("ARGS_MISMATCH", self.enter(rec, args={"n": 1.0})[1])
        rec = self.allowed(session="n2", args={"n": 1})
        self.assertEqual("ARGS_MISMATCH", self.enter(rec, args={"n": True})[1])

    def test_other_session_unknown_ids_and_unload(self):
        rec = self.allowed()
        self.assertEqual((None, "NO_PERMIT_FOR_CALL"), self.enter(rec, ids=("other", rec.call_id)))
        self.assertEqual("GATE_NO_PERMIT_FOR_CALL", self.links.session_blocked("other"))
        self.assertEqual((None, "CALL_IDS_UNAVAILABLE"), self.links.authorize_entry(None, self.gate_obj, {"q": "x"}))
        self.assertEqual("ISSUED", rec.permit_state)                 # untouched by the other ids
        self.links.close()
        self.assertEqual((None, "UNLOADED"), self.enter(rec))

    def test_continuity_and_epoch(self):
        rec = self.allowed()
        self.bindings.mark_lost("s1", "SESSION_CONTINUITY_LOST")
        self.assertEqual((None, "CONTINUITY_LOST"), self.enter(rec))
        self.bindings.bind("s2", "e" * 32)
        self.bindings.mark_lost("s2", "SESSION_CONTINUITY_LOST")
        with self.assertRaises(gl.PermitRefused) as caught:
            self.allowed(session="s2")                               # no permit for a lost session
        self.assertEqual("CONTINUITY_LOST", caught.exception.reason)
        self.bindings.bind("s3", "f" * 32)                           # bound to another generation
        with self.assertRaises(gl.PermitRefused) as caught:
            self.allowed(session="s3")
        self.assertEqual("EPOCH_MISMATCH", caught.exception.reason)

    def test_no_permit_after_the_deadline_or_a_post_and_none_for_a_decided_record(self):
        with self.assertRaises(gl.PermitRefused) as caught:
            self.allowed(session="d1", deadline=self.ft.clock() - 0.01)
        self.assertEqual("DEADLINE_PASSED", caught.exception.reason)
        rec = self.allowed(session="d2")
        self.links.on_post({"session_id": "d2", "tool_call_id": rec.call_id, "status": "blocked"})
        self.assertEqual(("REVOKED", "POST_BEFORE_ENTRY"), (rec.permit_state, rec.permit_reason))
        self.assertEqual((None, "PERMIT_REVOKED"), self.enter(rec))
        # a blocked call never gets one
        rec, _ = self.links.admit("d3", "c-blocked", "mcp__gw__search", self.ft.clock() + 8)
        self.links.control_blocked(rec, "deny", SimpleNamespace(request_id="r", evaluation_id="e-b",
                                                                outcome="accepted", status="PEI_READY"))
        self.assertEqual((None, "CALL_BLOCKED_BY_ADAPTER"), self.enter(rec))
        self.assertEqual("NOT_EXECUTED", rec.execution)

    def test_a_blocked_session_and_a_settled_record_cannot_consume(self):
        rec = self.allowed(session="x1")
        with self.links._lock:
            self.links._blocked["x1"] = "TEST"
        self.assertEqual((None, "SESSION_BLOCKED"), self.enter(rec))
        rec2 = self.allowed(session="x2")
        with self.links._lock:
            self.links._settle(rec2, gl.CB_NOT_REQUIRED, "TEST")
        self.assertEqual(("REVOKED", "SETTLED"), (rec2.permit_state, rec2.permit_reason))

    def test_concurrent_entries_consume_at_most_once(self):
        rec = self.allowed()
        barrier = threading.Barrier(8)
        results = []

        def run():
            barrier.wait()
            results.append(self.enter(rec)[1])
        threads = [threading.Thread(target=run) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(1, results.count(None))
        self.assertEqual(7, len([r for r in results if r is not None]))


if __name__ == "__main__":
    unittest.main()
