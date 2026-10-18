"""Synthetic PD prototype responses; no PD/OPA, HTTP server or actual Tools."""

from copy import deepcopy
import os
import socket
import subprocess
import unittest
from unittest.mock import patch

from ctrlai_enforcement import DecisionLinkError, link_decision


def original_call(request_id="req-004", session_id=" session-1 ", call_id=" 호출-1 "):
    return {
        "request_id": request_id, "session_id": session_id, "call_id": call_id,
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"command": "fixture_only_no_execution"},
    }


def success_response(request_id="req-004", decision="ALLOW"):
    # resolver/response.py:47 at PD d4c894f3..., not the former EN Draft model.
    denied = decision == "DENY"
    return {
        "request_id": request_id, "evaluation_id": "eval-004",
        "evaluation_digest": None, "decision": decision,
        "policy": {"policy_version": "core-0.1.0+enterprise-fixture",
                   "matched_rule_ids": ["AUTH-HB-010"] if denied else []},
        "reason": ({"code": "FIXTURE_REASON", "rule_id": "AUTH-HB-010"} if denied
                   else {"code": "NO_MATCHING_RULE"}),
        "decided_at": "2026-10-18T00:00:00Z",
        "detail": {
            "input_format": "D1", "fail_closed": False,
            "reasons": ([{"rule_id": "AUTH-HB-010", "reason_code": "FIXTURE_REASON"}]
                        if denied else []),
            "escalations": [], "problems": [],
            "rule_results": {"AUTH-HB-010": {
                "status": "MATCH" if denied else "NOT_MATCH",
                "candidate": "DENY" if denied else None,
            }},
        },
    }


def failure_response(request_id="req-004"):
    # resolver/response.py:75: error responses do not contain policy/reason.
    return {
        "http_status": 503, "request_id": request_id, "evaluation_id": "eval-004",
        "decision": None,
        "error": {"code": "DECISION_SERVICE_UNAVAILABLE",
                  "message": "synthetic failure", "retryable": True},
    }


class LinkDecisionTests(unittest.TestCase):
    def link(self, response=None, call=None):
        return link_decision(
            original_call=original_call() if call is None else call,
            pd_response=success_response() if response is None else response,
        )

    def test_allow_links_to_original_call(self):
        linked = self.link()
        self.assertEqual("decision", linked["kind"])
        self.assertEqual("ALLOW", linked["pd_response"]["decision"])
        self.assertEqual({"request_id": "req-004", "session_id": " session-1 ",
                          "call_id": " 호출-1 "}, linked["tool_call"])

    def test_deny_is_a_normal_decision(self):
        response = success_response(decision="DENY")
        response["detail"]["fail_closed"] = True
        linked = self.link(response)
        self.assertEqual("decision", linked["kind"])
        self.assertEqual("DENY", linked["pd_response"]["decision"])
        self.assertEqual(response, linked["pd_response"])

    def test_escalate_and_transform_are_preserved_without_execution_specs(self):
        for decision in ("ESCALATE", "TRANSFORM"):
            with self.subTest(decision=decision):
                response = success_response(decision=decision)
                linked = self.link(response)
                self.assertEqual("decision", linked["kind"])
                self.assertEqual(response, linked["pd_response"])
                self.assertNotIn("transform", linked["pd_response"])
                self.assertNotIn("approval", linked["pd_response"])

    def test_two_calls_can_be_linked_in_reverse_order_without_mixing(self):
        first = original_call("req-a", "session-a", "call-a")
        second = original_call("req-b", "session-b", "call-b")
        linked_b = self.link(success_response("req-b", "DENY"), second)
        linked_a = self.link(success_response("req-a", "ALLOW"), first)
        self.assertEqual(("session-a", "call-a", "ALLOW"),
                         (linked_a["tool_call"]["session_id"], linked_a["tool_call"]["call_id"],
                          linked_a["pd_response"]["decision"]))
        self.assertEqual(("session-b", "call-b", "DENY"),
                         (linked_b["tool_call"]["session_id"], linked_b["tool_call"]["call_id"],
                          linked_b["pd_response"]["decision"]))

    def test_mismatched_response_id_is_rejected(self):
        for response in (success_response("other"), failure_response("other")):
            with self.subTest(response=response):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)

    def test_each_missing_original_id_is_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            call = original_call()
            del call[field]
            with self.subTest(field=field):
                with self.assertRaises(DecisionLinkError):
                    self.link(call=call)

    def test_identifier_types_blanks_and_invalid_utf8_are_rejected(self):
        for field in ("request_id", "session_id", "call_id"):
            for value in (None, 1, True, [], {}, "", " ", "\t\n", "\ud800"):
                call = original_call()
                call[field] = value
                with self.subTest(field=field, value=repr(value)):
                    with self.assertRaises(DecisionLinkError):
                        self.link(call=call)

    def test_response_id_is_required_valid_and_compared_verbatim(self):
        for value in (None, 1, True, [], "", " ", "\ud800", " req-004 "):
            response = success_response()
            response["request_id"] = value
            with self.subTest(value=repr(value)):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)
        response = success_response()
        del response["request_id"]
        with self.assertRaises(DecisionLinkError):
            self.link(response)
        call = original_call(" req-004 ")
        linked = self.link(success_response(" req-004 "), call)
        self.assertEqual(" req-004 ", linked["tool_call"]["request_id"])

    def test_pd_failure_is_separate_from_normal_deny(self):
        failure = failure_response()
        linked = self.link(failure)
        self.assertEqual("pd_error", linked["kind"])
        self.assertIsNone(linked["pd_response"]["decision"])
        self.assertEqual(failure, linked["pd_response"])
        self.assertEqual("decision", self.link(success_response(decision="DENY"))["kind"])

    def test_missing_or_invalid_error_object_is_rejected(self):
        for error in (None, "", [], {}, True):
            response = failure_response()
            response["error"] = error
            with self.subTest(error=error):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)
        response = failure_response()
        del response["error"]
        with self.assertRaises(DecisionLinkError):
            self.link(response)

    def test_normal_decision_with_error_is_rejected(self):
        for error in (None, {}, {"code": "FAILURE"}):
            response = success_response()
            response["error"] = error
            with self.subTest(error=error):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)

    def test_missing_or_unsupported_decision_is_rejected(self):
        for decision in ("BLOCK", "HOLD", "ASK", "allow", "WARN", "", None, True, 1, [], {}):
            response = success_response(decision=decision)
            with self.subTest(decision=decision):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)
        response = success_response()
        del response["decision"]
        with self.assertRaises(DecisionLinkError):
            self.link(response)

    def test_non_mapping_inputs_are_rejected(self):
        for value in (None, [], "", 1):
            with self.subTest(value=value):
                with self.assertRaises(DecisionLinkError):
                    link_decision(original_call=value, pd_response=success_response())
                with self.assertRaises(DecisionLinkError):
                    link_decision(original_call=original_call(), pd_response=value)

    def test_nested_original_fields_and_optional_digest_are_preserved(self):
        response = success_response()
        response["future"] = {"nested": [None, True, {"value": "preserve"}]}
        for digest in (None, "sha256:fixture"):
            response["evaluation_digest"] = digest
            with self.subTest(digest=digest):
                linked = self.link(response)
                self.assertEqual(response, linked["pd_response"])
                self.assertNotIn("decision_id", linked["pd_response"])
                self.assertNotIn("reason_code", linked["pd_response"])
                self.assertNotIn("policy_version", linked["pd_response"])

    def test_no_new_required_metadata_fields_are_imposed(self):
        minimal = {"request_id": "req-004", "decision": "ALLOW"}
        self.assertEqual(minimal, self.link(minimal)["pd_response"])

    def test_invalid_optional_containers_and_digest_type_are_rejected(self):
        for field, value in (("reason", None), ("reason", "code"), ("policy", []),
                             ("policy", True), ("evaluation_digest", 1)):
            response = success_response()
            response[field] = value
            with self.subTest(field=field, value=value):
                with self.assertRaises(DecisionLinkError):
                    self.link(response)

    def test_input_and_return_mutations_are_isolated(self):
        call = original_call()
        response = success_response()
        before_call, before_response = deepcopy(call), deepcopy(response)
        linked = self.link(response, call)
        self.assertEqual(before_call, call)
        self.assertEqual(before_response, response)
        call["session_id"] = "changed-session"
        response["policy"]["matched_rule_ids"].append("changed-rule")
        self.assertEqual(before_call["session_id"], linked["tool_call"]["session_id"])
        self.assertEqual(before_response, linked["pd_response"])
        linked["tool_call"]["call_id"] = "changed-call"
        linked["pd_response"]["reason"]["code"] = "changed-reason"
        self.assertEqual(before_call["call_id"], call["call_id"])
        self.assertEqual(before_response["reason"], response["reason"])

    def test_failure_payload_and_separate_results_are_isolated(self):
        failure = failure_response()
        first = self.link(failure)
        second = self.link(failure)
        first["pd_response"]["error"]["message"] = "changed"
        self.assertEqual("synthetic failure", failure["error"]["message"])
        self.assertEqual("synthetic failure", second["pd_response"]["error"]["message"])

    def test_pd_metadata_never_overwrites_original_call_ids(self):
        response = success_response()
        response.update(session_id="other-session", call_id="other-call")
        linked = self.link(response)
        self.assertEqual(" session-1 ", linked["tool_call"]["session_id"])
        self.assertEqual(" 호출-1 ", linked["tool_call"]["call_id"])
        self.assertEqual(response, linked["pd_response"])

    def test_no_execution_calls_or_control_result_are_created(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("must not run")) as run:
            with patch.object(subprocess, "Popen", side_effect=AssertionError("must not spawn")) as popen:
                with patch.object(os, "system", side_effect=AssertionError("must not execute")) as system:
                    with patch.object(socket, "socket", side_effect=AssertionError("must not connect")) as sock:
                        for response in (success_response(), success_response(decision="DENY"),
                                         failure_response()):
                            linked = self.link(response)
                            self.assertEqual({"kind", "tool_call", "pd_response"}, set(linked))
                        run.assert_not_called()
                        popen.assert_not_called()
                        system.assert_not_called()
                        sock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
