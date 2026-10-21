"""Tests to be run explicitly by the user; not executed during implementation.

LIVE-format payloads here are CONSTRUCTED TEST INPUTS, not requests observed
from Hermes. TEST_EV_SOURCE=OBSERVED is an EXPLICIT TEST ASSUMPTION only:
neither origin authentication nor team agreement is asserted. Static EV
Evidence retains its actual value/state/source. Existing allow/deny fixtures
are used ONLY for regression, never as operating authorization/boundary proof.

Reuse the existing real-HTTP test harness, including loopback/OPA-only process
guards, real function spies, state assertions, ACK rejection and ID validation.
Do not execute this alongside other team suites in the same Python process.
"""
from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch

from jsonschema import ValidationError

if __package__:
    from . import test_terminal_pre_http_integration as http_tests
    from .hermes_terminal_pre_bridge import HermesTerminalPreBridge, running_bridge
    from .terminal_pre_processor import POLICIES, TerminalPreProcessor
else:
    import test_terminal_pre_http_integration as http_tests
    from hermes_terminal_pre_bridge import HermesTerminalPreBridge, running_bridge
    from terminal_pre_processor import POLICIES, TerminalPreProcessor


TEST_EV_SOURCE = "OBSERVED"  # Test assumption, NOT observed/authenticated Hermes provenance.


class BridgeConfigurationTests(TestCase):
    def test_both_local_arguments_are_required(self):
        with patch.object(TerminalPreProcessor, "__init__",
                          side_effect=AssertionError("PD construction must not occur")):
            for kwargs in ({}, {"enterprise_path": POLICIES["demo"]},
                           {"ev_data_source": TEST_EV_SOURCE}):
                with self.subTest(keys=tuple(kwargs)), self.assertRaises(TypeError):
                    HermesTerminalPreBridge(**kwargs)

    def test_invalid_source_is_rejected_before_parent_initialization(self):
        # Imports may load the existing contract, but no OPA/service/socket runs.
        with patch.object(TerminalPreProcessor, "__init__",
                          side_effect=AssertionError("PD construction must not occur")), \
             patch("subprocess.Popen", side_effect=AssertionError("OPA forbidden here")), \
             patch("socket.socket", side_effect=AssertionError("socket forbidden here")):
            for source in (None, "", "LIVE", "SYNTHETIC", "observed", "unknown", [], True):
                with self.subTest(source_type=type(source).__name__), self.assertRaises(ValueError):
                    HermesTerminalPreBridge(enterprise_path=POLICIES["demo"], ev_data_source=source)

    def test_invalid_policy_path_has_no_implicit_default(self):
        with patch.object(TerminalPreProcessor, "__init__",
                          side_effect=AssertionError("PD construction must not occur")):
            for policy in (None, "", " ", True, {}):
                with self.subTest(policy_type=type(policy).__name__), self.assertRaises(ValueError):
                    HermesTerminalPreBridge(enterprise_path=policy, ev_data_source=TEST_EV_SOURCE)


class HermesTerminalPreBridgeTests(http_tests.TerminalPreHTTPIntegrationTests):
    """Inherited HTTP cases now use the new Bridge and explicit local assumption.

    Includes real ALLOW/DENY, ESCALATE, missing policy, bad Identity/arguments,
    second HTTP call, normal response ID checks and real receipt-only ACK.
    The parent harness skips HTTP/OPA cases when real OPA is unavailable.
    """

    def processor(self, policy="allow-test", **kwargs):
        # Policy defaults exist ONLY in the regression harness, not in the Bridge.
        enterprise_path = kwargs.pop("enterprise_path", POLICIES[policy])
        return self.timed("processor_init", HermesTerminalPreBridge)(
            enterprise_path=enterprise_path, ev_data_source=TEST_EV_SOURCE, **kwargs)

    def request(self, *, tool=None, arguments=None):
        return self.m.request.build_request(
            session_id=" constructed LIVE-format test session ",
            call_id=" constructed LIVE-format test call ",
            tool={"origin": "built_in", "tool_name": "terminal"} if tool is None else tool,
            arguments={"command": "pwd"} if arguments is None else arguments,
            data_source="LIVE")

    def assert_evidence(self, processor, original):
        super().assert_evidence(processor, original)
        self.assertEqual(original, processor.original_request)
        self.assertEqual("LIVE", original["context"]["data_source"])
        self.assertEqual(TEST_EV_SOURCE, processor.ev_data_source)
        self.assertEqual(TEST_EV_SOURCE, processor.ev.session.state.data_source)

    def test_local_source_reaches_ev_without_changing_live_request(self):
        processor = self.processor()
        request = self.request()
        original = deepcopy(request)
        with patch.object(processor.ev, "begin", wraps=processor.ev.begin) as begin, \
             self.observe(processor), self.receiver(processor) as server:
            result = self.send(request, server)
        self.assertEqual(TEST_EV_SOURCE, begin.call_args.kwargs["data_source"])
        self.assertEqual(original, request)
        self.assert_evidence(processor, original)
        self.assert_pre_only(processor)
        self.assertEqual("CONTINUE", result["directive"])
        summary = processor.summary()
        self.assertEqual("LIVE", summary["source"])
        self.assertEqual(TEST_EV_SOURCE, summary["ev_data_source"])
        self.assertFalse(summary["hermes_origin_authenticated"])
        self.assertFalse(summary["registry_identity_verified"])
        self.assertEqual("TEST_ONLY_UNPUBLISHED", summary["profile_boundary_status"])
        self.assertNotIn("pwd", json.dumps(summary))

    def test_invalid_request_structure_and_context_cannot_configure_source(self):
        changes = (
            {"ev_data_source": "ASSERTED"},
            {"context": {"data_source": "LIVE", "ev_data_source": "ASSERTED"}},
            {"arguments": []},
            {"session_id": ""},
            {"tool": {"origin": "built_in", "tool_name": "terminal", "mcp_server_id": "fake"}},
            {"tool": {"origin": "built_in", "tool_name": "read_file"}},
        )
        for change in changes:
            with self.subTest(field=next(iter(change))):
                processor = self.processor()
                request = {**self.request(), **change}
                original = deepcopy(request)
                with self.observe(processor) as calls:
                    with self.assertRaises((self.m.request.RequestError, ValueError, ValidationError)):
                        processor(request)
                    for call in (calls[0], calls[2], calls[3]):
                        call.assert_not_called()
                    calls[1].validate.assert_not_called()
                self.assertEqual(original, request)
                self.assertEqual(TEST_EV_SOURCE, processor.ev_data_source)
                self.assertIsNone(processor.control_result)
                self.assertIsNone(processor.ev.pending_call)

    def test_argument_named_ev_data_source_cannot_override_local_configuration(self):
        processor = self.processor()
        request = self.request(arguments={"command": "pwd", "ev_data_source": "ASSERTED"})
        original = deepcopy(request)
        with patch.object(processor.ev, "begin", wraps=processor.ev.begin) as begin, \
             self.observe(processor):
            try:
                processor(request)
            except ValidationError:
                # If a later metadata schema rejects extra Tool arguments,
                # rejecting them is also safe; they still cannot select source.
                self.assertIsNone(processor.control_result)
            if begin.called:
                self.assertEqual(TEST_EV_SOURCE, begin.call_args.kwargs["data_source"])
            self.assertEqual(TEST_EV_SOURCE, processor.ev_data_source)
        self.assertEqual(original, request)

    def test_synthetic_payload_is_rejected_without_relabeling(self):
        processor = self.processor()
        request = self.request()
        request["context"]["data_source"] = "SYNTHETIC"
        original = deepcopy(request)
        with self.observe(processor) as calls, self.receiver(processor) as server:
            with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                self.send(request, server)
            self.assert_receipt(server, request)
            for call in (calls[0], calls[2], calls[3]):
                call.assert_not_called()
        self.assertEqual("response_lost", caught.exception.stage)
        self.assertEqual(original, request)
        self.assertEqual(original, processor.original_request)
        self.assertIsNone(processor.evaluation)
        self.assertIsNone(processor.control_result)
        self.assertIsNone(processor.ev.pending_call)

    def test_other_command_and_optional_arguments_are_forwarded_to_real_pd(self):
        processor = self.processor()
        request = self.request(arguments={"command": "ls", "timeout": 30, "workdir": "/test-only"})
        original = deepcopy(request)
        with self.observe(processor) as calls, self.receiver(processor) as server:
            result = self.send(request, server)
            self.assert_receipt(server, request)
            self.assert_chain_calls(calls, processor, original)
        self.assertEqual("ALLOW", processor.pd_result["decision"])
        self.assertEqual("CONTINUE", result["directive"])
        self.assertEqual(original, request)
        self.assert_evidence(processor, original)
        self.assert_pre_only(processor)

    def test_running_bridge_injects_processor_into_existing_receiver(self):
        # This context opens the server only when the user runs this test.
        server = None
        try:
            with running_bridge(enterprise_path=POLICIES["deny-test"],
                                ev_data_source=TEST_EV_SOURCE) as (processor, server):
                self.allowed_port = server.server_port
                self.assertIs(server.processor, processor)
                request = self.request()
                with self.observe(processor):
                    result = self.send(request, server)
                self.assertEqual("DENY", result["decision"])
                self.assertEqual("BLOCK", result["directive"])
                self.assert_receipt(server, request)
                self.assert_evidence(processor, request)
                self.assert_pre_only(processor)
        finally:
            self.allowed_port = None
            if server is not None:
                self.assertFalse(server.serving_thread.is_alive())
                self.assertEqual(-1, server.fileno())
                self.assertEqual(0, server.error_count)


if __name__ == "__main__":
    main()
