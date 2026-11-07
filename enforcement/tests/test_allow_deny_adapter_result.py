"""Synthetic ALLOW/DENY response tests; no PD, Adapter or Tool integration."""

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
import uuid

from ctrlai_enforcement import (
    DecisionLinkError,
    PDDecisionError,
    UnsupportedEnforcementDecision,
    build_allow_deny_adapter_result,
    build_allow_deny_result,
)


_IDS = ("request_id", "session_id", "call_id")
_MISSING = object()
_INVALID_IDS = (None, 1, True, 1.5, [], {}, b"id", "", " \t\n", "\ud800")


def original_call():
    return {
        "request_id": " req-original ", "session_id": " session-original ",
        "call_id": " 호출-original ",
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"payload": ["synthetic_only_no_execution"]},
    }


def pd_response(decision="ALLOW"):
    return {
        **{field: original_call()[field] for field in _IDS},
        "decision_id": "dec-original", "evaluation_id": "eval-original",
        "decision": decision,
        "reason_code": "FIXTURE_REASON", "reason": {"code": "FIXTURE_REASON"},
        "policy": {"policy_version": "fixture-only", "matched_rule_ids": ["FIXTURE"]},
        "decided_at": "2026-11-02T00:00:00Z",
        "detail": {"private": {"values": ["internal-audit-only"]}},
        "evaluation_digest": None,
    }


class AllowDenyAdapterResultTests(unittest.TestCase):
    def build(self, *, call=_MISSING, response=_MISSING):
        return build_allow_deny_adapter_result(
            original_call=original_call() if call is _MISSING else call,
            pd_response=pd_response() if response is _MISSING else response,
        )

    def assert_link_error(self, *, call=_MISSING, response=_MISSING):
        call = original_call() if call is _MISSING else call
        response = pd_response() if response is _MISSING else response
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(DecisionLinkError):
            self.build(call=call, response=response)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_allow_has_exact_five_field_contract(self):
        self.assertEqual({
            "tool_call": {"request_id": " req-original ",
                          "session_id": " session-original ", "call_id": " 호출-original "},
            "decision_id": "dec-original", "evaluation_id": "eval-original",
            "decision": "ALLOW", "directive": "CONTINUE",
        }, self.build())

    def test_deny_has_exact_five_field_contract(self):
        self.assertEqual({
            "tool_call": {"request_id": " req-original ",
                          "session_id": " session-original ", "call_id": " 호출-original "},
            "decision_id": "dec-original", "evaluation_id": "eval-original",
            "decision": "DENY", "directive": "BLOCK",
        }, self.build(response=pd_response("DENY")))

    def test_trace_ids_preserve_original_whitespace_and_unicode(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = pd_response(decision)
                response.update(decision_id=" \t판단-original \n", evaluation_id=" 평가-original ")
                result = self.build(response=response)
                self.assertEqual(response["decision_id"], result["decision_id"])
                self.assertEqual(response["evaluation_id"], result["evaluation_id"])

    def test_tool_call_has_only_original_ids(self):
        call = original_call()
        call["context"] = {"data_source": "SYNTHETIC"}
        call["decision_id"] = "not-a-pd-decision-id"
        call["evaluation_id"] = "not-a-pd-evaluation-id"
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                result = self.build(call=call, response=pd_response(decision))
                self.assertEqual({field: call[field] for field in _IDS}, result["tool_call"])
                self.assertEqual("dec-original", result["decision_id"])
                self.assertEqual("eval-original", result["evaluation_id"])

    def test_audit_and_extra_pd_fields_are_not_exposed(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = pd_response(decision)
                response["future_audit"] = {"private": ["do-not-expose"]}
                result = self.build(response=response)
                self.assertEqual({"tool_call", "decision_id", "evaluation_id",
                                  "decision", "directive"}, set(result))
                self.assertEqual(set(_IDS), set(result["tool_call"]))

    def test_mapping_inputs_are_accepted(self):
        self.assertEqual(self.build(), self.build(
            call=UserDict(original_call()), response=UserDict(pd_response())))

    def test_missing_original_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                with self.subTest(decision=decision, field=field):
                    call = original_call()
                    del call[field]
                    self.assert_link_error(call=call, response=pd_response(decision))

    def test_invalid_original_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                for value in _INVALID_IDS:
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        call = original_call()
                        call[field] = value
                        self.assert_link_error(call=call, response=pd_response(decision))

    def test_each_mismatched_pd_link_id_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                with self.subTest(decision=decision, field=field):
                    response = pd_response(decision)
                    response[field] = "other-id"
                    self.assert_link_error(response=response)

    def test_link_ids_are_compared_without_trimming(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                with self.subTest(decision=decision, field=field):
                    response = pd_response(decision)
                    response[field] = response[field].strip()
                    self.assert_link_error(response=response)

    def test_missing_pd_link_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                with self.subTest(decision=decision, field=field):
                    response = pd_response(decision)
                    del response[field]
                    self.assert_link_error(response=response)

    def test_invalid_pd_link_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in _IDS:
                for value in _INVALID_IDS:
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        response = pd_response(decision)
                        response[field] = value
                        self.assert_link_error(response=response)

    def test_missing_decision_id_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = pd_response(decision)
                del response["decision_id"]
                self.assert_link_error(response=response)

    def test_missing_evaluation_id_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = pd_response(decision)
                del response["evaluation_id"]
                self.assert_link_error(response=response)

    def test_invalid_trace_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in ("decision_id", "evaluation_id"):
                for value in _INVALID_IDS:
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        response = pd_response(decision)
                        response[field] = value
                        self.assert_link_error(response=response)

    def test_nonmapping_inputs_are_rejected(self):
        for value in (None, [], "text", 1, True):
            with self.subTest(argument="original_call", value=value):
                self.assert_link_error(call=value)
            with self.subTest(argument="pd_response", value=value):
                self.assert_link_error(response=value)

    def test_missing_or_invalid_decision_is_rejected(self):
        response = pd_response()
        del response["decision"]
        self.assert_link_error(response=response)
        for decision in (None, "allow", "UNKNOWN", "", 1, True, [], {}):
            with self.subTest(decision=decision):
                self.assert_link_error(response=pd_response(decision))

    def test_other_normal_decisions_retain_unsupported_exception(self):
        for decision in ("ESCALATE", "TRANSFORM"):
            with self.subTest(decision=decision):
                with self.assertRaises(UnsupportedEnforcementDecision) as caught:
                    self.build(response=pd_response(decision))
                self.assertEqual(decision, caught.exception.decision)

    def test_pd_failure_precedes_added_required_id_checks(self):
        response = {"request_id": original_call()["request_id"], "decision": None,
                    "error": {"code": "DECISION_TIMEOUT", "retryable": True}}
        before_response = deepcopy(response)
        with self.assertRaises(PDDecisionError):
            self.build(response=response)
        self.assertEqual(before_response, response)

    def test_pd_failure_precedes_invalid_session_call_and_trace_ids(self):
        response = pd_response(None)
        response.update(session_id=None, call_id="other-call", decision_id="", evaluation_id=None,
                        error={"code": "DECISION_TIMEOUT", "retryable": True})
        with self.assertRaises(PDDecisionError):
            self.build(response=response)

    def test_pd_failure_still_requires_linkable_request(self):
        response = {"request_id": "other-request", "decision": None, "error": {"code": "X"}}
        self.assert_link_error(response=response)

    def test_pd_failure_requires_nonempty_error_object(self):
        for error in (None, {}, [], "failure"):
            with self.subTest(error=error):
                self.assert_link_error(response={**pd_response(None), "error": error})

    def test_normal_decision_with_error_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for error in (None, {}, {"code": "X"}):
                with self.subTest(decision=decision, error=error):
                    self.assert_link_error(response={**pd_response(decision), "error": error})

    def test_existing_and_adapter_contracts_remain_distinct(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                internal = build_allow_deny_result(original_call=call, pd_response=response)
                external = self.build(call=call, response=response)
                self.assertEqual({"tool_call", "decision", "directive"}, set(internal))
                self.assertEqual(internal, {field: external[field] for field in internal})
                for field in ("session_id", "call_id", "decision_id", "evaluation_id"):
                    legacy_response = dict(response)
                    del legacy_response[field]
                    self.assertEqual(internal, build_allow_deny_result(
                        original_call=call, pd_response=legacy_response))
                    self.assert_link_error(call=call, response=legacy_response)

    def test_previous_same_call_result_never_fills_current_missing_ids(self):
        call = original_call()
        previous = self.build(call=call)
        current = pd_response("DENY")
        current.update(decision_id="dec-current", evaluation_id="eval-current")
        result = self.build(call=call, response=current)
        self.assertEqual(("dec-current", "eval-current", "DENY", "BLOCK"),
                         (result["decision_id"], result["evaluation_id"],
                          result["decision"], result["directive"]))
        self.assertEqual("dec-original", previous["decision_id"])
        for field in ("session_id", "call_id", "decision_id", "evaluation_id"):
            with self.subTest(field=field):
                incomplete = dict(current)
                del incomplete[field]
                self.assert_link_error(call=call, response=incomplete)

    def test_same_input_returns_equal_independent_results(self):
        call, response = original_call(), pd_response()
        first = self.build(call=call, response=response)
        second = self.build(call=call, response=response)
        self.assertEqual(first, second)
        first["tool_call"]["call_id"] = "changed-call"
        first["decision_id"] = "changed-decision"
        self.assertEqual(" 호출-original ", second["tool_call"]["call_id"])
        self.assertEqual("dec-original", second["decision_id"])

    def test_success_and_result_mutation_do_not_change_inputs(self):
        call, response = original_call(), pd_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        result = self.build(call=call, response=response)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)
        result["tool_call"]["session_id"] = "changed-session"
        result["decision_id"] = "changed-decision"
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_later_input_mutation_does_not_change_result(self):
        call, response = original_call(), pd_response()
        result = self.build(call=call, response=response)
        before_result = deepcopy(result)
        call.update(request_id="changed-request", call_id="changed-call")
        call["arguments"]["payload"].append("changed")
        response.update(decision="DENY", decision_id="changed-decision", evaluation_id="changed-eval")
        response["detail"]["private"]["values"].append("changed")
        self.assertEqual(before_result, result)

    def test_ids_and_directive_use_same_snapshot_when_source_changes(self):
        call, response = original_call(), pd_response()
        expected = self.build(call=call, response=response)

        def build_then_change_source(**kwargs):
            internal = build_allow_deny_result(**kwargs)
            call.update(request_id="changed-request", session_id="changed-session", call_id="changed-call")
            response.update(request_id="changed-request", session_id="changed-session", call_id="changed-call",
                            decision="DENY", decision_id="changed-decision", evaluation_id="changed-eval")
            return internal

        with patch("ctrlai_enforcement.build_allow_deny_result", side_effect=build_then_change_source):
            self.assertEqual(expected, self.build(call=call, response=response))

    def test_copy_failures_raise_link_error_without_exposing_private_values(self):
        class Uncopyable:
            def __init__(self, error_type):
                self.error_type = error_type

            def __deepcopy__(self, memo):
                raise self.error_type("PRIVATE_COPY_ERROR")

        for error_type in (TypeError, ValueError, RecursionError):
            with self.subTest(error_type=error_type):
                response = pd_response()
                response["detail"] = Uncopyable(error_type)
                with self.assertRaises(DecisionLinkError) as caught:
                    self.build(response=response)
                self.assertEqual("ALLOW/DENY inputs cannot be copied", str(caught.exception))

    def test_success_and_failures_do_not_execute_tools_io_or_generate_ids(self):
        tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        registry = SimpleNamespace(dispatch=tool)
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {
                "model_tools": SimpleNamespace(handle_function_call=tool),
                "tools": SimpleNamespace(registry=registry),
                "tools.registry": SimpleNamespace(registry=registry),
            }))
            guards = [stack.enter_context(patch.object(
                module, name, side_effect=AssertionError("external I/O or ID generation forbidden")))
                for module, name in ((subprocess, "run"), (subprocess, "Popen"),
                                     (os, "system"), (os, "open"), (io, "open"),
                                     (socket, "socket"), (socket, "create_connection"),
                                     (http.client.HTTPConnection, "request"),
                                     (http.client.HTTPSConnection, "request"),
                                     (urllib.request, "urlopen"), (uuid, "uuid4"))]
            file_open = stack.enter_context(patch("builtins.open", side_effect=AssertionError("no files")))
            for decision in ("ALLOW", "DENY"):
                self.build(response=pd_response(decision))
            self.assert_link_error(response={**pd_response(), "decision_id": None})
            self.assert_link_error(response={**pd_response(), "session_id": "other-session"})
            with self.assertRaises(PDDecisionError):
                self.build(response={"request_id": original_call()["request_id"], "decision": None,
                                     "error": {"code": "SYNTHETIC_PD_FAILURE"}})
            tool.assert_not_called()
            file_open.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
