"""Local call receipts of the guard loop (2026-11-12): receipts.py + LinkTable.receipt_sink.

Normal discovery, no Hermes code. Uses the guard-loop unit harness (loopback FakeResultArsf).
Files are written only inside a TemporaryDirectory.
"""
import importlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
import test_guard_loop as tgl  # noqa: E402

rc = importlib.import_module("ctrlai_adapter.receipts")
gc = importlib.import_module("ctrlai_adapter.guard_control")
gl = tgl.gl


class SettingTests(unittest.TestCase):
    def test_paths(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(os.path.normpath(d), rc.resolve_dir(d))
            f = os.path.join(d, "file")
            Path(f).write_text("x")
            for bad in ("relative/dir", "", "  ", 3, None, f, "/x\x00y"):
                with self.subTest(bad=bad), self.assertRaises(rc.ReceiptConfigError):
                    rc.resolve_dir(bad)
        self.assertTrue(rc.resolve_dir("~/r").startswith(os.path.expanduser("~")))

    def test_session_file_names_are_safe_and_distinct(self):
        a, b = rc.session_file_name("../../etc/x"), rc.session_file_name("..__..__etc_x")
        self.assertNotIn("/", a)
        self.assertNotEqual(a, b)
        self.assertTrue(a.endswith(".jsonl"))

    def test_router_refuses_receipts_without_the_loop_or_with_a_bad_path(self):
        self.assertIsNone(gc.make_control_router("http://127.0.0.1:9", "control-token", receipt_dir="/tmp/r"))
        self.assertIsNone(gc.make_control_router("http://127.0.0.1:9", "control-token",
                                                 result_token="result-token", receipt_dir="relative"))
        with tempfile.TemporaryDirectory() as d:
            r = gc.make_control_router("http://127.0.0.1:9", "control-token", result_token="result-token",
                                       receipt_dir=d)
            self.assertIsNotNone(r)
            self.assertIs(r.links.receipt_log, r.receipts)
            r.receipts.close()
            r.links.close()


class LoopReceiptTests(tgl.LoopTestBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = os.path.join(self.tmp.name, "receipts")
        self.log = rc.ReceiptLog(self.dir)
        self.addCleanup(self.log.close)
        settings = gl.LoopSettings(tgl.TOKEN, control_token=tgl.CONTROL, callback_deadline=3.0, settle=1.0)
        self.links = gl.LinkTable(self.endpoint, settings, receipt_sink=self.log.submit_record)

    def lines(self, session="s1"):
        self.assertTrue(self.log.flush())
        path = os.path.join(self.dir, rc.session_file_name(session))
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def intake(self, rec, intake, tool, decision=None, directive=None):
        payload = json.dumps({"tool": tool, "arguments": {"secret": "do-not-copy"}}).encode()
        return SimpleNamespace(**vars(intake), payload=payload, control_decision=decision,
                               control_directive=directive, control_decision_id="dec-1")

    def test_an_executed_call_and_a_blocked_call_are_written_with_their_ack(self):
        rec, intake = self.call()
        intake = self.intake(rec, intake, {"origin": "mcp", "tool_name": "search", "mcp_server_id": "gw"},
                             "ALLOW", "CONTINUE")
        self.run_allowed(rec, intake, result="Message ID: m-secret")
        rec2, intake2 = self.call(name="read_file")
        intake2 = self.intake(rec2, intake2, {"origin": "built_in", "tool_name": "read_file", "agent_id": "a"},
                              "ESCALATE", "REQUEST_USER_DECISION")
        self.links.control_blocked(rec2, "user_decision_unsupported", intake2)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec2.call_id, "status": "blocked",
                            "error_type": "plugin_block", "result": '{"error": "x"}'})
        first, second = self.lines()
        self.assertEqual(("s1", rec.call_id, intake.evaluation_id, "EXECUTED", 1, "ACKED"),
                         (first["hermes_session_id"], first["call_id"], first["evaluation_id"], first["execution"],
                          first["handler"]["entries"], first["settlement"]["callback_state"]))
        self.assertEqual({"call_index": 0, "next_state_index": 1},
                         {k: first["settlement"]["ack"][k] for k in ("call_index", "next_state_index")})
        self.assertEqual({"origin": "mcp", "tool_name": "search", "mcp_server_id": "gw"}, first["tool"])
        self.assertEqual(("ALLOW", "CONTINUE"), (first["control"]["decision"], first["control"]["directive"]))
        self.assertEqual(("NOT_EXECUTED", 0, "ACKED", "REQUEST_USER_DECISION", "built_in"),
                         (second["execution"], second["handler"]["entries"],
                          second["settlement"]["callback_state"], second["control"]["directive"],
                          second["tool"]["origin"]))
        text = json.dumps([first, second])
        self.assertNotIn("do-not-copy", text)            # no arguments
        self.assertNotIn("m-secret", text)               # no result
        self.assertNotIn(tgl.TOKEN, text)
        path = os.path.join(self.dir, rc.session_file_name("s1"))
        if os.name == "posix":  # Windows requires ACL checks instead of POSIX mode bits.
            self.assertEqual(0o600, stat.S_IMODE(os.stat(path).st_mode))
            self.assertEqual(0o700, stat.S_IMODE(os.stat(self.dir).st_mode))

    def test_a_call_blocked_before_any_pre_is_written_once(self):
        rec, _ = self.call()
        self.links.control_blocked(rec, "intake_not_sent", None)
        (line,) = self.lines()
        self.assertEqual(("NOT_EXECUTED", "NOT_REQUIRED", "NO_EVALUATION", None),
                         (line["execution"], line["settlement"]["callback_state"],
                          line["settlement"]["callback_reason"], line["evaluation_id"]))

    def test_a_duplicate_post_writes_nothing_more(self):
        rec, intake = self.call()
        self.run_allowed(rec, intake)
        self.links.on_post({"session_id": "s1", "tool_call_id": rec.call_id, "status": "ok", "result": "x"})
        self.assertEqual(1, len(self.lines()))

    def test_a_failing_sink_never_fails_the_call(self):
        settings = gl.LoopSettings(tgl.TOKEN, control_token=tgl.CONTROL, callback_deadline=3.0, settle=1.0)

        def broken(record):
            raise OSError("disk full")
        self.links = gl.LinkTable(self.endpoint, settings, receipt_sink=broken)
        rec, intake = self.call()
        self.run_allowed(rec, intake)
        view = self.links.lookup("s1", rec.call_id)
        self.assertEqual(("EXECUTED", "ACKED"), (view["execution"], view["callback_state"]))
        self.assertEqual(1, self.links.counts["receipt_errors"])

    def test_an_unwritable_directory_drops_and_counts(self):
        blocker = os.path.join(self.tmp.name, "blocker")
        Path(blocker).write_text("x")
        log = rc.ReceiptLog(os.path.join(self.tmp.name, "dir"))
        log.directory = os.path.join(blocker, "sub")        # makedirs will fail
        log.submit({"hermes_session_id": "s"})
        log.flush()
        log.close()
        self.assertEqual((0, 1), (log.counts["written"], log.counts["write_errors"]))


if __name__ == "__main__":
    unittest.main()
