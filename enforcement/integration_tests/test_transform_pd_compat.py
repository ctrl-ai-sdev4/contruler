"""Real PD/OPA compatibility, run independently of the EN unit suite.

Use an existing Python environment and OPA installation, for example:
    CTRLAI_PD_OPA_BIN=/path/to/opa python -B \
        enforcement/integration_tests/test_transform_pd_compat.py -v

Only OPA CLI processes and test-owned temporary policy files are allowed here.
No Adapter, HTTP server, Agent/LLM, Hermes or real Tool dispatch is exercised.
The HTTP/socket and synthetic Tool guards cover the patched entry points only;
this test does not prove actual execution blocking or an end-to-end handoff.
"""

from contextlib import ExitStack, contextmanager
from copy import deepcopy
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.request


ROOT = Path(__file__).resolve().parents[2]
PD_ROOT = ROOT / "policy-decision"
sys.path.insert(0, str(ROOT / "enforcement"))
sys.path.insert(0, str(PD_ROOT))

from ctrlai_enforcement import build_transform_adapter_result, build_transform_result  # noqa: E402
import opa_client  # noqa: E402
from service import DecisionService, Settings  # noqa: E402


class TransformPDCompatibilityTests(unittest.TestCase):
    @contextmanager
    def _real_pd_transform(self):
        """Evaluate the real policy separately for each test, owning all temp files."""
        opa_bin = shutil.which(os.environ.get("CTRLAI_PD_OPA_BIN", "opa"))
        self.assertIsNotNone(opa_bin, "OPA environment not ready: no executable found")
        body = json.loads((PD_ROOT / "tests/fixtures/arsf/extra_calls.json").read_text())[
            "bulk_relabel_150"]
        profile = PD_ROOT / "tests/fixtures/profiles/standard.json"
        before_body = deepcopy(body)
        pei = body["policy_evaluation_input"]
        original_call = {"request_id": body["request_id"],
                         "session_id": pei["session_id"], "call_id": pei["call_id"]}
        before_call = deepcopy(original_call)
        tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        registry = SimpleNamespace(dispatch=tool)

        with tempfile.TemporaryDirectory(prefix="ctrlai-transform-pd-", dir="/tmp") as owned_dir:
            with ExitStack() as stack:
                # write_data() really serializes the merged policy. Redirect its
                # delete=False file into our own directory, including when service
                # construction fails before _policy_path can be inspected.
                stack.enter_context(patch.object(tempfile, "tempdir", owned_dir))
                stack.enter_context(patch.dict(sys.modules, {
                    "model_tools": SimpleNamespace(handle_function_call=tool),
                    "tools": SimpleNamespace(registry=registry),
                    "tools.registry": SimpleNamespace(registry=registry),
                }))
                guards = [stack.enter_context(patch.object(
                    module, name, side_effect=AssertionError("HTTP/network forbidden")))
                    for module, name in ((socket, "socket"), (socket, "create_connection"),
                                         (http.client.HTTPConnection, "request"),
                                         (http.client.HTTPSConnection, "request"),
                                         (urllib.request, "urlopen"))]
                # Spy on real subprocesses; do not replace OPA output or policy.
                processes = stack.enter_context(patch.object(
                    subprocess, "run", wraps=subprocess.run))
                service = DecisionService(Settings(enterprise_path=profile, opa_bin=opa_bin))
                self.assertTrue(service._ready(service.checks),
                                f"PD/OPA environment not ready: {service.checks}")
                policy_path = service._policy_path
                self.assertIsNotNone(policy_path)
                self.assertEqual(Path(owned_dir), policy_path.parent)
                self.assertTrue(policy_path.is_file())

                pd_result = service.decide_for_enforcement(body)
                self.assertEqual("TRANSFORM", pd_result["decision"])
                self.assertEqual("ADJUSTABLE_LIMIT_EXCEEDED", pd_result["reason_code"])
                self.assertIs(type(pd_result["transform"]), dict)
                self.assertEqual("TARGETS_REDUCE", pd_result["transform"]["operation"])
                self.assertEqual("message_ids", pd_result["transform"]["target"])
                self.assertEqual(50, pd_result["transform"]["max"])
                self.assertEqual(150, pd_result["transform"]["current"])
                self.assertTrue(pd_result["decision_id"])
                self.assertEqual(pei["evaluation_id"], pd_result["evaluation_id"])
                self.assertEqual(body["request_id"], pd_result["request_id"])
                self.assertEqual(pei["session_id"], pd_result["session_id"])
                self.assertEqual(pei["call_id"], pd_result["call_id"])
                before_pd_result = deepcopy(pd_result)

                yield body, original_call, pd_result

                self.assertEqual(before_body, body)
                self.assertEqual(before_call, original_call)
                self.assertEqual(before_pd_result, pd_result)

                commands = [call.args[0] for call in processes.call_args_list]
                self.assertTrue(any(cmd[:2] == [opa_bin, "version"] for cmd in commands))
                self.assertTrue(any(cmd[:2] == [opa_bin, "eval"]
                                    and cmd[-1] == opa_client.MAIN_QUERY for cmd in commands))
                self.assertTrue(all(cmd[0] == opa_bin for cmd in commands))
                tool.assert_not_called()
                for guard in guards:
                    guard.assert_not_called()

        self.assertFalse(Path(owned_dir).exists())
        self.assertFalse(policy_path.exists())
        print("PD/EN compatibility evidence:", json.dumps({
            "test": self._testMethodName,
            "decision": pd_result["decision"], "reason_code": pd_result["reason_code"],
            "decision_id": pd_result["decision_id"], "evaluation_id": pd_result["evaluation_id"],
            "tool_call": original_call, "transform": pd_result["transform"],
            "opa_commands": len(commands), "temporary_policy_file": str(policy_path),
            "temporary_directory_removed": True,
        }, ensure_ascii=False))

    def test_real_bulk_relabel_transform_matches_internal_result(self):
        with self._real_pd_transform() as (_body, original_call, pd_result):
            result = build_transform_result(original_call=original_call, pd_response=pd_result)
            self.assertEqual({"tool_call", "decision", "transform"}, set(result))
            self.assertEqual(original_call, result["tool_call"])
            self.assertEqual("TRANSFORM", result["decision"])
            self.assertEqual(pd_result["transform"], result["transform"])
            self.assertIsNot(pd_result["transform"], result["transform"])
            self.assertNotEqual("ALLOW", result["decision"])
            self.assertNotIn("directive", result)

    def test_real_bulk_relabel_transform_matches_adapter_result(self):
        """Check the development response shape, not team approval or Adapter receipt."""
        with self._real_pd_transform() as (body, original_call, pd_result):
            result = build_transform_adapter_result(
                original_call=original_call, pd_response=pd_result)
            self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision",
                              "directive", "transform"}, set(result))
            self.assertEqual(original_call, result["tool_call"])
            self.assertEqual(pd_result["decision_id"], result["decision_id"])
            self.assertEqual(pd_result["evaluation_id"], result["evaluation_id"])
            self.assertEqual(body["policy_evaluation_input"]["evaluation_id"], result["evaluation_id"])
            self.assertEqual("TRANSFORM", result["decision"])
            self.assertEqual("REQUEST_REVISION", result["directive"])
            self.assertEqual(pd_result["transform"], result["transform"])
            self.assertIsNot(pd_result["transform"], result["transform"])
            self.assertNotEqual("ALLOW", result["decision"])
            self.assertNotEqual("CONTINUE", result["directive"])


if __name__ == "__main__":
    unittest.main()
