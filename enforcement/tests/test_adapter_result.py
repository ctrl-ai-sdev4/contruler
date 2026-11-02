"""Synthetic common EN entry-point tests; no PD/OPA or execution integration."""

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

import ctrlai_enforcement as enforcement
from ctrlai_enforcement import (
    DecisionLinkError,
    PDDecisionError,
    UnsupportedEnforcementDecision,
    build_adapter_result,
)


_IDS = ("request_id", "session_id", "call_id")
_DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")
_INVALID_IDS = (None, 1, True, 1.5, [], {}, b"id", "", " \t\n", "\ud800")
_BUILDERS = {
    "ALLOW": "build_allow_deny_adapter_result",
    "DENY": "build_allow_deny_adapter_result",
    "ESCALATE": "build_escalate_adapter_result",
    "TRANSFORM": "build_transform_adapter_result",
}
_MISSING = object()


def original_call():
    return {
        "request_id": " req-original ", "session_id": " session-original ",
        "call_id": " 호출-original ",
        "tool": {"origin": "built_in", "tool_name": "fixture_tool"},
        "arguments": {"payload": ["synthetic_only_no_execution"]},
    }


def pd_response(decision="ALLOW"):
    response = {
        **{field: original_call()[field] for field in _IDS},
        "decision_id": " 판단-original ", "evaluation_id": " \teval-original \n",
        "decision": decision, "reason_code": "FIXTURE_REASON",
        "reason": {"code": "FIXTURE_REASON"},
        "policy": {"policy_version": "fixture", "matched_rule_ids": ["FIXTURE"]},
        "detail": {"private": {"values": ["internal-audit-only"]}},
        "evaluation_digest": None, "decided_at": "2026-11-02T00:00:00Z",
    }
    if decision == "ESCALATE":
        response["message"] = {
            "title": " Review this request. ",
            "risks": ["risk-z", " risk-a ", "risk-z"], "unchecked": [],
            "future": {"nested": [None, True, {"text": "keep-original"}]},
        }
    elif decision == "TRANSFORM":
        response["transform"] = {
            "operation": "TARGETS_REDUCE", "target": "message_ids", "max": 1,
            "current": 2, "instruction": " Reduce the target list and send again. ",
            "future": {"nested": [None, True, {"text": "keep-original"}]},
        }
    return response


class AdapterResultTests(unittest.TestCase):
    def build(self, *, call=_MISSING, response=_MISSING):
        return build_adapter_result(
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

    def assert_result(self, decision, directive, payload=None):
        call, response = original_call(), pd_response(decision)
        expected = {
            "tool_call": {field: call[field] for field in _IDS},
            "decision_id": response["decision_id"], "evaluation_id": response["evaluation_id"],
            "decision": decision, "directive": directive,
        }
        if payload is not None:
            expected[payload] = deepcopy(response[payload])
        self.assertEqual(expected, self.build(call=call, response=response))

    def test_allow_has_exact_five_field_continue_result(self):
        self.assert_result("ALLOW", "CONTINUE")

    def test_deny_has_exact_five_field_block_result(self):
        self.assert_result("DENY", "BLOCK")

    def test_escalate_has_exact_six_field_user_decision_result(self):
        self.assert_result("ESCALATE", "REQUEST_USER_DECISION", "message")

    def test_transform_has_exact_six_field_revision_result(self):
        self.assert_result("TRANSFORM", "REQUEST_REVISION", "transform")

    def test_each_decision_calls_only_its_existing_adapter_builder(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision), ExitStack() as stack:
                builders = {name: stack.enter_context(patch.object(
                    enforcement, name, wraps=getattr(enforcement, name)))
                    for name in set(_BUILDERS.values())}
                result = self.build(response=pd_response(decision))
                self.assertEqual(decision, result["decision"])
                builders[_BUILDERS[decision]].assert_called_once()
                for name, builder in builders.items():
                    if name != _BUILDERS[decision]:
                        builder.assert_not_called()

    def test_original_and_trace_ids_preserve_whitespace_and_unicode(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                result = self.build(call=call, response=response)
                self.assertEqual({field: call[field] for field in _IDS}, result["tool_call"])
                for field in ("decision_id", "evaluation_id"):
                    self.assertEqual(response[field], result[field])

    def test_mapping_inputs_are_accepted(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                self.assertEqual(self.build(call=call, response=response),
                                 self.build(call=UserDict(call), response=UserDict(response)))

    def test_missing_or_invalid_original_ids_are_rejected(self):
        for decision in _DECISIONS:
            for field in _IDS:
                for value in (_MISSING, *_INVALID_IDS):
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        call = original_call()
                        if value is _MISSING:
                            del call[field]
                        else:
                            call[field] = value
                        self.assert_link_error(call=call, response=pd_response(decision))

    def test_each_pd_link_id_mismatch_is_rejected_without_trimming(self):
        for decision in _DECISIONS:
            for field in _IDS:
                for value in ("other-id", original_call()[field].strip()):
                    with self.subTest(decision=decision, field=field, value=value):
                        response = pd_response(decision)
                        response[field] = value
                        self.assert_link_error(response=response)

    def test_missing_or_invalid_pd_link_ids_are_rejected(self):
        for decision in _DECISIONS:
            for field in _IDS:
                for value in (_MISSING, *_INVALID_IDS):
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        response = pd_response(decision)
                        if value is _MISSING:
                            del response[field]
                        else:
                            response[field] = value
                        self.assert_link_error(response=response)

    def test_missing_or_invalid_pd_trace_ids_are_rejected(self):
        for decision in _DECISIONS:
            for field in ("decision_id", "evaluation_id"):
                for value in (_MISSING, *_INVALID_IDS):
                    with self.subTest(decision=decision, field=field, value=repr(value)):
                        response = pd_response(decision)
                        if value is _MISSING:
                            del response[field]
                        else:
                            response[field] = value
                        self.assert_link_error(response=response)

    def test_nonmapping_inputs_are_rejected(self):
        for value in (None, [], "text", 1, True):
            with self.subTest(argument="original_call", value=value):
                self.assert_link_error(call=value)
            with self.subTest(argument="pd_response", value=value):
                self.assert_link_error(response=value)

    def test_missing_or_malformed_decision_is_link_error(self):
        response = pd_response()
        del response["decision"]
        self.assert_link_error(response=response)
        for decision in (None, 1, True, [], {}):
            with self.subTest(decision=decision):
                self.assert_link_error(response=pd_response(decision))

    def test_unknown_decision_strings_are_unsupported_without_builder_fallback(self):
        with ExitStack() as stack:
            builders = [stack.enter_context(patch.object(enforcement, name))
                        for name in set(_BUILDERS.values())]
            for decision in ("UNKNOWN", "allow", "ALLOW ", "", " "):
                with self.subTest(decision=decision):
                    with self.assertRaises(UnsupportedEnforcementDecision) as caught:
                        self.build(response=pd_response(decision))
                    self.assertEqual(decision, caught.exception.decision)
            for builder in builders:
                builder.assert_not_called()

    def test_pd_failure_precedes_normal_result_ids_and_has_no_pd_layer_attributes(self):
        for extra in ({}, {"session_id": None, "call_id": "other-call",
                           "decision_id": "", "evaluation_id": None}):
            with self.subTest(extra=extra):
                response = {
                    "request_id": original_call()["request_id"], "decision": None,
                    "error": {"code": "DECISION_TIMEOUT", "retryable": True,
                              "message": "PRIVATE_PD_ERROR"}, **extra,
                }
                before = deepcopy(response)
                with self.assertRaises(PDDecisionError) as caught:
                    self.build(response=response)
                self.assertIs(type(caught.exception), PDDecisionError)
                self.assertFalse(hasattr(caught.exception, "code"))
                self.assertFalse(hasattr(caught.exception, "retryable"))
                self.assertNotIn("PRIVATE_PD_ERROR", str(caught.exception))
                self.assertEqual(before, response)

    def test_pd_failure_retains_original_and_request_link_checks(self):
        failure = {"request_id": original_call()["request_id"], "decision": None,
                   "error": {"code": "DECISION_TIMEOUT"}}
        for field in _IDS:
            with self.subTest(original_field=field):
                call = original_call()
                del call[field]
                self.assert_link_error(call=call, response=failure)
        for value in (_MISSING, None, "other-request"):
            with self.subTest(request_id=value):
                response = dict(failure)
                if value is _MISSING:
                    del response["request_id"]
                else:
                    response["request_id"] = value
                self.assert_link_error(response=response)

    def test_pd_failure_requires_nonempty_error_object(self):
        for error in (None, {}, [], "failure"):
            with self.subTest(error=error):
                self.assert_link_error(response={**pd_response(None), "error": error})

    def test_normal_decision_with_error_is_rejected(self):
        for decision in _DECISIONS:
            for error in (None, {}, {"code": "X"}):
                with self.subTest(decision=decision, error=error):
                    self.assert_link_error(response={**pd_response(decision), "error": error})

    def test_existing_escalate_message_validation_is_preserved(self):
        for message in (
            _MISSING, None, [], {},
            {"title": "", "risks": ["risk"], "unchecked": []},
            {"title": "review", "risks": [], "unchecked": []},
            {"title": "review", "risks": [""], "unchecked": []},
            {"title": "review", "risks": "risk", "unchecked": []},
            {"title": "review", "risks": ["risk"]},
        ):
            with self.subTest(message=message):
                response = pd_response("ESCALATE")
                if message is _MISSING:
                    del response["message"]
                else:
                    response["message"] = message
                self.assert_link_error(response=response)

    def test_existing_transform_validation_is_preserved(self):
        for transform in (_MISSING, None, [], {}):
            with self.subTest(transform=transform):
                response = pd_response("TRANSFORM")
                if transform is _MISSING:
                    del response["transform"]
                else:
                    response["transform"] = transform
                self.assert_link_error(response=response)
        for field, value in (("operation", "OTHER"), ("target", 1), ("max", True),
                             ("max", -1), ("current", 1.5), ("instruction", "")):
            with self.subTest(field=field, value=value):
                response = pd_response("TRANSFORM")
                response["transform"][field] = value
                self.assert_link_error(response=response)

    def test_opposite_payload_key_is_still_rejected(self):
        for decision, field in (("ESCALATE", "transform"), ("TRANSFORM", "message")):
            for value in (None, {}):
                with self.subTest(decision=decision, value=value):
                    self.assert_link_error(response={**pd_response(decision), field: value})

    def test_schema_allowed_payload_values_are_not_rewritten(self):
        response = pd_response("ESCALATE")
        response["message"] = {"title": " ", "risks": [], "unchecked": ["\t", "\t"]}
        self.assertEqual(response["message"], self.build(response=response)["message"])
        response = pd_response("TRANSFORM")
        response["transform"].update(target=None, max=1.0, current=None, instruction=" ")
        self.assertEqual(response["transform"], self.build(response=response)["transform"])

    def test_audit_and_execution_data_are_not_exposed(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                call["context"] = {"private": ["original-context"]}
                response["future_audit"] = {"private": ["do-not-expose"]}
                result = self.build(call=call, response=response)
                keys = {"tool_call", "decision_id", "evaluation_id", "decision", "directive"}
                if decision == "ESCALATE":
                    keys.add("message")
                elif decision == "TRANSFORM":
                    keys.add("transform")
                self.assertEqual(keys, set(result))
                self.assertEqual(set(_IDS), set(result["tool_call"]))

    def test_existing_linker_metadata_validation_is_preserved(self):
        for decision in _DECISIONS:
            for field, value in (("reason", None), ("policy", []), ("evaluation_digest", 1)):
                with self.subTest(decision=decision, field=field):
                    self.assert_link_error(response={**pd_response(decision), field: value})

    def test_direct_builders_keep_their_existing_contracts(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                direct = getattr(enforcement, _BUILDERS[decision])
                expected = self.build(call=call, response=response)
                self.assertEqual(expected, direct(original_call=call, pd_response=response))
                legacy = dict(response)
                del legacy["session_id"]
                del legacy["call_id"]
                if decision in ("ALLOW", "DENY"):
                    del legacy["decision_id"]
                    del legacy["evaluation_id"]
                    result = enforcement.build_allow_deny_result(
                        original_call=call, pd_response=legacy)
                    self.assertEqual({field: expected[field] for field in
                                      ("tool_call", "decision", "directive")}, result)
                else:
                    self.assertEqual(expected, direct(original_call=call, pd_response=legacy))
                    del legacy["decision_id"]
                    del legacy["evaluation_id"]
                    payload = "message" if decision == "ESCALATE" else "transform"
                    internal = (enforcement.build_escalate_result if decision == "ESCALATE"
                                else enforcement.build_transform_result)
                    self.assertEqual({field: expected[field] for field in
                                      ("tool_call", "decision", payload)},
                                     internal(original_call=call, pd_response=legacy))
                self.assert_link_error(call=call, response=legacy)

    def test_current_result_never_uses_previous_success_or_original_trace_metadata(self):
        call = original_call()
        previous = self.build(call=call)
        call.update(decision_id="not-pd-decision", evaluation_id="not-pd-evaluation")
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                current = pd_response(decision)
                current.update(decision_id="dec-current", evaluation_id="eval-current")
                result = self.build(call=call, response=current)
                self.assertEqual(("dec-current", "eval-current", decision),
                                 (result["decision_id"], result["evaluation_id"], result["decision"]))
                for field in ("session_id", "call_id", "decision_id", "evaluation_id"):
                    incomplete = dict(current)
                    del incomplete[field]
                    self.assert_link_error(call=call, response=incomplete)
        with self.assertRaises(PDDecisionError):
            self.build(call=call, response={"request_id": call["request_id"], "decision": None,
                                           "error": {"code": "DECISION_TIMEOUT"}})
        self.assertEqual("ALLOW", previous["decision"])
        self.assertEqual(" 판단-original ", previous["decision_id"])

    def test_success_and_output_mutation_do_not_change_inputs(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                before_call, before_response = deepcopy(call), deepcopy(response)
                result = self.build(call=call, response=response)
                self.assertEqual(before_call, call)
                self.assertEqual(before_response, response)
                result["tool_call"]["call_id"] = "changed-call"
                result["decision_id"] = "changed-decision"
                for payload in ("message", "transform"):
                    if payload in result:
                        result[payload]["future"]["nested"][2]["text"] = "changed-payload"
                self.assertEqual(before_call, call)
                self.assertEqual(before_response, response)

    def test_later_input_mutation_does_not_change_results(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                result = self.build(call=call, response=response)
                before = deepcopy(result)
                call.update(request_id="changed-request", call_id="changed-call")
                call["arguments"]["payload"].append("changed")
                response.update(decision="DENY", decision_id="changed-decision", evaluation_id="changed-eval")
                response["detail"]["private"]["values"].append("changed")
                for payload in ("message", "transform"):
                    if payload in response:
                        response[payload]["future"]["nested"][2]["text"] = "changed-payload"
                self.assertEqual(before, result)

    def test_repeated_inputs_produce_equal_independent_results(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                first = self.build(call=call, response=response)
                second = self.build(call=call, response=response)
                self.assertEqual(first, second)
                before_second = deepcopy(second)
                first["tool_call"]["session_id"] = "changed-session"
                for payload in ("message", "transform"):
                    if payload in first:
                        first[payload]["future"]["nested"][2]["text"] = "changed-payload"
                self.assertEqual(before_second, second)

    def test_validation_dispatch_and_payload_use_snapshot_when_source_changes(self):
        for decision in _DECISIONS:
            with self.subTest(decision=decision):
                call, response = original_call(), pd_response(decision)
                expected = self.build(call=call, response=response)
                real_builder = getattr(enforcement, _BUILDERS[decision])

                def change_source_then_build(**kwargs):
                    call.update(request_id="changed-request", session_id="changed-session", call_id="changed-call")
                    response.update(request_id="changed-request", session_id="changed-session", call_id="changed-call",
                                    decision="DENY", decision_id="changed-decision", evaluation_id="changed-eval")
                    for payload in ("message", "transform"):
                        if payload in response:
                            response[payload]["future"]["nested"][2]["text"] = "changed-payload"
                    return real_builder(**kwargs)

                with patch.object(enforcement, _BUILDERS[decision], side_effect=change_source_then_build):
                    self.assertEqual(expected, self.build(call=call, response=response))

    def test_existing_builder_errors_propagate_unchanged(self):
        for decision in _DECISIONS:
            for error in (DecisionLinkError("synthetic payload error"), PDDecisionError("synthetic PD failure")):
                with self.subTest(decision=decision, error=error):
                    with patch.object(enforcement, _BUILDERS[decision], side_effect=error):
                        with self.assertRaises(type(error)) as caught:
                            self.build(response=pd_response(decision))
                    self.assertIs(error, caught.exception)

    def test_copy_failures_are_link_errors_without_private_details(self):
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
                self.assertEqual("Adapter inputs cannot be copied", str(caught.exception))

    def test_success_and_failure_do_not_execute_tools_io_generate_ids_or_import_services(self):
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
            importer = stack.enter_context(patch("builtins.__import__", side_effect=AssertionError("no runtime imports")))
            for decision in _DECISIONS:
                self.build(response=pd_response(decision))
                self.assert_link_error(response={**pd_response(decision), "evaluation_id": None})
            with self.assertRaises(PDDecisionError):
                self.build(response={"request_id": original_call()["request_id"], "decision": None,
                                     "error": {"code": "SYNTHETIC_FAILURE"}})
            with self.assertRaises(UnsupportedEnforcementDecision):
                self.build(response=pd_response("UNKNOWN"))
            tool.assert_not_called()
            file_open.assert_not_called()
            importer.assert_not_called()
            for guard in guards:
                guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
