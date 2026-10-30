"""Synthetic EN ESCALATE control response tests; no PD, Guard, Adapter or Hermes integration."""

from contextlib import ExitStack
from copy import deepcopy
import http.client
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
    build_escalate_adapter_result,
)


_MISSING = object()


def original_call(request_id=" req-v02 ", session_id=" session-v02 ",
                  call_id=" call-v02 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"payload": ["synthetic_only_no_execution"]},
    }


def pd_response(request_id=" req-v02 ", session_id=" session-v02 ",
                call_id=" call-v02 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "decision_id": "dec-fixture", "evaluation_id": "eval-fixture",
        "decision": "ESCALATE", "reason_code": "FIXTURE_REVIEW",
        "reason": {"code": "FIXTURE_REVIEW"},
        "policy": {"policy_version": "fixture-only"},
        "decided_at": "2026-10-28T00:00:00Z", "detail": {},
        "message": {
            "title": " Review the original request. ",
            "risks": ["risk-z", " risk-a ", "risk-z"],
            "unchecked": ["unchecked-z", "unchecked-a"],
            "future": {"nested": [None, True, {"text": "keep-extra"}]},
        },
    }


class EscalateAdapterResultTests(unittest.TestCase):
    def build(self, *, call=_MISSING, response=_MISSING):
        return build_escalate_adapter_result(
            original_call=original_call() if call is _MISSING else call,
            pd_response=pd_response() if response is _MISSING else response,
        )

    def assert_link_error(self, *, call=_MISSING, response=_MISSING):
        call = original_call() if call is _MISSING else call
        response = pd_response() if response is _MISSING else response
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(DecisionLinkError) as caught:
            self.build(call=call, response=response)
        self.assertNotIsInstance(caught.exception, PDDecisionError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_representative_response_has_exact_six_field_contract(self):
        call, response = original_call(), pd_response()
        expected = {
            "tool_call": {"request_id": " req-v02 ",
                          "session_id": " session-v02 ", "call_id": " call-v02 "},
            "decision_id": "dec-fixture", "evaluation_id": "eval-fixture",
            "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION",
            "message": deepcopy(response["message"]),
        }
        self.assertEqual(expected, self.build(call=call, response=response))

    def test_tool_call_contains_only_original_ids_without_execution_fields(self):
        call = original_call()
        call["context"] = {"data_source": "SYNTHETIC"}
        result = self.build(call=call)
        self.assertEqual({"request_id", "session_id", "call_id"}, set(result["tool_call"]))
        self.assertEqual({field: call[field] for field in
                          ("request_id", "session_id", "call_id")}, result["tool_call"])
        for field in ("tool", "arguments", "context"):
            self.assertNotIn(field, result)
            self.assertNotIn(field, result["tool_call"])

    def test_pd_trace_ids_are_preserved_with_surrounding_whitespace(self):
        response = pd_response()
        response.update(decision_id=" \tdec-original \n", evaluation_id=" 평가-original ")
        expected_ids = (response["decision_id"], response["evaluation_id"])
        result = self.build(response=response)
        self.assertEqual(expected_ids, (result["decision_id"], result["evaluation_id"]))

    def test_risks_only_message_is_accepted(self):
        response = pd_response()
        response["message"]["unchecked"] = []
        expected = deepcopy(response["message"])
        self.assertEqual(expected, self.build(response=response)["message"])

    def test_unchecked_only_message_is_accepted(self):
        response = pd_response()
        response["message"]["risks"] = []
        expected = deepcopy(response["message"])
        self.assertEqual(expected, self.build(response=response)["message"])

    def test_whitespace_message_strings_are_accepted_verbatim(self):
        response = pd_response()
        response["message"] = {"title": " ", "risks": ["\t"], "unchecked": ["\n "]}
        expected = deepcopy(response["message"])
        self.assertEqual(expected, self.build(response=response)["message"])

    def test_message_order_values_duplicates_and_nested_extra_fields_are_preserved(self):
        response = pd_response()
        expected = deepcopy(response["message"])
        self.assertEqual(expected, self.build(response=response)["message"])

    def test_optional_pd_session_and_call_ids_can_be_omitted(self):
        for omitted in (("session_id",), ("call_id",), ("session_id", "call_id")):
            response = pd_response()
            for field in omitted:
                del response[field]
            with self.subTest(omitted=omitted):
                self.assertEqual({"request_id": " req-v02 ", "session_id": " session-v02 ",
                                  "call_id": " call-v02 "},
                                 self.build(response=response)["tool_call"])

    def test_each_missing_pd_trace_id_is_rejected(self):
        for field in ("decision_id", "evaluation_id"):
            response = pd_response()
            del response[field]
            with self.subTest(field=field):
                self.assert_link_error(response=response)

    def test_invalid_pd_trace_id_types_blanks_and_utf8_are_rejected(self):
        for field in ("decision_id", "evaluation_id"):
            for value in (None, 1, True, [], {}, 1.5, "", " ", "\t\n", "\ud800"):
                response = pd_response()
                response[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(response=response)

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

    def test_each_missing_original_call_id_is_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            call = original_call()
            del call[field]
            with self.subTest(field=field):
                self.assert_link_error(call=call)

    def test_invalid_original_call_id_types_and_values_are_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, 1, True, [], {}, "", " \t", "\ud800"):
                call = original_call()
                call[field] = value
                with self.subTest(field=field, value=repr(value)):
                    self.assert_link_error(call=call)

    def test_nonmapping_original_call_or_pd_response_is_rejected(self):
        for value in (None, [], "text", 1, True):
            with self.subTest(argument="original_call", value=value):
                self.assert_link_error(call=value)
            with self.subTest(argument="pd_response", value=value):
                self.assert_link_error(response=value)

    def test_allow_deny_and_transform_decisions_are_rejected(self):
        for decision in ("ALLOW", "DENY", "TRANSFORM"):
            response = pd_response()
            response["decision"] = decision
            with self.subTest(decision=decision):
                self.assert_link_error(response=response)

    def test_normal_decision_with_error_is_rejected(self):
        for error in (None, {}, {"code": "SYNTHETIC_FAILURE"}):
            response = pd_response()
            response["error"] = error
            with self.subTest(error=error):
                self.assert_link_error(response=response)

    def test_missing_message_is_rejected(self):
        response = pd_response()
        del response["message"]
        self.assert_link_error(response=response)

    def test_nonobject_message_is_rejected(self):
        for value in (None, [], "message", True, 1):
            response = pd_response()
            response["message"] = value
            with self.subTest(value=value):
                self.assert_link_error(response=response)

    def test_missing_title_is_rejected(self):
        response = pd_response()
        del response["message"]["title"]
        self.assert_link_error(response=response)

    def test_empty_or_nonstring_title_is_rejected(self):
        for value in ("", None, 1, True, [], {}):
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

    def test_nonarray_risks_or_unchecked_is_rejected(self):
        for field in ("risks", "unchecked"):
            for value in (None, 1, True, {}, "text", ("tuple-item",)):
                response = pd_response()
                response["message"][field] = value
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_empty_or_nonstring_message_array_items_are_rejected(self):
        for field in ("risks", "unchecked"):
            for value in ("", None, 1, True, [], {}):
                response = pd_response()
                response["message"][field] = ["valid-before", value, "valid-after"]
                with self.subTest(field=field, value=value):
                    self.assert_link_error(response=response)

    def test_both_message_arrays_empty_is_rejected(self):
        response = pd_response()
        response["message"].update(risks=[], unchecked=[])
        self.assert_link_error(response=response)

    def test_pd_no_decision_remains_pd_error_without_fallback_or_input_mutation(self):
        call = original_call()
        response = {"request_id": call["request_id"], "decision": None,
                    "error": {"code": "SYNTHETIC_PD_FAILURE"}}
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(PDDecisionError) as caught:
            self.build(call=call, response=response)
        self.assertNotIsInstance(caught.exception, DecisionLinkError)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_top_level_transform_none_is_rejected(self):
        response = pd_response()
        response["transform"] = None
        self.assert_link_error(response=response)

    def test_top_level_transform_empty_object_is_rejected(self):
        response = pd_response()
        response["transform"] = {}
        self.assert_link_error(response=response)

    def test_top_level_transform_spec_is_rejected(self):
        response = pd_response()
        response["transform"] = {"target": "arguments.payload", "operation": "REDACT"}
        self.assert_link_error(response=response)

    def test_success_does_not_mutate_original_call_or_pd_response(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        self.build(call=call, response=response)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_result_mutation_does_not_change_inputs_including_nested_extras(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        result = self.build(call=call, response=response)
        result["tool_call"]["call_id"] = "changed-call"
        result["decision_id"] = "changed-decision-id"
        result["evaluation_id"] = "changed-evaluation-id"
        result["message"]["title"] = "changed-title"
        result["message"]["risks"].clear()
        result["message"]["unchecked"].append("changed-unchecked")
        result["message"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_later_input_mutation_does_not_change_result(self):
        call, response = original_call(), pd_response()
        result = self.build(call=call, response=response)
        before_result = deepcopy(result)
        call.update(request_id="changed-request", session_id="changed-session", call_id="changed-call")
        call["arguments"]["payload"].append("changed-argument")
        response.update(request_id="other-request", session_id="other-session", call_id="other-call",
                        decision_id="changed-decision", evaluation_id="changed-evaluation",
                        decision="ALLOW")
        response["message"]["title"] = "changed-title"
        response["message"]["risks"].append("changed-risk")
        response["message"]["unchecked"].clear()
        response["message"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_result, result)

    def test_two_calls_in_reverse_order_keep_ids_metadata_and_messages_separate(self):
        call_a = original_call("req-a", "session-a", "call-a")
        call_b = original_call("req-b", "session-b", "call-b")
        response_a = pd_response("req-a", "session-a", "call-a")
        response_b = pd_response("req-b", "session-b", "call-b")
        response_a.update(decision_id="dec-a", evaluation_id="eval-a")
        response_b.update(decision_id="dec-b", evaluation_id="eval-b")
        response_a["message"] = {"title": "A", "risks": ["risk-a"], "unchecked": []}
        response_b["message"] = {"title": "B", "risks": [], "unchecked": ["unknown-b"]}
        before_a, before_b = deepcopy(response_a), deepcopy(response_b)
        result_b = self.build(call=call_b, response=response_b)
        result_a = self.build(call=call_a, response=response_a)
        for call, before, result in ((call_a, before_a, result_a), (call_b, before_b, result_b)):
            self.assertEqual({field: call[field] for field in
                              ("request_id", "session_id", "call_id")}, result["tool_call"])
            for field in ("decision_id", "evaluation_id", "message"):
                self.assertEqual(before[field], result[field])
            self.assertEqual(("ESCALATE", "REQUEST_USER_DECISION"),
                             (result["decision"], result["directive"]))

    def test_same_input_produces_independent_results(self):
        call, response = original_call(), pd_response()
        before_response = deepcopy(response)
        first = self.build(call=call, response=response)
        second = self.build(call=call, response=response)
        before_second = deepcopy(second)
        first["tool_call"]["session_id"] = "changed-session"
        first["decision_id"] = "changed-decision"
        first["evaluation_id"] = "changed-evaluation"
        first["message"]["title"] = "changed-title"
        first["message"]["risks"].clear()
        first["message"]["unchecked"].append("changed-unchecked")
        first["message"]["future"]["nested"][2]["text"] = "changed-extra"
        self.assertEqual(before_second, second)
        self.assertEqual(before_response, response)

    def test_success_and_failure_do_not_execute_tools_http_network_or_processes(self):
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
                                     (socket, "create_connection"),
                                     (http.client.HTTPConnection, "request"),
                                     (http.client.HTTPSConnection, "request"),
                                     (urllib.request, "urlopen"))]
            result = self.build()
            self.assertEqual("ESCALATE", result["decision"])
            self.assertEqual("REQUEST_USER_DECISION", result["directive"])
            self.assertNotEqual("CONTINUE", result["directive"])
            invalid_id = pd_response()
            invalid_id["decision_id"] = ""
            self.assert_link_error(response=invalid_id)
            missing_message = pd_response()
            del missing_message["message"]
            self.assert_link_error(response=missing_message)
            with self.assertRaises(PDDecisionError):
                self.build(response={"request_id": " req-v02 ", "decision": None,
                                     "error": {"code": "SYNTHETIC_PD_FAILURE"}})
            tool.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
