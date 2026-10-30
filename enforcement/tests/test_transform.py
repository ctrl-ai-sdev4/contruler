"""Synthetic CTRLAI-69 internal results; no PD, Adapter or execution integration."""

from collections import UserDict
from contextlib import ExitStack
from copy import deepcopy
import http.client
import io
import os
import socket
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.request

from ctrlai_enforcement import (
    DecisionLinkError,
    PDDecisionError,
    build_transform_result,
)


_MISSING = object()
_IDS = ("request_id", "session_id", "call_id")


def original_call(request_id=" req-transform ", session_id=" session-1 ",
                  call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"message_ids": ["synthetic-a", "synthetic-b"]},
    }


def pd_response(request_id=" req-transform ", session_id=" session-1 ",
                call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "decision_id": "dec-fixture", "evaluation_id": "eval-fixture",
        "decision": "TRANSFORM", "reason_code": "ADJUSTABLE_LIMIT_EXCEEDED",
        "reason": {"code": "ADJUSTABLE_LIMIT_EXCEEDED"},
        "policy": {"policy_version": "fixture-only"},
        "detail": {"escalations": []},
        "transform": {
            "operation": "TARGETS_REDUCE", "target": "message_ids",
            "max": 1, "current": 2,
            "instruction": " Reduce message_ids to 1 or fewer and send again. ",
            "future": {"nested": [None, True, {"text": "keep-extra"}]},
        },
    }


class TransformResultTests(unittest.TestCase):
    def build(self, *, call=_MISSING, response=_MISSING):
        return build_transform_result(
            original_call=original_call() if call is _MISSING else call,
            pd_response=pd_response() if response is _MISSING else response,
        )

    def assert_link_error(self, *, call=_MISSING, response=_MISSING):
        call = original_call() if call is _MISSING else call
        response = pd_response() if response is _MISSING else response
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(DecisionLinkError) as caught:
            self.build(call=call, response=response)
        self.assertIs(type(caught.exception), DecisionLinkError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_representative_result_has_exact_three_fields(self):
        call, response = original_call(), pd_response()
        expected = {
            "tool_call": {field: call[field] for field in _IDS},
            "decision": "TRANSFORM", "transform": deepcopy(response["transform"]),
        }
        self.assertEqual(expected, self.build(call=call, response=response))

    def test_result_contains_only_original_ids_without_execution_or_external_fields(self):
        call = original_call()
        call["context"] = {"data_source": "SYNTHETIC"}
        result = self.build(call=call)
        self.assertEqual(set(_IDS), set(result["tool_call"]))
        for field in ("tool", "arguments", "context", "directive",
                      "decision_id", "evaluation_id", "message"):
            self.assertNotIn(field, result)
            self.assertNotIn(field, result["tool_call"])

    def test_two_calls_in_reverse_order_keep_ids_and_transforms_separate(self):
        call_a = original_call("req-a", "session-a", "call-a")
        call_b = original_call("req-b", "session-b", "call-b")
        response_a = pd_response("req-a", "session-a", "call-a")
        response_b = pd_response("req-b", "session-b", "call-b")
        response_b["transform"].update(target=None, max=0, instruction="Different revision.")
        result_b = self.build(call=call_b, response=response_b)
        result_a = self.build(call=call_a, response=response_a)
        for call, response, result in ((call_a, response_a, result_a),
                                       (call_b, response_b, result_b)):
            self.assertEqual({field: call[field] for field in _IDS}, result["tool_call"])
            self.assertEqual(response["transform"], result["transform"])
            self.assertEqual("TRANSFORM", result["decision"])

    def test_target_null_and_empty_or_whitespace_text_are_preserved(self):
        for target in (None, "", " \t", " message_ids ", "대상_목록"):
            response = pd_response()
            response["transform"]["target"] = target
            with self.subTest(target=target):
                self.assertEqual(target, self.build(response=response)["transform"]["target"])

    def test_current_can_be_omitted_or_null(self):
        response = pd_response()
        del response["transform"]["current"]
        self.assertNotIn("current", self.build(response=response)["transform"])
        response["transform"]["current"] = None
        self.assertIsNone(self.build(response=response)["transform"]["current"])

    def test_zero_and_unbounded_integer_values_are_preserved(self):
        for value in (0, 10**1000):
            response = pd_response()
            response["transform"].update(max=value, current=value)
            with self.subTest(value=value):
                result = self.build(response=response)
                self.assertEqual(response["transform"], result["transform"])

    def test_integral_floats_follow_schema_integer_without_coercion(self):
        # Draft 2020-12 integer accepts numbers with no fractional part, e.g. 1.0.
        for field in ("max", "current"):
            for value in (0.0, -0.0, 1.0, 1e100):
                response = pd_response()
                response["transform"][field] = value
                with self.subTest(field=field, value=value):
                    actual = self.build(response=response)["transform"][field]
                    self.assertIs(type(actual), float)
                    self.assertEqual(repr(value), repr(actual))

    def test_current_is_not_compared_with_max(self):
        for current in (0, 1, 2):
            response = pd_response()
            response["transform"].update(max=1, current=current)
            with self.subTest(current=current):
                self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_instruction_whitespace_unicode_and_original_wording_are_preserved(self):
        for instruction in (" ", "\t\n", " Keep original wording. \n", " 수정 안내 그대로 "):
            response = pd_response()
            response["transform"]["instruction"] = instruction
            with self.subTest(instruction=instruction):
                self.assertEqual(instruction, self.build(response=response)["transform"]["instruction"])

    def test_nested_extra_fields_are_preserved_without_new_restrictions(self):
        response = pd_response()
        response["transform"].update(message=None, extra=["z", "a", "z"],
                                     unknown={"values": [False, None, {"empty": ""}]})
        self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_mapping_inputs_and_transform_are_accepted(self):
        response = pd_response()
        response["transform"] = UserDict(response["transform"])
        result = self.build(call=UserDict(original_call()), response=UserDict(response))
        self.assertEqual(response["transform"], result["transform"])
        self.assertIsNot(response["transform"], result["transform"])

    def test_optional_pd_session_and_call_ids_can_be_omitted(self):
        for omitted in (("session_id",), ("call_id",), ("session_id", "call_id")):
            response = pd_response()
            for field in omitted:
                del response[field]
            with self.subTest(omitted=omitted):
                self.assertEqual({field: original_call()[field] for field in _IDS},
                                 self.build(response=response)["tool_call"])

    def test_internal_contract_does_not_require_external_metadata(self):
        response = {"request_id": original_call()["request_id"], "decision": "TRANSFORM",
                    "transform": pd_response()["transform"]}
        self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_reason_policy_and_detail_do_not_replace_transform_or_instruction(self):
        response = pd_response()
        response.update(reason_code="UNRELATED", reason={"code": "UNRELATED"},
                        policy={"transform": {"max": 999}},
                        detail={"transform": {"instruction": "Do not use this."}})
        self.assertEqual(response["transform"], self.build(response=response)["transform"])
        del response["transform"]
        self.assert_link_error(response=response)

    def test_each_missing_original_id_is_rejected(self):
        for field in _IDS:
            call = original_call()
            del call[field]
            with self.subTest(field=field):
                self.assert_link_error(call=call)

    def test_invalid_original_id_types_blanks_and_utf8_are_rejected(self):
        for field in _IDS:
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                call = original_call()
                call[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(call=call)

    def test_missing_invalid_or_mismatched_pd_request_id_is_rejected(self):
        response = pd_response()
        del response["request_id"]
        self.assert_link_error(response=response)
        for value in (None, True, 1, [], {}, "", " \t", "\ud800",
                      "other-request", original_call()["request_id"].strip()):
            response = pd_response()
            response["request_id"] = value
            with self.subTest(value=repr(value)):
                self.assert_link_error(response=response)

    def test_explicit_pd_session_and_call_id_mismatches_are_rejected(self):
        for field in ("session_id", "call_id"):
            for value in ("other", original_call()[field].strip()):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_invalid_explicit_pd_session_and_call_ids_are_rejected(self):
        for field in ("session_id", "call_id"):
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(response=response)

    def test_nonmapping_inputs_are_rejected(self):
        for value in (None, [], "text", 1, True):
            with self.subTest(value=value):
                self.assert_link_error(call=value)
                self.assert_link_error(response=value)

    def test_pd_no_decision_remains_pd_error_without_mutation_or_fallback(self):
        call = original_call()
        response = {"request_id": call["request_id"], "decision": None,
                    "error": {"code": "SYNTHETIC_PD_FAILURE", "details": ["keep"]}}
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(PDDecisionError) as caught:
            self.build(call=call, response=response)
        self.assertIs(type(caught.exception), PDDecisionError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_pd_failure_with_request_mismatch_is_link_error(self):
        self.assert_link_error(response={"request_id": "other", "decision": None,
                                         "error": {"code": "SYNTHETIC_PD_FAILURE"}})

    def test_pd_no_decision_requires_nonempty_error_object(self):
        response = {"request_id": original_call()["request_id"], "decision": None}
        self.assert_link_error(response=response)
        for error in (None, {}, [], "error", True):
            with self.subTest(error=error):
                self.assert_link_error(response={**response, "error": error})

    def test_other_normal_decisions_are_rejected(self):
        for decision in ("ALLOW", "DENY", "ESCALATE"):
            response = pd_response()
            response["decision"] = decision
            with self.subTest(decision=decision):
                self.assert_link_error(response=response)

    def test_missing_or_unsupported_decision_is_rejected(self):
        response = pd_response()
        del response["decision"]
        self.assert_link_error(response=response)
        for decision in ("transform", "REQUEST_REVISION", "", True, 1, [], {}):
            response = pd_response()
            response["decision"] = decision
            with self.subTest(decision=decision):
                self.assert_link_error(response=response)

    def test_normal_decision_with_any_error_key_is_rejected(self):
        for error in (None, {}, {"code": "SYNTHETIC_PD_FAILURE"}):
            response = pd_response()
            response["error"] = error
            with self.subTest(error=error):
                self.assert_link_error(response=response)

    def test_top_level_message_key_is_rejected_regardless_of_value(self):
        for message in (None, {}, "", [], False,
                        {"title": "Review", "risks": ["risk"], "unchecked": []}):
            response = pd_response()
            response["message"] = message
            with self.subTest(message=message):
                self.assert_link_error(response=response)

    def test_missing_or_nonobject_transform_is_rejected(self):
        response = pd_response()
        del response["transform"]
        self.assert_link_error(response=response)
        for transform in (None, [], "transform", True, 1):
            response = pd_response()
            response["transform"] = transform
            with self.subTest(transform=transform):
                self.assert_link_error(response=response)

    def test_each_required_transform_field_is_required(self):
        for field in ("operation", "target", "max", "instruction"):
            response = pd_response()
            del response["transform"][field]
            with self.subTest(field=field):
                self.assert_link_error(response=response)
        response = pd_response()
        response["transform"] = {}
        self.assert_link_error(response=response)

    def test_invalid_operation_values_and_types_are_rejected(self):
        for operation in ("LIMIT_REDUCE", "REDACT", "targets_reduce", "TARGETS_REDUCE ",
                          "", None, True, 1, [], {}):
            response = pd_response()
            response["transform"]["operation"] = operation
            with self.subTest(operation=operation):
                self.assert_link_error(response=response)

    def test_nonstring_nonnull_target_is_rejected(self):
        for target in (True, 1, 1.0, [], {}):
            response = pd_response()
            response["transform"]["target"] = target
            with self.subTest(target=target):
                self.assert_link_error(response=response)

    def test_invalid_numeric_values_are_rejected_in_both_fields(self):
        for field in ("max", "current"):
            for value in (True, False, "1", [], {}, -1, -1.0, 0.5,
                          float("nan"), float("inf"), float("-inf")):
                response = pd_response()
                response["transform"][field] = value
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)
        response = pd_response()
        response["transform"]["max"] = None
        self.assert_link_error(response=response)

    def test_empty_or_nonstring_instruction_is_rejected(self):
        for instruction in ("", None, True, 1, [], {}):
            response = pd_response()
            response["transform"]["instruction"] = instruction
            with self.subTest(instruction=instruction):
                self.assert_link_error(response=response)

    def test_link_error_propagates_unchanged(self):
        error = DecisionLinkError("synthetic link failure")
        with patch("ctrlai_enforcement.link_decision", side_effect=error):
            with self.assertRaises(DecisionLinkError) as caught:
                self.build()
        self.assertIs(error, caught.exception)

    def test_success_does_not_mutate_inputs(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        self.build(call=call, response=response)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_result_mutation_does_not_change_inputs(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        result = self.build(call=call, response=response)
        result["tool_call"]["call_id"] = "changed-call"
        result["decision"] = "ALLOW"
        result["transform"].update(target="changed-target", instruction="changed-instruction")
        result["transform"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_later_input_mutation_does_not_change_result(self):
        call, response = original_call(), pd_response()
        result = self.build(call=call, response=response)
        before_result = deepcopy(result)
        call.update(request_id="changed-request", session_id="changed-session", call_id="changed-call")
        call["arguments"]["message_ids"].clear()
        response.update(request_id="other-request", decision="ALLOW")
        response["transform"].update(max=999, instruction="changed-instruction")
        response["transform"]["future"]["nested"].append("changed-extra")
        self.assertEqual(before_result, result)

    def test_separate_results_do_not_share_nested_data(self):
        call, response = original_call(), pd_response()
        first = self.build(call=call, response=response)
        second = self.build(call=call, response=response)
        before_second, before_response = deepcopy(second), deepcopy(response)
        first["tool_call"]["session_id"] = "changed-session"
        first["transform"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_second, second)
        self.assertEqual(before_response, response)

    def test_success_and_failures_do_not_execute_tools_or_external_io(self):
        tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        registry = SimpleNamespace(dispatch=tool)
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {
                "model_tools": SimpleNamespace(handle_function_call=tool),
                "tools": SimpleNamespace(registry=registry),
                "tools.registry": SimpleNamespace(registry=registry),
            }))
            guards = [stack.enter_context(patch.object(
                module, name, side_effect=AssertionError("external I/O forbidden")))
                for module, name in ((subprocess, "run"), (subprocess, "Popen"),
                                     (os, "system"), (os, "open"), (io, "open"),
                                     (socket, "socket"), (socket, "create_connection"),
                                     (http.client.HTTPConnection, "request"),
                                     (http.client.HTTPSConnection, "request"),
                                     (urllib.request, "urlopen"))]
            file_open = stack.enter_context(patch("builtins.open", side_effect=AssertionError("no files")))
            result = self.build()
            self.assertEqual({"tool_call", "decision", "transform"}, set(result))
            self.assertEqual("TRANSFORM", result["decision"])
            malformed = pd_response()
            malformed["transform"]["max"] = True
            self.assert_link_error(response=malformed)
            wrong_decision = pd_response()
            wrong_decision["decision"] = "ALLOW"
            self.assert_link_error(response=wrong_decision)
            with self.assertRaises(PDDecisionError):
                self.build(response={"request_id": original_call()["request_id"], "decision": None,
                                     "error": {"code": "SYNTHETIC_PD_FAILURE"}})
            tool.assert_not_called()
            file_open.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
