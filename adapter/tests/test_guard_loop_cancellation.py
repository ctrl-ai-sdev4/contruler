"""Cancellation unit tests (2026-11-08): LinkTable + read_control, no Hermes code.

Hermes cancels a call in two observable ways: its stop bit on the Tool's thread (stop_requested() here,
injected) and the terminal POST `cancelled` / `timeout` when it abandons the worker. A cancellation that is
confirmed before the Handler must keep the Handler from running (no PRE when nothing was sent yet, no use of a
late ALLOW, no permit consumed); an entry that came first is recorded from the probe like any other call; the
abandoned worker's late dispatch is refused without blocking the session; nothing crosses calls or sessions.
The Hermes-source boundary (real interrupt, real executor, real POST) is the cancel_repro harness of the work
folder (2026-11-08), not this file.
"""
import importlib
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
from test_guard_loop import CONTROL, TOKEN, FakeTime, LoopTestBase  # noqa: E402

gl = importlib.import_module("ctrlai_adapter.guard_loop")
gc = importlib.import_module("ctrlai_adapter.guard_control")
pi = importlib.import_module("ctrlai_adapter.pre_intake")
NAME = "mcp__gw__search"


class AbandonedBeforePreTests(LoopTestBase):
    """POST cancelled/timeout before this table had a record (the worker was before / inside an earlier Hook)."""

    def setUp(self):
        super().setUp()
        self.stop = False
        self.links = gl.LinkTable(self.endpoint, gl.LoopSettings(TOKEN, control_token=CONTROL, settle=1.0),
                                  stop_requested=lambda: self.stop)

    def test_post_cancelled_first_then_the_late_pre_is_refused_without_a_record(self):
        self.links.on_post({"session_id": "s1", "tool_call_id": "c1", "status": "cancelled",
                            "error_type": "tool_interrupted"})
        self.assertEqual({"c1": "POST_CANCELLED"}, self.links.cancel_view("s1"))
        rec, why = self.links.admit("s1", "c1", NAME, time.monotonic() + 2)
        self.assertEqual((None, "cancelled_before_pre"), (rec, why))
        self.assertIsNone(self.links.lookup("s1", "c1"))                  # no record, nothing to settle
        self.assertIsNone(self.links.session_blocked("s1"))
        self.assertEqual((1, 1), (self.links.counts["post_before_pre"], self.links.counts["cancelled_before_pre"]))
        # a NEW call of the same session, and the same call id in ANOTHER session, are untouched
        for session, call in (("s1", "c2"), ("s2", "c1")):
            rec, why = self.links.admit(session, call, NAME, time.monotonic() + 2)
            self.assertIsNone(why)
            self.links.control_blocked(rec, "deny")                       # settle (no evaluation)
        self.assertEqual({}, self.links.cancel_view("s2"))

    def test_timeout_is_kept_apart_from_cancelled_and_a_repeat_post_is_idempotent(self):
        for _ in range(2):
            self.links.on_post({"session_id": "s1", "tool_call_id": "t1", "status": "timeout"})
        self.assertEqual({"t1": "POST_TIMEOUT"}, self.links.cancel_view("s1"))
        self.assertEqual("cancelled_before_pre", self.links.admit("s1", "t1", NAME, time.monotonic() + 2)[1])
        # other unlinked statuses leave no mark (ok / error / blocked of an unknown call)
        for status in ("ok", "error", "blocked", None):
            self.links.on_post({"session_id": "s1", "tool_call_id": f"x-{status}", "status": status})
        self.assertEqual({"t1": "POST_TIMEOUT"}, self.links.cancel_view("s1"))

    def test_stop_bit_at_admit(self):
        self.stop = True
        self.assertEqual((None, "cancelled_before_pre"), self.links.admit("s1", "c1", NAME, time.monotonic() + 2))
        self.assertEqual({"c1": "THREAD_STOP_REQUESTED"}, self.links.cancel_view("s1"))
        self.stop = False
        rec, why = self.links.admit("s1", "c2", NAME, time.monotonic() + 2)
        self.assertIsNone(why)

    def test_cancel_while_waiting_for_the_session_order(self):
        held, _ = self.links.admit("s1", "c0", NAME, time.monotonic() + 5)   # the previous call is still open
        box = {}
        waiter = threading.Thread(target=lambda: box.update(
            out=self.links.admit("s1", "c1", NAME, time.monotonic() + 5)))
        waiter.start()
        time.sleep(0.3)
        self.assertTrue(waiter.is_alive())                              # waiting for c0, no record for c1
        self.links.on_post({"session_id": "s1", "tool_call_id": "c1", "status": "cancelled"})
        waiter.join(3)
        self.assertEqual((None, "cancelled_before_pre"), box["out"])
        self.links.control_blocked(held, "deny")
        self.assertIsNone(self.links.lookup("s1", "c1"))

    def test_the_marks_are_bounded(self):
        saved = gl.MAX_ABANDONED_MARKS
        gl.MAX_ABANDONED_MARKS = 3
        try:
            for n in range(5):
                self.links.on_post({"session_id": "s1", "tool_call_id": f"c{n}", "status": "cancelled"})
            self.assertEqual(["c2", "c3", "c4"], sorted(self.links.cancel_view("s1")))
        finally:
            gl.MAX_ABANDONED_MARKS = saved


class CancelAroundThePermitTests(LoopTestBase):
    """Permit issue / consumption against Hermes' stop bit and POST cancelled (one linearization point)."""

    def setUp(self):
        super().setUp()
        self.stop = False
        self.ft = FakeTime()
        self.bindings = pi.SessionBindings()
        self.links = gl.LinkTable(self.endpoint, gl.LoopSettings(TOKEN, control_token=CONTROL, settle=1.0,
                                                                 callback_deadline=3.0),
                                  bindings=self.bindings, stop_requested=lambda: self.stop)
        self.gate = SimpleNamespace(registry_name=NAME)

    def admitted(self, session="s1"):
        self.n += 1
        cid, eid = f"c{self.n}", f"e{self.n}"
        self.server.state["evals"][eid] = {"session_id": session, "call_id": cid, "status": "PEI_READY",
                                           "index": self.n - 1}
        rec, why = self.links.admit(session, cid, NAME, time.monotonic() + 8)
        self.assertIsNone(why)
        intake = SimpleNamespace(request_id=f"r{self.n}", evaluation_id=eid, outcome="accepted",
                                 status="PEI_READY", session_id=session, call_id=cid,
                                 payload=json.dumps({"arguments": {"q": "x"}}).encode(), receipt_epoch="e" * 32)
        if self.bindings.lookup(session) == (None, None):
            self.bindings.bind(session, "e" * 32)
        return rec, intake

    def allowed(self, session="s1"):
        rec, intake = self.admitted(session)
        self.links.permitted(rec, intake, gate=self.gate, deadline_at=time.monotonic() + 8)
        return rec

    def enter(self, rec):
        return self.links.authorize_entry((rec.session_id, rec.call_id), self.gate, {"q": "x"})

    def test_stop_before_the_permit_turns_a_late_allow_into_a_block(self):
        rec, intake = self.admitted()
        self.stop = True
        with self.assertRaises(gl.PermitRefused) as caught:
            self.links.permitted(rec, intake, gate=self.gate, deadline_at=time.monotonic() + 8)
        self.assertEqual("CANCELLED", caught.exception.reason)
        self.assertIsNone(rec.permit_state)
        self.links.control_blocked(rec, "cancelled", intake)
        self.assertEqual(("NOT_EXECUTED", "ADAPTER_PRE_BLOCK_CANCELLED:THREAD_STOP_REQUESTED"),
                         (rec.execution, rec.execution_basis))
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "cancelled"})
        self.assertEqual([], rec.anomalies)                              # abandoning a blocked call is no contradiction
        self.assertIsNone(self.links.session_blocked("s1"))
        self.assertEqual("ACKED", rec.callback_state)
        self.assertEqual("NOT_EXECUTED", self.sent(rec.evaluation_id)["execution"])

    def test_stop_first_at_the_gate(self):
        rec = self.allowed()
        self.stop = True
        self.assertEqual((None, "CANCELLED_BEFORE_ENTRY"), self.enter(rec))
        self.assertEqual(("REVOKED", "NOT_EXECUTED", "HANDLER_DISPATCH_REFUSED:CANCELLED_BEFORE_ENTRY"),
                         (rec.permit_state, rec.execution, rec.execution_basis))
        self.assertIsNone(self.links.session_blocked("s1"))             # the session stays usable
        self.assertEqual("READY", rec.callback_state)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "cancelled"})
        self.assertEqual("ACKED", rec.callback_state)
        self.assertEqual("NOT_EXECUTED", self.sent(rec.evaluation_id)["execution"])
        self.stop = False
        nxt = self.allowed()                                            # next call: its own permit, consumed
        self.assertIsNone(self.enter(nxt)[1])

    def test_entry_first_then_stop_is_recorded_as_executed(self):
        rec = self.allowed()
        self.assertIsNone(self.enter(rec)[1])                           # consumed: the entry won
        self.stop = True
        ids = (rec.session_id, rec.call_id)
        self.links.on_probe("enter", ids, NAME)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "cancelled"})
        self.assertIsNone(rec.execution)                                # running: never closed early
        self.links.on_probe("return", ids, NAME)
        self.assertEqual(("EXECUTED", "POST_STATUS_CANCELLED"), (rec.execution, rec.result_loss))
        self.assertEqual("POST_CANCELLED", rec.cancel_reason)          # display / delivery, not the execution
        self.assertNotEqual("NOT_EXECUTED", rec.execution)

    def test_post_cancelled_revokes_an_unconsumed_permit_and_the_late_dispatch_is_harmless(self):
        rec = self.allowed()
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "cancelled",
                            "error_type": "tool_interrupted"})
        self.assertEqual(("NOT_EXECUTED", "PERMIT_REVOKED_UNCONSUMED_AT_POST_CANCELLED", "ACKED"),
                         (rec.execution, rec.execution_basis, rec.callback_state))
        self.assertEqual((None, "LATE_DISPATCH_AFTER_ABANDON"), self.enter(rec))   # the abandoned worker
        self.assertIsNone(self.links.session_blocked("s1"))
        self.assertEqual(1, self.links.counts["late_dispatch_after_abandon"])
        self.assertEqual(1, self.server.state["applied"])               # settled once, never re-sent
        nxt = self.allowed()
        self.assertIsNone(self.enter(nxt)[1])

    def test_the_cancelled_callback_survives_a_lost_answer_and_orders_the_next_pre(self):
        rec = self.allowed()
        self.server.state["drop_next_response"] = True                  # applied by ARSF, answer lost
        self.server.state["script"] = ["500"] * 3                        # then transient failures
        self.links.settings.callback_deadline = 0.5                       # the POST Hook's budget runs out first
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "cancelled"})
        self.assertEqual(("NOT_EXECUTED", "RETRYABLE"), (rec.execution, rec.callback_state))
        nxt, why = self.admitted()                                      # the next PRE drives the same bytes first
        self.assertEqual(("ACKED", 1, 1), (rec.callback_state, self.server.state["applied"],
                                           self.server.state["replays"]))
        self.assertIsNone(self.links.session_blocked("s1"))
        self.assertEqual("NOT_EXECUTED", self.sent(rec.evaluation_id)["execution"])

    def test_timeout_post_settles_the_same_way_with_its_own_basis(self):
        rec = self.allowed()
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "timeout"})
        self.assertEqual("PERMIT_REVOKED_UNCONSUMED_AT_POST_TIMEOUT", rec.execution_basis)

    def test_a_non_abandon_post_without_entry_still_blocks_a_late_dispatch(self):
        rec = self.allowed()
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "blocked"})
        self.assertEqual((None, "PERMIT_REVOKED"), self.enter(rec))
        self.assertEqual("GATE_PERMIT_REVOKED", self.links.session_blocked("s1"))

    def test_another_calls_permit_or_cancel_is_never_used(self):
        a = self.allowed(session="sa")
        b = self.allowed(session="sb")
        self.links.on_post({"session_id": "sa", "tool_call_id": a.call_id, "status": "cancelled"})
        self.assertEqual("REVOKED", a.permit_state)
        self.assertEqual("ISSUED", b.permit_state)                     # session B untouched
        self.assertIsNone(self.enter(b)[1])
        self.assertEqual((None, "NO_PERMIT_FOR_CALL"),
                         self.links.authorize_entry(("sb", a.call_id), self.gate, {"q": "x"}))


class ReadControlCancelTests(unittest.TestCase):
    def test_cancelled_before_a_read_returns_cancelled_without_reading(self):
        settings = SimpleNamespace(endpoint=None, token="t", poll=0.05)
        record = SimpleNamespace(evaluation_id="e1", control_outcome=None)
        called = []
        saved = gc._exchange
        gc._exchange = lambda *a, **k: called.append(1)
        try:
            out = gc.read_control(settings, record, deadline_at=time.monotonic() + 5, cancelled=lambda: True)
        finally:
            gc._exchange = saved
        self.assertEqual((gc.CONTROL_CANCELLED, []), (out, called))


class LoopLessStopBitTests(unittest.TestCase):
    """2026-11-09: the loop-less ALLOW path reads Hermes' stop bit from sys.modules only (no import)."""

    def check(self, value):
        saved = sys.modules.get("tools.interrupt")
        fake = SimpleNamespace(is_interrupted=value)
        sys.modules["tools.interrupt"] = fake
        try:
            return gc._thread_stop_requested()
        finally:
            if saved is None:
                sys.modules.pop("tools.interrupt", None)
            else:
                sys.modules["tools.interrupt"] = saved

    def test_only_a_true_stop_bit_counts(self):
        def boom():
            raise RuntimeError("x")
        self.assertEqual([True, False, False, False],
                         [self.check(lambda: True), self.check(lambda: False), self.check(boom),
                          self.check("not callable")])

    def test_without_hermes_module_nothing_is_imported(self):
        saved = sys.modules.pop("tools.interrupt", None)
        try:
            self.assertFalse(gc._thread_stop_requested())
            self.assertNotIn("tools.interrupt", sys.modules)
        finally:
            if saved is not None:
                sys.modules["tools.interrupt"] = saved


if __name__ == "__main__":
    unittest.main()
