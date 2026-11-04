"""Synthetic HTTP tests; optional real EN calls, no EV/PD policy or Hermes execution."""

from contextlib import redirect_stderr, redirect_stdout
import copy
from http.client import HTTPConnection, RemoteDisconnected
import importlib.util
import io
import json
import logging
from pathlib import Path
import socket
import sys
import traceback
import unittest
from unittest.mock import Mock, patch

import receiver

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter/hermes_plugin"))
from ctrlai_adapter.request import build_request
from ctrlai_adapter.mock_transport import send_mock_request


# Load the unique EN module by file, avoiding EV's enforcement package and
# additional sys.path changes. The implementation itself is not replaced.
_EN_SPEC = importlib.util.spec_from_file_location(
    "ctrlai_enforcement", Path(__file__).resolve().parents[1] / "enforcement/ctrlai_enforcement.py")
enforcement = importlib.util.module_from_spec(_EN_SPEC)
_EN_SPEC.loader.exec_module(enforcement)


def fixture():
    return {
        "request_id": "request_fixture",
        "session_id": "session_fixture",
        "call_id": "call_fixture",
        "tool": {"origin": "built_in", "tool_name": "builtin_fixture"},
        "arguments": {},
        "context": {"data_source": "SYNTHETIC"},
    }


def encode(body):
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def en_allow_deny_result(original, decision="ALLOW"):
    return enforcement.build_adapter_result(
        original_call=original,
        pd_response={
            **{name: original[name] for name in receiver._IDS},
            "decision_id": " 결정-" + original["request_id"] + " ",
            "evaluation_id": " 평가-" + original["call_id"] + " ",
            "decision": decision,
        })


def en_escalate_result(original):
    return enforcement.build_escalate_adapter_result(
        original_call=original,
        pd_response={
            **{name: original[name] for name in receiver._IDS},
            "decision_id": " 결정-" + original["request_id"] + " ",
            "evaluation_id": " 평가-" + original["call_id"] + " ",
            "decision": "ESCALATE",
            "message": {"title": " 확인이 필요해요. ",
                        "risks": ["두 번째 위험", "첫 번째 위험", "두 번째 위험"],
                        "unchecked": ["확인하지 못한 항목"],
                        "extra": {"call": original["call_id"],
                                  "nested": [None, True, 0, 1.5, " 원문 🙂 "]}},
        })


def en_transform_result(original, transform=None):
    return enforcement.build_transform_adapter_result(
        original_call=original,
        pd_response={
            **{name: original[name] for name in receiver._IDS},
            "decision_id": " 결정-" + original["request_id"] + " ",
            "evaluation_id": " 평가-" + original["call_id"] + " ",
            "decision": "TRANSFORM",
            "transform": transform if transform is not None else {
                "operation": "TARGETS_REDUCE", "target": "message_ids",
                "max": 1, "current": 2,
                "instruction": " Reduce message_ids to 1 or fewer and send again. ",
                "extra": {"nested": [None, True, 0, 1.5, " 원문 🙂 "]},
            },
        })


def exchange(server, raw, *, method="POST", path=receiver.PATH, headers=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        connection.request(method, path, body=raw,
                           headers=headers if headers is not None else
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        try:
            return response.status, response.read()
        finally:
            response.close()
    finally:
        connection.close()


class ValidationTests(unittest.TestCase):
    def test_builtin_mcp_and_sources_preserve_values(self):
        for origin in ("built_in", "mcp"):
            for source in ("SYNTHETIC", "LIVE"):
                body = fixture()
                if origin == "mcp":
                    body["tool"] = {"origin": "mcp", "tool_name": "original_fixture",
                                    "mcp_server_id": "server_fixture"}
                body["context"]["data_source"] = source
                body["arguments"] = {"nested": [None, True, 0, 1.5, {"text": "합성"}]}
                before = copy.deepcopy(body)
                self.assertEqual(before, receiver.decode_request(encode(body)))
                self.assertEqual(before, body)
        receiver.validate_request(fixture())  # Empty arguments are valid.

    def test_missing_extra_fields_and_bad_ids_are_rejected(self):
        for field in fixture():
            body = fixture()
            del body[field]
            with self.subTest(missing=field), self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, "", " \t", 1, False, [], {}):
                body = fixture()
                body[field] = value
                with self.subTest(field=field), self.assertRaises(receiver.InvalidRequest):
                    receiver.validate_request(body)
        for value in (None, [], 1, True):
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(value)
        for field in ("tool", "arguments", "context"):
            body = fixture()
            body[field] = []
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for field in (None, "tool", "context"):
            body = fixture()
            (body if field is None else body[field])["extra_fixture"] = True
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)

    def test_invalid_tool_identity_and_context_are_rejected(self):
        tools = (
            {}, {"origin": "unknown", "tool_name": "fixture"},
            {"origin": "built_in", "tool_name": " "},
            {"origin": "built_in", "tool_name": 1},
            {"origin": "built_in", "tool_name": "fixture", "mcp_server_id": "server"},
            {"origin": "mcp", "tool_name": "fixture"},
            {"origin": "mcp", "tool_name": "fixture", "mcp_server_id": ""},
            {"origin": "mcp", "tool_name": "fixture", "mcp_server_id": 1},
        )
        for tool in tools:
            body = fixture()
            body["tool"] = tool
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)
        for context in ({}, {"data_source": "OBSERVED"}, {"data_source": True}):
            body = fixture()
            body["context"] = context
            with self.assertRaises(receiver.InvalidRequest):
                receiver.validate_request(body)

    def test_malformed_utf8_duplicate_keys_and_nonfinite_json_are_rejected(self):
        valid = encode(fixture())
        bad = (
            b"", b"{", b"null", b"[]", b"\xff", valid + b" trailing",
            valid.replace(b'"request_fixture"', b'"a","request_id":"b"'),
            valid.replace(b'"arguments": {}', b'"arguments": {"x":1,"x":2}'),
            valid.replace(b'"arguments": {}', b'"arguments": {"x":"\\ud800"}'),
        )
        for raw in bad:
            with self.assertRaises(receiver.InvalidRequest):
                receiver.decode_request(raw)
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
            raw = valid.replace(b'"arguments": {}', b'"arguments": {"x":' + number + b"}")
            with self.assertRaises(receiver.InvalidRequest):
                receiver.decode_request(raw)

    def test_nonjson_argument_values_are_rejected_without_leaking(self):
        secret = "SYNTHETIC_SECRET_DO_NOT_LOG"
        cycle = {}
        cycle["self"] = cycle
        for arguments in ({1: secret}, {"x": (secret,)}, {"x": float("nan")},
                          {"x": float("inf")}, cycle):
            body = fixture()
            body["arguments"] = arguments
            with self.assertRaises(receiver.InvalidRequest) as caught:
                receiver.validate_request(body)
            self.assertNotIn(secret, str(caught.exception))


class ControlResultTests(unittest.TestCase):
    def setUp(self):
        self.original = fixture()
        self.ids = tuple(self.original[name] for name in receiver._IDS)

    def reject(self, result):
        with self.assertRaises(ValueError) as caught:
            receiver._validate_control_result(result, self.ids)
        self.assertEqual("invalid control result", str(caught.exception))

    def test_real_en_escalate_is_valid_without_mutating_original_or_result(self):
        result = en_escalate_result(self.original)
        before = copy.deepcopy((self.original, result))
        self.assertIsNone(receiver._validate_control_result(result, self.ids))
        self.assertEqual(before, (self.original, result))

    def test_allow_deny_require_five_fields_and_preserve_ids(self):
        for field in receiver._IDS:
            self.original[field] = " " + self.original[field] + " 호출 "
        self.ids = tuple(self.original[name] for name in receiver._IDS)
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            with self.subTest(decision=decision):
                result = en_allow_deny_result(self.original, decision)
                before = copy.deepcopy((self.original, result))
                self.assertIsNone(receiver._validate_control_result(result, self.ids))
                self.assertEqual({"tool_call", "decision_id", "evaluation_id",
                                  "decision", "directive"}, set(result))
                self.assertEqual((decision, directive), (result["decision"], result["directive"]))
                self.assertEqual(dict(zip(receiver._IDS, self.ids)), result["tool_call"])
                self.assertEqual(" 결정-" + self.original["request_id"] + " ", result["decision_id"])
                self.assertEqual(" 평가-" + self.original["call_id"] + " ", result["evaluation_id"])
                self.assertEqual(before, (self.original, result))

    def test_legacy_three_field_allow_deny_results_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            result = enforcement.build_allow_deny_result(
                original_call=self.original,
                pd_response={"request_id": self.original["request_id"], "decision": decision})
            before = copy.deepcopy(result)
            with self.subTest(decision=decision):
                self.reject(result)
                self.assertEqual(before, result)

    def test_allow_deny_require_exact_five_field_shape(self):
        for decision in ("ALLOW", "DENY"):
            result = en_allow_deny_result(self.original, decision)
            for field in result:
                with self.subTest(decision=decision, missing=field):
                    self.reject({key: value for key, value in result.items() if key != field})
            for field in ("extra", "message", "transform", "error", "failure", "reason_code", "policy", "detail"):
                with self.subTest(decision=decision, extra=field):
                    self.reject({**result, field: None})

    def test_allow_deny_wrong_decision_directive_pairs_are_rejected(self):
        result = en_allow_deny_result(self.original)
        pairs = (("ALLOW", "BLOCK"), ("DENY", "CONTINUE"), ("ALLOW", None),
                 ("DENY", True), ("allow", "CONTINUE"), ("UNKNOWN", "CONTINUE"),
                 ("ESCALATE", "REQUEST_USER_DECISION"), ("TRANSFORM", "REQUEST_REVISION"),
                 (None, "CONTINUE"), (True, "BLOCK"), ([], "CONTINUE"), ("ALLOW", []))
        for decision, directive in pairs:
            with self.subTest(decision=decision, directive=directive):
                self.reject({**result, "decision": decision, "directive": directive})

    def test_missing_top_level_fields_and_mixed_payloads_are_rejected(self):
        for field in en_escalate_result(self.original):
            result = en_escalate_result(self.original)
            del result[field]
            with self.subTest(missing=field):
                self.reject(result)
        for field in ("extra", "transform", "error", "failure", "reason_code", "policy", "detail"):
            with self.subTest(extra=field):
                self.reject({**en_escalate_result(self.original), field: None})
        for value in (None, [], True, "ESCALATE"):
            self.reject(value)

    def test_call_ids_must_be_exact_and_complete(self):
        for result in (en_allow_deny_result(self.original, "ALLOW"),
                       en_allow_deny_result(self.original, "DENY"), en_escalate_result(self.original)):
            for field in receiver._IDS:
                for value in ("different", None, True, 1, [], {}, "", " \t", "\ud800"):
                    changed = copy.deepcopy(result)
                    changed["tool_call"][field] = value
                    with self.subTest(decision=result["decision"], field=field, value=repr(value)):
                        self.reject(changed)
                changed = copy.deepcopy(result)
                del changed["tool_call"][field]
                self.reject(changed)
            changed = copy.deepcopy(result)
            changed["tool_call"]["extra"] = "unexpected"
            self.reject(changed)
            for value in (None, [], "call"):
                self.reject({**result, "tool_call": value})

    def test_trace_ids_require_nonblank_utf8_strings(self):
        for result in (en_allow_deny_result(self.original, "ALLOW"),
                       en_allow_deny_result(self.original, "DENY"), en_escalate_result(self.original)):
            for field in ("decision_id", "evaluation_id"):
                for value in (None, True, 1, 1.5, [], {}, b"bytes", "", " \t\n", "\ud800"):
                    with self.subTest(decision=result["decision"], field=field, value=repr(value)):
                        self.reject({**result, field: value})

    def test_allow_deny_limit_counts_complete_utf8_response_bytes(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                result = en_allow_deny_result(self.original, decision)
                result["decision_id"] = ""
                remaining = 16 * 1024 - len(encode(result))
                result["decision_id"] = "가" * (remaining // 3) + "x" * (remaining % 3)
                self.assertEqual(16 * 1024, len(encode(result)))
                self.assertIsNone(receiver._validate_control_result(result, self.ids))
                result["decision_id"] += "x"
                self.reject(result)

    def test_only_the_escalate_decision_directive_pair_is_accepted(self):
        pairs = [("ESCALATE", value) for value in
                 ("CONTINUE", "BLOCK", "REQUEST_REVISION", "request_user_decision", "", None, True, [])]
        pairs += [(decision, "REQUEST_USER_DECISION") for decision in
                  ("ALLOW", "DENY", "TRANSFORM", "escalate", None, True, [])]
        pairs += [("ALLOW", "CONTINUE"), ("DENY", "BLOCK")]
        for index, (decision, directive) in enumerate(pairs):
            with self.subTest(case=index):
                self.reject({**en_escalate_result(self.original),
                             "decision": decision, "directive": directive})

    def test_invalid_message_objects_titles_and_arrays_are_rejected(self):
        for message in (None, True, "message", [], 1):
            self.reject({**en_escalate_result(self.original), "message": message})
        for field in ("title", "risks", "unchecked"):
            result = en_escalate_result(self.original)
            del result["message"][field]
            self.reject(result)
            values = ((None, True, 1, [], {}, "") if field == "title" else
                      (None, True, 1, "text", {}, ("text",), [""], [None], [True], [1], [[]], [{}]))
            for value in values:
                result = en_escalate_result(self.original)
                result["message"][field] = value
                with self.subTest(field=field):
                    self.reject(result)
        result = en_escalate_result(self.original)
        result["message"].update(risks=[], unchecked=[])
        self.reject(result)

    def test_empty_single_array_and_whitespace_message_text_are_preserved(self):
        for field in ("risks", "unchecked"):
            result = en_escalate_result(self.original)
            result["message"].update(title=" \t", risks=[" "], unchecked=["\n"])
            result["message"][field] = []
            before = copy.deepcopy(result)
            self.assertIsNone(receiver._validate_control_result(result, self.ids))
            self.assertEqual(before, result)

    def test_nested_nonjson_nonfinite_and_invalid_unicode_are_rejected(self):
        cycle = {}
        cycle["self"] = cycle
        values = (cycle, ("tuple",), {"set"}, b"bytes", object(), {1: "nonstring key"},
                  {"\ud800": "invalid key"}, {"nested": ["\ud800"]},
                  {"nested": [float("nan")]}, {"nested": [float("inf")]},
                  {"nested": [float("-inf")]})
        for index, value in enumerate(values):
            result = en_escalate_result(self.original)
            result["message"]["extra"] = value
            with self.subTest(case=index):
                self.reject(result)
        for field in ("title", "risks", "unchecked"):
            result = en_escalate_result(self.original)
            result["message"][field] = "\ud800" if field == "title" else ["\ud800"]
            self.reject(result)

    def test_escalate_limit_counts_complete_utf8_response_bytes(self):
        result = en_escalate_result(self.original)
        result["message"]["extra"] = ""
        remaining = 16 * 1024 - len(encode(result))
        result["message"]["extra"] = "가" * (remaining // 3) + "x" * (remaining % 3)
        self.assertEqual(16 * 1024, len(encode(result)))
        self.assertIsNone(receiver._validate_control_result(result, self.ids))
        result["message"]["extra"] += "x"
        self.assertEqual(16 * 1024 + 1, len(encode(result)))
        self.reject(result)

    def test_validation_errors_do_not_expose_sensitive_message(self):
        result = en_escalate_result(self.original)
        secret = "SYNTHETIC_CONTROL_MESSAGE_MUST_NOT_ESCAPE"
        result["message"].update(title=secret, extra={"private": secret, "bad": "\ud800"})
        with self.assertRaises(ValueError) as caught:
            receiver._validate_control_result(result, self.ids)
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn(secret, "".join(traceback.format_exception(caught.exception)))


class TransformControlResultTests(unittest.TestCase):
    def setUp(self):
        self.original = fixture()
        self.ids = tuple(self.original[name] for name in receiver._IDS)

    def reject(self, result):
        with self.assertRaises(ValueError) as caught:
            receiver._validate_control_result(result, self.ids)
        self.assertEqual("invalid control result", str(caught.exception))

    def test_real_en_transform_has_exact_six_fields_and_is_not_mutated(self):
        for name in receiver._IDS:
            self.original[name] = " " + self.original[name] + " 호출 "
        self.ids = tuple(self.original[name] for name in receiver._IDS)
        result = en_transform_result(self.original)
        self.assertEqual({"tool_call", "decision_id", "evaluation_id", "decision",
                          "directive", "transform"}, set(result))
        self.assertEqual(("TRANSFORM", "REQUEST_REVISION"),
                         (result["decision"], result["directive"]))
        before = copy.deepcopy((self.original, result))
        self.assertIsNone(receiver._validate_control_result(result, self.ids))
        self.assertEqual(before, (self.original, result))

    def test_wrong_decision_directive_pairs_are_rejected(self):
        pairs = [("TRANSFORM", value) for value in
                 ("CONTINUE", "BLOCK", "REQUEST_USER_DECISION", "request_revision", "", None, True, [])]
        pairs += [(decision, "REQUEST_REVISION") for decision in
                  ("ALLOW", "DENY", "ESCALATE", "transform", None, True, [])]
        for decision, directive in pairs:
            with self.subTest(decision=decision, directive=directive):
                self.reject({**en_transform_result(self.original),
                             "decision": decision, "directive": directive})

    def test_missing_top_level_fields_and_mixed_payloads_are_rejected(self):
        for field in en_transform_result(self.original):
            result = en_transform_result(self.original)
            del result[field]
            with self.subTest(missing=field):
                self.reject(result)
        for field in ("message", "extra", "error", "failure", "reason_code", "policy", "detail"):
            with self.subTest(extra=field):
                self.reject({**en_transform_result(self.original), field: None})

    def test_call_ids_must_be_exact_and_complete(self):
        for field in receiver._IDS:
            for value in ("different", None, True, 1, [], {}, "", " \t", "\ud800"):
                result = en_transform_result(self.original)
                result["tool_call"][field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.reject(result)
            result = en_transform_result(self.original)
            del result["tool_call"][field]
            self.reject(result)
        result = en_transform_result(self.original)
        result["tool_call"]["extra"] = "unexpected"
        self.reject(result)
        for value in (None, [], "call"):
            self.reject({**en_transform_result(self.original), "tool_call": value})

    def test_trace_ids_require_nonblank_utf8_strings(self):
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, [], {}, "", " \t\n", "\ud800"):
                with self.subTest(field=field, value=repr(value)):
                    self.reject({**en_transform_result(self.original), field: value})

    def test_missing_or_invalid_transform_fields_are_rejected(self):
        for value in (None, {}, [], "transform", True, 1):
            self.reject({**en_transform_result(self.original), "transform": value})
        for field in ("operation", "target", "max", "instruction"):
            result = en_transform_result(self.original)
            del result["transform"][field]
            with self.subTest(missing=field):
                self.reject(result)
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
                result = en_transform_result(self.original)
                result["transform"][field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.reject(result)

    def test_en_boundary_values_optional_fields_and_extras_are_preserved(self):
        base = en_transform_result(self.original)["transform"]
        # The real EN builder must accept each payload before Receiver validation.
        payloads = [
            {key: value for key, value in base.items() if key != "current"},
            {**base, "target": None, "current": None},
            {**base, "target": "", "max": 0.0, "current": 1.0, "instruction": " \t\n"},
            {**base, "target": " \t", "max": 1.0, "current": 0.0},
            {**base, "max": 10 ** 100, "current": 0, "message": None,
             "future": {"nested": ["z", "a", "z"]}},
        ]
        for index, transform in enumerate(payloads):
            with self.subTest(case=index):
                result = en_transform_result(self.original, transform)
                before = copy.deepcopy(result)
                self.assertIsNone(receiver._validate_control_result(result, self.ids))
                self.assertEqual(before, result)
                self.assertEqual(transform, result["transform"])
                for field in ("max", "current"):
                    if field in transform:
                        self.assertIs(type(transform[field]), type(result["transform"][field]))

    def test_nested_nonjson_nonfinite_and_invalid_unicode_are_rejected(self):
        cycle = {}
        cycle["self"] = cycle
        values = (cycle, ("tuple",), {"set"}, b"bytes", object(), {1: "nonstring key"},
                  {"\ud800": "invalid key"}, {"nested": ["\ud800"]},
                  {"nested": [float("nan")]}, {"nested": [float("inf")]})
        for index, value in enumerate(values):
            result = en_transform_result(self.original)
            result["transform"]["extra"] = value
            with self.subTest(case=index):
                self.reject(result)
        for field in ("target", "instruction"):
            result = en_transform_result(self.original)
            result["transform"][field] = "\ud800"
            self.reject(result)

    def test_limit_counts_complete_utf8_response_bytes(self):
        result = en_transform_result(self.original)
        result["transform"]["extra"] = ""
        remaining = 16 * 1024 - len(encode(result))
        result["transform"]["extra"] = "가" * (remaining // 3) + "x" * (remaining % 3)
        self.assertEqual(16 * 1024, len(encode(result)))
        self.assertIsNone(receiver._validate_control_result(result, self.ids))
        result["transform"]["extra"] += "x"
        self.reject(result)

    def test_validation_errors_do_not_expose_sensitive_transform(self):
        result = en_transform_result(self.original)
        secret = "SYNTHETIC_TRANSFORM_MUST_NOT_ESCAPE"
        result["transform"].update(instruction=secret, extra={"private": secret, "bad": "\ud800"})
        with self.assertRaises(ValueError) as caught:
            receiver._validate_control_result(result, self.ids)
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn(secret, "".join(traceback.format_exception(caught.exception)))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.context = receiver.running_receiver()
        self.server = self.context.__enter__()
        self.addCleanup(self.stop)

    def stop(self):
        self.context.__exit__(None, None, None)
        self.assertFalse(self.server.serving_thread.is_alive())
        self.assertEqual(-1, self.server.fileno())
        self.assertIsNone(self.server.receipt_snapshot()[1])
        self.assertEqual(0, self.server.error_count)

    def test_adapter_round_trip_matches_request_ack_and_receiver_ids(self):
        request = build_request(
            session_id=" session_fixture ", call_id=" 호출_fixture ",
            tool={"origin": "built_in", "tool_name": "builtin_fixture"},
            arguments={"nested": [None, True, {"text": "합성"}]},
            data_source="SYNTHETIC",
        )
        before = copy.deepcopy(request)
        ack = send_mock_request(request, port=self.server.server_port)
        ids = tuple(request[key] for key in ("request_id", "session_id", "call_id"))
        self.assertEqual({"mock_received": True, **dict(zip(
            ("request_id", "session_id", "call_id"), ids))}, ack)
        self.assertEqual((1, ids), self.server.receipt_snapshot())
        self.assertEqual(before, request)
        self.assertFalse(hasattr(self.server, "payloads"))
        self.assertFalse(hasattr(self.server, "requests"))

    def test_invalid_http_payload_is_not_acked_and_is_not_logged(self):
        secret = "SYNTHETIC_SECRET_DO_NOT_LOG"
        body = fixture()
        body["arguments"] = {"token_fixture": secret}
        body["unexpected_fixture"] = secret
        output = io.StringIO()
        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                status, raw = exchange(self.server, encode(body))
        finally:
            logger.removeHandler(handler)
        self.assertEqual(400, status)
        self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual((0, None), self.server.receipt_snapshot())
        self.assertEqual("", output.getvalue())
        self.assertNotIn(secret, log_stream.getvalue())
        self.assertNotIn(secret, raw.decode("utf-8"))

    def test_http_path_method_media_and_framing_are_rejected(self):
        cases = (
            ({"method": "GET"}, 405),
            ({"path": "/not-the-endpoint"}, 404),
            ({"headers": {"Content-Type": "text/plain"}}, 415),
            ({"headers": {"Content-Type": "application/json; charset=latin-1"}}, 415),
            ({"headers": {"Content-Type": "application/json",
                          "Transfer-Encoding": "chunked"}}, 400),
            ({"headers": {"Content-Type": "application/json",
                          "Content-Length": str(receiver._MAX_BODY_BYTES + 1)}}, 400),
        )
        for options, expected in cases:
            status, raw = exchange(self.server, b"{}", **options)
            self.assertEqual(expected, status)
            self.assertEqual({"mock_received": False}, json.loads(raw))
        self.assertEqual((0, None), self.server.receipt_snapshot())

    def test_malformed_json_is_rejected_over_http(self):
        for raw in (b"{", b"\xff", b'{"request_id":"a","request_id":"b"}'):
            status, body = exchange(self.server, raw)
            self.assertEqual(400, status)
            self.assertEqual({"mock_received": False}, json.loads(body))
        self.assertEqual((0, None), self.server.receipt_snapshot())


class EnforcementHTTPTests(unittest.TestCase):
    def assert_no_control_reply(self, processor, body):
        output, log_stream = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log_stream)
        logger = logging.getLogger()
        logger.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                with receiver.running_receiver(processor=processor) as server:
                    with self.assertRaises(RemoteDisconnected):
                        exchange(server, encode(body))
                    ids = tuple(body[name] for name in receiver._IDS)
                    self.assertEqual((1, ids), server.receipt_snapshot())
                self.assertEqual(0, server.error_count)
                self.assertFalse(server.serving_thread.is_alive())
        finally:
            logger.removeHandler(handler)
        self.assertEqual("", output.getvalue())
        self.assertEqual("", log_stream.getvalue())

    def test_allow_and_deny_return_actual_en_result_with_original_ids(self):
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            with self.subTest(decision=decision):
                body = build_request(
                    session_id=" session_fixture ", call_id=" 호출_fixture ",
                    tool=fixture()["tool"], arguments=fixture()["arguments"],
                    data_source="SYNTHETIC")
                body["request_id"] = " request_fixture_" + decision + " "
                before = copy.deepcopy(body)
                pd_response = {
                    **{name: body[name] for name in receiver._IDS},
                    "decision_id": " 결정-" + body["request_id"] + " ",
                    "evaluation_id": " 평가-" + body["call_id"] + " ",
                    "decision": decision,
                }
                produced = []

                def processor(original):
                    result = enforcement.build_adapter_result(
                        original_call=original, pd_response=pd_response)
                    produced.append(copy.deepcopy(result))
                    return result

                with patch.object(enforcement, "build_adapter_result",
                                  wraps=enforcement.build_adapter_result) as actual_en:
                    with receiver.running_receiver(processor=processor) as server:
                        status, raw = exchange(server, encode(body))
                        self.assertEqual(200, status)
                        result = json.loads(raw)
                        self.assertEqual(produced[0], result)
                        self.assertEqual({"tool_call", "decision_id", "evaluation_id",
                                          "decision", "directive"}, set(result))
                        self.assertEqual((decision, directive),
                                         (result["decision"], result["directive"]))
                        self.assertEqual({name: body[name] for name in receiver._IDS}, result["tool_call"])
                        for field in ("decision_id", "evaluation_id"):
                            self.assertEqual(pd_response[field], result[field])
                    actual_en.assert_called_once_with(original_call=before, pd_response=pd_response)
                self.assertEqual(before, body)
                self.assertEqual(0, server.error_count)

    def test_real_en_escalate_returns_http_200_json_with_verbatim_payload(self):
        body = fixture()
        for name in receiver._IDS:
            body[name] = " " + body[name] + " 호출 "
        before = copy.deepcopy(body)
        produced = []

        def processor(original):
            result = en_escalate_result(original)
            produced.append((result, copy.deepcopy(result)))
            return result

        with receiver.running_receiver(processor=processor) as server:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                connection.request("POST", receiver.PATH, body=encode(body),
                                   headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                try:
                    self.assertEqual(200, response.status)
                    self.assertEqual("application/json", response.headers.get_content_type())
                    self.assertEqual("utf-8", response.headers.get_content_charset())
                    raw = response.read()
                    self.assertEqual(len(raw), int(response.getheader("Content-Length")))
                    result = json.loads(raw)
                finally:
                    response.close()
            finally:
                connection.close()
            self.assertEqual((1, tuple(body[name] for name in receiver._IDS)), server.receipt_snapshot())
        self.assertEqual(en_escalate_result(before), result)
        self.assertEqual(produced[0][1], result)
        self.assertEqual(produced[0][1], produced[0][0])
        self.assertEqual(before, body)
        self.assertEqual(0, server.error_count)

    def test_real_en_transform_returns_http_200_json_with_verbatim_payload(self):
        body = fixture()
        for name in receiver._IDS:
            body[name] = " " + body[name] + " 호출 "
        produced = []

        def processor(original):
            result = en_transform_result(original)
            produced.append((result, copy.deepcopy(result)))
            return result

        before = copy.deepcopy(body)
        with receiver.running_receiver(processor=processor) as server:
            status, raw = exchange(server, encode(body))
            self.assertEqual(200, status)
            self.assertEqual(encode(produced[0][1]), raw)
            self.assertEqual(en_transform_result(before), json.loads(raw))
            self.assertEqual((1, tuple(body[name] for name in receiver._IDS)), server.receipt_snapshot())
        self.assertEqual(produced[0][1], produced[0][0])
        self.assertEqual(before, body)
        self.assertEqual(0, server.error_count)

    def test_invalid_transform_closes_without_reply_or_fallback_decision(self):
        changes = (
            lambda result: {**result, "directive": "CONTINUE"},
            lambda result: {**result, "tool_call": {**result["tool_call"], "call_id": "other"}},
            lambda result: {key: value for key, value in result.items() if key != "evaluation_id"},
            lambda result: {**result, "message": None},
            lambda result: {**result, "transform": {**result["transform"], "max": True}},
            lambda result: {**result, "transform": {**result["transform"], "extra": "가" * (16 * 1024)}},
        )
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                self.assert_no_control_reply(lambda original: change(en_transform_result(original)), fixture())

    def test_invalid_escalate_processor_results_close_without_reply_or_output(self):
        changes = (
            lambda result: {**result, "directive": "CONTINUE"},
            lambda result: {**result, "tool_call": {**result["tool_call"], "call_id": "other"}},
            lambda result: {key: value for key, value in result.items() if key != "decision_id"},
            lambda result: {**result, "evaluation_id": " "},
            lambda result: {**result, "transform": None},
            lambda result: {**result, "message": {**result["message"], "risks": [], "unchecked": []}},
            lambda result: {**result, "message": {**result["message"], "extra": {"bad": ("tuple",)}}},
            lambda result: {**result, "message": {**result["message"], "extra": {"bad": "\ud800"}}},
            lambda result: {**result, "message": {**result["message"], "extra": {"bad": float("nan")}}},
            lambda result: {**result, "message": {**result["message"], "extra": "가" * (16 * 1024)}},
        )
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                self.assert_no_control_reply(lambda original: change(en_escalate_result(original)), fixture())

    def test_consecutive_escalate_error_and_allow_deny_results_do_not_mix(self):
        decisions = iter(("ESCALATE", "ALLOW", "ERROR", "DENY", "ESCALATE"))

        def processor(original):
            decision = next(decisions)
            if decision == "ERROR":
                raise RuntimeError("SYNTHETIC_PROCESSOR_ERROR")
            if decision == "ESCALATE":
                return en_escalate_result(original)
            return en_allow_deny_result(original, decision)

        with receiver.running_receiver(processor=processor) as server:
            for index, decision in enumerate(("ESCALATE", "ALLOW", "ERROR", "DENY", "ESCALATE")):
                body = fixture()
                for name in receiver._IDS:
                    body[name] += str(index)
                if decision == "ERROR":
                    with self.assertRaises(RemoteDisconnected):
                        exchange(server, encode(body))
                else:
                    status, raw = exchange(server, encode(body))
                    result = json.loads(raw)
                    self.assertEqual(200, status)
                    self.assertEqual(decision, result["decision"])
                    self.assertEqual({name: body[name] for name in receiver._IDS}, result["tool_call"])
                    if decision == "ESCALATE":
                        self.assertEqual(en_escalate_result(body), result)
                    else:
                        self.assertEqual(en_allow_deny_result(body, decision), result)
                self.assertEqual((index + 1, tuple(body[name] for name in receiver._IDS)),
                                 server.receipt_snapshot())
        self.assertEqual(0, server.error_count)

    def test_consecutive_calls_keep_separate_ids_and_decisions(self):
        decisions = iter(("ALLOW", "DENY"))

        def processor(original):
            return en_allow_deny_result(original, next(decisions))

        with receiver.running_receiver(processor=processor) as server:
            for index, decision in enumerate(("ALLOW", "DENY")):
                body = fixture()
                for name in receiver._IDS:
                    body[name] += str(index)
                status, raw = exchange(server, encode(body))
                self.assertEqual(200, status)
                result = json.loads(raw)
                self.assertEqual(decision, result["decision"])
                self.assertEqual({name: body[name] for name in receiver._IDS}, result["tool_call"])
                self.assertEqual(en_allow_deny_result(body, decision), result)

    def test_legacy_three_field_results_close_without_reply_or_fallback(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                def processor(original):
                    return enforcement.build_allow_deny_result(
                        original_call=original,
                        pd_response={"request_id": original["request_id"], "decision": decision})

                self.assert_no_control_reply(processor, fixture())

    def test_en_failures_close_without_ack_control_result_or_traceback(self):
        body = fixture()
        cases = (
            ({"request_id": body["request_id"], "decision": None,
              "error": {"code": "SYNTHETIC_PD_FAILURE"}}, enforcement.PDDecisionError),
            ({"request_id": "different_fixture", "decision": "ALLOW"}, enforcement.DecisionLinkError),
            ({"request_id": body["request_id"], "decision": "ESCALATE"},
             enforcement.UnsupportedEnforcementDecision),
        )
        for pd_response, expected_error in cases:
            with self.subTest(error=expected_error.__name__):
                raised = []

                def processor(original):
                    try:
                        return enforcement.build_allow_deny_result(
                            original_call=original, pd_response=pd_response)
                    except Exception as error:
                        raised.append(type(error))
                        raise

                self.assert_no_control_reply(processor, body)
                self.assertEqual([expected_error], raised)

    def test_unexpected_processor_error_has_no_reply_or_output(self):
        def processor(original):
            raise RuntimeError("SYNTHETIC_EXCEPTION_MUST_NOT_ESCAPE")

        self.assert_no_control_reply(processor, fixture())

    def test_invalid_processor_results_never_become_normal_responses(self):
        changes = (
            lambda result: None,
            lambda result: {"mock_received": True, **result["tool_call"]},
            lambda result: {**result, "directive": "BLOCK"},
            lambda result: {**result, "failure": {}},
            lambda result: {**result, "tool_call": {**result["tool_call"], "call_id": "other_fixture"}},
            lambda result: {key: value for key, value in result.items() if key != "decision_id"},
            lambda result: {key: value for key, value in result.items() if key != "evaluation_id"},
            lambda result: {**result, "evaluation_id": " "},
            lambda result: {**result, "decision_id": "\ud800"},
        )
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                def processor(original):
                    result = en_allow_deny_result(original)
                    return change(result)

                self.assert_no_control_reply(processor, fixture())

    def test_invalid_request_is_rejected_before_processor(self):
        processor = Mock(side_effect=AssertionError("processor must not run"))
        with receiver.running_receiver(processor=processor) as server:
            for change in ({"decision": "ALLOW"}, {"call_id": " "}):
                status, raw = exchange(server, encode({**fixture(), **change}))
                self.assertEqual(400, status)
                self.assertEqual({"mock_received": False}, json.loads(raw))
            self.assertEqual((0, None), server.receipt_snapshot())
        processor.assert_not_called()

    def test_noncallable_processor_rejected_before_socket_creation(self):
        with patch.object(socket, "socket", side_effect=AssertionError("socket opened")):
            with self.assertRaises(ValueError):
                receiver.DevelopmentReceiver(processor=True)


class BindingTests(unittest.TestCase):
    def test_external_hosts_are_rejected_before_socket_creation(self):
        for host in ("0.0.0.0", "localhost", "::1", "192.0.2.1", "", None):
            with patch.object(socket, "socket", side_effect=AssertionError("socket opened")):
                with self.assertRaises(ValueError):
                    receiver.DevelopmentReceiver(host=host)


if __name__ == "__main__":
    unittest.main()
