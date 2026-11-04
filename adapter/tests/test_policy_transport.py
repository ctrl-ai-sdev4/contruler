"""Local synthetic EN -> HTTP -> Adapter tests; no PD/OPA/EV or Hermes execution."""

from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
import copy
from email.message import Message
from http.client import HTTPConnection, RemoteDisconnected
import importlib
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import traceback
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapter/hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.policy_transport")
requests = importlib.import_module("ctrlai_adapter.request")


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


receiver = load_source("policy_test_guard_receiver", ROOT / "guard_api/receiver.py")
enforcement = load_source("policy_test_enforcement", ROOT / "enforcement/ctrlai_enforcement.py")
IDS = ("request_id", "session_id", "call_id")
REPLY = receiver._Handler._reply


def make_request(*, call=" call_fixture ", session=" session_fixture "):
    return requests.build_request(session_id=session, call_id=call,
                                  tool={"origin": "built_in", "tool_name": "fixture_tool"},
                                  arguments={}, data_source="SYNTHETIC")


def encode(body):
    return json.dumps(body).encode("utf-8")


def normal_result(request, decision="ALLOW"):
    # Parser fixtures only. HTTP success tests use the real EN implementation.
    return {"tool_call": {name: request[name] for name in IDS},
            "decision_id": " 결정_fixture ", "evaluation_id": " 평가_fixture ", "decision": decision,
            "directive": "CONTINUE" if decision == "ALLOW" else "BLOCK"}


def escalate_result(request):
    return {"tool_call": {name: request[name] for name in IDS},
            "decision_id": " 결정_fixture ", "evaluation_id": " 평가_fixture ",
            "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION",
            "message": {"title": " 확인이 필요해요. ",
                        "risks": ["두 번째 위험", "첫 번째 위험", "두 번째 위험"],
                        "unchecked": ["확인하지 못한 항목", "다른 항목"],
                        "extra": {"ordered": [2, 1], "text": " 원문 🙂 "}}}


def en_processor(original, decision="ALLOW"):
    expected = normal_result(original, decision)
    return enforcement.build_adapter_result(
        original_call=original,
        pd_response={**expected["tool_call"], **{name: expected[name] for name in
                     ("decision_id", "evaluation_id", "decision")}})


def en_escalate_processor(original, *, message=None):
    expected = escalate_result(original)
    pd = {**expected["tool_call"], **{name: expected[name] for name in
          ("decision_id", "evaluation_id", "decision", "message")}}
    if message is not None:
        pd["message"] = message
    return enforcement.build_escalate_adapter_result(original_call=original, pd_response=pd)


def transform_result(request):
    return {"tool_call": {name: request[name] for name in IDS},
            "decision_id": " 결정_transform ", "evaluation_id": " 평가_transform ",
            "decision": "TRANSFORM", "directive": "REQUEST_REVISION",
            "transform": {"operation": "TARGETS_REDUCE", "target": "message_ids",
                          "max": 1, "current": 2,
                          "instruction": " Reduce message_ids to 1 or fewer and send again. ",
                          "extra": {"ordered": [2, 1, 2], "text": " 원문 🙂 "}}}


def en_transform_processor(original, *, transform=None):
    expected = transform_result(original)
    pd = {**expected["tool_call"], **{name: expected[name] for name in
          ("decision_id", "evaluation_id", "decision", "transform")}}
    if transform is not None:
        pd["transform"] = transform
    return enforcement.build_transform_adapter_result(original_call=original, pd_response=pd)


def wire_reply(handler, raw, *, status=200, length="auto", content_type="application/json",
               extra_headers=()):
    handler.close_connection = True
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        if length is not None:
            handler.send_header("Content-Length", str(len(raw) if length == "auto" else length))
        handler.send_header("Connection", "close")
        for name, value in extra_headers:
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(raw)
        handler.wfile.flush()
    except OSError:
        pass


class PDEnReceiverContractTests(unittest.TestCase):
    """Actual PD service/resolver -> EN -> Receiver Handler -> Adapter parser.

    OPA outputs/startup are mocked; no processes, sockets, servers or policy
    data files are created. D1 is an existing synthetic evidence fixture with
    matching IDs/tool. This explicit test bridge is NOT M-0.3 -> EV conversion,
    and does not evaluate the command/path arguments or prove regular E2E.
    """

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.socket = stack.enter_context(patch.object(socket, "socket",
            side_effect=AssertionError("network forbidden")))
        self.process = stack.enter_context(patch.object(subprocess, "Popen",
            side_effect=AssertionError("process forbidden")))
        stack.enter_context(patch.dict(sys.modules))
        for name in tuple(sys.modules):
            if name.split(".")[0] in {"adapter", "audit", "resolver", "service", "engine", "enforce", "opa_client"}:
                sys.modules.pop(name, None)
        pd_root = ROOT / "policy-decision"
        stack.enter_context(patch.object(sys, "path", [str(pd_root), *sys.path]))
        self.opa = importlib.import_module("opa_client")
        stack.enter_context(patch.object(self.opa, "version", return_value="synthetic OPA version"))
        stack.enter_context(patch.object(self.opa, "selection_errors", return_value=[]))
        self.write_data = stack.enter_context(patch.object(
            self.opa, "write_data", return_value=Path("/synthetic/no-policy-file-created")))
        self.engine = importlib.import_module("engine")
        self.backend = stack.enter_context(patch.object(self.engine, "run_opa"))
        self.service_module = importlib.import_module("service")
        self.pd_en = importlib.import_module("enforce")
        self.service = self.service_module.DecisionService(self.service_module.Settings())
        fixture_path = pd_root / "tests/fixtures/arsf/gmail_normal.json"
        self.d1_fixture = json.loads(fixture_path.read_text())["steps"][0]
        self.decisions = []

    def tearDown(self):
        self.socket.assert_not_called()
        self.process.assert_not_called()

    def request(self, tool_name):
        arguments = ({"command": "synthetic command data", "workdir": "/synthetic"}
                     if tool_name == "terminal" else {"path": "/synthetic/input.txt", "offset": 2})
        return requests.build_request(session_id="contract-session", call_id="contract-call",
            tool={"origin": "built_in", "tool_name": tool_name}, arguments=arguments,
            data_source="SYNTHETIC")

    def d1(self, original):
        body = copy.deepcopy(self.d1_fixture)
        body["request_id"] = original["request_id"]
        body["policy_evaluation_input"].update(
            evaluation_id="contract-evaluation-" + original["request_id"],
            session_id=original["session_id"], call_id=original["call_id"],
            tool=copy.deepcopy(original["tool"]))
        return body

    def select(self, decision):
        rule = "AUTH-HB-020"
        result = {"rule_id": rule, "status": "NOT_MATCH" if decision == "ALLOW" else "MATCH",
                  "candidate": None if decision == "ALLOW" else decision,
                  "reason_code": "APPROVAL_REQUIRED" if decision == "ESCALATE" else "SYNTHETIC_RULE_RESULT"}
        self.backend.side_effect = None
        self.backend.return_value = {"selection": {"selected": [rule], "errors": []},
            "results": {rule: result}, "families": {rule: "AUTH"}, "bundle_version": "core-0.1.0"}

    def processor(self, original):
        # Deliberate test-only D1 injection: no production conversion exists here.
        out = self.pd_en.decide_and_enforce(self.service, self.d1(original))
        self.decisions.append(out)
        return out["en_result"]

    def receive(self, original, processor):
        # Execute real do_POST/_reply against byte streams, without HTTPServer.
        raw = requests.serialize_request(original)
        handler = object.__new__(receiver._Handler)
        handler.command = "POST"
        handler.path = receiver.PATH
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Content-Length"] = str(len(raw))
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.server = SimpleNamespace(processor=processor, record_receipt=Mock())
        handler.send_response = Mock()
        response_headers = Message()
        handler.send_header = lambda name, value: response_headers.__setitem__(name, value)
        handler.end_headers = Mock()
        receiver._Handler.do_POST(handler)
        handler.server.record_receipt.assert_called_once_with(tuple(original[key] for key in IDS))
        return handler, response_headers

    def parse_reply(self, original, handler, headers):
        handler.send_response.assert_called_once_with(200)
        body = handler.wfile.getvalue()
        response = SimpleNamespace(status=200, headers=headers, read=io.BytesIO(body).read)
        return transport._read_response(response, tuple(original[key] for key in IDS))

    def test_terminal_and_read_file_each_decision_uses_existing_wire_contract(self):
        for tool_name in ("terminal", "read_file"):
            for decision in ("ALLOW", "DENY", "ESCALATE"):
                with self.subTest(tool=tool_name, decision=decision):
                    self.select(decision)
                    self.backend.reset_mock()
                    original = self.request(tool_name)
                    handler, headers = self.receive(original, self.processor)
                    actual = self.parse_reply(original, handler, headers)
                    pd_result = self.decisions[-1]["pd_result"]
                    pd_fields = {"request_id", "session_id", "call_id", "evaluation_id",
                        "decision_id", "evaluation_digest", "decision", "reason_code", "reason",
                        "policy_version", "matched_rule_ids", "policy", "decided_at", "detail"}
                    self.assertEqual(pd_fields | ({"message"} if decision == "ESCALATE" else set()),
                                     set(pd_result))
                    self.assertEqual(decision, pd_result["decision"])
                    self.assertEqual(decision, actual["decision"])
                    self.assertEqual({key: original[key] for key in IDS}, actual["tool_call"])
                    fields = {"tool_call", "decision_id", "evaluation_id", "decision", "directive"}
                    for field in ("decision_id", "evaluation_id"):
                        self.assertEqual(pd_result[field], actual[field])
                    if decision == "ESCALATE":
                        fields.add("message")
                        self.assertEqual(pd_result["message"], actual["message"])
                    self.assertEqual(fields, set(actual))
                    self.assertEqual({"ALLOW": "CONTINUE", "DENY": "BLOCK",
                                      "ESCALATE": "REQUEST_USER_DECISION"}[decision], actual["directive"])
                    self.assertNotIn("pd_result", actual)
                    self.assertNotIn("detail", actual)
                    self.backend.assert_called_once()

    def test_new_common_builder_five_field_allow_deny_are_preserved_by_both_consumers(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                self.select(decision)
                original = self.request("terminal")
                out = self.pd_en.decide_and_enforce(self.service, self.d1(original))
                produced = enforcement.build_adapter_result(original_call=original, pd_response=out["pd_result"])
                before = copy.deepcopy(produced)
                self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision", "directive"}, set(produced))
                self.assertIsNone(receiver._validate_control_result(produced, tuple(original[key] for key in IDS)))
                self.assertEqual(before, transport._parse_policy_response(
                    encode(produced), expected_ids=tuple(original[key] for key in IDS)))
                handler, headers = self.receive(original, lambda request: produced)
                self.assertEqual(before, self.parse_reply(original, handler, headers))
                self.assertTrue(handler.close_connection)
                self.assertEqual(before, produced)

    def test_pd_backend_failure_remains_no_decision_and_receiver_emits_no_deny(self):
        self.backend.side_effect = self.opa.EvaluationUnavailable("DECISION_TIMEOUT", "synthetic failure")
        original = self.request("read_file")
        pd_result = self.service.decide_for_enforcement(self.d1(original))
        self.assertEqual({"request_id", "session_id", "call_id", "evaluation_id", "decision_id",
                          "evaluation_digest", "decision", "error"}, set(pd_result))
        self.assertIsNone(pd_result["decision"])
        self.assertEqual("DECISION_TIMEOUT", pd_result["error"]["code"])
        with self.assertRaises(self.pd_en.DecisionUnavailable) as caught:
            self.pd_en.decide_and_enforce(self.service, self.d1(original))
        self.assertIsInstance(caught.exception, self.pd_en.PDDecisionError)
        self.assertEqual("DECISION_TIMEOUT", caught.exception.code)
        handler, _ = self.receive(original, self.processor)
        handler.send_response.assert_not_called()
        self.assertTrue(handler.close_connection)
        self.assertEqual(b"", handler.wfile.getvalue())
        self.assertEqual([], self.decisions)

    def test_adapter_request_is_not_d1_and_default_receiver_ack_is_not_decision(self):
        original = self.request("terminal")
        result = self.service.decide_for_enforcement(original)
        self.assertIsNone(result["decision"])
        self.assertEqual("INVALID_EVALUATION_INPUT", result["error"]["code"])
        self.backend.assert_not_called()
        handler, headers = self.receive(original, None)
        self.assertTrue(json.loads(handler.wfile.getvalue())["mock_received"])
        with self.assertRaises(transport.PolicyResponseError) as caught:
            self.parse_reply(original, handler, headers)
        self.assertEqual("response_structure", caught.exception.stage)

    def test_pd_http_layer_payload_is_acceptance_only_not_adapter_control(self):
        self.select("ALLOW")
        original = self.request("read_file")
        outcome = self.service.evaluate(self.d1(original))
        self.assertEqual(202, outcome.status)
        self.assertEqual({"request_id", "evaluation_id", "session_id", "call_id", "status"}, set(outcome.body))
        self.assertEqual("ACCEPTED", outcome.body["status"])
        self.assertNotIn("decision", outcome.body)
        self.assertEqual("ALLOW", outcome.result["decision"])
        headers = Message()
        headers["Content-Type"] = "application/json"
        response = SimpleNamespace(status=outcome.status, headers=headers,
                                   read=io.BytesIO(encode(outcome.body)).read)
        with self.assertRaises(transport.PolicyResponseError) as caught:
            transport._read_response(response, tuple(original[key] for key in IDS))
        self.assertEqual("http_rejected", caught.exception.stage)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.request = make_request()
        self.ids = tuple(self.request[name] for name in IDS)

    def parse(self, result):
        return transport._parse_policy_response(encode(result), expected_ids=self.ids)

    def test_both_normal_pairs_preserve_ids_verbatim(self):
        for decision in ("ALLOW", "DENY"):
            result = normal_result(self.request, decision)
            before = copy.deepcopy(result)
            self.assertEqual({"tool_call", "decision_id", "evaluation_id",
                              "decision", "directive"}, set(result))
            for raw in (encode(result), json.dumps(result, ensure_ascii=False).encode("utf-8")):
                parsed = transport._parse_policy_response(raw, expected_ids=self.ids)
                self.assertEqual(before, parsed)
                for field in ("decision_id", "evaluation_id"):
                    self.assertEqual(result[field], parsed[field])
            self.assertEqual(before, result)

    def test_three_and_four_field_allow_deny_results_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            legacy = enforcement.build_allow_deny_result(
                original_call=self.request,
                pd_response={"request_id": self.request["request_id"], "decision": decision})
            valid = normal_result(self.request, decision)
            cases = [legacy, {**legacy, "decision_id": valid["decision_id"]},
                     {**legacy, "evaluation_id": valid["evaluation_id"]}]
            for result in cases:
                before = copy.deepcopy(result)
                with self.subTest(decision=decision, fields=sorted(result)), \
                     self.assertRaises(transport.PolicyResponseError) as caught:
                    self.parse(result)
                self.assertEqual("response_structure", caught.exception.stage)
                self.assertTrue(caught.exception.processing_unknown)
                self.assertEqual(before, result)

    def test_allow_deny_trace_ids_require_nonblank_utf8_strings(self):
        for decision in ("ALLOW", "DENY"):
            for field in ("decision_id", "evaluation_id"):
                for value in (None, True, 1, 1.5, [], {}, "", " \t\n", "\ud800"):
                    result = {**normal_result(self.request, decision), field: value}
                    with self.subTest(decision=decision, field=field, value=repr(value)), \
                         self.assertRaises(transport.PolicyResponseError) as caught:
                        self.parse(result)
                    self.assertEqual("response_structure", caught.exception.stage)
                    self.assertTrue(caught.exception.processing_unknown)

    def test_allow_deny_limit_counts_complete_utf8_response_bytes(self):
        for decision in ("ALLOW", "DENY"):
            result = normal_result(self.request, decision)
            result["decision_id"] = ""
            remaining = transport._MAX_RESPONSE_BYTES - len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
            result["decision_id"] = "가" * (remaining // 3) + "x" * (remaining % 3)
            raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.assertEqual(transport._MAX_RESPONSE_BYTES, len(raw))
            self.assertEqual(result, transport._parse_policy_response(raw, expected_ids=self.ids))
            result["decision_id"] += "x"
            raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
            with self.subTest(decision=decision), self.assertRaises(transport.PolicyResponseError) as caught:
                transport._parse_policy_response(raw, expected_ids=self.ids)
            self.assertEqual("response_structure", caught.exception.stage)

    def test_transform_preserves_exact_six_fields_and_literal_or_escaped_unicode(self):
        result = transform_result(self.request)
        before = copy.deepcopy(result)
        self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision",
                          "directive", "transform"}, set(result))
        for raw in (encode(result), json.dumps(result, ensure_ascii=False).encode("utf-8")):
            self.assertEqual(before, transport._parse_policy_response(raw, expected_ids=self.ids))
        self.assertEqual(before, result)

    def test_transform_en_boundaries_optional_fields_and_extras_are_accepted(self):
        base = transform_result(self.request)["transform"]
        payloads = [base,
            {key: value for key, value in base.items() if key != "current"},
            {**base, "target": None, "current": None},
            {**base, "target": "", "max": 0.0, "current": 1.0, "instruction": " \t\n"},
            {**base, "target": " \t", "max": 1.0, "current": 0.0},
            {**base, "max": 10 ** 100, "current": 0, "message": None,
             "future": {"nested": [None, True, 1.5, "z", "a", "z"]}},
        ]
        for index, payload in enumerate(payloads):
            with self.subTest(case=index):
                produced = en_transform_processor(self.request, transform=payload)
                before = copy.deepcopy(produced)
                receiver._validate_control_result(produced, self.ids)
                parsed = self.parse(produced)
                self.assertEqual(before, parsed)
                self.assertEqual(before, produced)
                for field in ("max", "current"):
                    if field in payload:
                        self.assertIs(type(payload[field]), type(parsed["transform"][field]))

    def test_transform_each_call_id_mismatch_is_rejected(self):
        for name in IDS:
            result = transform_result(self.request)
            result["tool_call"][name] += "different"
            with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("id_mismatch", caught.exception.stage)
            self.assertEqual(name, caught.exception.field)
            self.assertTrue(caught.exception.processing_unknown)

    def test_transform_missing_fields_invalid_ids_and_mixed_payloads_are_rejected(self):
        cases = []
        for field in transform_result(self.request):
            result = transform_result(self.request)
            del result[field]
            cases.append(result)
        for field in IDS:
            result = transform_result(self.request)
            del result["tool_call"][field]
            cases.append(result)
        for field in (*IDS, "decision_id", "evaluation_id"):
            for value in (None, True, 1, [], {}, "", " \t\n", "\ud800"):
                result = transform_result(self.request)
                (result["tool_call"] if field in IDS else result)[field] = value
                cases.append(result)
        for field in ("message", "error", "failure", "extra", "reason_code", "policy", "detail"):
            cases.append({**transform_result(self.request), field: None})
        result = transform_result(self.request)
        result["tool_call"]["extra"] = None
        cases.append(result)
        cases.append({**transform_result(self.request), "tool_call": []})
        for index, result in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("response_structure", caught.exception.stage)
            self.assertTrue(caught.exception.processing_unknown)

    def test_transform_wrong_decision_directive_pairs_are_rejected(self):
        pairs = [("TRANSFORM", value) for value in
                 ("CONTINUE", "BLOCK", "REQUEST_USER_DECISION", "request_revision", "", None, True, [])]
        pairs += [(decision, "REQUEST_REVISION") for decision in
                  ("ALLOW", "DENY", "ESCALATE", "transform", None, True, [])]
        for decision, directive in pairs:
            result = {**transform_result(self.request), "decision": decision, "directive": directive}
            with self.subTest(decision=decision, directive=directive), \
                 self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("response_structure", caught.exception.stage)

    def test_transform_missing_or_invalid_payload_fields_are_rejected(self):
        cases = [{**transform_result(self.request), "transform": value}
                 for value in (None, {}, [], True, 1, "transform")]
        for field in ("operation", "target", "max", "instruction"):
            result = transform_result(self.request)
            del result["transform"][field]
            cases.append(result)
        invalid = {
            "operation": (None, True, 1, [], {}, "", "targets_reduce", "LIMIT_REDUCE"),
            "target": (True, 1, [], {}),
            "max": (None, True, False, "1", [], {}, -1, -0.5, 0.5,
                    float("inf"), float("-inf"), float("nan")),
            "current": (True, False, "1", [], {}, -1, -0.5, 0.5,
                        float("inf"), float("-inf"), float("nan")),
            "instruction": (None, True, 1, [], {}, ""),
        }
        for field, values in invalid.items():
            for value in values:
                result = transform_result(self.request)
                result["transform"][field] = value
                cases.append(result)
        for index, result in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("response_structure", caught.exception.stage)

    def test_transform_json_integrity_utf8_and_nested_extras_are_checked(self):
        valid = encode(transform_result(self.request))
        cases = [b"\xff", valid + b" trailing",
                 valid.replace(b'"transform": {', b'"transform": {"operation":"duplicate",'),
                 valid.replace(b'"extra": {', b'"extra": {"text":"duplicate",')]
        cases.extend(valid.replace(b'"ordered": [2, 1, 2]', b'"ordered": [' + number + b']')
                     for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"))
        for field in ("target", "instruction", "extra", "\ud800"):
            result = transform_result(self.request)
            result["transform"][field] = {"nested": ["\ud800"]} if field == "extra" else "\ud800"
            cases.append(encode(result))
        for index, raw in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError) as caught:
                transport._parse_policy_response(raw, expected_ids=self.ids)
            self.assertEqual("response_structure", caught.exception.stage)

    def test_transform_limit_counts_complete_utf8_response_bytes(self):
        result = transform_result(self.request)
        result["transform"]["extra"] = ""
        size = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        remaining = transport._MAX_RESPONSE_BYTES - size
        result["transform"]["extra"] = "가" * (remaining // 3) + "x" * (remaining % 3)
        raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.assertEqual(transport._MAX_RESPONSE_BYTES, len(raw))
        self.assertEqual(result, transport._parse_policy_response(raw, expected_ids=self.ids))
        result["transform"]["extra"] += "x"
        raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
        with self.assertRaises(transport.PolicyResponseError):
            transport._parse_policy_response(raw, expected_ids=self.ids)

    def test_transform_validation_failure_does_not_expose_instruction(self):
        result = transform_result(self.request)
        secret = "SYNTHETIC_TRANSFORM_MUST_NOT_ESCAPE"
        result["transform"].update(instruction=secret, extra={"private": secret, "bad": "\ud800"})
        output, logs = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(logs)
        logging.getLogger().addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output), \
                 self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("response_structure", caught.exception.stage)
            self.assertNotIn(secret, "".join(traceback.format_exception(caught.exception)))
            self.assertEqual("", output.getvalue())
            self.assertEqual("", logs.getvalue())
        finally:
            logging.getLogger().removeHandler(handler)

    def test_escalate_preserves_exact_six_fields_message_order_and_extras(self):
        result = escalate_result(self.request)
        before = copy.deepcopy(result)
        self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision",
                          "directive", "message"}, set(result))
        # Exercise both literal UTF-8 and JSON-escaped Unicode on the wire.
        for raw in (encode(result), json.dumps(result, ensure_ascii=False).encode("utf-8")):
            parsed = transport._parse_policy_response(raw, expected_ids=self.ids)
            self.assertEqual(before, parsed)
            self.assertEqual("ESCALATE", parsed["decision"])
            self.assertEqual("REQUEST_USER_DECISION", parsed["directive"])
        self.assertEqual(before, result)

    def test_real_en_escalate_result_is_accepted(self):
        expected = escalate_result(self.request)
        pd = {**expected["tool_call"], **{name: expected[name] for name in
              ("decision_id", "evaluation_id", "decision", "message")}}
        produced = enforcement.build_escalate_adapter_result(
            original_call=self.request, pd_response=pd)
        self.assertEqual(expected, self.parse(produced))

    def test_escalate_wrong_pairs_and_decision_types_are_rejected(self):
        pairs = [("ESCALATE", value) for value in
                 ("CONTINUE", "BLOCK", "REQUEST_REVISION", "request_user_decision", "", None, True, [])]
        pairs += [(decision, "REQUEST_USER_DECISION") for decision in
                  ("ALLOW", "DENY", "TRANSFORM", "escalate", None, True, [])]
        pairs += [("ALLOW", "CONTINUE"), ("DENY", "BLOCK")]
        for index, (decision, directive) in enumerate(pairs):
            result = {**escalate_result(self.request), "decision": decision, "directive": directive}
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("response_structure", caught.exception.stage)

    def test_escalate_each_call_id_mismatch_is_rejected(self):
        for name in IDS:
            result = escalate_result(self.request)
            result["tool_call"][name] += "different"
            with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("id_mismatch", caught.exception.stage)
            self.assertEqual(name, caught.exception.field)
            self.assertTrue(caught.exception.processing_unknown)

    def test_escalate_missing_fields_and_invalid_call_ids_are_rejected(self):
        for field in escalate_result(self.request):
            result = escalate_result(self.request)
            del result[field]
            with self.subTest(missing=field), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)
        for field in IDS:
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                result = escalate_result(self.request)
                result["tool_call"][field] = value
                with self.subTest(field=field), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)
            result = escalate_result(self.request)
            del result["tool_call"][field]
            with self.subTest(missing_id=field), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_escalate_invalid_trace_ids_are_rejected(self):
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, [], {}, "", " \t\n", "\ud800"):
                result = {**escalate_result(self.request), field: value}
                with self.subTest(field=field), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)

    def test_escalate_invalid_message_objects_and_titles_are_rejected(self):
        for message in (None, True, "text", [], 1):
            result = {**escalate_result(self.request), "message": message}
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)
        result = escalate_result(self.request)
        del result["message"]["title"]
        with self.assertRaises(transport.PolicyResponseError):
            self.parse(result)
        for title in (None, True, 1, [], {}, ""):
            result = escalate_result(self.request)
            result["message"]["title"] = title
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_escalate_invalid_message_arrays_and_items_are_rejected(self):
        for field in ("risks", "unchecked"):
            result = escalate_result(self.request)
            del result["message"][field]
            with self.subTest(missing=field), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)
            for value in (None, True, 1, "text", {}, [""], [None], [True], [1], [[]], [{}]):
                result = escalate_result(self.request)
                result["message"][field] = value
                with self.subTest(field=field), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)
        result = escalate_result(self.request)
        result["message"].update(risks=[], unchecked=[])
        with self.assertRaises(transport.PolicyResponseError):
            self.parse(result)

    def test_escalate_one_empty_array_and_whitespace_text_are_preserved(self):
        for empty_field in ("risks", "unchecked"):
            result = escalate_result(self.request)
            result["message"] = {"title": " \t", "risks": [" "], "unchecked": ["\n"]}
            result["message"][empty_field] = []
            self.assertEqual(result, self.parse(result))

    def test_escalate_extra_top_level_and_mixed_payloads_are_rejected(self):
        for field in ("extra", "transform", "failure", "error", "reason_code", "policy", "detail"):
            result = {**escalate_result(self.request), field: None}
            with self.subTest(field=field), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)
        result = escalate_result(self.request)
        result["tool_call"]["extra"] = None
        with self.assertRaises(transport.PolicyResponseError):
            self.parse(result)
        for decision in ("ALLOW", "DENY"):
            for field, payload in (("message", escalate_result(self.request)["message"]),
                                   ("transform", transform_result(self.request)["transform"])):
                result = {**normal_result(self.request, decision), field: payload}
                with self.subTest(decision=decision, extra=field), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)

    def test_escalate_json_integrity_and_size_limits_are_enforced(self):
        valid = encode(escalate_result(self.request))
        cases = [b"\xff", valid + b" trailing",
                 valid.replace(b'"message": {', b'"message": {"title":"duplicate",'),
                 valid.replace(b'"extra": {', b'"extra": {"text":"duplicate",')]
        cases.extend(valid.replace(b'"ordered": [2, 1]', b'"ordered": [' + number + b']')
                     for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"))
        oversized = escalate_result(self.request)
        oversized["message"]["extra"] = "x" * transport._MAX_RESPONSE_BYTES
        cases.append(encode(oversized))
        for index, raw in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError):
                transport._parse_policy_response(raw, expected_ids=self.ids)

    def test_escalate_escaped_invalid_unicode_in_message_is_rejected(self):
        for field in ("title", "risks", "unchecked", "extra"):
            result = escalate_result(self.request)
            value = "\ud800"
            if field in ("risks", "unchecked"):
                value = [value]
            elif field == "extra":
                value = {"nested": [value]}
            result["message"][field] = value
            with self.subTest(field=field), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)
        result = escalate_result(self.request)
        result["message"]["\ud800"] = "extra key"
        with self.assertRaises(transport.PolicyResponseError):
            self.parse(result)

    def test_escalate_sensitive_message_is_not_logged_or_exposed_on_failure(self):
        secret = "SYNTHETIC_MESSAGE_MUST_NOT_ESCAPE"
        output, logs = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(logs)
        logging.getLogger().addHandler(handler)
        try:
            for bad_message in (False, True):
                result = escalate_result(self.request)
                result["message"].update(title=secret, risks=[secret], extra={"private": secret})
                if bad_message:
                    result["message"]["unchecked"] = [""]
                else:
                    result["directive"] = "CONTINUE"
                with redirect_stdout(output), redirect_stderr(output):
                    with self.assertRaises(transport.PolicyResponseError) as caught:
                        self.parse(result)
                error = caught.exception
                self.assertEqual("response_structure", error.stage)
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            self.assertEqual("", output.getvalue())
            self.assertEqual("", logs.getvalue())
        finally:
            logging.getLogger().removeHandler(handler)

    def test_parsed_escalate_is_still_blocked_by_terminal_and_mcp_hooks(self):
        # Real helpers and parser, synthetic identities only; no Hermes or I/O.
        allow = importlib.import_module("ctrlai_adapter.allow_hook")
        parsed = []

        def sender(request, **kwargs):
            result = transport._parse_policy_response(
                encode(escalate_result(request)), expected_ids=tuple(request[name] for name in IDS))
            parsed.append(result)
            return result

        with patch.object(allow, "send_policy_request", side_effect=sender) as send, \
             patch.object(allow, "observe_loaded_terminal_identity", return_value=
                          allow.TerminalIdentityObservation(True, "synthetic")), \
             patch.object(allow, "observe_registered_mcp_identity", return_value=
                          allow.MCPIdentityObservation(True, "synthetic", "mcp_fixture",
                                                       "fixture_server", "fixture_tool", "fixture_scope")), \
             patch.object(socket, "socket", side_effect=AssertionError("network forbidden")), \
             patch.object(subprocess, "Popen", side_effect=AssertionError("process forbidden")):
            common = {"session_id": self.request["session_id"],
                      "tool_call_id": self.request["call_id"], "port": 12345}
            terminal = allow.run_terminal_allow(tool_name="terminal", args={"command": "pwd"}, **common)
            mcp = allow.run_mcp_allow(registry_name="mcp_fixture", args={}, **common)
        self.assertEqual(2, send.call_count)
        self.assertEqual(["ESCALATE", "ESCALATE"], [result["decision"] for result in parsed])
        for result in (terminal, mcp):
            self.assertEqual({"action": "block",
                              "message": "CONTRULER policy check did not permit continuation."}, result)

    def test_each_id_mismatch_is_rejected(self):
        for name in IDS:
            result = normal_result(self.request)
            result["tool_call"][name] += "different"
            with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("id_mismatch", caught.exception.stage)
            self.assertEqual(name, caught.exception.field)

    def test_missing_extra_fields_and_nonobjects_are_rejected(self):
        cases = [None, [], True, "ALLOW"]
        for field in ("tool_call", "decision_id", "evaluation_id", "decision", "directive"):
            result = normal_result(self.request)
            del result[field]
            cases.append(result)
        for field in IDS:
            result = normal_result(self.request)
            del result["tool_call"][field]
            cases.append(result)
        result = normal_result(self.request)
        result["tool_call"]["extra"] = "fixture"
        cases.extend((result, {**normal_result(self.request), "extra": None},
                      {**normal_result(self.request), "tool_call": []}))
        for index, result in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_invalid_id_types_blanks_and_surrogates_are_rejected(self):
        for name in IDS:
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                result = normal_result(self.request)
                result["tool_call"][name] = value
                with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)

    def test_invalid_decisions_types_and_contradictory_pairs_are_rejected(self):
        for decision, directive in (("ALLOW", "BLOCK"), ("DENY", "CONTINUE"),
                                    ("allow", "CONTINUE"), ("ESCALATE", "BLOCK"),
                                    ("TRANSFORM", "CONTINUE"), (None, "CONTINUE"),
                                    ([], "CONTINUE"), ("ALLOW", True)):
            result = {**normal_result(self.request), "decision": decision, "directive": directive}
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_ack_accepted_and_failure_are_not_normal_results(self):
        ids = normal_result(self.request)["tool_call"]
        cases = ({"mock_received": True, **ids}, {"status": "ACCEPTED", **ids},
                 {"tool_call": ids, "failure": {"decision": "ALLOW"}},
                 {**normal_result(self.request), "failure": None})
        for result in cases:
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_invalid_json_utf8_duplicate_keys_and_nonfinite_numbers(self):
        valid = encode(normal_result(self.request))
        cases = [b"", b"{", b"null", b"[]", b"\xff", valid + b" trailing",
                 valid.replace(b'"decision": "ALLOW"', b'"decision":"ALLOW","decision":"DENY"'),
                 valid.replace(b'"tool_call": {', b'"tool_call": {"call_id":"duplicate",')]
        for field in (b'"decision_id":', b'"evaluation_id":'):
            cases.append(valid.replace(field, field + b'"duplicate",' + field))
        cases.extend(valid.replace(b'"decision": "ALLOW"', b'"decision":' + number)
                     for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"))
        for index, raw in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError):
                transport._parse_policy_response(raw, expected_ids=self.ids)

    def test_oversized_parser_input_is_rejected(self):
        with self.assertRaises(transport.PolicyResponseError):
            transport._parse_policy_response(b" " * (transport._MAX_RESPONSE_BYTES + 1),
                                             expected_ids=self.ids)

    def test_response_values_do_not_appear_in_error_or_formatted_exception(self):
        secret = "SYNTHETIC_RESPONSE_VALUE_MUST_NOT_ESCAPE"
        for result in ({**normal_result(self.request), "decision": secret},
                       {"failure": {"message": secret}}):
            try:
                self.parse(result)
            except transport.PolicyResponseError as error:
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            else:
                self.fail("invalid response accepted")


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.connections = []
        owner = self

        class TrackedConnection(HTTPConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.responses = []
                owner.connections.append(self)

            def getresponse(self):
                response = super().getresponse()
                self.responses.append(response)
                return response

        connection_patch = patch.object(transport, "HTTPConnection", TrackedConnection)
        connection_patch.start()
        self.addCleanup(connection_patch.stop)
        self.addCleanup(self.check_closed)

    def check_closed(self):
        for connection in self.connections:
            self.assertIsNone(connection.sock)
            for response in connection.responses:
                self.assertTrue(response.isclosed())

    @contextmanager
    def server(self, reply=None, *, processor=en_processor):
        with patch.object(receiver._Handler, "_reply", reply or REPLY):
            with receiver.running_receiver(processor=processor) as server:
                yield server
            self.assertEqual(0, server.error_count)
            self.assertFalse(server.serving_thread.is_alive())
            self.assertEqual(-1, server.fileno())

    def failure(self, stage, request, server, **kwargs):
        with self.assertRaises(transport.PolicyResponseError) as caught:
            transport.send_policy_request(request, port=server.server_port, **kwargs)
        self.assertEqual(stage, caught.exception.stage)
        self.assertTrue(caught.exception.processing_unknown)
        return caught.exception

    def test_real_en_allow_and_deny_round_trip(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                request = make_request()
                request["request_id"] = " request_" + decision + " "
                before = copy.deepcopy(request)
                expected = normal_result(request, decision)
                pd_response = {**expected["tool_call"], **{name: expected[name] for name in
                               ("decision_id", "evaluation_id", "decision")}}
                produced = []

                def processor(original):
                    result = enforcement.build_adapter_result(
                        original_call=original, pd_response=pd_response)
                    produced.append(copy.deepcopy(result))
                    return result

                with patch.object(enforcement, "build_adapter_result",
                                  wraps=enforcement.build_adapter_result) as actual_en:
                    with self.server(processor=processor) as server:
                        result = transport.send_policy_request(request, port=server.server_port)
                        self.assertEqual((1, tuple(request[name] for name in IDS)), server.receipt_snapshot())
                    actual_en.assert_called_once_with(original_call=before, pd_response=pd_response)
                self.assertEqual(produced[0], result)
                self.assertEqual(normal_result(request, decision), result)
                self.assertEqual(before, request)

    def test_three_and_four_field_allow_deny_wire_results_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for missing in (("decision_id", "evaluation_id"), ("decision_id",), ("evaluation_id",)):
                def changed(handler, status, body):
                    result = {key: value for key, value in body.items() if key not in missing}
                    wire_reply(handler, encode(result), status=status)

                with self.subTest(decision=decision, missing=missing), \
                     self.server(changed, processor=lambda original: en_processor(original, decision)) as server:
                    self.failure("response_structure", make_request(), server)

    def test_real_en_transform_passes_receiver_and_transport_over_http(self):
        produced = []

        def processor(original):
            result = en_transform_processor(original)
            produced.append((result, copy.deepcopy(result)))
            return result

        request = make_request()
        before = copy.deepcopy(request)
        with self.server(processor=processor) as server:
            result = transport.send_policy_request(request, port=server.server_port)
            self.assertEqual((1, tuple(request[name] for name in IDS)), server.receipt_snapshot())
        self.assertEqual(transform_result(before), result)
        self.assertEqual(produced[0][1], result)
        self.assertEqual(produced[0][1], produced[0][0])
        self.assertEqual(before, request)

    def test_transform_wire_status_content_type_ids_and_invalid_payload(self):
        # Corrupt only the wire reply, after the actual EN and Receiver checks.
        cases = [(202, "application/json", None, False, "http_rejected"),
                 (200, "text/plain", None, False, "response_structure"),
                 (200, "application/json; charset=latin-1", None, False, "response_structure"),
                 (200, "application/json", None, True, "response_structure")]
        cases += [(200, "application/json", name, False, "id_mismatch") for name in IDS]
        for status, content_type, mismatch, bad_payload, stage in cases:
            def injected(handler, _status, body):
                if mismatch is not None:
                    body["tool_call"][mismatch] += "different"
                if bad_payload:
                    body["transform"]["max"] = True
                wire_reply(handler, encode(body), status=status, content_type=content_type)

            before = len(self.connections)
            with self.subTest(status=status, field=mismatch, bad_payload=bad_payload), \
                 self.server(injected, processor=en_transform_processor) as server:
                error = self.failure(stage, make_request(), server)
                if mismatch is not None:
                    self.assertEqual(mismatch, error.field)
            self.assertEqual(before + 1, len(self.connections))

    def test_transform_http_size_limit_matches_receiver_utf8_bytes(self):
        request = make_request()
        result = en_transform_processor(request)
        result["transform"]["extra"] = ""
        remaining = transport._MAX_RESPONSE_BYTES - len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        result["transform"]["extra"] = "가" * (remaining // 3) + "x" * (remaining % 3)
        with self.server(processor=lambda original: result) as server:
            self.assertEqual(result, transport.send_policy_request(request, port=server.server_port))

        def oversized(handler, status, body):
            body["transform"]["extra"] += "x"
            REPLY(handler, status, body)

        with self.server(oversized, processor=lambda original: result) as server:
            self.failure("response_structure", request, server)

    def test_consecutive_transform_and_existing_decisions_keep_results_separate(self):
        decisions = ("TRANSFORM", "ALLOW", "ESCALATE", "DENY", "TRANSFORM")
        pending = iter(decisions)

        def processor(original):
            decision = next(pending)
            if decision == "TRANSFORM":
                payload = transform_result(original)["transform"]
                payload["extra"] = {name: original[name] for name in IDS}
                return en_transform_processor(original, transform=payload)
            if decision == "ESCALATE":
                return en_escalate_processor(original)
            return en_processor(original, decision)

        with self.server(processor=processor) as server:
            for index, decision in enumerate(decisions):
                request = make_request(call="call_" + str(index), session="session_" + str(index))
                result = transport.send_policy_request(request, port=server.server_port)
                self.assertEqual(decision, result["decision"])
                self.assertEqual({name: request[name] for name in IDS}, result["tool_call"])
                if decision == "TRANSFORM":
                    self.assertEqual(result["tool_call"], result["transform"]["extra"])
            self.assertEqual(len(decisions), server.receipt_snapshot()[0])

    def test_injected_en_escalate_wire_response_is_preserved(self):
        # Inject at the wire seam, bypassing Receiver control-result validation.
        # Normal processor-path integration is tested separately below.
        produced = []

        def injected(handler, status, body):
            expected = escalate_result(body["tool_call"])
            pd = {**expected["tool_call"], **{name: expected[name] for name in
                  ("decision_id", "evaluation_id", "decision", "message")}}
            result = enforcement.build_escalate_adapter_result(
                original_call=body["tool_call"], pd_response=pd)
            produced.append(result)
            REPLY(handler, status, result)

        request = make_request()
        before = copy.deepcopy(request)
        with self.server(injected) as server:
            result = transport.send_policy_request(request, port=server.server_port)
            self.assertEqual((1, tuple(request[name] for name in IDS)), server.receipt_snapshot())
        self.assertEqual([escalate_result(before)], produced)
        self.assertEqual(produced[0], result)
        self.assertEqual(before, request)

    def test_escalate_wire_status_content_type_and_id_checks_are_preserved(self):
        cases = [(202, "application/json", None, "http_rejected"),
                 (200, "text/plain", None, "response_structure")]
        cases += [(200, "application/json", name, "id_mismatch") for name in IDS]
        for status, content_type, mismatch, stage in cases:
            def injected(handler, _status, body):
                result = escalate_result(body["tool_call"])
                if mismatch is not None:
                    result["tool_call"][mismatch] += "different"
                wire_reply(handler, encode(result), status=status, content_type=content_type)

            with self.subTest(status=status, field=mismatch), self.server(injected) as server:
                error = self.failure(stage, make_request(), server)
                if mismatch is not None:
                    self.assertEqual(mismatch, error.field)

    def test_real_en_escalate_passes_receiver_validation_and_adapter_over_http(self):
        produced = []

        def processor(original):
            result = en_escalate_processor(original)
            produced.append((result, copy.deepcopy(result)))
            return result

        # No reply injection or validation replacement: exercise the actual
        # Receiver processor -> validation -> HTTP response -> Adapter parser.
        request = make_request()
        before = copy.deepcopy(request)
        with receiver.running_receiver(processor=processor) as server:
            result = transport.send_policy_request(request, port=server.server_port)
            self.assertEqual((1, tuple(request[name] for name in IDS)), server.receipt_snapshot())
        self.assertEqual(escalate_result(before), result)
        self.assertEqual(produced[0][1], result)
        self.assertEqual(produced[0][1], produced[0][0])
        self.assertEqual(before, request)
        self.assertEqual(0, server.error_count)

    def test_real_receiver_rejects_invalid_escalate_before_http_success(self):
        changes = [lambda result, name=name:
                   {**result, "tool_call": {**result["tool_call"], name: "other"}} for name in IDS]
        changes += [
            lambda result: {**result, "directive": "CONTINUE"},
            lambda result: {key: value for key, value in result.items() if key != "evaluation_id"},
            lambda result: {**result, "decision_id": True},
            lambda result: {**result, "message": {"title": "text", "risks": [], "unchecked": []}},
            lambda result: {**result, "transform": {}},
            lambda result: {**result, "message": {**result["message"], "extra": {"bad": ("tuple",)}}},
        ]
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                with receiver.running_receiver(processor=lambda original:
                                               change(en_escalate_processor(original))) as server:
                    self.failure("response_lost", make_request(), server)
                self.assertEqual(0, server.error_count)

    def test_real_escalate_http_limit_matches_adapter_utf8_byte_limit(self):
        # Pin the current development wire limit, independently of either
        # module's constant, including the complete envelope and UTF-8 bytes.
        oversized = False
        produced = []

        def processor(original):
            expected = escalate_result(original)
            expected["message"]["extra"] = ""
            remaining = 16 * 1024 - len(json.dumps(expected, ensure_ascii=False).encode("utf-8"))
            expected["message"]["extra"] = "가" * (remaining // 3) + "x" * (remaining % 3)
            if oversized:
                expected["message"]["extra"] += "x"
            result = en_escalate_processor(original, message=expected["message"])
            produced.append(copy.deepcopy(result))
            return result

        with receiver.running_receiver(processor=processor) as server:
            request = make_request(call="boundary_call")
            result = transport.send_policy_request(request, port=server.server_port)
            self.assertEqual("ESCALATE", result["decision"])
            self.assertEqual(produced[0], result)
            oversized = True
            self.failure("response_lost", make_request(call="oversized_call"), server)
        self.assertEqual([16 * 1024, 16 * 1024 + 1],
                         [len(json.dumps(item, ensure_ascii=False).encode("utf-8")) for item in produced])
        self.assertEqual(0, server.error_count)

    def test_real_escalate_consecutive_calls_keep_payloads_and_ids_separate(self):
        def processor(original):
            expected = escalate_result(original)
            expected["message"]["extra"] = {name: original[name] for name in IDS}
            return en_escalate_processor(original, message=expected["message"])

        results = []
        with receiver.running_receiver(processor=processor) as server:
            for index in range(3):
                request = make_request(call="call_" + str(index), session="session_" + str(index))
                result = transport.send_policy_request(request, port=server.server_port)
                self.assertEqual(processor(request), result)
                self.assertEqual({name: request[name] for name in IDS}, result["tool_call"])
                self.assertEqual(result["tool_call"], result["message"]["extra"])
                results.append(result)
            self.assertEqual(3, server.receipt_snapshot()[0])
        self.assertEqual(3, len({result["tool_call"]["request_id"] for result in results}))
        self.assertEqual(0, server.error_count)

    def test_other_call_result_is_not_reused(self):
        with self.server() as server:
            first = transport.send_policy_request(make_request(call="call_a"), port=server.server_port)

            def stale(handler, status, body):
                REPLY(handler, status, first)

            with patch.object(receiver._Handler, "_reply", stale):
                self.failure("id_mismatch", make_request(call="call_b"), server)
                self.failure("id_mismatch", make_request(call="call_a", session="other_session"), server)

    def test_each_wire_id_mismatch_is_rejected_after_real_en_validation(self):
        for name in IDS:
            def changed(handler, status, body):
                result = {**body, "tool_call": {**body["tool_call"], name: "other_fixture"}}
                REPLY(handler, status, result)

            with self.subTest(field=name), self.server(changed) as server:
                error = self.failure("id_mismatch", make_request(), server)
                self.assertEqual(name, error.field)

    def test_mutation_after_serialization_keeps_sent_snapshot(self):
        request = make_request()
        before = copy.deepcopy(request)

        def mutate(handler, status, body):
            for name in IDS:
                request[name] = "changed_after_send"
            REPLY(handler, status, body)

        with self.server(mutate) as server:
            result = transport.send_policy_request(request, port=server.server_port)
        self.assertEqual(normal_result(before), result)
        self.assertNotEqual(before, request)

    def test_default_mock_ack_is_rejected(self):
        with self.server(processor=None) as server:
            self.failure("response_structure", make_request(), server)

    def test_202_and_other_statuses_are_rejected_without_redirect_or_retry(self):
        for code in (202, 201, 204, 307, 400, 503):
            def changed(handler, status, body):
                wire_reply(handler, encode(body), status=code,
                           extra_headers=(("Location", "http://192.0.2.1/never-follow"),))

            before = len(self.connections)
            with self.subTest(status=code), self.server(changed) as server:
                error = self.failure("http_rejected", make_request(), server)
                self.assertEqual(code, error.http_status)
            self.assertEqual(before + 1, len(self.connections))

    def test_failure_and_mixed_results_over_200_are_rejected(self):
        for mixed in (False, True):
            def changed(handler, status, body):
                failure = {"failure": {"decision": "ALLOW", "unconfirmed_stage": "fixture"}}
                REPLY(handler, status, {**body, **failure} if mixed else failure)

            with self.server(changed) as server:
                self.failure("response_structure", make_request(), server)

    def test_invalid_json_over_http_is_rejected(self):
        for raw in (b"{", b"\xff", b'{"decision":"ALLOW","decision":"ALLOW"}'):
            def changed(handler, status, body):
                wire_reply(handler, raw)

            with self.server(changed) as server:
                self.failure("response_structure", make_request(), server)

    def test_pd_error_and_id_link_error_close_without_normal_result(self):
        for bad_id in (False, True):
            def processor(original):
                pd = ({"request_id": "different_fixture", "decision": "ALLOW"} if bad_id else
                      {"request_id": original["request_id"], "decision": None,
                       "error": {"code": "SYNTHETIC_PD_FAILURE"}})
                return enforcement.build_allow_deny_result(original_call=original, pd_response=pd)

            with self.server(processor=processor) as server:
                self.failure("response_lost", make_request(), server)

    def test_header_and_body_timeouts_are_not_retried(self):
        for send_headers in (False, True):
            release = threading.Event()

            def delayed(handler, status, body):
                if send_headers:
                    raw = encode(body)
                    wire_reply(handler, raw[:1], length=len(raw))
                release.wait(1.0)
                handler.close_connection = True

            before = len(self.connections)
            with self.server(delayed) as server:
                try:
                    self.failure("response_timeout", make_request(), server, timeout=0.02)
                finally:
                    release.set()
            self.assertEqual(before + 1, len(self.connections))

    def test_truncated_oversized_and_bad_framing_responses_are_rejected(self):
        cases = (
            ("response_lost", lambda h, b: wire_reply(h, encode(b)[:-1], length=len(encode(b)))),
            ("response_structure", lambda h, b: wire_reply(h, b" " * (transport._MAX_RESPONSE_BYTES + 1))),
            ("response_structure", lambda h, b: wire_reply(h, b" " * (transport._MAX_RESPONSE_BYTES + 1), length=None)),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), length=-1)),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), extra_headers=(("Content-Length", "1"),))),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), extra_headers=(("Transfer-Encoding", "chunked"),))),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), content_type="text/plain")),
        )
        for stage, writer in cases:
            def changed(handler, status, body):
                writer(handler, body)

            with self.server(changed) as server:
                self.failure(stage, make_request(), server)

    def test_chunked_and_close_delimited_valid_results(self):
        for chunked in (False, True):
            def changed(handler, status, body):
                raw = encode(body)
                if chunked:
                    raw = f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n"
                wire_reply(handler, raw, length=None,
                           extra_headers=(("Transfer-Encoding", "chunked"),) if chunked else ())

            request = make_request()
            with self.server(changed) as server:
                self.assertEqual(normal_result(request),
                                 transport.send_policy_request(request, port=server.server_port))

    def test_connect_and_send_failures_are_safe_and_not_retried(self):
        for method, stage, unknown in (("connect", "connect_failed", False),
                                       ("request", "send_failed", True)):
            with patch.object(transport.HTTPConnection, method,
                              side_effect=OSError("SYNTHETIC_NETWORK_DETAIL")) as operation:
                with self.server() as server:
                    with self.assertRaises(transport.PolicyResponseError) as caught:
                        transport.send_policy_request(make_request(), port=server.server_port)
                operation.assert_called_once()
            self.assertEqual(stage, caught.exception.stage)
            self.assertIs(unknown, caught.exception.processing_unknown)
            self.assertNotIn("SYNTHETIC_NETWORK_DETAIL", str(caught.exception))

    def test_configuration_and_invalid_request_fail_before_connection(self):
        cases = ({"host": "localhost"}, {"host": "0.0.0.0"}, {"port": True}, {"port": 0},
                 {"port": 65536}, {"timeout": 0}, {"timeout": None},
                 {"timeout": float("nan")}, {"timeout": float("inf")}, {"timeout": 10 ** 999})
        with patch.object(transport, "HTTPConnection", side_effect=AssertionError("no connection")):
            for options in cases:
                with self.assertRaises(transport.PolicyResponseError):
                    transport.send_policy_request(make_request(), **{"port": 1, **options})
            request = make_request()
            del request["call_id"]
            with self.assertRaises(transport.PolicyResponseError) as caught:
                transport.send_policy_request(request, port=1)
            self.assertEqual("request", caught.exception.stage)
            self.assertFalse(caught.exception.processing_unknown)

    def test_proxy_environment_cannot_redirect_destination(self):
        request = make_request()
        with patch.dict(os.environ, {"HTTP_PROXY": "http://192.0.2.1:1", "http_proxy": "http://192.0.2.1:1"}):
            with self.server() as server:
                self.assertEqual(normal_result(request),
                                 transport.send_policy_request(request, port=server.server_port))
        self.assertEqual("127.0.0.1", self.connections[0].host)

    def test_error_body_and_network_exception_are_not_logged_or_exposed(self):
        secret = "SYNTHETIC_SERVER_DETAIL_MUST_NOT_ESCAPE"
        output, logs = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(logs)
        logging.getLogger().addHandler(handler)
        try:
            def changed(h, status, body):
                wire_reply(h, encode({"failure": {"message": secret}}), status=503)

            with redirect_stdout(output), redirect_stderr(output):
                with self.server(changed) as server:
                    error = self.failure("http_rejected", make_request(), server)
                with patch.object(transport.HTTPConnection, "getresponse",
                                  side_effect=RemoteDisconnected(secret)):
                    with self.server() as server:
                        lost = self.failure("response_lost", make_request(), server)
            for error in (error, lost):
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            self.assertEqual("", output.getvalue())
            self.assertEqual("", logs.getvalue())
        finally:
            logging.getLogger().removeHandler(handler)


class ImportTests(unittest.TestCase):
    def test_import_has_no_socket_or_process_side_effect(self):
        with patch.object(socket, "socket", side_effect=AssertionError("socket forbidden")), \
             patch.object(subprocess, "Popen", side_effect=AssertionError("process forbidden")):
            importlib.reload(transport)


if __name__ == "__main__":
    unittest.main()
