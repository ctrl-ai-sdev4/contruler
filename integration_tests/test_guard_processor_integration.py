"""Real loopback Transport -> Receiver -> EV -> D1 -> PD/OPA -> EN tests.

Test-only integration implementation. Run only after separate execution approval,
from repository root in a fresh process (do not discover every team suite together):

    PATH="$HOME/.local/opt/ctrlai/opa/v1.21.2:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 "$HOME/.venvs/ctrlai-pd-uv/bin/python" \
        -B -m unittest discover -s integration_tests \
        -p 'test_guard_processor_integration.py' -v

Requires Python >=3.10, real OPA 1.x on PATH and loopback sockets/threads.
OPA creates/removes temporary policy JSON through the existing PD client.
No pytest or new packages are introduced. Missing OPA skips this class; a skip
is not integration evidence. Importing this test starts no server or OPA.
No Hermes, Gmail, DB, AWS or real Profile Server is used. The search/deletion
arguments are existing synthetic fixtures; no result or execution is replayed.
"""

from contextlib import contextmanager
from copy import deepcopy
import builtins
import json
from pathlib import Path
import shutil
import socket
import subprocess
import unittest
from unittest.mock import patch
import urllib.request
import os

if __package__:
    from .temporary_guard_processor import (
        DEMO_POLICY, PD_ROOT, ROOT, TEST_BOUNDARY_ID, TEST_PROFILE_VERSION,
        TemporaryGuardProcessor, load_components,
    )
else:
    from temporary_guard_processor import (
        DEMO_POLICY, PD_ROOT, ROOT, TEST_BOUNDARY_ID, TEST_PROFILE_VERSION,
        TemporaryGuardProcessor, load_components,
    )

IDS = ("request_id", "session_id", "call_id")


@unittest.skipUnless(shutil.which("opa"), "real opa on PATH required; no policy mock fallback")
class GuardProcessorIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = load_components()
        cls.opa_path = Path(shutil.which("opa")).resolve()
        cls.normal = json.loads((ROOT / "execution-evaluation/examples/scenarios/gmail_normal.json")
                                .read_text(encoding="utf-8"))
        cls.extra = json.loads((PD_ROOT / "tests/fixtures/extra_calls.json").read_text(encoding="utf-8"))

    def setUp(self):
        self.connections = []
        self.allowed_port = None
        real_connect = socket.create_connection
        real_popen = subprocess.Popen
        real_import = builtins.__import__

        def loopback_only(address, *args, **kwargs):
            if address != ("127.0.0.1", self.allowed_port) or self.allowed_port is None:
                raise AssertionError("Only the test Receiver connection is allowed")
            self.connections.append(address)
            return real_connect(address, *args, **kwargs)

        def opa_only(command, *args, **kwargs):
            if (not isinstance(command, (list, tuple)) or len(command) < 2
                    or command[1] not in ("version", "eval") or kwargs.get("shell")):
                raise AssertionError("Only real OPA CLI version/eval is allowed")
            executable = shutil.which(str(command[0]))
            if executable is None or Path(executable).resolve() != self.opa_path:
                raise AssertionError("External Tool process forbidden")
            return real_popen(command, *args, **kwargs)

        def local_imports_only(name, *args, **kwargs):
            if name.split(".", 1)[0] in {
                "psycopg", "psycopg2", "boto3", "botocore", "capability_server",
                "capability_supply", "model_tools", "tools", "hermes_cli",
            }:
                raise AssertionError("External service or Agent import forbidden")
            return real_import(name, *args, **kwargs)

        for item in (
            patch("socket.create_connection", side_effect=loopback_only),
            patch("subprocess.Popen", side_effect=opa_only),
            patch("builtins.__import__", side_effect=local_imports_only),
            patch.object(os, "system", side_effect=AssertionError("Tool execution forbidden")),
            patch.object(urllib.request, "urlopen", side_effect=AssertionError("Profile HTTP forbidden")),
        ):
            item.start()
            self.addCleanup(item.stop)

    def request_for(self, call, server):
        return self.modules.request.build_request(
            session_id=" session_guard_integration ", call_id=" call_guard_integration ",
            tool={"origin": "mcp", "mcp_server_id": server, "tool_name": call["tool"]},
            arguments=deepcopy(call["arguments"]), data_source="SYNTHETIC",
        )

    @contextmanager
    def receiver_for(self, processor):
        server = None
        try:
            with self.modules.receiver.running_receiver(processor=processor) as server:
                self.allowed_port = server.server_port
                with patch.object(processor.ev, "absorb_result",
                                  side_effect=AssertionError("No Tool executed; POST forbidden")) as absorb:
                    yield server
                    absorb.assert_not_called()
        finally:
            self.allowed_port = None
            if server is not None:
                self.assertFalse(server.serving_thread.is_alive())
                self.assertEqual(-1, server.fileno())
                self.assertEqual(0, server.error_count)
                self.assertEqual([("127.0.0.1", server.server_port)], self.connections)

    def send(self, request, server):
        # Test-only socket inactivity allowance for real EV + OPA work;
        # this is neither a production timeout nor an overall deadline.
        return self.modules.transport.send_policy_request(
            request, host="127.0.0.1", port=server.server_port, timeout=30.0,
        )

    def assert_pre_only(self, processor):
        self.assertEqual("LOCAL", processor.ev.gateway.classification_source)
        self.assertEqual(processor.before_state, processor.ev.state())
        self.assertEqual([], processor.ev.state()["executed_tools"])
        self.assertEqual([], processor.ev.state()["attempted"])
        self.assertIsNone(processor.ev.pending_call)

    def assert_chain(self, processor, request, result, decision, directive, reason):
        self.assertEqual({"tool_call": {key: request[key] for key in IDS},
                          "decision": decision, "directive": directive}, result)
        self.assertEqual(result, processor.control_result)
        self.assertEqual("PRE_EXECUTION", processor.evaluation["stage"])
        self.assertEqual([request["tool"]["mcp_server_id"], request["tool"]["tool_name"]],
                         processor.evaluation["identity"])
        d1 = processor.d1_request
        pei = d1["policy_evaluation_input"]
        self.assertEqual(request["request_id"], d1["request_id"])
        for key in ("session_id", "call_id"):
            self.assertEqual(request[key], pei[key])
        self.assertEqual({"mcp_server_id": request["tool"]["mcp_server_id"],
                          "tool_name": request["tool"]["tool_name"]}, pei["tool"])
        self.assertEqual(TEST_PROFILE_VERSION, pei["static_profile_ref"]["profile_version"])
        self.assertTrue(pei["static_profile_ref"]["profile_id"].startswith("test-only-local-classification:"))
        self.assertEqual(TEST_BOUNDARY_ID, pei["authorization"]["boundary_id"])
        self.assertNotIn("subject", pei)
        self.assertNotIn("profile_digest", pei["static_profile_ref"])
        self.assertNotIn("integrity", d1)
        pd_result = processor.pd_result
        self.assertEqual(decision, pd_result["decision"])
        self.assertEqual(reason, pd_result["reason_code"])
        self.assertEqual("core-0.1.0+demo-1", pd_result["policy"]["policy_version"])
        self.assertEqual(pei["evaluation_id"], pd_result["evaluation_id"])
        for key in IDS:
            self.assertEqual(request[key], pd_result[key])
        self.assertIsNone(processor.failure_type)
        self.assert_pre_only(processor)

    def test_real_search_allow_returns_continue_with_original_ids(self):
        processor = TemporaryGuardProcessor()
        request = self.request_for(self.normal["calls"][0], self.normal["server"])
        before = deepcopy(request)
        with self.receiver_for(processor) as server:
            result = self.send(request, server)
            self.assertEqual((1, tuple(request[key] for key in IDS)), server.receipt_snapshot())
        self.assertEqual(before, request)
        self.assert_chain(processor, request, result, "ALLOW", "CONTINUE", "NO_MATCHING_RULE")

    def test_real_label_delete_returns_deny_block_with_original_ids(self):
        processor = TemporaryGuardProcessor()
        request = self.request_for(self.extra["calls"]["label_delete"], self.extra["server"])
        before = deepcopy(request)
        with self.receiver_for(processor) as server:
            result = self.send(request, server)
            self.assertEqual((1, tuple(request[key] for key in IDS)), server.receipt_snapshot())
        self.assertEqual(before, request)
        self.assert_chain(processor, request, result, "DENY", "BLOCK", "ACTION_DENYLISTED")
        rule = processor.pd_result["detail"]["rule_results"]["AUTH-HB-020"]
        self.assertEqual("MATCH", rule["status"])
        self.assertEqual("DENY", rule["candidate"])

    def test_real_pd_unavailable_closes_without_allow_or_deny_response(self):
        # Missing local policy is configuration failure in the REAL service;
        # do not mock its Decision, readiness, OPA or EN response.
        missing = DEMO_POLICY.with_name("__missing_guard_integration_policy__.json")
        self.assertFalse(missing.exists(), "Failure fixture path must remain absent")
        processor = TemporaryGuardProcessor(enterprise_path=missing)
        request = self.request_for(self.normal["calls"][0], self.normal["server"])
        before = deepcopy(request)
        with self.receiver_for(processor) as server:
            with self.assertRaises(self.modules.transport.PolicyResponseError) as caught:
                self.send(request, server)
            self.assertEqual("response_lost", caught.exception.stage)
            self.assertTrue(caught.exception.processing_unknown)
            self.assertEqual((1, tuple(request[key] for key in IDS)), server.receipt_snapshot())
        self.assertEqual(before, request)
        self.assertEqual("PRE_EXECUTION", processor.evaluation["stage"])
        self.assertIsNone(processor.pd_result["decision"])
        self.assertEqual("DECISION_SERVICE_UNAVAILABLE", processor.pd_result["error"]["code"])
        self.assertIs(processor.failure_type, self.modules.en.PDDecisionError)
        self.assertIsNone(processor.control_result)
        self.assert_pre_only(processor)

    def test_second_call_is_rejected_without_runtime_commit(self):
        processor = TemporaryGuardProcessor()
        request = self.request_for(self.normal["calls"][0], self.normal["server"])
        with self.receiver_for(processor) as server:
            result = self.send(request, server)
        self.assert_chain(processor, request, result, "ALLOW", "CONTINUE", "NO_MATCHING_RULE")
        first_pd_result = deepcopy(processor.pd_result)
        with self.assertRaisesRegex(RuntimeError, "one independent call"):
            processor(deepcopy(request))
        self.assertEqual(first_pd_result, processor.pd_result)
        self.assert_pre_only(processor)


if __name__ == "__main__":
    unittest.main()
