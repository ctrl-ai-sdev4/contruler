"""Offline synthetic fixtures only; never import Hermes or execute terminal."""

from contextlib import redirect_stderr, redirect_stdout
import copy
import importlib
import io
import json
import logging
from pathlib import Path
import sys
import traceback
import unittest
from unittest.mock import patch
from uuid import UUID


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
requests = importlib.import_module("ctrlai_adapter.request")
terminal = importlib.import_module("ctrlai_adapter.synthetic_terminal")
FIXED_ID = UUID("c97874e2-971c-46e4-9f69-a2ec97d0563f")


def fixture():
    return {"tool_name": "terminal", "origin": "built_in",
            "session_id": " synthetic_session ", "tool_call_id": " synthetic_call ",
            "args": {"command": "pwd"}}


class SyntheticTerminalTests(unittest.TestCase):
    def test_expected_request_and_serialized_values(self):
        expected = {"request_id": str(FIXED_ID),
                    "session_id": " synthetic_session ", "call_id": " synthetic_call ",
                    "tool": {"origin": "built_in", "tool_name": "terminal"},
                    "arguments": {"command": "pwd"},
                    "context": {"data_source": "SYNTHETIC"}}
        with patch.object(requests, "uuid4", return_value=FIXED_ID):
            actual = terminal.build_synthetic_terminal_request(**fixture())
        self.assertEqual(expected, actual)
        self.assertIsNone(requests.validate_request(actual))
        self.assertEqual(expected, json.loads(requests.serialize_request(actual)))

    def test_new_request_ids_and_verbatim_source_ids(self):
        first = terminal.build_synthetic_terminal_request(**fixture())
        second = terminal.build_synthetic_terminal_request(**fixture())
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(4, UUID(first["request_id"]).version)
        for request in (first, second):
            self.assertEqual(" synthetic_session ", request["session_id"])
            self.assertEqual(" synthetic_call ", request["call_id"])

    def test_other_names_and_mcp_origins_are_rejected(self):
        for name in ("read_file", "terminal_fixture", "mcp__server__terminal",
                     " terminal ", "Terminal", "", None, 1, {}, []):
            candidate = fixture()
            candidate["tool_name"] = name
            with self.subTest(name_type=type(name).__name__):
                with self.assertRaises(requests.RequestError):
                    terminal.build_synthetic_terminal_request(**candidate)
        for origin in ("mcp", "unknown", "", None, True, 1, {}, []):
            candidate = fixture()
            candidate["origin"] = origin
            with self.subTest(origin_type=type(origin).__name__):
                with self.assertRaises(requests.RequestError):
                    terminal.build_synthetic_terminal_request(**candidate)

    def test_missing_inputs_are_not_filled(self):
        for field in fixture():
            candidate = fixture()
            del candidate[field]
            with self.subTest(field=field):
                with self.assertRaises(requests.RequestError):
                    terminal.build_synthetic_terminal_request(**candidate)

    def test_invalid_ids_are_not_repaired(self):
        for field in ("session_id", "tool_call_id"):
            for invalid in ("", " ", "\t\n", None, False, 0, [], {}):
                candidate = fixture()
                candidate[field] = invalid
                with self.subTest(field=field, kind=type(invalid).__name__):
                    with self.assertRaises(requests.RequestError):
                        terminal.build_synthetic_terminal_request(**candidate)

    def test_empty_arguments_are_preserved(self):
        candidate = fixture()
        candidate["args"] = {}
        self.assertEqual({}, terminal.build_synthetic_terminal_request(**candidate)["arguments"])

    def test_nested_snapshot_and_source_remain_independent(self):
        candidate = fixture()
        candidate["args"]["nested"] = {"values": ["한글", None, True, 1, 1.25, {}]}
        original = copy.deepcopy(candidate)
        request = terminal.build_synthetic_terminal_request(**candidate)
        wire = requests.serialize_request(request)
        self.assertEqual(original, candidate)
        self.assertEqual(original["args"], request["arguments"])
        candidate["args"]["nested"]["values"].append("later input change")
        self.assertEqual(original["args"], request["arguments"])
        request["arguments"]["nested"]["values"].append("later request change")
        self.assertEqual(original["args"], json.loads(wire)["arguments"])
        self.assertNotEqual(candidate["args"], request["arguments"])

    def test_invalid_arguments_delegate_to_existing_validation(self):
        cycle = {}
        cycle["cycle"] = cycle
        for invalid in (None, "pwd", [], {"value": object()}, {"value": float("nan")},
                        {"value": float("inf")}, {1: "nonstring key"}, cycle):
            candidate = fixture()
            candidate["args"] = invalid
            with self.subTest(kind=type(invalid).__name__):
                with self.assertRaises(requests.RequestError):
                    terminal.build_synthetic_terminal_request(**candidate)

    def test_source_is_synthetic_and_cannot_be_overridden(self):
        candidate = fixture()
        candidate["args"].update(data_source="LIVE", tool_name="mcp__server__tool")
        actual = terminal.build_synthetic_terminal_request(**candidate)
        self.assertEqual({"data_source": "SYNTHETIC"}, actual["context"])
        self.assertEqual(candidate["args"], actual["arguments"])
        with self.assertRaises(TypeError):
            terminal.build_synthetic_terminal_request(**fixture(), data_source="LIVE")
        with self.assertRaises(TypeError):
            terminal.build_synthetic_terminal_request(**fixture(), mcp_server_id="synthetic_server")

    def test_builder_failure_propagates_without_fallback(self):
        with patch.object(requests, "uuid4", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaises(requests.RequestError) as caught:
                terminal.build_synthetic_terminal_request(**fixture())
        self.assertEqual("request_id", caught.exception.field)
        self.assertEqual("generation_failed", caught.exception.reason)

    def test_no_socket_or_process_is_used(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected socket")), \
             patch("subprocess.Popen", side_effect=AssertionError("unexpected process")), \
             patch("os.system", side_effect=AssertionError("unexpected execution")):
            importlib.reload(terminal)
            terminal.build_synthetic_terminal_request(**fixture())

    def test_synthetic_secrets_are_absent_from_logs_and_exceptions(self):
        secret = "SYNTHETIC-G3-1-DO-NOT-LOG"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                candidate = fixture()
                candidate["args"]["synthetic_token"] = secret
                terminal.build_synthetic_terminal_request(**candidate)
                candidates = []
                for field in ("tool_name", "origin"):
                    bad = copy.deepcopy(candidate)
                    bad[field] = secret
                    candidates.append(bad)
                bad = copy.deepcopy(candidate)
                bad["args"]["unsupported"] = object()
                candidates.append(bad)
                bad = copy.deepcopy(candidate)
                bad["session_id"] = {"synthetic_token": secret}
                candidates.append(bad)
                for bad in candidates:
                    try:
                        terminal.build_synthetic_terminal_request(**bad)
                    except requests.RequestError as error:
                        output.write(str(error))
                        output.write(repr(error))
                        output.write("".join(traceback.format_exception(error)))
                    else:
                        self.fail("expected rejection")
        finally:
            root.removeHandler(handler)
        self.assertNotIn(secret, output.getvalue())


if __name__ == "__main__":
    unittest.main()
