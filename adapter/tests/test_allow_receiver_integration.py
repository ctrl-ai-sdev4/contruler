"""Synthetic Hook -> real loopback HTTP -> real EN -> Hook result integration.

PD decisions and trace IDs are fixtures, not real EV/PD evaluation. Identity is mocked and
LIVE is only the existing bridge's label, not real Hermes evidence. No Hook
registration, Hermes import or Tool execution occurs. Detailed parser and
input-validation matrices remain in the existing unit/transport tests.
"""

from contextlib import contextmanager
import copy
import importlib
import importlib.util
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapter/hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
allow = importlib.import_module("ctrlai_adapter.allow_hook")
transport = importlib.import_module("ctrlai_adapter.policy_transport")
identity = importlib.import_module("ctrlai_adapter.terminal_identity")


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


receiver = load_source("allow_integration_receiver", ROOT / "guard_api/receiver.py")
enforcement = load_source("allow_integration_enforcement", ROOT / "enforcement/ctrlai_enforcement.py")
IDS = ("request_id", "session_id", "call_id")
# Synthetic PD fixture values, not IDs issued by a real policy evaluation.
DECISION_ID = "synthetic-receiver-decision"
EVALUATION_ID = "synthetic-receiver-evaluation"


class AllowReceiverIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.decision = "ALLOW"
        self.en_results = []
        self.transport_results = []
        self.transport_errors = []
        self.direct_tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        real_connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            self.assertEqual("127.0.0.1", address[0])
            return real_connect(address, *args, **kwargs)

        def traced_transport(request, **kwargs):
            try:
                result = transport.send_policy_request(request, **kwargs)
            except transport.PolicyResponseError as error:
                self.transport_errors.append((error.stage, error.field))
                raise
            self.transport_results.append(copy.deepcopy(result))
            return result

        patches = [
            patch.dict(sys.modules, {
                "model_tools": SimpleNamespace(handle_function_call=self.direct_tool),
                "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.direct_tool)),
                "tools.terminal_tool": SimpleNamespace(_handle_terminal=self.direct_tool,
                                                       terminal_tool=self.direct_tool),
            }),
            patch("socket.create_connection", side_effect=loopback_only),
            patch("subprocess.Popen", side_effect=AssertionError("process execution forbidden")),
            patch.object(allow, "observe_loaded_terminal_identity", return_value=
                         identity.TerminalIdentityObservation(True, "matched_at_lookup")),
            patch.object(allow, "send_policy_request", side_effect=traced_transport),
            patch.object(enforcement, "build_adapter_result", wraps=enforcement.build_adapter_result),
        ]
        values = []
        for item in patches:
            values.append(item.start())
            self.addCleanup(item.stop)
        _, self.connections, self.processes, self.identity, self.sender, self.en = values
        self.processor = Mock(side_effect=self.process_request)

    def tearDown(self):
        self.direct_tool.assert_not_called()
        self.processes.assert_not_called()

    def process_request(self, request):
        result = enforcement.build_adapter_result(
            original_call=request,
            pd_response={**{key: request[key] for key in IDS},
                         "decision_id": DECISION_ID, "evaluation_id": EVALUATION_ID,
                         "decision": self.decision},
        )
        self.en_results.append(copy.deepcopy(result))
        return result

    @contextmanager
    def server(self, *, processor):
        with receiver.running_receiver(processor=processor) as server:
            yield server
        self.assertFalse(server.serving_thread.is_alive())
        self.assertEqual(-1, server.fileno())
        self.assertEqual(0, server.error_count)

    def invoke(self, server):
        inputs = {"tool_name": "terminal", "args": {"command": "pwd"},
                  "session_id": " session_integration ", "tool_call_id": " call_integration ",
                  "task_id": "task_integration", "turn_id": "turn_integration",
                  "api_request_id": "api_integration"}
        before = copy.deepcopy(inputs)
        result = adapter._on_allow_pre_tool_call(port=server.server_port, **inputs)
        self.assertEqual(before, inputs)
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=server.server_port)
        self.identity.assert_called_once_with()
        self.connections.assert_called_once()
        self.assertEqual(("127.0.0.1", server.server_port), self.connections.call_args.args[0])
        self.assertEqual((1, tuple(request[key] for key in IDS)), server.receipt_snapshot())
        return result

    def assert_en_result(self, decision, directive):
        request = self.sender.call_args.args[0]
        self.processor.assert_called_once_with(request)
        self.en.assert_called_once_with(
            original_call=request,
            pd_response={**{key: request[key] for key in IDS},
                         "decision_id": DECISION_ID, "evaluation_id": EVALUATION_ID,
                         "decision": decision},
        )
        self.assertEqual([{"tool_call": {key: request[key] for key in IDS},
                           "decision_id": DECISION_ID, "evaluation_id": EVALUATION_ID,
                           "decision": decision, "directive": directive}], self.en_results)

    def assert_block(self, result):
        self.assertEqual({"action", "message"}, set(result))
        self.assertEqual("block", result["action"])
        self.assertIs(str, type(result["message"]))
        self.assertTrue(result["message"].strip())

    def test_real_en_allow_over_http_returns_none(self):
        with self.server(processor=self.processor) as server:
            self.assertIsNone(self.invoke(server))
        self.assert_en_result("ALLOW", "CONTINUE")
        self.assertEqual(self.en_results, self.transport_results)
        self.assertEqual([], self.transport_errors)

    def test_real_en_deny_over_http_returns_block(self):
        self.decision = "DENY"
        with self.server(processor=self.processor) as server:
            self.assert_block(self.invoke(server))
        self.assert_en_result("DENY", "BLOCK")
        self.assertEqual(self.en_results, self.transport_results)
        self.assertEqual([], self.transport_errors)

    def test_receiver_mock_ack_is_rejected_by_hook(self):
        with self.server(processor=None) as server:
            self.assert_block(self.invoke(server))
        self.en.assert_not_called()
        self.processor.assert_not_called()
        self.assertEqual([], self.transport_results)
        self.assertEqual([("response_structure", None)], self.transport_errors)

    def test_wire_id_mismatch_after_valid_en_result_returns_block(self):
        original_reply = receiver._Handler._reply

        def mismatched_reply(handler, status, body):
            changed = copy.deepcopy(body)
            changed["tool_call"]["call_id"] = "other_integration_call"
            original_reply(handler, status, changed)

        # Inject after the Receiver has validated the real EN result, so the
        # client must reject a received mismatched response, not a closed socket.
        with patch.object(receiver._Handler, "_reply", mismatched_reply):
            with self.server(processor=self.processor) as server:
                self.assert_block(self.invoke(server))
        self.assert_en_result("ALLOW", "CONTINUE")
        self.assertEqual([], self.transport_results)
        self.assertEqual([("id_mismatch", "call_id")], self.transport_errors)

    def test_lost_response_after_valid_en_result_returns_block(self):
        def drop_reply(handler, status, body):
            handler.close_connection = True

        with patch.object(receiver._Handler, "_reply", drop_reply):
            with self.server(processor=self.processor) as server:
                self.assert_block(self.invoke(server))
        self.assert_en_result("ALLOW", "CONTINUE")
        self.assertEqual([], self.transport_results)
        self.assertEqual([("response_lost", None)], self.transport_errors)


if __name__ == "__main__":
    unittest.main()
