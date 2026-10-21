"""Actual EV/PD/OPA/EN on synthetic inputs; no sockets, Hermes or Tool execution."""
from copy import deepcopy
from contextlib import redirect_stdout
import builtins
import io
import json
from pathlib import Path
import os
import shutil
import socket
import subprocess
import unittest
from unittest.mock import patch
import urllib.request

from jsonschema import ValidationError

from terminal_metadata import HERMES_SOURCE, METADATA, extract_terminal_metadata, load_terminal_metadata
from terminal_pre_processor import IDS, POLICIES, TerminalPreProcessor, main
from temporary_guard_processor import load_components


class TerminalMetadataTests(unittest.TestCase):
    def test_fixture_matches_installed_source_without_import_or_execution(self):
        with patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")):
            actual = extract_terminal_metadata(HERMES_SOURCE)
        self.assertEqual(actual, load_terminal_metadata())
        self.assertEqual(600, actual["provenance"]["foreground_max_timeout_source_default"])
        self.assertFalse(actual["provenance"]["runtime_settings_read"])
        self.assertNotIn("_server", actual["tools"][0])

    def test_missing_metadata_or_tool_schema_is_rejected(self):
        original = json.loads(METADATA.read_text())
        cases = [{}, {**original, "tools": []}]
        for key in ("name", "description", "inputSchema"):
            body = deepcopy(original)
            del body["tools"][0][key]
            cases.append(body)
        body = deepcopy(original)
        body["tools"][0]["_server"] = "fake_mcp"
        cases.append(body)
        for body in cases:
            with self.subTest(case=len(str(body))), patch.object(Path, "read_text", return_value=json.dumps(body)):
                with self.assertRaises(ValueError):
                    load_terminal_metadata()
        with self.assertRaises(FileNotFoundError):
            load_terminal_metadata(METADATA.with_name("__missing_terminal_metadata__.json"))


@unittest.skipUnless(shutil.which("opa"), "real OPA on PATH required")
class TerminalPreIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_components()
        cls.opa = Path(shutil.which("opa")).resolve()

    def setUp(self):
        self.opa_commands = []
        real_popen, real_import = subprocess.Popen, builtins.__import__

        def opa_only(command, *args, **kwargs):
            if (not isinstance(command, (list, tuple)) or len(command) < 2
                    or command[1] not in ("version", "eval") or kwargs.get("shell")
                    or Path(shutil.which(str(command[0])) or "/missing").resolve() != self.opa):
                raise AssertionError("Only installed OPA version/eval permitted")
            self.opa_commands.append(list(command))
            return real_popen(command, *args, **kwargs)

        def local_imports(name, *args, **kwargs):
            if name.split(".", 1)[0] in {"tools", "model_tools", "hermes_cli", "boto3", "botocore",
                                           "psycopg", "psycopg2", "capability_server", "capability_supply"}:
                raise AssertionError("Agent/external service import forbidden")
            return real_import(name, *args, **kwargs)

        for item in (patch("socket.socket", side_effect=AssertionError("socket forbidden")),
                     patch("subprocess.Popen", side_effect=opa_only),
                     patch("builtins.__import__", side_effect=local_imports),
                     patch.object(os, "system", side_effect=AssertionError("Tool forbidden")),
                     patch.object(urllib.request, "urlopen", side_effect=AssertionError("HTTP forbidden"))):
            self.enterContext(item)

    def request(self, args=None):
        return self.m.request.build_request(
            session_id=" synthetic terminal session ", call_id=" synthetic terminal call ",
            tool={"origin": "built_in", "tool_name": "terminal"},
            arguments={"command": "pwd"} if args is None else args, data_source="SYNTHETIC")

    def assert_pre_only(self, processor):
        self.assertEqual(processor.before_state, processor.ev.state())
        self.assertEqual([], processor.ev.state()["executed_tools"])
        self.assertEqual([], processor.ev.state()["attempted"])
        self.assertIsNone(processor.ev.pending_call)

    def test_actual_allow_and_deny_preserve_same_ev_evidence_and_ids(self):
        evaluations = []
        for policy, decision, directive in (("allow-test", "ALLOW", "CONTINUE"), ("deny-test", "DENY", "BLOCK")):
            with self.subTest(policy=policy):
                p = TerminalPreProcessor(enterprise_path=POLICIES[policy])
                request = self.request()
                before = deepcopy(request)
                with patch.object(p.ev, "evaluate_call", wraps=p.ev.evaluate_call) as evaluate, \
                     patch.object(p.service, "decide_for_enforcement", wraps=p.service.decide_for_enforcement) as pd, \
                     patch.object(self.m.en, "build_allow_deny_result", wraps=self.m.en.build_allow_deny_result) as en, \
                     patch.object(p.ev, "absorb_result", side_effect=AssertionError("POST forbidden")) as absorb:
                    opa_before = len(self.opa_commands)
                    result = p(request)
                    self.assertGreater(len(self.opa_commands), opa_before)
                    evaluate.assert_called_once_with("terminal", before["arguments"])
                    pd.assert_called_once_with(p.d1_request)
                    en.assert_called_once()
                    absorb.assert_not_called()
                self.assertEqual(before, request)
                self.assertEqual({"tool_call": {key: before[key] for key in IDS},
                                  "decision": decision, "directive": directive}, result)
                self.assertEqual([None, "terminal"], p.evaluation["identity"])
                self.assertEqual("PRE_EXECUTION", p.evaluation["stage"])
                self.assertEqual("LOCAL", p.ev.gateway.classification_source)
                pei = p.d1_request["policy_evaluation_input"]
                self.assertEqual(before["tool"], pei["tool"])
                self.assertNotIn("mcp_server_id", pei["tool"])
                self.assertEqual(p.evaluation["reach"], pei["reach"])
                self.assertNotIn("subject", pei)
                self.assertNotIn("profile_digest", pei["static_profile_ref"])
                self.assertNotIn("integrity", p.d1_request)
                for key in IDS:
                    self.assertEqual(before[key], p.pd_result[key])
                for field in p.evaluation["policy_evaluation_input"]["fields"]:
                    area, name = field["field"].split(".", 1)
                    self.assertEqual({key: value for key, value in field.items() if key != "field"},
                                     pei["evidence_view"][area][name])
                for key, value in (("execution_effect", "RUN_CODE"), ("reversibility", "UNKNOWN")):
                    self.assertEqual({"value": value, "state": "ASSUMED", "source": "ASSERTED"},
                                     {k: pei["evidence_view"]["side_effect"][key][k] for k in ("value", "state", "source")})
                p.d1_validator.validate(p.d1_request)
                self.assertEqual(decision, p.pd_result["decision"])
                if decision == "DENY":
                    self.assertIn("AUTH-HB-010", p.pd_result["matched_rule_ids"])
                    self.assertEqual("TOOL_DENYLISTED", p.pd_result["reason_code"])
                else:
                    self.assertEqual("NO_MATCHING_RULE", p.pd_result["reason_code"])
                self.assert_pre_only(p)
                evaluations.append(pei["evidence_view"])
        self.assertEqual(*evaluations)

    def test_existing_demo_escalates_and_en_does_not_invent_directive(self):
        p = TerminalPreProcessor()
        with self.assertRaises(self.m.en.UnsupportedEnforcementDecision):
            p(self.request())
        self.assertEqual("ESCALATE", p.pd_result["decision"])
        self.assertEqual("APPROVAL_REQUIRED", p.pd_result["reason_code"])
        self.assertIn("AUTH-HB-080", p.pd_result["matched_rule_ids"])
        self.assertIsNone(p.control_result)
        self.assert_pre_only(p)

    def test_other_commands_and_valid_optional_arguments_are_evaluated(self):
        for args in ({"command": "ls"}, {"command": "ls", "timeout": 30, "workdir": "/synthetic"}):
            p = TerminalPreProcessor(enterprise_path=POLICIES["allow-test"])
            with patch.object(p.ev, "evaluate_call", wraps=p.ev.evaluate_call) as evaluate:
                self.assertEqual("CONTINUE", p(self.request(args))["directive"])
                evaluate.assert_called_once_with("terminal", args)
            self.assert_pre_only(p)

    def test_mcp_other_builtin_live_and_invalid_requests_never_reach_pd(self):
        cases = []
        for tool in ({"origin": "mcp", "mcp_server_id": "builtin", "tool_name": "terminal"},
                     {"origin": "mcp", "mcp_server_id": "real_mcp_name", "tool_name": "terminal"},
                     {"origin": "built_in", "tool_name": "read_file"},
                     {"origin": "built_in", "tool_name": "terminal", "mcp_server_id": "fake"}):
            request = self.request()
            request["tool"] = tool
            cases.append(request)
        for change in ({"context": {"data_source": "LIVE"}}, {"session_id": ""},
                       {"arguments": []}, {"arguments": {"timeout": float("nan")}}, {"arguments": {}}):
            cases.append({**self.request(), **change})
        for index, request in enumerate(cases):
            with self.subTest(index=index):
                p = TerminalPreProcessor(enterprise_path=POLICIES["allow-test"])
                with patch.object(p.ev, "evaluate_call", wraps=p.ev.evaluate_call) as evaluate, \
                     patch.object(p.service, "decide_for_enforcement", wraps=p.service.decide_for_enforcement) as pd:
                    with self.assertRaises((ValueError, ValidationError)):
                        p(request)
                    evaluate.assert_not_called()
                    pd.assert_not_called()
                self.assertIsNone(p.control_result)

    def test_invalid_d1_is_rejected_before_pd_with_real_ev_unchanged(self):
        p = TerminalPreProcessor(enterprise_path=POLICIES["allow-test"])
        build = p._build_d1
        def invalid(original, evaluation):
            body = build(original, evaluation)
            body["policy_evaluation_input"]["tool"]["mcp_server_id"] = "spoofed"
            return body
        with patch.object(p, "_build_d1", side_effect=invalid), \
             patch.object(p.service, "decide_for_enforcement", wraps=p.service.decide_for_enforcement) as pd:
            from jsonschema import ValidationError
            with self.assertRaises(ValidationError):
                p(self.request())
            pd.assert_not_called()
        self.assertIsNone(p.control_result)
        self.assert_pre_only(p)

    def test_pd_configuration_failure_is_not_deny_or_continue(self):
        missing = POLICIES["demo"].with_name("__missing_terminal_pre_policy__.json")
        self.assertFalse(missing.exists())
        p = TerminalPreProcessor(enterprise_path=missing)
        with self.assertRaises(self.m.en.PDDecisionError):
            p(self.request())
        self.assertIsNone(p.pd_result["decision"])
        self.assertEqual("DECISION_SERVICE_UNAVAILABLE", p.pd_result["error"]["code"])
        self.assertIsNone(p.control_result)
        self.assert_pre_only(p)

    def test_second_request_is_rejected_without_state_commit(self):
        p = TerminalPreProcessor(enterprise_path=POLICIES["allow-test"])
        p(self.request())
        with self.assertRaisesRegex(RuntimeError, "one independent request"):
            p(self.request())
        self.assert_pre_only(p)

    def test_cli_summary_excludes_arguments_and_results(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(["--policy", "allow-test", "--command", "SYNTHETIC_PRIVATE_VALUE"])
        self.assertEqual(0, result)
        self.assertNotIn("SYNTHETIC_PRIVATE_VALUE", output.getvalue())
        summary = json.loads(output.getvalue())
        self.assertEqual("SYNTHETIC", summary["source"])
        self.assertEqual("CONTINUE", summary["directive"])
        self.assertFalse(summary["state_committed"])
        self.assertNotIn("arguments", summary)
        self.assertNotIn("result", summary)


if __name__ == "__main__":
    unittest.main()
