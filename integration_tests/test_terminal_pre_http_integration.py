"""Synthetic terminal PRE over real loopback HTTP and EV/PD/OPA/EN.

Run in a fresh process with -I -B and the existing OPA on PATH. Only the
Receiver's ephemeral IPv4 loopback port and installed OPA version/eval are
permitted. No Hermes, Tool Handler, remote service, or POST commit is used.
Timing output contains phase labels and durations only, never input values.
"""
from contextlib import contextmanager
from copy import deepcopy
import builtins
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from time import perf_counter
import unittest
from unittest.mock import patch
import urllib.request

if __package__:
    from .terminal_pre_processor import IDS, POLICIES, TerminalPreProcessor
    from .temporary_guard_processor import load_components
else:
    from terminal_pre_processor import IDS, POLICIES, TerminalPreProcessor
    from temporary_guard_processor import load_components


@unittest.skipUnless(shutil.which("opa"), "installed real OPA required; no mock fallback")
class TerminalPreHTTPIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.allowed_port = None
        self.connections = []
        self.http_statuses = []
        self.opa_commands = []
        self.timings = []
        opa_path = Path(shutil.which("opa")).resolve()
        real_connect = socket.socket.connect
        real_bind = socket.socket.bind
        real_getaddrinfo = socket.getaddrinfo
        real_popen = subprocess.Popen
        real_import = builtins.__import__

        def connect(sock, address):
            if (sock.family != socket.AF_INET or self.allowed_port is None
                    or address != ("127.0.0.1", self.allowed_port)):
                raise AssertionError("Only this Receiver connection is permitted")
            self.connections.append(address)
            return real_connect(sock, address)

        def bind(sock, address):
            if sock.family != socket.AF_INET or address != ("127.0.0.1", 0):
                raise AssertionError("Only an ephemeral loopback Receiver may bind")
            return real_bind(sock, address)

        def getaddrinfo(host, port, *args, **kwargs):
            if self.allowed_port is None or (host, port) != ("127.0.0.1", self.allowed_port):
                raise AssertionError("External name resolution is forbidden")
            return real_getaddrinfo(host, port, *args, **kwargs)

        def opa_only(command, *args, **kwargs):
            if (not isinstance(command, (list, tuple)) or len(command) < 2
                    or command[1] not in ("version", "eval")
                    or kwargs.get("shell") or kwargs.get("executable") is not None
                    or Path(shutil.which(str(command[0])) or "/missing").resolve() != opa_path):
                raise AssertionError("Only installed OPA version/eval is permitted")
            self.opa_commands.append(tuple(command))
            return real_popen(command, *args, **kwargs)

        def local_imports(name, *args, **kwargs):
            if name.split(".", 1)[0] in {
                "tools", "model_tools", "hermes_cli", "run_agent", "mcp",
                "boto3", "botocore", "psycopg", "psycopg2",
                "capability_server", "capability_supply",
            }:
                raise AssertionError("Agent and external service imports are forbidden")
            return real_import(name, *args, **kwargs)

        for guard in (
            patch.object(socket.socket, "connect", new=connect),
            patch.object(socket.socket, "bind", new=bind),
            patch.object(socket, "getaddrinfo", new=getaddrinfo),
            patch.object(socket.socket, "connect_ex", side_effect=AssertionError("connect_ex forbidden")),
            patch.object(socket.socket, "sendto", side_effect=AssertionError("datagrams forbidden")),
            patch.object(subprocess, "Popen", side_effect=opa_only),
            patch.object(builtins, "__import__", side_effect=local_imports),
            patch.object(os, "system", side_effect=AssertionError("Tool execution forbidden")),
            patch.object(urllib.request, "urlopen", side_effect=AssertionError("External HTTP forbidden")),
        ):
            self.enterContext(guard)
        self.m = load_components()

        # Observe the REAL HTTP response; never replace or construct its body.
        read_response = self.m.transport._read_response

        def observed_response(response, expected_ids):
            self.http_statuses.append(response.status)
            return read_response(response, expected_ids)

        self.enterContext(patch.object(self.m.transport, "_read_response", new=observed_response))

    def tearDown(self):
        print("TIMING " + json.dumps({"case": self._testMethodName,
                                     "observations": self.timings}, sort_keys=True))

    def timed(self, phase, function):
        def delegate(*args, **kwargs):
            started = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                self.timings.append({"phase": phase, "seconds": round(perf_counter() - started, 6)})
        return delegate

    def processor(self, policy="allow-test", **kwargs):
        return self.timed("processor_init", TerminalPreProcessor)(
            enterprise_path=kwargs.pop("enterprise_path", POLICIES[policy]), **kwargs)

    def request(self, *, tool=None, arguments=None):
        return self.m.request.build_request(
            session_id=" synthetic terminal HTTP session ", call_id=" synthetic terminal HTTP call ",
            tool={"origin": "built_in", "tool_name": "terminal"} if tool is None else tool,
            arguments={"command": "pwd"} if arguments is None else arguments,
            data_source="SYNTHETIC")

    @contextmanager
    def observe(self, processor):
        with patch.object(processor.ev, "evaluate_call",
                          wraps=self.timed("ev_evaluate", processor.ev.evaluate_call)) as ev, \
             patch.object(processor, "d1_validator", wraps=processor.d1_validator) as schema, \
             patch.object(processor.service, "decide_for_enforcement",
                          wraps=self.timed("pd_decide", processor.service.decide_for_enforcement)) as pd, \
             patch.object(self.m.en, "build_allow_deny_result",
                          wraps=self.timed("en_build", self.m.en.build_allow_deny_result)) as en, \
             patch.object(processor.ev, "absorb_result",
                          side_effect=AssertionError("POST commit forbidden")) as absorb:
            yield ev, schema, pd, en
            absorb.assert_not_called()

    @contextmanager
    def receiver(self, processor=None):
        before_connections = len(self.connections)
        server = None
        try:
            with self.m.receiver.running_receiver(processor=processor) as server:
                self.allowed_port = server.server_port
                self.assertIs(server.processor, processor)
                yield server
        finally:
            self.allowed_port = None
            if server is not None:
                self.assertFalse(server.serving_thread.is_alive())
                self.assertEqual(-1, server.fileno())
                self.assertEqual(0, server.error_count)
                self.assertTrue(all(address == ("127.0.0.1", server.server_port)
                                    for address in self.connections[before_connections:]))

    def send(self, request, server):
        # Test-only 30s SOCKET INACTIVITY allowance. Product default stays 2s.
        return self.timed("http_round_trip", self.m.transport.send_policy_request)(
            request, host="127.0.0.1", port=server.server_port, timeout=30.0)

    def assert_receipt(self, server, request, count=1):
        self.assertEqual((count, tuple(request[key] for key in IDS)), server.receipt_snapshot())
        self.assertEqual(count, len(self.connections))

    def assert_pre_only(self, processor):
        self.assertEqual(processor.before_state, processor.ev.state())
        self.assertEqual([], processor.ev.state()["executed_tools"])
        self.assertEqual([], processor.ev.state()["attempted"])
        self.assertIsNone(processor.ev.pending_call)

    def assert_evidence(self, processor, original):
        evaluation = processor.evaluation
        pei = processor.d1_request["policy_evaluation_input"]
        self.assertEqual("PRE_EXECUTION", evaluation["stage"])
        self.assertEqual([None, "terminal"], evaluation["identity"])
        self.assertEqual("LOCAL", processor.ev.gateway.classification_source)
        self.assertEqual(original["tool"], pei["tool"])
        self.assertNotIn("mcp_server_id", pei["tool"])
        self.assertEqual(original["request_id"], processor.d1_request["request_id"])
        for key in ("session_id", "call_id"):
            self.assertEqual(original[key], pei[key])
        self.assertEqual(evaluation["reach"], pei["reach"])
        self.assertEqual("SELECTION_OUTSIDE_PROJECTED_SPACE", pei["reach"]["selection"])
        for field in evaluation["policy_evaluation_input"]["fields"]:
            area, name = field["field"].split(".", 1)
            self.assertEqual({key: value for key, value in field.items() if key != "field"},
                             pei["evidence_view"][area][name])
        for key, value in (("execution_effect", "RUN_CODE"), ("reversibility", "UNKNOWN")):
            actual = pei["evidence_view"]["side_effect"][key]
            self.assertEqual({"value": value, "state": "ASSUMED", "source": "ASSERTED"},
                             {part: actual[part] for part in ("value", "state", "source")})
        self.assertNotIn("subject", pei)
        self.assertNotIn("profile_digest", pei["static_profile_ref"])
        self.assertNotIn("integrity", processor.d1_request)

    def assert_chain_calls(self, calls, processor, original):
        ev, schema, pd, en = calls
        ev.assert_called_once_with("terminal", original["arguments"])
        schema.validate.assert_called_once_with(processor.d1_request)
        pd.assert_called_once_with(processor.d1_request)
        en.assert_called_once_with(original_call=original, pd_response=processor.pd_result)
        for key in IDS:
            self.assertEqual(original[key], processor.pd_result[key])
        self.assertEqual(processor.d1_request["policy_evaluation_input"]["evaluation_id"],
                         processor.pd_result["evaluation_id"])

    def normal_round_trip(self, policy, decision, directive, reason):
        processor = self.processor(policy)
        request = self.request()
        original = deepcopy(request)
        with self.observe(processor) as calls:
            before_eval = sum(command[1] == "eval" for command in self.opa_commands)
            with self.receiver(processor) as server:
                result = self.send(request, server)
                self.assert_receipt(server, request)
            self.assertGreater(sum(command[1] == "eval" for command in self.opa_commands), before_eval)
            self.assert_chain_calls(calls, processor, original)
        self.assertEqual(original, request)
        self.assertEqual([200], self.http_statuses)
        self.assertEqual({"tool_call": {key: original[key] for key in IDS},
                          "decision": decision, "directive": directive}, result)
        self.assertNotIn("mock_received", result)
        self.assertEqual(result, processor.control_result)
        self.assertEqual(decision, processor.pd_result["decision"])
        self.assertEqual(reason, processor.pd_result["reason_code"])
        self.assertIsNone(processor.failure_type)
        self.assert_evidence(processor, original)
        self.assert_pre_only(processor)
        return processor, result

    def test_allow_http_200_real_ev_pd_opa_en(self):
        processor, _ = self.normal_round_trip("allow-test", "ALLOW", "CONTINUE", "NO_MATCHING_RULE")
        self.assertEqual([], processor.pd_result["matched_rule_ids"])

    def test_deny_http_200_real_ev_pd_opa_en(self):
        processor, _ = self.normal_round_trip("deny-test", "DENY", "BLOCK", "TOOL_DENYLISTED")
        self.assertIn("AUTH-HB-010", processor.pd_result["matched_rule_ids"])

    def assert_processing_failure(self, processor):
        request = self.request()
        original = deepcopy(request)
        with self.observe(processor) as calls:
            with self.receiver(processor) as server:
                with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                    self.send(request, server)
                self.assert_receipt(server, request)
            self.assert_chain_calls(calls, processor, original)
        self.assertEqual("response_lost", caught.exception.stage)
        self.assertTrue(caught.exception.processing_unknown)
        self.assertIsNone(caught.exception.http_status)
        self.assertEqual([], self.http_statuses)
        self.assertEqual(original, request)
        self.assertIsNone(processor.control_result)
        self.assert_evidence(processor, original)
        self.assert_pre_only(processor)

    def test_demo_escalate_closes_without_normal_directive(self):
        processor = self.processor("demo")
        self.assert_processing_failure(processor)
        self.assertEqual("ESCALATE", processor.pd_result["decision"])
        self.assertEqual("APPROVAL_REQUIRED", processor.pd_result["reason_code"])
        self.assertIn("AUTH-HB-080", processor.pd_result["matched_rule_ids"])
        self.assertIs(processor.failure_type, self.m.en.UnsupportedEnforcementDecision)

    def test_missing_policy_is_pd_error_not_deny(self):
        missing = POLICIES["demo"].with_name("__missing_terminal_http_policy__.json")
        self.assertFalse(missing.exists(), "Failure fixture must remain absent")
        processor = self.processor(enterprise_path=missing)
        self.assert_processing_failure(processor)
        self.assertIsNone(processor.pd_result["decision"])
        self.assertEqual("DECISION_SERVICE_UNAVAILABLE", processor.pd_result["error"]["code"])
        self.assertIs(processor.failure_type, self.m.en.PDDecisionError)

    def test_second_http_request_cannot_reuse_previous_allow(self):
        processor = self.processor()
        first, second = self.request(), self.request()
        self.assertNotEqual(first["request_id"], second["request_id"])
        with self.observe(processor) as calls:
            with self.receiver(processor) as server:
                result = self.send(first, server)
                saved = deepcopy((processor.pd_result, processor.control_result))
                opa_count = len(self.opa_commands)
                with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                    self.send(second, server)
                self.assert_receipt(server, second, count=2)
            self.assert_chain_calls(calls, processor, first)
        self.assertEqual("CONTINUE", result["directive"])
        self.assertEqual("response_lost", caught.exception.stage)
        self.assertTrue(caught.exception.processing_unknown)
        self.assertEqual([200], self.http_statuses)
        self.assertEqual(opa_count, len(self.opa_commands))
        self.assertEqual(saved, (processor.pd_result, processor.control_result))
        self.assert_pre_only(processor)

    def test_mcp_identity_and_missing_command_fail_before_evaluation(self):
        cases = (
            {"tool": {"origin": "mcp", "mcp_server_id": "test-local-mcp", "tool_name": "terminal"}},
            {"arguments": {"timeout": 30}},
        )
        for change in cases:
            with self.subTest(case=next(iter(change))):
                processor = self.processor()
                request = self.request(**change)
                original = deepcopy(request)
                connections_before = len(self.connections)
                with self.observe(processor) as calls:
                    with self.receiver(processor) as server:
                        with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                            self.send(request, server)
                        self.assertEqual((1, tuple(request[key] for key in IDS)), server.receipt_snapshot())
                    for call in (calls[0], calls[2], calls[3]):
                        call.assert_not_called()
                    calls[1].validate.assert_not_called()
                self.assertEqual(connections_before + 1, len(self.connections))
                self.assertEqual("response_lost", caught.exception.stage)
                self.assertTrue(caught.exception.processing_unknown)
                self.assertEqual(original, request)
                self.assertIsNone(processor.evaluation)
                self.assertIsNone(processor.control_result)
                self.assertIsNone(processor.ev.pending_call)
        self.assertEqual([], self.http_statuses)

    def test_real_response_fails_existing_parser_with_each_wrong_expected_id(self):
        _, result = self.normal_round_trip("allow-test", "ALLOW", "CONTINUE", "NO_MATCHING_RULE")
        # Keep the genuine response unchanged. Exercise the existing parser's
        # correlation check with wrong LOCAL expectations, not a forged HTTP reply.
        raw = json.dumps(result, allow_nan=False).encode("utf-8")
        correct = tuple(result["tool_call"][key] for key in IDS)
        for index, field in enumerate(IDS):
            wrong = list(correct)
            wrong[index] += "-different-expectation"
            with self.subTest(field=field), self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                self.m.transport._parse_policy_response(raw, expected_ids=tuple(wrong))
            self.assertEqual("id_mismatch", caught.exception.stage)
            self.assertEqual(field, caught.exception.field)
            self.assertTrue(caught.exception.processing_unknown)

    def test_real_receipt_only_ack_is_rejected_by_transport(self):
        request = self.request()
        with self.receiver() as server:
            with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                self.send(request, server)
            self.assert_receipt(server, request)
        self.assertEqual([200], self.http_statuses)
        self.assertEqual("response_structure", caught.exception.stage)
        self.assertTrue(caught.exception.processing_unknown)


if __name__ == "__main__":
    unittest.main()
