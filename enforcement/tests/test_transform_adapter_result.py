"""Synthetic EN TRANSFORM response proposal tests; no PD, HTTP, Adapter or Hermes integration."""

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
    build_transform_adapter_result,
    build_transform_result,
)


_MISSING = object()
_IDS = ("request_id", "session_id", "call_id")


def original_call(request_id=" req-transform-v02 ", session_id=" session-v02 ",
                  call_id=" 호출-v02 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"message_ids": ["synthetic-a", "synthetic-b"]},
    }


def pd_response(request_id=" req-transform-v02 ", session_id=" session-v02 ",
                call_id=" 호출-v02 "):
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
        "future_audit": {"diagnostic": ["not-an-external-field"]},
    }


class TransformAdapterResultTests(unittest.TestCase):
    def build(self, *, call=_MISSING, response=_MISSING):
        return build_transform_adapter_result(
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

    def test_representative_result_has_exact_six_field_contract(self):
        call, response = original_call(), pd_response()
        expected = {
            "tool_call": {field: call[field] for field in _IDS},
            "decision_id": response["decision_id"], "evaluation_id": response["evaluation_id"],
            "decision": "TRANSFORM", "directive": "REQUEST_REVISION",
            "transform": deepcopy(response["transform"]),
        }
        self.assertEqual(expected, self.build(call=call, response=response))

    def test_only_original_ids_are_returned_without_execution_or_audit_fields(self):
        call = original_call()
        call["context"] = {"data_source": "SYNTHETIC"}
        result = self.build(call=call)
        self.assertEqual(set(_IDS), set(result["tool_call"]))
        for field in ("tool", "arguments", "context", "reason_code", "reason", "policy",
                      "detail", "future_audit", "message"):
            self.assertNotIn(field, result)
            self.assertNotIn(field, result["tool_call"])

    def test_pd_trace_ids_preserve_whitespace_and_unicode(self):
        response = pd_response()
        response.update(decision_id=" \t판단-original \n", evaluation_id=" 평가-original ")
        result = self.build(response=response)
        for field in ("decision_id", "evaluation_id"):
            self.assertEqual(response[field], result[field])

    def test_target_null_and_current_omitted_or_null_are_preserved(self):
        for current in (_MISSING, None):
            response = pd_response()
            response["transform"]["target"] = None
            if current is _MISSING:
                del response["transform"]["current"]
            else:
                response["transform"]["current"] = current
            with self.subTest(omitted=current is _MISSING):
                self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_schema_allowed_numbers_and_strings_are_not_normalized(self):
        response = pd_response()
        response["transform"].update(target="", max=0.0, current=1.0, instruction=" \t\n")
        result = self.build(response=response)
        self.assertEqual(response["transform"], result["transform"])
        self.assertIs(type(result["transform"]["max"]), float)
        self.assertIs(type(result["transform"]["current"]), float)

    def test_transform_additional_fields_and_original_instruction_are_preserved(self):
        response = pd_response()
        response["transform"].update(message=None, extra=["z", "a", "z"],
                                     instruction=" 원문을 번역하거나 변경하지 않음. ")
        response["detail"]["transform"] = {"instruction": "Do not use this."}
        self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_optional_pd_session_and_call_ids_can_be_omitted(self):
        for omitted in (("session_id",), ("call_id",), ("session_id", "call_id")):
            response = pd_response()
            for field in omitted:
                del response[field]
            with self.subTest(omitted=omitted):
                self.assertEqual({field: original_call()[field] for field in _IDS},
                                 self.build(response=response)["tool_call"])

    def test_mapping_inputs_and_transform_are_accepted(self):
        response = pd_response()
        response["transform"] = UserDict(response["transform"])
        result = self.build(call=UserDict(original_call()), response=UserDict(response))
        self.assertEqual(response["transform"], result["transform"])
        self.assertIsNot(response["transform"], result["transform"])

    def test_two_calls_in_reverse_order_keep_ids_trace_ids_and_transforms_separate(self):
        call_a = original_call("req-a", "session-a", "call-a")
        call_b = original_call("req-b", "session-b", "call-b")
        response_a = pd_response("req-a", "session-a", "call-a")
        response_b = pd_response("req-b", "session-b", "call-b")
        response_a.update(decision_id="dec-a", evaluation_id="eval-a")
        response_b.update(decision_id="dec-b", evaluation_id="eval-b")
        response_b["transform"].update(target=None, max=0, instruction="Different revision.")
        result_b = self.build(call=call_b, response=response_b)
        result_a = self.build(call=call_a, response=response_a)
        for call, response, result in ((call_a, response_a, result_a),
                                       (call_b, response_b, result_b)):
            self.assertEqual({field: call[field] for field in _IDS}, result["tool_call"])
            for field in ("decision_id", "evaluation_id", "transform"):
                self.assertEqual(response[field], result[field])
            self.assertEqual(("TRANSFORM", "REQUEST_REVISION"),
                             (result["decision"], result["directive"]))

    def test_missing_or_invalid_original_ids_are_rejected(self):
        for field in _IDS:
            call = original_call()
            del call[field]
            with self.subTest(field=field, missing=True):
                self.assert_link_error(call=call)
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

    def test_invalid_or_mismatched_explicit_pd_session_and_call_ids_are_rejected(self):
        for field in ("session_id", "call_id"):
            for value in (None, True, 1, [], {}, "", " \t", "\ud800",
                          "other", original_call()[field].strip()):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(response=response)

    def test_each_missing_trace_id_is_rejected_only_by_external_builder(self):
        for omitted in (("decision_id",), ("evaluation_id",), ("decision_id", "evaluation_id")):
            response = pd_response()
            for field in omitted:
                del response[field]
            with self.subTest(omitted=omitted):
                internal = build_transform_result(original_call=original_call(), pd_response=response)
                self.assertEqual({"tool_call", "decision", "transform"}, set(internal))
                self.assert_link_error(response=response)

    def test_invalid_trace_id_types_blanks_and_utf8_are_rejected(self):
        class TextSubclass(str):
            pass

        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, 1.0, [], {}, "", " ", "\t\n", "\ud800",
                          TextSubclass("trace-id")):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(response=response)

    def test_nonmapping_inputs_are_rejected(self):
        for value in (None, [], "text", 1, True):
            with self.subTest(value=value):
                self.assert_link_error(call=value)
                self.assert_link_error(response=value)

    def test_other_normal_decisions_are_rejected(self):
        for decision in ("ALLOW", "DENY", "ESCALATE"):
            response = pd_response()
            response["decision"] = decision
            with self.subTest(decision=decision):
                self.assert_link_error(response=response)

    def test_pd_no_decision_remains_pd_error_even_without_trace_ids(self):
        call = original_call()
        response = {"request_id": call["request_id"], "decision": None,
                    "error": {"code": "SYNTHETIC_PD_FAILURE"}}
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

    def test_normal_decision_with_error_is_rejected(self):
        for error in (None, {}, {"code": "SYNTHETIC_PD_FAILURE"}):
            response = pd_response()
            response["error"] = error
            with self.subTest(error=error):
                self.assert_link_error(response=response)

    def test_top_level_message_key_is_rejected_regardless_of_value(self):
        for message in (None, {}, [], "", False,
                        {"title": "Review", "risks": ["risk"], "unchecked": []}):
            response = pd_response()
            response["message"] = message
            with self.subTest(message=message):
                self.assert_link_error(response=response)

    def test_missing_or_nonobject_transform_is_rejected(self):
        response = pd_response()
        del response["transform"]
        self.assert_link_error(response=response)
        for transform in (None, {}, [], "transform", True, 1):
            response = pd_response()
            response["transform"] = transform
            with self.subTest(transform=transform):
                self.assert_link_error(response=response)

    def test_missing_or_invalid_transform_fields_retain_internal_validation(self):
        for field in ("operation", "target", "max", "instruction"):
            response = pd_response()
            del response["transform"][field]
            with self.subTest(missing=field):
                self.assert_link_error(response=response)
        for field, values in (("operation", (None, "REDACT", "LIMIT_REDUCE", 1)),
                              ("target", (True, 1, [])),
                              ("max", (None, True, -1, 0.5, float("inf"))),
                              ("current", (True, -1, 0.5, float("nan"))),
                              ("instruction", (None, "", True))):
            for value in values:
                response = pd_response()
                response["transform"][field] = value
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_snapshot_copy_failures_raise_link_error_without_exposing_values(self):
        class Uncopyable:
            def __init__(self, error_type):
                self.error_type = error_type

            def __deepcopy__(self, memo):
                raise self.error_type("SYNTHETIC_PRIVATE_COPY_ERROR")

        for error_type in (TypeError, ValueError, RecursionError):
            call, response = original_call(), pd_response()
            response["future_audit"] = Uncopyable(error_type)
            before_call, before_response = deepcopy(call), dict(response)
            with self.subTest(error_type=error_type):
                with self.assertRaises(DecisionLinkError) as caught:
                    self.build(call=call, response=response)
                self.assertEqual("TRANSFORM inputs cannot be copied", str(caught.exception))
                self.assertEqual(before_call, call)
                self.assertEqual(before_response, response)

    def test_trace_ids_and_transform_use_same_snapshot_when_source_changes(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)

        def build_then_change_source(**kwargs):
            internal = build_transform_result(**kwargs)
            call.update(request_id="changed-request", call_id="changed-call")
            response.update(decision_id="changed-decision", evaluation_id="changed-evaluation")
            response["transform"]["instruction"] = "changed-instruction"
            return internal

        with patch("ctrlai_enforcement.build_transform_result", side_effect=build_then_change_source):
            result = self.build(call=call, response=response)
        self.assertEqual({field: before_call[field] for field in _IDS}, result["tool_call"])
        for field in ("decision_id", "evaluation_id", "transform"):
            self.assertEqual(before_response[field], result[field])

    def test_internal_link_and_pd_errors_propagate_unchanged(self):
        for error in (DecisionLinkError("synthetic link failure"), PDDecisionError("synthetic PD failure")):
            with self.subTest(error_type=type(error)):
                with patch("ctrlai_enforcement.build_transform_result", side_effect=error):
                    with self.assertRaises(type(error)) as caught:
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
        result.update(decision_id="changed-decision", evaluation_id="changed-evaluation")
        result["transform"]["instruction"] = "changed-instruction"
        result["transform"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_later_input_mutation_does_not_change_result(self):
        call, response = original_call(), pd_response()
        result = self.build(call=call, response=response)
        before_result = deepcopy(result)
        call.update(request_id="changed-request", session_id="changed-session", call_id="changed-call")
        call["arguments"]["message_ids"].clear()
        response.update(request_id="other-request", decision="ALLOW",
                        decision_id="changed-decision", evaluation_id="changed-evaluation")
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
            self.assertEqual(("TRANSFORM", "REQUEST_REVISION"),
                             (result["decision"], result["directive"]))
            invalid_trace = pd_response()
            invalid_trace["decision_id"] = ""
            self.assert_link_error(response=invalid_trace)
            invalid_transform = pd_response()
            invalid_transform["transform"]["max"] = True
            self.assert_link_error(response=invalid_transform)
            with self.assertRaises(PDDecisionError):
                self.build(response={"request_id": original_call()["request_id"], "decision": None,
                                     "error": {"code": "SYNTHETIC_PD_FAILURE"}})
            tool.assert_not_called()
            file_open.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
