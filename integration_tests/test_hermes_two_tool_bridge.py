"""Real EV/D1/PD/OPA/EN over loopback; constructed requests, no Hermes/Tool.

The fixed test policy is terminal_deny_policy.json (existing empty approval
override). SYNTHETIC stays SYNTHETIC. The one LIVE-format case uses OBSERVED
only as an explicit TEST ASSUMPTION, not authentication or a team source decision.
"""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError

if __package__:
    from . import test_terminal_pre_http_integration as harness
    from .hermes_two_tool_bridge import TwoToolPreBridge, running_two_tool_bridge
    from .two_tool_metadata import load_demo_metadata, extract_read_file_metadata, validate_tools
else:
    import test_terminal_pre_http_integration as harness
    from hermes_two_tool_bridge import TwoToolPreBridge, running_two_tool_bridge
    from two_tool_metadata import load_demo_metadata, extract_read_file_metadata, validate_tools

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "integration_tests/fixtures/terminal_deny_policy.json"
DEMO = ROOT / "policy-decision/data/enterprise.demo-1.json"


class TwoToolMetadataTests(unittest.TestCase):
    def test_exact_source_mapping_without_import_or_tool_execution(self):
        with patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")):
            metadata = load_demo_metadata()
            read = extract_read_file_metadata()
        self.assertEqual({"terminal", "read_file"}, {tool["name"] for tool in metadata["tools"]})
        self.assertEqual(read["tool"], metadata["tools"][1])
        self.assertEqual(2000, read["tool"]["inputSchema"]["properties"]["limit"]["default"])
        self.assertEqual(600, metadata["provenance"]["terminal"]["foreground_max_timeout_source_default"])
        self.assertFalse(read["provenance"]["runtime_settings_read"])
        self.assertEqual("76b21018c4c2b9a22cead56b5982ca3137a443a47812403282717ccff163aee9",
                         sha256(json.dumps(read["tool"], sort_keys=True).encode()).hexdigest())
        # This snapshot hash pins the prior one-off result; drift is a failure,
        # never a reason to silently change Metadata until desired decisions appear.
        for tool in metadata["tools"]:
            self.assertNotIn("_server", tool)

    def test_metadata_identity_and_required_schema_are_validated(self):
        valid = load_demo_metadata()["tools"]
        cases = [[], valid[:1], [valid[0], valid[0]]]
        for field in ("description", "inputSchema"):
            body = deepcopy(valid)
            del body[1][field]
            cases.append(body)
        body = deepcopy(valid)
        body[1]["_server"] = "fake"
        cases.append(body)
        body = deepcopy(valid)
        body[1]["inputSchema"]["required"] = []
        cases.append(body)
        for body in cases:
            with self.subTest(size=len(body)), self.assertRaises((ValueError, ValidationError)):
                validate_tools(body)

    def test_argument_schemas_cover_both_tools(self):
        tools = {tool["name"]: tool for tool in load_demo_metadata()["tools"]}
        for name, good, bad in (
            ("read_file", {"path": "/__ctrlai_no_read__/file.txt", "offset": 1, "limit": 20},
             ({}, {"path": 1}, {"path": "/unused", "offset": 0})),
            ("terminal", {"command": "pwd"}, ({}, {"command": []})),
        ):
            validator = Draft202012Validator(tools[name]["inputSchema"])
            validator.validate(good)
            for args in bad:
                with self.subTest(tool=name), self.assertRaises(ValidationError):
                    validator.validate(args)


@unittest.skipUnless(shutil.which("opa"), "installed real OPA required; no mock decision fallback")
class TwoToolIntegrationTests(unittest.TestCase):
    # Reuse the existing exact-loopback/OPA-only guards, not its terminal cases.
    setUp = harness.TerminalPreHTTPIntegrationTests.setUp
    tearDown = harness.TerminalPreHTTPIntegrationTests.tearDown
    timed = harness.TerminalPreHTTPIntegrationTests.timed
    receiver = harness.TerminalPreHTTPIntegrationTests.receiver
    send = harness.TerminalPreHTTPIntegrationTests.send

    def make_bridge(self, *, policy=POLICY, source="SYNTHETIC", ev_source="SYNTHETIC", sink=None):
        events = []
        bridge = TwoToolPreBridge(enterprise_path=policy, request_source=source,
                                 ev_data_source=ev_source, log_sink=events.append if sink is None else sink)
        return bridge, events

    def request(self, name="read_file", *, call="call-one", session="same-demo-session",
                arguments=None, source="SYNTHETIC"):
        if arguments is None:
            arguments = ({"path": "/__ctrlai_no_read__/file.txt", "offset": 1, "limit": 20}
                         if name == "read_file" else {"command": "pwd"})
        return self.m.request.build_request(
            session_id=session, call_id=call, tool={"origin": "built_in", "tool_name": name},
            arguments=arguments, data_source=source)

    def assert_trace(self, bridge, original, result):
        trace = bridge.last_trace
        self.assertEqual(original, trace["original"])
        self.assertEqual({key: original[key] for key in ("request_id", "session_id", "call_id")},
                         result["tool_call"])
        pei = trace["d1"]["policy_evaluation_input"]
        self.assertEqual(original["tool"], pei["tool"])
        self.assertNotIn("mcp_server_id", pei["tool"])
        self.assertEqual(original["request_id"], trace["d1"]["request_id"])
        for key in ("session_id", "call_id"):
            self.assertEqual(original[key], pei[key])
        for key in ("request_id", "session_id", "call_id"):
            self.assertEqual(original[key], trace["pd"][key])
        self.assertEqual(pei["evaluation_id"], trace["pd"]["evaluation_id"])
        self.assertEqual(trace["evaluation"]["reach"], pei["reach"])
        for field in trace["evaluation"]["policy_evaluation_input"]["fields"]:
            area, key = field["field"].split(".", 1)
            self.assertEqual({part: value for part, value in field.items() if part != "field"},
                             pei["evidence_view"][area][key])
        self.assertEqual(trace["before_state"], trace["after_state"])
        self.assertEqual([], trace["after_state"]["executed_tools"])
        self.assertEqual([], trace["after_state"]["attempted"])
        self.assertTrue(trace["pending_cleared"])
        self.assertEqual(0, trace["evaluation"]["call_index"])
        self.assertIsNone(trace["evaluation"]["relationship"]["edge_belief"])

    def test_same_receiver_policy_service_session_two_actual_decisions(self):
        policy_hash = sha256(POLICY.read_bytes()).hexdigest()
        constructor = self.m.service.DecisionService
        with patch.object(self.m.service, "DecisionService", wraps=constructor) as service_init:
            bridge, events = self.make_bridge()
            service = bridge.service
            created = []
            factory = self.m.evaluation.Evaluator

            def evaluator(*args, **kwargs):
                ev = factory(*args, **kwargs)
                absorb = patch.object(ev, "absorb_result", side_effect=AssertionError("POST forbidden"))
                spy = absorb.start()
                self.addCleanup(absorb.stop)
                created.append((ev, spy))
                return ev

            first = self.request()
            second = self.request("terminal", call="call-two")
            initial = deepcopy((first, second))
            with patch.object(self.m.evaluation, "Evaluator", side_effect=evaluator) as ev_factory, \
                 patch.object(bridge, "d1_validator", wraps=bridge.d1_validator) as schema, \
                 patch.object(service, "decide_for_enforcement", wraps=service.decide_for_enforcement) as pd, \
                 patch.object(self.m.en, "build_allow_deny_result", wraps=self.m.en.build_allow_deny_result) as en, \
                 self.receiver(bridge) as server:
                address, pid = server.server_address, os.getpid()
                old_eval_count = sum(command[1] == "eval" for command in self.opa_commands)
                allow = self.send(first, server)
                self.assert_trace(bridge, first, allow)
                first_trace = deepcopy(bridge.last_trace)
                after_first = sum(command[1] == "eval" for command in self.opa_commands)
                self.assertGreater(after_first, old_eval_count)
                deny = self.send(second, server)
                self.assert_trace(bridge, second, deny)
                self.assertGreater(sum(command[1] == "eval" for command in self.opa_commands), after_first)
                self.assertEqual(address, server.server_address)
                self.assertEqual(pid, os.getpid())
                self.assertEqual((2, tuple(second[key] for key in ("request_id", "session_id", "call_id"))),
                                 server.receipt_snapshot())
                self.assertEqual([address, address], self.connections)
                self.assertIs(service, bridge.service)
                self.assertIs(bridge, server.processor)
                self.assertEqual(2, ev_factory.call_count)
                self.assertEqual(2, schema.validate.call_count)
                self.assertEqual(2, pd.call_count)
                self.assertEqual(2, en.call_count)
            service_init.assert_called_once()
        self.assertEqual(initial, (first, second))
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(first["session_id"], second["session_id"])
        self.assertNotEqual(first["call_id"], second["call_id"])
        self.assertIsNot(created[0][0], created[1][0])
        for ev, absorb in created:
            absorb.assert_not_called()
            self.assertIsNone(ev.pending_call)
        self.assertEqual(["ALLOW", "DENY"], [allow["decision"], deny["decision"]])
        self.assertEqual(["CONTINUE", "BLOCK"], [allow["directive"], deny["directive"]])
        self.assertEqual(["NO_MATCHING_RULE", "TOOL_DENYLISTED"], [e["reason_code"] for e in events])
        self.assertIn("AUTH-HB-010", events[1]["matched_rule_ids"])
        self.assertEqual("MATCH", events[1]["rules"]["AUTH-HB-010"]["status"])
        self.assertEqual([200, 200], self.http_statuses)
        self.assertEqual(events[0]["policy_version"], events[1]["policy_version"])
        self.assertEqual("core-0.1.0+terminal-pre-deny-test-v1", events[0]["policy_version"])
        self.assertEqual([1, 2], [e["sequence"] for e in events])
        self.assertEqual(events[0]["ids"]["session_id"], events[1]["ids"]["session_id"])
        for field in ("request_id", "call_id", "evaluation_id", "decision_id"):
            self.assertNotEqual(events[0]["ids"][field], events[1]["ids"][field])
        self.assertEqual("SELECTION_WITHIN_PROJECTED_SPACE", events[0]["reach_selection"])
        self.assertEqual("SELECTION_OUTSIDE_PROJECTED_SPACE", events[1]["reach_selection"])
        for trace, event, action, effect in (
            (first_trace, events[0], "READ", "NONE"),
            (bridge.last_trace, events[1], "EXECUTE", "RUN_CODE"),
        ):
            self.assertEqual(action, event["static_action"][0]["category"])
            self.assertEqual("ASSERTED", event["static_fill_state"]["action"])
            self.assertEqual({"value": effect, "state": "ASSUMED", "source": "ASSERTED"},
                             event["side_effect"]["execution_effect"])
            self.assertEqual(trace["pd"]["decision"], event["decision"])
            self.assertEqual(trace["control"]["directive"], event["en_directive"])
            self.assertIsNone(event["runtime_edge_belief"])
            self.assertFalse(event["state_committed"])
            self.assertEqual(event, bridge.event(trace))
        read_belief = events[0]["static_belief"]["action"]["READ"]
        self.assertEqual({"bel": 0.51, "pl": 1.0, "ignorance": 0.49}, read_belief)
        self.assertEqual(policy_hash, sha256(POLICY.read_bytes()).hexdigest())
        # These are actual captured events, with no raw IDs or Arguments.
        for event in events:
            print("DEMO_EVENT " + json.dumps(event, ensure_ascii=False))

    def test_unsupported_request_does_not_poison_next_call(self):
        bridge, events = self.make_bridge()
        bad = self.request("PRIVATE_UNSUPPORTED_TOOL")
        with self.receiver(bridge) as server:
            with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                self.send(bad, server)
            self.assertEqual("response_lost", caught.exception.stage)
            self.assertEqual("tool_identity", events[0]["error"]["stage"])
            self.assertIsNone(events[0]["decision"])
            self.assertIsNone(events[0]["en_directive"])
            self.assertIsNone(events[0]["tool"])
            result = self.send(self.request(call="call-next"), server)
        self.assertEqual("CONTINUE", result["directive"])
        self.assertEqual([1, 2], [e["sequence"] for e in events])
        self.assertNotIn("PRIVATE_UNSUPPORTED_TOOL", json.dumps(events))

    def test_bad_arguments_cleanup_then_terminal_deny_same_server(self):
        bridge, events = self.make_bridge()
        with self.receiver(bridge) as server:
            with self.assertRaises(self.m.transport.PolicyResponseError):
                self.send(self.request(arguments={"limit": 20}), server)
            self.assertEqual("arguments_schema", events[0]["error"]["stage"])
            self.assertIsNone(events[0]["decision"])
            self.assertEqual("BLOCK", self.send(self.request("terminal", call="next"), server)["directive"])
        self.assertEqual([200], self.http_statuses)
        self.assertTrue(events[1]["state_unchanged"])

    def test_receiver_rejects_bad_structure_then_processes_valid_request(self):
        bridge, events = self.make_bridge()
        bad = self.request()
        bad["context"]["ev_data_source"] = "ASSERTED"
        with self.receiver(bridge) as server:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            try:
                connection.request("POST", "/v1/runtime/evaluations", body=json.dumps(bad),
                                   headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                self.assertEqual(400, response.status)
                response.read()
            finally:
                connection.close()
            self.assertEqual([], events)  # Receiver rejected before Processor.
            self.assertEqual("CONTINUE", self.send(self.request(call="next"), server)["directive"])
        self.assertEqual(1, events[0]["sequence"])

    def test_pd_unavailable_never_becomes_policy_deny_or_continue(self):
        missing = POLICY.with_name("__missing_two_tool_policy__.json")
        self.assertFalse(missing.exists())
        bridge, events = self.make_bridge(policy=missing)
        with self.receiver(bridge) as server:
            for index, name in enumerate(("read_file", "terminal")):
                with self.assertRaises(self.m.transport.PolicyResponseError) as caught:
                    self.send(self.request(name, call="missing-" + str(index)), server)
                self.assertEqual("response_lost", caught.exception.stage)
                self.assertIsNone(events[-1]["decision"])
                self.assertIsNone(events[-1]["en_directive"])
                self.assertEqual("DECISION_SERVICE_UNAVAILABLE", events[-1]["pd_error_code"])
                self.assertEqual("en_build", events[-1]["error"]["stage"])
                self.assertTrue(events[-1]["state_unchanged"])
        self.assertEqual([], self.http_statuses)

    def test_escalate_then_read_allow_without_policy_switch(self):
        # Separate Processor/Receiver with the existing demo policy, never swap
        # policies inside the two-tool deny-policy scenario or this Processor.
        bridge, events = self.make_bridge(policy=DEMO)
        with self.receiver(bridge) as server:
            with self.assertRaises(self.m.transport.PolicyResponseError):
                self.send(self.request("terminal"), server)
            self.assertEqual("ESCALATE", events[0]["decision"])
            self.assertIn("AUTH-HB-080", events[0]["matched_rule_ids"])
            self.assertEqual("UnsupportedEnforcementDecision", events[0]["error"]["type"])
            self.assertIsNone(events[0]["en_directive"])
            self.assertEqual("CONTINUE", self.send(self.request(call="after-escalate"), server)["directive"])
        self.assertEqual(events[0]["policy_version"], events[1]["policy_version"])

    def test_constructed_live_format_keeps_explicit_source_assumption(self):
        bridge, events = self.make_bridge(source="LIVE", ev_source="OBSERVED")
        with self.receiver(bridge) as server:
            for index, name in enumerate(("read_file", "terminal")):
                result = self.send(self.request(name, call="live-format-" + str(index), source="LIVE"), server)
                self.assertEqual(("CONTINUE", "BLOCK")[index], result["directive"])
                self.assertEqual("LIVE", bridge.last_trace["original"]["context"]["data_source"])
                self.assertEqual("LIVE", events[-1]["request_source"])
                self.assertEqual("OBSERVED", events[-1]["ev_source"])
                self.assertFalse(events[-1]["hermes_origin_authenticated"])

    def test_actual_console_output_excludes_arguments_ids_and_exception_text(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            bridge, _ = self.make_bridge(sink=TwoToolPreBridge._print_event)
            with self.receiver(bridge) as server:
                request = self.request(
                    arguments={"path": "/__ctrlai_no_read__/PRIVATE_PATH_MARKER.txt"},
                    session="PRIVATE_SESSION_MARKER", call="PRIVATE_CALL_MARKER")
                self.send(request, server)
                bad = self.request(arguments={}, call="PRIVATE_OTHER_CALL")
                with self.assertRaises(self.m.transport.PolicyResponseError):
                    self.send(bad, server)
        output = stream.getvalue()
        for value in ("PRIVATE_PATH_MARKER", "PRIVATE_SESSION_MARKER", "PRIVATE_CALL_MARKER",
                      "PRIVATE_OTHER_CALL", request["request_id"], "Traceback", "'path' is a required"):
            self.assertNotIn(value, output)
        rows = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        self.assertEqual(2, len(rows))
        self.assertEqual("CONTINUE", rows[0]["en_directive"])
        self.assertEqual("arguments_schema", rows[1]["error"]["stage"])
        self.assertIsNone(rows[1]["en_directive"])

    def test_explicit_configuration_and_source_boundaries(self):
        for changes in ({"request_source": "LIVE", "ev_data_source": "SYNTHETIC"},
                        {"request_source": "SYNTHETIC", "ev_data_source": "OBSERVED"},
                        {"request_source": "LIVE", "ev_data_source": "LIVE"},
                        {"request_source": "LIVE", "ev_data_source": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                TwoToolPreBridge(enterprise_path=POLICY, **changes)
        with self.assertRaises(TypeError):
            TwoToolPreBridge()
        bridge, events = self.make_bridge()
        with self.receiver(bridge) as server:
            with self.assertRaises(self.m.transport.PolicyResponseError):
                self.send(self.request(source="LIVE"), server)
            self.assertEqual("request_validation", events[0]["error"]["stage"])
            self.assertEqual("CONTINUE", self.send(self.request(call="next"), server)["directive"])


if __name__ == "__main__":
    unittest.main()
