"""Synthetic PRE-intake/POST coexistence; no Hermes, server or Tool execution.

POST is delivered explicitly by these tests. They do not prove that Hermes
emits POST after a PRE veto. Unload assertions cover only the POST buffer;
they make no guarantee about PRE IntakeStore cleanup.
"""

import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


_original_sys_path = sys.path[:]
try:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
    adapter = importlib.import_module("ctrlai_adapter")
    intake = importlib.import_module("ctrlai_adapter.pre_intake")
finally:
    sys.path[:] = _original_sys_path


def fixture():
    return {
        "tool_name": "mcp__fixture_server__read_tool", "args": {"limit": 1},
        "session_id": "session_handoff", "tool_call_id": "call_handoff",
        "task_id": "task_handoff", "turn_id": "turn_handoff",
        "api_request_id": "api_handoff",
    }


class PreIntakeHandoffTests(unittest.TestCase):
    def setUp(self):
        # Match the existing POST fixture: never close the shared module buffer.
        self.buffer = adapter._PostObservationBuffer(
            limits=adapter.DEFAULT_POST_OBSERVATION_LIMITS)
        self.enterContext(patch.object(adapter, "_post_tool_observations", self.buffer))
        self.addCleanup(self.buffer.close)
        self.g3_flag = None
        self.enterContext(patch.object(adapter.os.environ, "get", side_effect=self.env_get))
        self.safety_guards = [
            self.enterContext(patch(target, side_effect=AssertionError("I/O forbidden")))
            for target in ("socket.socket", "socket.getaddrinfo", "subprocess.Popen")
        ]
        self.safety_guards.extend(
            self.enterContext(patch.object(
                intake, name, side_effect=AssertionError("HTTP connection forbidden")))
            for name in ("HTTPConnection", "HTTPSConnection")
        )
        self.handler = Mock(side_effect=AssertionError("Tool execution forbidden"))
        self.enterContext(patch.dict(sys.modules, {
            "model_tools": SimpleNamespace(handle_function_call=self.handler),
            "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.handler)),
            "tools.mcp_tool_handlers": SimpleNamespace(_make_tool_handler=self.handler),
        }))
        identity = intake.MCPIdentityObservation(
            True, "matched_at_lookup", fixture()["tool_name"],
            "fixture-server", "read-tool", "/synthetic/profile")
        self.lookup = self.enterContext(patch.object(
            intake, "observe_registered_mcp_identity", return_value=identity))
        # Keep real request building, receipt validation and store updates.
        self.exchange = self.enterContext(patch.object(
            intake, "_exchange", side_effect=self.receipt))

    def env_get(self, key, default=None):
        if key == "CTRLAI_ADAPTER_G3_TEST_ENABLED":
            return self.g3_flag
        return default

    def tearDown(self):
        for guard in (*self.safety_guards, self.handler):
            guard.assert_not_called()

    def receipt(self, endpoint, method, path, payload=None):
        self.assertEqual(("http", "127.0.0.1", 12345),
                         (endpoint.scheme, endpoint.host, endpoint.port))
        self.assertEqual(("POST", "/v1/runtime/evaluations"), (method, path))
        request = json.loads(payload)
        return 202, {
            **{name: request[name] for name in ("request_id", "session_id", "call_id")},
            "evaluation_id": "eval-handoff", "status": "RECEIVED",
            "status_url": "/v1/runtime/evaluations/eval-handoff",
            "state_epoch": "handoff-epoch",
        }

    def register_route(self, overrides=None):
        settings = {
            "ctrlai_execution_mode": "pre_intake",
            "ctrlai_arsf_url": "http://127.0.0.1:12345",
            "ctrlai_arsf_timeout_seconds": 1.0,
        }
        settings.update(overrides or {})
        context = SimpleNamespace(get_config=settings.get,
                                  register_hook=Mock(), on_unload=Mock())
        adapter.register(context)
        registrations = context.register_hook.call_args_list
        self.assertEqual(["pre_tool_call", "post_tool_call"],
                         [call.args[0] for call in registrations])
        pre, post = (call.args[1] for call in registrations)
        self.assertTrue(callable(pre))
        self.assertIs(adapter._on_post_tool_call, post)
        context.on_unload.assert_called_once_with(self.buffer.close)
        return context, pre, post

    def test_valid_settings_register_real_intake_pre_and_post_once(self):
        with patch.object(intake, "make_intake_router", wraps=intake.make_intake_router) as factory:
            _, pre, _ = self.register_route()
        factory.assert_called_once_with(
            "http://127.0.0.1:12345", timeout=1.0,
            g3_disabled=adapter._policy_g3_disabled)
        self.assertIsNot(adapter._on_router_block, pre)
        self.assertIsInstance(pre.endpoint, intake.ArsfEndpoint)
        self.assertIsInstance(pre.store, intake.IntakeStore)
        self.lookup.assert_not_called()
        self.exchange.assert_not_called()

    def test_pre_receipt_blocks_and_manually_delivered_post_stays_unknown(self):
        _, pre, post = self.register_route()
        payload = fixture()
        block = pre(**payload)
        self.assertEqual("block", block["action"])
        self.assertNotIn("decision", block)
        self.lookup.assert_called_once_with(payload["tool_name"])
        self.exchange.assert_called_once()
        record = pre.store.lookup(payload["session_id"], payload["tool_call_id"])
        self.assertEqual("accepted", record["outcome"])
        self.assertEqual("eval-handoff", record["evaluation_id"])
        self.assertEqual(1, record["attempts"])
        self.assertIsNone(adapter.take_post_tool_observation())

        # Explicit synthetic delivery, not a Hermes-generated POST assertion.
        self.assertIsNone(post(
            **payload, result={"error": block["message"]}, status="blocked",
            error_type="plugin_block", error_message=block["message"], duration_ms=0))
        observation = adapter.take_post_tool_observation()
        self.assertIsInstance(observation, adapter.PostToolObservation)
        self.assertEqual("blocked", observation.fields["status"])
        self.assertEqual("plugin_block", observation.fields["error_type"])
        self.assertEqual(payload["session_id"], observation.fields["session_id"])
        self.assertEqual(payload["tool_call_id"], observation.fields["tool_call_id"])
        assessment = adapter.assess_post_tool_execution(observation)
        self.assertEqual({name: "EXECUTION_UNKNOWN" for name in (
            "handler_entry", "external_request", "external_effect")},
            dict(assessment.execution_states))
        self.assertEqual("POST_OBSERVATION_ONLY", assessment.evidence_scope)
        self.assertIn("PRE_DISPATCH_BLOCK_REPORTED", assessment.evidence)
        self.assertIn("BLOCK_CAUSE_UNCONFIRMED", assessment.unknown_reasons)
        self.assertIsNone(adapter.take_post_tool_observation())

    def test_invalid_url_or_g3_conflict_blocks_and_keeps_post_registration(self):
        for label, overrides, flag in (
            ("invalid_url", {"ctrlai_arsf_url": "http://example.invalid"}, None),
            ("g3_conflict", {}, "1"),
        ):
            with self.subTest(reason=label):
                self.g3_flag = flag
                _, pre, post = self.register_route(overrides)
                self.assertIs(adapter._on_router_block, pre)
                self.assertEqual("block", pre(**fixture())["action"])
                self.assertIsNone(post(
                    **fixture(), status="blocked", error_type="plugin_block"))
                observation = adapter.take_post_tool_observation()
                self.assertEqual("blocked", observation.fields["status"])
                self.assertIsNone(adapter.take_post_tool_observation())
        self.lookup.assert_not_called()
        self.exchange.assert_not_called()

    def test_pre_intake_unload_clears_post_fifo_and_rejects_late_manual_post(self):
        context, _, post = self.register_route()
        self.assertIsNone(post(**fixture(), status="blocked", error_type="plugin_block"))
        self.assertEqual(1, adapter.read_post_tool_observation_diagnostics()["pending_records"])
        close = context.on_unload.call_args.args[0]
        close()
        close()
        self.assertIsNone(adapter.take_post_tool_observation())
        self.assertIsNone(post(**fixture(), status="blocked", error_type="plugin_block"))
        diagnostics = adapter.read_post_tool_observation_diagnostics()
        self.assertTrue(diagnostics["closed"])
        self.assertEqual(1, diagnostics["records_cleared"])
        self.assertEqual(1, diagnostics["records_rejected_closed"])
        self.assertEqual(0, diagnostics["pending_records"])
        self.assertEqual(0, diagnostics["pending_bytes"])
        # No PRE IntakeStore lifecycle guarantee is asserted here.
        self.lookup.assert_not_called()
        self.exchange.assert_not_called()


if __name__ == "__main__":
    unittest.main()
