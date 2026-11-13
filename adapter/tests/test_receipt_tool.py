"""adapter/tools/ctrlai_receipt.py (2026-11-12): local + server receipts joined per session.

Normal discovery, no Hermes code. A loopback fake serves ARSF's /receipt shape; files only in a
TemporaryDirectory.
"""
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "hermes_plugin"))
rc = importlib.import_module("ctrlai_adapter.receipts")
_spec = importlib.util.spec_from_file_location("ctrlai_receipt_tool", HERE.parents[0] / "tools" / "ctrlai_receipt.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

TOKEN = "control-token-for-receipts"
SESSION = "20261112_101500_ab12cd"


def local(call_id, eid, tool_def, execution, entries, call_index, directive):
    return {"receipt_schema_version": "1.0", "kind": "adapter_call", "hermes_session_id": SESSION,
            "call_id": call_id, "registry_name": tool_def["tool_name"], "tool": tool_def, "evaluation_id": eid,
            "request_id": "r-" + call_id, "control": {"outcome": "allow", "decision": None, "directive": directive},
            "handler": {"entries": entries, "exits": entries}, "post": {"status": "ok"},
            "execution": execution, "execution_basis": "x",
            "settlement": {"callback_state": "ACKED", "callback_reason": "RESULT_RECORDED",
                           "ack": {"call_index": call_index, "next_state_index": call_index + 1}},
            "written_utc": "2026-11-12T01:00:00Z"}


RECEIPTS = {
    "eval-1": {"evaluation_id": "eval-1", "profile": {"profile_id": "cap-notion-fetch"},
               "state_before": {"trajectory_index": 0, "trajectory": []},
               "decision": {"pd": {"decision": "ALLOW", "matched_rule_ids": []},
                            "en": {"decision": "ALLOW", "directive": "CONTINUE"}}},
    "eval-2": {"evaluation_id": "eval-2", "profile": {"profile_id": "cap-read-file"},
               "state_before": {"trajectory_index": 1, "trajectory": [
                   {"index": 0, "server": "notion", "tool": "notion-fetch", "execution": "EXECUTED",
                    "returned_sensitivity": [{"category": "PERSONAL", "level": "SENSITIVE"}]}]},
               "decision": {"pd": {"decision": "ESCALATE", "matched_rule_ids": ["TRJ-080"]},
                            "en": {"decision": "ESCALATE", "directive": "REQUEST_USER_DECISION"}}},
    "eval-3": {"evaluation_id": "eval-3", "profile": {"profile_id": "cap-draft"},
               "state_before": {"trajectory_index": 2, "trajectory": [
                   {"index": 0, "server": "notion", "tool": "notion-fetch", "execution": "EXECUTED",
                    "returned_sensitivity": [{"category": "PERSONAL", "level": "SENSITIVE"}]},
                   {"index": 1, "server": "hermes-local-agent", "tool": "read_file",
                    "execution": "NOT_EXECUTED", "returned_sensitivity": None}]},
               "decision": {"pd": {"decision": "ALLOW", "matched_rule_ids": []},
                            "en": {"decision": "ALLOW", "directive": "CONTINUE"}}},
}


class FakeArsf(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("Authorization")))
        eid = self.path.split("/")[-2]
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            code, body = 401, {"error": {"code": "UNAUTHORIZED"}}
        elif eid in RECEIPTS:
            code, body = 200, RECEIPTS[eid]
        else:
            code, body = 404, {"error": {"code": "EVALUATION_NOT_FOUND"}}
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ReceiptToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeArsf)
        cls.server.seen = []
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        lines = [local("toolu_1", "eval-1", {"origin": "mcp", "tool_name": "notion-fetch", "mcp_server_id": "notion"},
                       "EXECUTED", 1, 0, "CONTINUE"),
                 local("toolu_2", "eval-2", {"origin": "built_in", "tool_name": "read_file",
                                             "agent_id": "hermes-local-agent"}, "NOT_EXECUTED", 0, 1,
                       "REQUEST_USER_DECISION"),
                 local("toolu_3", "eval-3", {"origin": "mcp", "tool_name": "draft_gmail_message",
                                             "mcp_server_id": "google_workspace"}, "EXECUTED", 1, 2, "CONTINUE")]
        (self.dir / rc.session_file_name(SESSION)).write_text("".join(json.dumps(x) + "\n" for x in lines))
        self.token_file = self.dir / "token"
        self.token_file.write_text(TOKEN + "\n")

    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = tool.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_file_names_match_the_adapter(self):
        for s in (SESSION, "../x", "", "한글"):
            self.assertEqual(rc.session_file_name(s), tool.session_file_name(s))

    def test_show_joins_local_and_server_receipts_and_names_what_was_carried(self):
        out_json = self.dir / "view.json"
        code, out, err = self.run_tool("show", "latest", "--dir", str(self.dir), "--server-url", self.url,
                                       "--control-token-file", str(self.token_file), "--json", str(out_json))
        self.assertEqual(0, code, err)
        view = json.loads(out_json.read_text())
        chain = {c["from_call"]: c for c in view["chain"]}
        self.assertIn("returned sensitivity carried: PERSONAL->SENSITIVE", chain["toolu_1"]["carried"])
        self.assertEqual(("toolu_2", "state.trajectory[index=0]"),
                         (chain["toolu_1"]["into_call"], chain["toolu_1"]["into_field"]))
        self.assertEqual("NOT_EXECUTED history only (no returned value)", chain["toolu_2"]["carried"])
        self.assertEqual("toolu_3", chain["toolu_2"]["into_call"])
        self.assertTrue(chain["toolu_3"]["carried"].startswith("NOT_OBSERVED"))
        calls = {c["call_id"]: c for c in view["calls"]}
        self.assertEqual((["TRJ-080"], 0, "NOT_EXECUTED"),
                         (calls["toolu_2"]["pd"]["matched_rule_ids"], calls["toolu_2"]["handler_entries"],
                          calls["toolu_2"]["execution"]))
        self.assertIn("TRJ-080", out)
        self.assertNotIn(TOKEN, out + err + out_json.read_text())
        cache = self.dir / rc.session_file_name(SESSION).replace(".jsonl", ".server.json")
        if os.name == "posix":  # Windows chmod modes do not describe NTFS ACLs.
            self.assertEqual(0o600, os.stat(cache).st_mode & 0o777)
        self.assertNotIn(TOKEN, cache.read_text())

    def test_wrong_token_is_reported_as_incomplete_and_local_part_still_shown(self):
        bad = self.dir / "bad"
        bad.write_text("nope")
        code, out, err = self.run_tool("show", SESSION, "--dir", str(self.dir), "--server-url", self.url,
                                       "--control-token-file", str(bad))
        self.assertEqual(3, code)
        self.assertIn("toolu_2", out)

    def test_list_and_unknown_session(self):
        code, out, _ = self.run_tool("list", "--dir", str(self.dir))
        self.assertEqual(0, code)
        self.assertEqual(3, json.loads(out.splitlines()[0])["calls"])
        self.assertEqual(2, self.run_tool("show", "nope", "--dir", str(self.dir), "--no-server")[0])

    def test_reads_the_hermes_config_for_dir_url_and_token(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML not installed")
        home = self.dir / "home"
        home.mkdir()
        (home / "config.yaml").write_text(json.dumps({"plugins": {"entries": {"ctrlai_adapter": {"settings": {
            "ctrlai_receipt_dir": str(self.dir), "ctrlai_arsf_url": self.url, "ctrlai_control_token": TOKEN}}}}}))
        code, out, err = self.run_tool("show", "latest", "--hermes-home", str(home))
        self.assertEqual(0, code, err)
        self.assertIn("TRJ-080", out)
        self.assertNotIn(TOKEN, out + err)


if __name__ == "__main__":
    unittest.main()
