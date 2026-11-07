"""Synthetic E1-2 unit tests; no real EV/PD/Adapter or Tool integration."""

from contextlib import ExitStack
from copy import deepcopy
import os
import socket
import subprocess
import unittest
from unittest.mock import patch

from ctrlai_enforcement import (
    DecisionLinkError,
    PDDecisionError,
    UnsupportedEnforcementDecision,
    build_allow_deny_result,
)


def original_call(request_id=" req-004 ", session_id=" session-1 ", call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"command": "fixture_only_no_execution"},
    }


def pd_response(decision="ALLOW", request_id=" req-004 "):
    return {"request_id": request_id, "decision": decision}


class AllowDenyResultTests(unittest.TestCase):
    def test_allow_returns_only_continue_contract(self):
        self.assertEqual(
            {"tool_call": {"request_id": " req-004 ", "session_id": " session-1 ",
                           "call_id": " 호출-1 "},
             "decision": "ALLOW", "directive": "CONTINUE"},
            build_allow_deny_result(original_call=original_call(), pd_response=pd_response()),
        )

    def test_deny_returns_only_block_contract(self):
        self.assertEqual(
            {"tool_call": {"request_id": " req-004 ", "session_id": " session-1 ",
                           "call_id": " 호출-1 "},
             "decision": "DENY", "directive": "BLOCK"},
            build_allow_deny_result(original_call=original_call(), pd_response=pd_response("DENY")),
        )

    def test_both_results_accept_matching_pd_session_and_call_ids(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = pd_response(decision)
                response.update(session_id=" session-1 ", call_id=" 호출-1 ")
                result = build_allow_deny_result(original_call=original_call(), pd_response=response)
                self.assertEqual(
                    {"request_id": " req-004 ", "session_id": " session-1 ", "call_id": " 호출-1 "},
                    result["tool_call"],
                )

    def test_explicit_pd_session_id_mismatch_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = {**pd_response(decision), "session_id": "other-session"}
                with self.assertRaisesRegex(DecisionLinkError, "session_id mismatch"):
                    build_allow_deny_result(original_call=original_call(), pd_response=response)

    def test_explicit_pd_call_id_mismatch_is_rejected(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                response = {**pd_response(decision), "call_id": "other-call"}
                with self.assertRaisesRegex(DecisionLinkError, "call_id mismatch"):
                    build_allow_deny_result(original_call=original_call(), pd_response=response)

    def test_invalid_explicit_pd_session_and_call_ids_are_rejected(self):
        for decision in ("ALLOW", "DENY"):
            for field in ("session_id", "call_id"):
                for value in (None, 1, True, [], {}, "", " \t\n", "\ud800"):
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        response = {**pd_response(decision), field: value}
                        with self.assertRaises(DecisionLinkError):
                            build_allow_deny_result(
                                original_call=original_call(), pd_response=response)

    def test_optional_pd_ids_and_trace_ids_can_still_be_omitted(self):
        call = original_call()
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            for fields in ((), ("session_id",), ("call_id",), ("session_id", "call_id")):
                with self.subTest(decision=decision, fields=fields):
                    response = pd_response(decision)
                    response.update({field: call[field] for field in fields})
                    self.assertEqual(
                        {"tool_call": {field: call[field] for field in
                                       ("request_id", "session_id", "call_id")},
                         "decision": decision, "directive": directive},
                        build_allow_deny_result(original_call=call, pd_response=response),
                    )

    def test_pd_failure_precedes_optional_session_and_call_validation(self):
        response = {**pd_response(None), "session_id": None, "call_id": "other-call",
                    "error": {"code": "SYNTHETIC_FAILURE"}}
        with self.assertRaises(PDDecisionError):
            build_allow_deny_result(original_call=original_call(), pd_response=response)

    def test_two_calls_in_reverse_order_do_not_mix(self):
        second = build_allow_deny_result(
            original_call=original_call("req-b", "session-b", "call-b"),
            pd_response=pd_response("DENY", "req-b"),
        )
        first = build_allow_deny_result(
            original_call=original_call("req-a", "session-a", "call-a"),
            pd_response=pd_response("ALLOW", "req-a"),
        )
        self.assertEqual(
            {"tool_call": {"request_id": "req-a", "session_id": "session-a", "call_id": "call-a"},
             "decision": "ALLOW", "directive": "CONTINUE"}, first,
        )
        self.assertEqual(
            {"tool_call": {"request_id": "req-b", "session_id": "session-b", "call_id": "call-b"},
             "decision": "DENY", "directive": "BLOCK"}, second,
        )

    def test_pd_failure_raises_distinct_exception_without_mutation(self):
        call = original_call()
        response = {**pd_response(None), "error": {"code": "SYNTHETIC_FAILURE"}}
        before_call, before_response = deepcopy(call), deepcopy(response)
        with self.assertRaises(PDDecisionError) as caught:
            build_allow_deny_result(original_call=call, pd_response=response)
        self.assertNotIsInstance(caught.exception, DecisionLinkError)
        self.assertNotIsInstance(caught.exception, UnsupportedEnforcementDecision)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)

    def test_invalid_inputs_and_id_mismatches_raise_link_error(self):
        cases = []
        for field in ("request_id", "session_id", "call_id"):
            call = original_call()
            del call[field]
            cases.append((call, pd_response()))
        for field, value in (("call_id", " "), ("session_id", 1), ("request_id", "\ud800")):
            call = original_call()
            call[field] = value
            cases.append((call, pd_response()))
        cases.extend([
            (None, pd_response()),
            (original_call(), None),
            (original_call(), {"decision": "ALLOW"}),
            (original_call(), {"request_id": " req-004 "}),
            (original_call(), pd_response("ALLOW", "other")),
            (original_call(), {**pd_response(None, "other"), "error": {"code": "FAIL"}}),
            (original_call(), pd_response("allow")),
            (original_call(), {**pd_response(), "error": None}),
            (original_call(), {**pd_response(None), "error": {}}),
            (original_call(), {**pd_response(), "reason": None}),
            (original_call(), {**pd_response(), "policy": []}),
            (original_call(), {**pd_response(), "evaluation_digest": 1}),
        ])
        for index, (call, response) in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(DecisionLinkError):
                    build_allow_deny_result(original_call=call, pd_response=response)

    def test_link_error_is_propagated_unchanged(self):
        error = DecisionLinkError("synthetic link failure")
        with patch("ctrlai_enforcement.link_decision", side_effect=error):
            with self.assertRaises(DecisionLinkError) as caught:
                build_allow_deny_result(original_call=original_call(), pd_response=pd_response())
        self.assertIs(error, caught.exception)

    def test_valid_unsupported_decisions_raise_identifiable_exception(self):
        for decision in ("ESCALATE", "TRANSFORM"):
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                before_call, before_response = deepcopy(call), deepcopy(response)
                with self.assertRaises(UnsupportedEnforcementDecision) as caught:
                    build_allow_deny_result(original_call=call, pd_response=response)
                self.assertEqual(decision, caught.exception.decision)
                self.assertNotIsInstance(caught.exception, PDDecisionError)
                self.assertNotIsInstance(caught.exception, DecisionLinkError)
                self.assertEqual(before_call, call)
                self.assertEqual(before_response, response)

    def test_input_and_result_mutations_are_isolated(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                response["policy"] = {"matched_rule_ids": ["fixture"]}
                before_call, before_response = deepcopy(call), deepcopy(response)
                result = build_allow_deny_result(original_call=call, pd_response=response)
                before_result = deepcopy(result)
                self.assertEqual(before_call, call)
                self.assertEqual(before_response, response)
                call["session_id"] = "changed-session"
                call["arguments"]["command"] = "changed-command"
                response["decision"] = "ESCALATE"
                response["policy"]["matched_rule_ids"].append("changed")
                self.assertEqual(before_result, result)
                after_call, after_response = deepcopy(call), deepcopy(response)
                result["tool_call"]["call_id"] = "changed-call"
                result["decision"] = "changed"
                self.assertEqual(after_call, call)
                self.assertEqual(after_response, response)

    def test_separate_results_are_isolated(self):
        call, response = original_call(), pd_response()
        first = build_allow_deny_result(original_call=call, pd_response=response)
        second = build_allow_deny_result(original_call=call, pd_response=response)
        before_second = deepcopy(second)
        first["tool_call"]["call_id"] = "changed"
        first["directive"] = "changed"
        self.assertEqual(before_second, second)

    def test_no_tool_execution_or_network_calls(self):
        with ExitStack() as stack:
            guards = [
                stack.enter_context(patch.object(module, name, side_effect=AssertionError("no I/O")))
                for module, name in (
                    (subprocess, "run"), (subprocess, "Popen"), (os, "system"),
                    (socket, "socket"), (socket, "create_connection"),
                )
            ]
            for decision in ("ALLOW", "DENY"):
                build_allow_deny_result(original_call=original_call(), pd_response=pd_response(decision))
            for decision in ("ESCALATE", "TRANSFORM"):
                with self.assertRaises(UnsupportedEnforcementDecision):
                    build_allow_deny_result(original_call=original_call(), pd_response=pd_response(decision))
            with self.assertRaises(PDDecisionError):
                build_allow_deny_result(
                    original_call=original_call(),
                    pd_response={**pd_response(None), "error": {"code": "SYNTHETIC_FAILURE"}},
                )
            with self.assertRaises(DecisionLinkError):
                build_allow_deny_result(original_call=original_call(), pd_response=pd_response("INVALID"))
            for guard in guards:
                guard.assert_not_called()

    def test_unexpected_linked_kind_fails_even_with_allow(self):
        linked = {"kind": "unexpected", "tool_call": {},
                  "pd_response": {"decision": "ALLOW"}}
        with patch("ctrlai_enforcement.link_decision", return_value=linked):
            with self.assertRaisesRegex(RuntimeError, "unexpected linked result kind"):
                build_allow_deny_result(original_call=original_call(), pd_response=pd_response())

    def test_unexpected_linked_decision_fails(self):
        linked = {"kind": "decision", "tool_call": {},
                  "pd_response": {"decision": "FUTURE_DECISION"}}
        with patch("ctrlai_enforcement.link_decision", return_value=linked):
            with self.assertRaisesRegex(RuntimeError, "unexpected linked Decision"):
                build_allow_deny_result(original_call=original_call(), pd_response=pd_response())


if __name__ == "__main__":
    unittest.main()
