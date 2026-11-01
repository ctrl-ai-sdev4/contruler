"""Synthetic EN-only ESCALATE tests; no PD, HTTP, Adapter or Hermes integration."""

from contextlib import ExitStack
from copy import deepcopy
import os
import socket
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ctrlai_enforcement import (
    DecisionLinkError,
    PDDecisionError,
    build_escalate_result,
)


def original_call(request_id=" req-escalate ", session_id=" session-1 ",
                  call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"payload": ["synthetic_only_no_execution"]},
    }


def pd_response(request_id=" req-escalate ", session_id=" session-1 ",
                call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "decision_id": "dec-fixture", "evaluation_id": "eval-fixture",
        "decision": "ESCALATE", "reason_code": "FIXTURE_REVIEW",
        "reason": {"code": "FIXTURE_REVIEW"},
        "policy": {"policy_version": "fixture-only"},
        "decided_at": "2026-10-28T00:00:00Z", "detail": {},
        "message": {
            "title": " 원본 요청의 실행 여부를 판단해 주세요. ",
            "risks": ["두 번째라고 적힌 첫 위험", "첫 번째라고 적힌 둘째 위험"],
            "unchecked": [" 확인하지 못한 항목 ", "추가 확인 항목"],
        },
    }


class EscalateResultTests(unittest.TestCase):
    def build(self, *, call=None, response=None):
        return build_escalate_result(
            original_call=original_call() if call is None else call,
            pd_response=pd_response() if response is None else response,
        )

    def assert_link_error(self, *, call=None, response=None):
        call = original_call() if call is None else call
        response = pd_response() if response is None else response
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(DecisionLinkError) as caught:
            build_escalate_result(original_call=call, pd_response=response)
        self.assertIs(type(caught.exception), DecisionLinkError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_representative_result_preserves_original_ids_and_message(self):
        call, response = original_call(), pd_response()
        self.assertEqual(
            {"tool_call": {"request_id": " req-escalate ",
                           "session_id": " session-1 ", "call_id": " 호출-1 "},
             "decision": "ESCALATE", "message": deepcopy(response["message"])},
            self.build(call=call, response=response),
        )

    def test_two_calls_in_reverse_order_keep_their_own_ids_and_messages(self):
        call_a = original_call("req-a", "session-a", "call-a")
        call_b = original_call("req-b", "session-b", "call-b")
        response_a = pd_response("req-a", "session-a", "call-a")
        response_b = pd_response("req-b", "session-b", "call-b")
        response_a["message"] = {"title": "A", "risks": ["risk-a"], "unchecked": []}
        response_b["message"] = {"title": "B", "risks": [], "unchecked": ["unknown-b"]}
        result_b = self.build(call=call_b, response=response_b)
        result_a = self.build(call=call_a, response=response_a)
        for call, response, result in ((call_a, response_a, result_a),
                                       (call_b, response_b, result_b)):
            self.assertEqual({name: call[name] for name in
                              ("request_id", "session_id", "call_id")}, result["tool_call"])
            self.assertEqual(response["message"], result["message"])
            self.assertEqual("ESCALATE", result["decision"])

    def test_risks_only_message_is_accepted(self):
        response = pd_response()
        response["message"]["unchecked"] = []
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_unchecked_only_message_is_accepted(self):
        response = pd_response()
        response["message"]["risks"] = []
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_whitespace_only_title_and_array_items_are_preserved(self):
        response = pd_response()
        response["message"] = {"title": " ", "risks": ["\t"], "unchecked": ["\n "]}
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_additional_message_fields_are_preserved(self):
        response = pd_response()
        response["message"]["future"] = {"nested": [None, True, {"text": "추가 필드"}]}
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_message_array_order_and_string_values_are_preserved(self):
        response = pd_response()
        response["message"]["risks"] = [" z ", "a", "z", "a"]
        response["message"]["unchecked"] = ["둘째", "첫째", "\n"]
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_matching_optional_pd_session_and_call_ids_are_accepted(self):
        response = pd_response()
        result = self.build(response=response)
        self.assertEqual(response["session_id"], result["tool_call"]["session_id"])
        self.assertEqual(response["call_id"], result["tool_call"]["call_id"])

    def test_optional_pd_session_and_call_ids_can_be_omitted(self):
        for omitted in (("session_id",), ("call_id",), ("session_id", "call_id")):
            response = pd_response()
            for field in omitted:
                del response[field]
            with self.subTest(omitted=omitted):
                result = self.build(response=response)
                self.assertEqual(" session-1 ", result["tool_call"]["session_id"])
                self.assertEqual(" 호출-1 ", result["tool_call"]["call_id"])

    def test_internal_input_does_not_require_full_pd_schema_metadata(self):
        response = {"request_id": " req-escalate ", "decision": "ESCALATE",
                    "message": pd_response()["message"]}
        self.assertEqual(response["message"], self.build(response=response)["message"])

    def test_request_id_mismatch_is_rejected(self):
        response = pd_response()
        response["request_id"] = "other-request"
        self.assert_link_error(response=response)

    def test_explicit_pd_session_id_mismatch_is_rejected(self):
        response = pd_response()
        response["session_id"] = "other-session"
        self.assert_link_error(response=response)

    def test_explicit_pd_call_id_mismatch_is_rejected(self):
        response = pd_response()
        response["call_id"] = "other-call"
        self.assert_link_error(response=response)

    def test_each_missing_original_id_is_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            call = original_call()
            del call[field]
            with self.subTest(field=field):
                self.assert_link_error(call=call)

    def test_invalid_original_id_types_and_values_are_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                call = original_call()
                call[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(call=call)

    def test_invalid_optional_pd_session_and_call_ids_are_rejected(self):
        for field in ("session_id", "call_id"):
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(response=response)

    def test_missing_message_is_rejected(self):
        response = pd_response()
        del response["message"]
        self.assert_link_error(response=response)

    def test_nonobject_message_is_rejected(self):
        for value in (None, [], "message", 1, True):
            response = pd_response()
            response["message"] = value
            with self.subTest(value=value):
                self.assert_link_error(response=response)

    def test_missing_title_is_rejected(self):
        response = pd_response()
        del response["message"]["title"]
        self.assert_link_error(response=response)

    def test_empty_or_nonstring_title_is_rejected(self):
        for value in ("", None, True, 1, [], {}):
            response = pd_response()
            response["message"]["title"] = value
            with self.subTest(value=value):
                self.assert_link_error(response=response)

    def test_each_missing_message_array_is_rejected(self):
        for field in ("risks", "unchecked"):
            response = pd_response()
            del response["message"][field]
            with self.subTest(field=field):
                self.assert_link_error(response=response)

    def test_nonarray_risks_and_unchecked_are_rejected(self):
        for field in ("risks", "unchecked"):
            for value in (None, True, 1, "text", {}, ("tuple-item",)):
                response = pd_response()
                response["message"][field] = value
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_empty_or_nonstring_array_items_are_rejected(self):
        for field in ("risks", "unchecked"):
            for value in ("", None, True, 1, [], {}):
                response = pd_response()
                response["message"][field] = ["valid-before", value, "valid-after"]
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_both_message_arrays_empty_is_rejected(self):
        response = pd_response()
        response["message"].update(risks=[], unchecked=[])
        self.assert_link_error(response=response)

    def test_normal_decision_with_error_is_rejected(self):
        for error in (None, {}, {"code": "SYNTHETIC_FAILURE"}):
            response = pd_response()
            response["error"] = error
            with self.subTest(error=error):
                self.assert_link_error(response=response)

    def test_allow_deny_and_transform_are_rejected(self):
        for decision in ("ALLOW", "DENY", "TRANSFORM"):
            response = pd_response()
            response["decision"] = decision
            with self.subTest(decision=decision):
                self.assert_link_error(response=response)

    def test_pd_no_decision_raises_pd_error_without_mutation(self):
        call, response = original_call(), pd_response()
        response.update(decision=None, error={"code": "SYNTHETIC_PD_FAILURE"})
        del response["message"]
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(PDDecisionError) as caught:
            self.build(call=call, response=response)
        self.assertIs(type(caught.exception), PDDecisionError)
        self.assertNotIsInstance(caught.exception, DecisionLinkError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_success_does_not_mutate_original_call_or_pd_response(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        self.build(call=call, response=response)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_result_mutation_does_not_change_original_inputs(self):
        call, response = original_call(), pd_response()
        response["message"]["future"] = {"nested": ["original"]}
        before_call, before_response = deepcopy(call), deepcopy(response)
        result = self.build(call=call, response=response)
        result["tool_call"]["call_id"] = "changed-call"
        result["message"]["title"] = "changed-title"
        result["message"]["risks"].append("changed-risk")
        result["message"]["unchecked"].clear()
        result["message"]["future"]["nested"].append("changed-extra")
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_original_input_mutation_does_not_change_result(self):
        call, response = original_call(), pd_response()
        response["message"]["future"] = {"nested": ["original"]}
        result = self.build(call=call, response=response)
        before_result = deepcopy(result)
        call["call_id"] = "changed-call"
        call["arguments"]["payload"].append("changed-argument")
        response["decision"] = "ALLOW"
        response["message"]["title"] = "changed-title"
        response["message"]["risks"].clear()
        response["message"]["unchecked"].append("changed-unchecked")
        response["message"]["future"]["nested"].append("changed-extra")
        self.assertEqual(before_result, result)

    def test_separate_results_are_independent(self):
        call, response = original_call(), pd_response()
        response["message"]["future"] = {"nested": ["original"]}
        first = self.build(call=call, response=response)
        second = self.build(call=call, response=response)
        before_second = deepcopy(second)
        first["tool_call"]["session_id"] = "changed-session"
        first["message"]["title"] = "changed-title"
        first["message"]["risks"].clear()
        first["message"]["unchecked"].append("changed-unchecked")
        first["message"]["future"]["nested"].append("changed-extra")
        self.assertEqual(before_second, second)

    def test_escalate_is_never_allow_or_continue(self):
        result = self.build()
        self.assertEqual("ESCALATE", result["decision"])
        self.assertEqual({"tool_call", "decision", "message"}, set(result))
        self.assertNotIn("directive", result)

    def test_no_tool_network_or_process_execution_on_success_or_failure(self):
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
                                     (os, "system"), (socket, "socket"),
                                     (socket, "create_connection"))]
            result = self.build()
            self.assertEqual("ESCALATE", result["decision"])
            self.assert_link_error(response={"request_id": " req-escalate ",
                                             "decision": "ESCALATE"})
            failure = {"request_id": " req-escalate ", "decision": None,
                       "error": {"code": "SYNTHETIC_PD_FAILURE"}}
            with self.assertRaises(PDDecisionError):
                self.build(response=failure)
            tool.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
