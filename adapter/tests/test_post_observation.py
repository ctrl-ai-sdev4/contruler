"""Synthetic POST acquisition only; no Hermes, MCP, servers or Tool execution.

These fixtures exercise the Adapter boundary. They do not prove that a live
Hermes route emits POST, uses canonical IDs, or supplies an untransformed result.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import importlib
import importlib.util
import io
import logging
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")

# Independent fixture budgets matching the approved initial protection. Boundary
# tests can replace individual values; these are not measured operational sizing.
TEST_LIMITS = adapter.PostToolObservationLimits(
    max_records=64, max_result_bytes=1024 * 1024,
    max_record_bytes=2 * 1024 * 1024, max_total_bytes=16 * 1024 * 1024,
    max_copy_nodes=10_000, max_copy_depth=64,
)


def fixture(**overrides):
    payload = {
        "tool_name": "terminal", "args": {"command": "pwd"},
        "result": '{"output":"/synthetic","exit_code":0,"error":null}',
        "status": "ok", "error_type": None, "error_message": None,
        "task_id": "task_post", "session_id": " session_post ",
        "tool_call_id": " call_post ", "turn_id": "turn_post",
        "api_request_id": "api_post", "duration_ms": 0,
        "middleware_trace": [], "telemetry_schema_version": "hermes.observer.v1",
    }
    payload.update(overrides)
    return payload


class PostObservationTests(unittest.TestCase):
    def setUp(self):
        self.buffer = adapter._PostObservationBuffer(limits=TEST_LIMITS)
        self.enterContext(patch.object(adapter, "_post_tool_observations", self.buffer))
        self.addCleanup(self.buffer.close)
        self.socket = self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.process = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("process forbidden")))

    def tearDown(self):
        self.socket.assert_not_called()
        self.process.assert_not_called()

    def drain(self):
        while adapter.take_post_tool_observation() is not None:
            pass

    def capture(self, payload):
        self.assertIsNone(adapter._on_post_tool_call(**payload))
        observation = adapter.take_post_tool_observation()
        self.assertIsInstance(observation, adapter.PostToolObservation)
        self.assertIsNone(adapter.take_post_tool_observation())
        return observation

    def test_registration_hands_post_callback_to_legacy_and_policy_contexts(self):
        for settings in ({}, {"ctrlai_execution_mode": "policy", "ctrlai_guard_port": 12345},
                         {"ctrlai_execution_mode": None}):
            context = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
            with patch.object(adapter, "_policy_g3_disabled", return_value=True):
                adapter.register(context)
            self.assertEqual(2, context.register_hook.call_count)
            hooks = dict(call.args for call in context.register_hook.call_args_list)
            self.assertEqual({"pre_tool_call", "post_tool_call"}, set(hooks))
            self.assertIs(adapter._on_post_tool_call, hooks["post_tool_call"])
            context.on_unload.assert_called_once()
            self.assertIsNone(hooks["post_tool_call"](**fixture()))
            self.assertEqual("terminal", adapter.take_post_tool_observation().fields["tool_name"])
            self.assertIsNone(adapter.take_post_tool_observation())

    def test_builtin_string_and_mcp_rendered_string_are_retained_verbatim(self):
        for name, result in (
            ("terminal", fixture()["result"]),
            ("mcp__fixture__list_gmail_labels", '{"result":"Found 1 labels: SYNTHETIC_LABEL"}'),
            ("mcp__fixture__search_gmail_messages", '{"result":"Message ID: synthetic-message",'
             '"structuredContent":{"result":"synthetic summary"},"_meta":{"synthetic":true}}'),
        ):
            with self.subTest(name=name):
                payload = fixture(tool_name=name, result=result)
                observation = self.capture(payload)
                self.assertEqual(payload, dict(observation.fields))
                self.assertIs(str, type(observation.fields["result"]))
                self.assertEqual("PRESENT", observation.field_states["result"])
                self.assertEqual("NULL", observation.field_states["error_type"])
                self.assertEqual("PRESENT", observation.field_states["duration_ms"])

    def test_multimodal_dict_is_detached_without_serializing_or_truncating(self):
        result = {"_multimodal": True, "content": [
            {"type": "text", "text": "SYNTHETIC_GMAIL_DATA"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,SYNTHETIC"}},
        ], "text_summary": "synthetic summary", "extra": "x" * 300_000}
        payload = fixture(result=result, middleware_trace=[{"plugin": "synthetic"}])
        observation = self.capture(payload)
        self.assertEqual(result, observation.fields["result"])
        self.assertIsNot(result, observation.fields["result"])
        result["content"][0]["text"] = "changed"
        payload["args"]["command"] = "changed"
        payload["middleware_trace"][0]["plugin"] = "changed"
        self.assertEqual("SYNTHETIC_GMAIL_DATA", observation.fields["result"]["content"][0]["text"])
        self.assertEqual("pwd", observation.fields["args"]["command"])
        self.assertEqual("synthetic", observation.fields["middleware_trace"][0]["plugin"])
        self.assertEqual(300_000, len(observation.fields["result"]["extra"]))
        with self.assertRaises(TypeError):
            observation.fields["status"] = "changed"
        with self.assertRaises(TypeError):
            observation.field_states["status"] = "changed"

    def test_shared_and_cyclic_native_containers_are_preserved(self):
        shared = []
        result = {"first": shared, "second": shared}
        shared.append(result)
        observation = self.capture(fixture(result=result))
        captured = observation.fields["result"]
        self.assertIsNot(result, captured)
        self.assertIs(captured["first"], captured["second"])
        self.assertIs(captured, captured["first"][0])

    def test_missing_null_empty_and_wrong_type_are_distinct(self):
        for name, empty, invalid in (
            ("result", "", 42), ("args", {}, "invalid"),
            ("status", " ", {}), ("error_type", "", []),
            ("error_message", "", False), ("tool_call_id", "", 42),
            ("session_id", "", []), ("middleware_trace", [], {}),
            ("tool_name", "", []), ("task_id", "", 42),
            ("turn_id", "", {}), ("api_request_id", "", False),
            ("telemetry_schema_version", "", []),
        ):
            for state, value in (("NOT_PROVIDED", adapter._NOT_PROVIDED),
                                 ("NULL", None), ("EMPTY", empty), ("INVALID_TYPE", invalid)):
                with self.subTest(field=name, state=state):
                    payload = fixture()
                    if state == "NOT_PROVIDED":
                        del payload[name]
                    else:
                        payload[name] = value
                    observation = self.capture(payload)
                    self.assertEqual(state, observation.field_states[name])
                    if state == "NOT_PROVIDED":
                        self.assertNotIn(name, observation.fields)
                    else:
                        self.assertEqual(value, observation.fields[name])
        observation = self.capture(fixture(result={}))
        self.assertEqual("EMPTY", observation.field_states["result"])
        for duration in (True, "0", 0.5):
            observation = self.capture(fixture(duration_ms=duration))
            self.assertEqual("INVALID_TYPE", observation.field_states["duration_ms"])
            self.assertEqual(duration, observation.fields["duration_ms"])
        observation = self.capture(fixture(duration_ms=-1))
        self.assertEqual("PRESENT", observation.field_states["duration_ms"])
        self.assertEqual(-1, observation.fields["duration_ms"])

    def test_status_and_errors_are_observations_not_execution_verdicts(self):
        for status in ("ok", "error", "blocked", "timeout", "cancelled", "future_status"):
            payload = fixture(status=status, result='{"error":"SYNTHETIC_ERROR"}',
                              error_type="synthetic_error_type", error_message="SYNTHETIC_ERROR")
            observation = self.capture(payload)
            self.assertEqual(payload, dict(observation.fields))
            self.assertNotIn("execution", observation.fields)
            self.assertNotIn("executed", observation.fields)
        # Identical error observations can accompany different actual executions;
        # A5-1 retains the observation without inventing an execution fact.
        first = self.capture(fixture(status="error", result=None))
        second = self.capture(fixture(status="error", result=None))
        self.assertEqual(dict(first.fields), dict(second.fields))

    def assert_execution_unknown(self, assessment):
        self.assertEqual({
            "handler_entry": "EXECUTION_UNKNOWN",
            "external_request": "EXECUTION_UNKNOWN",
            "external_effect": "EXECUTION_UNKNOWN",
        }, dict(assessment.execution_states))
        self.assertEqual("POST_OBSERVATION_ONLY", assessment.evidence_scope)
        self.assertIn("POST_RECEIVED", assessment.evidence)
        self.assertTrue(assessment.unknown_reasons)

    def test_execution_assessment_status_result_and_duration_do_not_prove_execution(self):
        for status in ("ok", "error", "timeout", "cancelled", "future_status"):
            for result in ('{"success":true}', '{"error":"SYNTHETIC_ERROR"}',
                           {"success": True}, {"error": "SYNTHETIC_ERROR"}):
                with self.subTest(status=status, result=result):
                    observation = self.capture(fixture(status=status, result=result, duration_ms=9000))
                    assessment = adapter.assess_post_tool_execution(observation)
                    self.assert_execution_unknown(assessment)
                    self.assertIs(observation, assessment.observation)
                    self.assertIn("RESULT_IS_NOT_EXECUTION_PROOF", assessment.unknown_reasons)
                    self.assertIn("STATUS_IS_NOT_EXECUTION_PROOF", assessment.unknown_reasons)
                    self.assertIn("DURATION_REPORTED", assessment.evidence)
        self.assert_execution_unknown(adapter.assess_post_tool_execution(
            self.capture({"duration_ms": 9000})))

    def test_execution_assessment_distinguishes_missing_null_empty_and_invalid_result(self):
        for state, value in (("NOT_PROVIDED", adapter._NOT_PROVIDED), ("NULL", None),
                             ("EMPTY", ""), ("EMPTY", {}), ("INVALID_TYPE", 42)):
            with self.subTest(state=state, value=value):
                payload = fixture()
                if state == "NOT_PROVIDED":
                    del payload["result"]
                else:
                    payload["result"] = value
                observation = self.capture(payload)
                assessment = adapter.assess_post_tool_execution(observation)
                self.assert_execution_unknown(assessment)
                self.assertEqual(state, assessment.observation.field_states["result"])
                self.assertIn(f"result:{state}", assessment.unknown_reasons)
                self.assertEqual(state != "NOT_PROVIDED", "RESULT_CAPTURED" in assessment.evidence)

    def test_execution_assessment_capture_failure_is_partial_observation_not_partial_execution(self):
        for field in ("result", "args", "status", "error_type", "session_id", "tool_call_id"):
            with self.subTest(field=field):
                payload = fixture(status="blocked", error_type="plugin_block")
                original = adapter._snapshot_post_field

                def fail_one(value, **budget):
                    if value is payload[field]:
                        raise RuntimeError("SYNTHETIC_COPY_FAILURE")
                    return original(value, **budget)

                with patch.object(adapter, "_snapshot_post_field", side_effect=fail_one):
                    observation = self.capture(payload)
                assessment = adapter.assess_post_tool_execution(observation)
                self.assert_execution_unknown(assessment)
                self.assertEqual("PRESENT", observation.field_states[field])
                self.assertEqual("CAPTURE_FAILED", observation.capture_states[field])
                self.assertNotIn(field, observation.fields)
                self.assertIn(f"{field}:CAPTURE_FAILED", assessment.unknown_reasons)
                if field in ("status", "error_type"):
                    self.assertNotIn("PRE_DISPATCH_BLOCK_REPORTED", assessment.evidence)

    def test_execution_assessment_mcp_uncertain_result_is_not_non_execution(self):
        for result in (
            '{"error":"SYNTHETIC_TRANSPORT_ERROR","outcome_uncertain":true}',
            {"error": "SYNTHETIC_TRANSPORT_ERROR", "outcome_uncertain": True},
        ):
            observation = self.capture(fixture(tool_name="mcp__fixture__write", status="error", result=result))
            assessment = adapter.assess_post_tool_execution(observation)
            self.assert_execution_unknown(assessment)
            self.assertIs(observation.fields["result"], assessment.observation.fields["result"])
            self.assertEqual(result, assessment.observation.fields["result"])
            self.assertIn("STATUS_ERROR_REPORTED", assessment.evidence)

    def test_execution_assessment_block_markers_do_not_verify_branch_or_policy_cause(self):
        for status, error_type, reported in (
            ("blocked", "plugin_block", True), ("blocked", None, False),
            ("error", "plugin_block", False), ("ok", "plugin_block", False),
        ):
            for message in ("SYNTHETIC_POLICY_DENY", "SYNTHETIC_PRE_TRANSPORT_FAILURE"):
                with self.subTest(status=status, error_type=error_type, message=message):
                    observation = self.capture(fixture(status=status, error_type=error_type,
                                                       error_message=message))
                    assessment = adapter.assess_post_tool_execution(observation)
                    self.assert_execution_unknown(assessment)
                    self.assertEqual(reported, "PRE_DISPATCH_BLOCK_REPORTED" in assessment.evidence)
                    if reported:
                        self.assertIn("PRE_BLOCK_BRANCH_UNVERIFIED", assessment.unknown_reasons)
                        self.assertIn("BLOCK_CAUSE_UNCONFIRMED", assessment.unknown_reasons)

    def test_execution_assessment_missing_or_unusable_status_and_ids_explain_insufficient_evidence(self):
        observation = self.capture({})
        assessment = adapter.assess_post_tool_execution(observation)
        self.assert_execution_unknown(assessment)
        for field in ("status", "result", "session_id", "tool_call_id"):
            self.assertIn(f"{field}:NOT_PROVIDED", assessment.unknown_reasons)
        for field in ("status", "session_id", "tool_call_id"):
            for value, state in ((None, "NULL"), (" ", "EMPTY"), ({}, "INVALID_TYPE")):
                with self.subTest(field=field, value=value):
                    assessment = adapter.assess_post_tool_execution(self.capture(fixture(**{field: value})))
                    self.assert_execution_unknown(assessment)
                    self.assertIn(f"{field}:{state}", assessment.unknown_reasons)

    def test_execution_assessment_does_not_copy_mutate_consume_or_log(self):
        shared = ["SYNTHETIC_PRIVATE_RESULT"]
        result = {"first": shared, "second": shared}
        shared.append(result)
        observation = self.capture(fixture(result=result))
        self.buffer.capture(fixture(tool_call_id="pending"))
        before = dict(adapter.read_post_tool_observation_diagnostics())
        mappings = (observation.fields, observation.field_states,
                    observation.capture_states, observation.capture_errors)
        metadata_before = tuple(dict(mapping) for mapping in mappings[1:])
        field_names_before = tuple(observation.fields)
        args_before = dict(observation.fields["args"])
        output = io.StringIO()
        with patch.object(adapter, "_snapshot_post_field", side_effect=AssertionError("no copy")), \
                patch.object(adapter, "take_post_tool_observation", side_effect=AssertionError("no take")), \
                patch.object(adapter.logger, "handle", side_effect=AssertionError("no log")), \
                redirect_stdout(output), redirect_stderr(output):
            first = adapter.assess_post_tool_execution(observation)
            second = adapter.assess_post_tool_execution(observation)
            output.write(repr(first))
        self.assertNotIn("SYNTHETIC_PRIVATE_RESULT", output.getvalue())
        self.assertIs(observation, first.observation)
        self.assertEqual(first.execution_states, second.execution_states)
        self.assertEqual(first.evidence, second.evidence)
        self.assertEqual(first.unknown_reasons, second.unknown_reasons)
        self.assertTrue(all(original is current for original, current in zip(mappings, (
            observation.fields, observation.field_states, observation.capture_states, observation.capture_errors))))
        self.assertEqual(metadata_before, tuple(dict(mapping) for mapping in mappings[1:]))
        self.assertEqual(field_names_before, tuple(observation.fields))
        self.assertEqual(args_before, observation.fields["args"])
        captured = observation.fields["result"]
        self.assertEqual("SYNTHETIC_PRIVATE_RESULT", captured["first"][0])
        self.assertIs(captured["first"], captured["second"])
        self.assertIs(captured, captured["first"][1])
        self.assertEqual(before, dict(adapter.read_post_tool_observation_diagnostics()))
        self.assertEqual("pending", adapter.take_post_tool_observation().fields["tool_call_id"])
        with self.assertRaises(TypeError):
            first.execution_states["handler_entry"] = "EXECUTED"

    def test_execution_assessment_rejects_absent_record_without_fabricating_post(self):
        before = dict(adapter.read_post_tool_observation_diagnostics())
        self.assertIsNone(adapter.take_post_tool_observation())
        with self.assertRaises(TypeError):
            adapter.assess_post_tool_execution(None)
        self.assertEqual(before, dict(adapter.read_post_tool_observation_diagnostics()))
        self.assertIsNone(adapter.take_post_tool_observation())

    def test_empty_queue_and_pre_without_post_do_not_fabricate_observations(self):
        self.assertIsNone(adapter.take_post_tool_observation())
        with patch.object(adapter, "adapter_entry"), patch.object(adapter.os.environ, "get", return_value=None):
            self.assertIsNone(adapter._on_pre_tool_call(tool_name="terminal", args={"command": "pwd"}))
        self.assertIsNone(adapter.take_post_tool_observation())
        # POST without PRE is still a received observation, not a pairing claim.
        observation = self.capture({"result": None})
        self.assertEqual({"result": None}, dict(observation.fields))
        self.assertEqual("NOT_PROVIDED", observation.field_states["status"])
        self.assertEqual("NOT_PROVIDED", observation.field_states["tool_call_id"])

    def test_out_of_order_duplicate_and_mismatched_ids_are_not_repaired_or_overwritten(self):
        payloads = [fixture(tool_call_id="call_B"), fixture(tool_call_id="call_A"),
                    fixture(tool_call_id="call_A", session_id="different_session"),
                    fixture(tool_call_id="call_B")]
        for payload in payloads:
            adapter._on_post_tool_call(**payload)
        observations = [adapter.take_post_tool_observation() for _ in payloads]
        self.assertEqual(payloads, [dict(item.fields) for item in observations])
        self.assertIsNone(adapter.take_post_tool_observation())

    def test_concurrent_delivery_keeps_each_result_with_its_received_ids(self):
        def deliver(index):
            return adapter._on_post_tool_call(**fixture(
                tool_call_id=f"call_{index}", result={"synthetic_index": index}))
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual([None] * 32, list(pool.map(deliver, range(32))))
        observations = [adapter.take_post_tool_observation() for _ in range(32)]
        self.assertEqual({f"call_{index}" for index in range(32)},
                         {item.fields["tool_call_id"] for item in observations})
        for item in observations:
            self.assertEqual(f"call_{item.fields['result']['synthetic_index']}", item.fields["tool_call_id"])
        self.assertIsNone(adapter.take_post_tool_observation())

    def test_supplied_result_is_not_recovered_or_retransformed(self):
        # Simulate direct/concurrent pre-transform data and sequential data that
        # was already transformed. No claim about a live Hermes path is made.
        for result in ('{"result":"synthetic original"}', "synthetic transformed"):
            self.assertEqual(result, self.capture(fixture(result=result)).fields["result"])

    def test_unknown_values_are_not_retained_as_successful_snapshots(self):
        class ForeignValue:
            def __deepcopy__(self, memo):
                raise AssertionError("foreign deepcopy forbidden")

            def __repr__(self):
                raise AssertionError("foreign repr forbidden")

        value = ForeignValue()
        observation = self.capture(fixture(result=value))
        self.assertNotIn("result", observation.fields)
        self.assertEqual("INVALID_TYPE", observation.field_states["result"])
        self.assertEqual("CAPTURE_FAILED", observation.capture_states["result"])
        self.assertEqual("UNSUPPORTED_TYPE", observation.capture_errors["result"])
        self.assertEqual(" call_post ", observation.fields["tool_call_id"])
        self.assertIn("PostToolObservation", repr(observation))

    def test_payload_and_capture_exception_are_not_exposed_in_logs_or_repr(self):
        secret = "SYNTHETIC_PRIVATE_GMAIL_ARGUMENT_AUTH_ERROR"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        payload = fixture(tool_name=secret, tool_call_id=secret, args={secret: secret},
                          result={"result": secret}, status=secret, error_type=secret,
                          error_message=secret, middleware_trace=[{secret: secret}],
                          authorization=secret, execution="NOT_EXECUTED")
        with redirect_stdout(output), redirect_stderr(output):
            observation = self.capture(payload)
            output.write(repr(observation))
            self.assertNotIn("authorization", observation.fields)
            self.assertNotIn("execution", observation.fields)
            with patch.object(adapter, "_copy_hook_containers", side_effect=RuntimeError(secret)):
                self.assertIsNone(adapter._on_post_tool_call(**payload))
            failed = adapter.take_post_tool_observation()
            self.assertEqual({}, dict(failed.fields))
            self.assertTrue(all(state == "CAPTURE_FAILED" for state in failed.capture_states.values()))
            self.assertEqual({"COPY_ERROR"}, set(failed.capture_errors.values()))
            output.write(repr(failed))
            output.write(repr(adapter.read_post_tool_observation_diagnostics()))
            self.assertIsNone(adapter.take_post_tool_observation())
        self.assertNotIn(secret, output.getvalue())

    def test_copy_failure_is_isolated_to_each_supplied_field(self):
        original = adapter._snapshot_post_field
        for field in ("args", "result", "middleware_trace"):
            with self.subTest(field=field):
                payload = fixture(status="error", error_type="tool_error",
                                  error_message="SYNTHETIC_TOOL_ERROR")
                target = payload[field]

                def fail_one(value, **budget):
                    if value is target:
                        raise RuntimeError("SYNTHETIC_PRIVATE_COPY_ERROR")
                    return original(value, **budget)

                with patch.object(adapter, "_snapshot_post_field", side_effect=fail_one):
                    observation = self.capture(payload)
                self.assertEqual({key: value for key, value in payload.items() if key != field},
                                 dict(observation.fields))
                self.assertEqual("CAPTURE_FAILED", observation.capture_states[field])
                self.assertEqual("COPY_ERROR", observation.capture_errors[field])
                self.assertEqual(" call_post ", observation.fields["tool_call_id"])
                self.assertEqual(" session_post ", observation.fields["session_id"])
                self.assertEqual("error", observation.fields["status"])
                self.assertEqual("tool_error", observation.fields["error_type"])
                self.assertEqual("SYNTHETIC_TOOL_ERROR", observation.fields["error_message"])
                self.assertEqual("CAPTURED", observation.capture_states["status"])

    def test_missing_null_and_failed_capture_have_independent_states(self):
        missing = self.capture({"status": "ok"})
        null = self.capture({"status": "ok", "result": None})
        original = adapter._snapshot_post_field

        def fail_result(value, **budget):
            if value == "fail_copy":
                raise ValueError("SYNTHETIC_PRIVATE")
            return original(value, **budget)

        with patch.object(adapter, "_snapshot_post_field", side_effect=fail_result):
            failed = self.capture({"status": "ok", "result": "fail_copy"})
        self.assertEqual("NOT_PROVIDED", missing.field_states["result"])
        self.assertEqual("NOT_PROVIDED", missing.capture_states["result"])
        self.assertEqual("NULL", null.field_states["result"])
        self.assertEqual("CAPTURED", null.capture_states["result"])
        self.assertIsNone(null.fields["result"])
        self.assertEqual("PRESENT", failed.field_states["result"])
        self.assertEqual("CAPTURE_FAILED", failed.capture_states["result"])
        self.assertNotIn("result", failed.fields)

    def test_nested_unsupported_object_does_not_leak_a_mutable_reference(self):
        original = {"items": ({"mutable": []},)}
        observation = self.capture(fixture(result=original))
        original["items"][0]["mutable"].append("changed")
        self.assertEqual("PRESENT", observation.field_states["result"])
        self.assertEqual("CAPTURE_FAILED", observation.capture_states["result"])
        self.assertEqual("UNSUPPORTED_TYPE", observation.capture_errors["result"])
        self.assertNotIn("result", observation.fields)

    def test_count_overflow_rejects_new_record_before_copy_and_keeps_old(self):
        buffer = adapter._PostObservationBuffer(limits=replace(TEST_LIMITS, max_records=1))
        buffer.capture(fixture(tool_call_id="first"))
        with patch.object(adapter, "_snapshot_post_field", side_effect=AssertionError("must not copy")) as copy:
            buffer.capture(fixture(tool_call_id="rejected"))
        copy.assert_not_called()
        diagnostics = buffer.diagnostics()
        self.assertEqual(1, diagnostics["pending_records"])
        self.assertEqual(1, diagnostics["records_rejected_count"])
        self.assertEqual("first", buffer.take().fields["tool_call_id"])
        self.assertIsNone(buffer.take())
        self.assertEqual(0, buffer.diagnostics()["pending_bytes"])
        buffer.capture(fixture(tool_call_id="next"))
        self.assertEqual("next", buffer.take().fields["tool_call_id"])

    def test_total_byte_overflow_keeps_existing_record_and_releases_on_take(self):
        payload = fixture(result=None)
        probe = adapter._PostObservationBuffer(limits=TEST_LIMITS)
        probe.capture(payload)
        size = probe.diagnostics()["pending_bytes"]
        probe.close()
        # Measure the native-size accounting on this interpreter rather than
        # assuming CPython object headers have an approved fixed byte size.
        limits = replace(TEST_LIMITS, max_result_bytes=sys.getsizeof(None), max_record_bytes=size,
                         max_total_bytes=size)
        buffer = adapter._PostObservationBuffer(limits=limits)
        buffer.capture(payload)
        first_size = buffer.diagnostics()["pending_bytes"]
        self.assertGreater(first_size, 0)
        buffer.capture(payload)
        self.assertEqual(1, buffer.diagnostics()["records_rejected_bytes"])
        self.assertEqual(first_size, buffer.diagnostics()["pending_bytes"])
        self.assertEqual(payload["tool_call_id"], buffer.take().fields["tool_call_id"])
        self.assertIsNone(buffer.take())
        buffer.capture(payload)
        self.assertIsNotNone(buffer.take())

    def test_record_metadata_overflow_is_reported_without_a_raw_diagnostic(self):
        limits = replace(TEST_LIMITS, max_result_bytes=1, max_record_bytes=1, max_total_bytes=1)
        buffer = adapter._PostObservationBuffer(limits=limits)
        buffer.capture(fixture())
        self.assertIsNone(buffer.take())
        self.assertEqual(1, buffer.diagnostics()["records_rejected_size"])
        self.assertEqual(0, buffer.diagnostics()["pending_bytes"])

    def test_large_result_node_and_depth_limits_preserve_other_fields(self):
        for limits, result, reason in (
            (replace(TEST_LIMITS, max_result_bytes=1), "large synthetic result", "BYTE_LIMIT"),
            (replace(TEST_LIMITS, max_copy_nodes=3), {"items": [1, 2, 3]}, "NODE_LIMIT"),
            (replace(TEST_LIMITS, max_copy_depth=1), {"items": [{"nested": True}]}, "DEPTH_LIMIT"),
        ):
            with self.subTest(reason=reason):
                buffer = adapter._PostObservationBuffer(limits=limits)
                buffer.capture(fixture(result=result))
                observation = buffer.take()
                self.assertEqual("CAPTURE_FAILED", observation.capture_states["result"])
                self.assertEqual(reason, observation.capture_errors["result"])
                self.assertNotIn("result", observation.fields)
                self.assertEqual(" call_post ", observation.fields["tool_call_id"])
                self.assertEqual(" session_post ", observation.fields["session_id"])
                self.assertEqual("ok", observation.fields["status"])
                self.assertGreaterEqual(buffer.diagnostics()["fields_budget_exceeded"], 1)

    def test_unload_discards_pending_data_and_rejects_late_post(self):
        context = SimpleNamespace(get_config=lambda key, default: default,
                                  register_hook=Mock(), on_unload=Mock())
        adapter.register(context)
        adapter._on_post_tool_call(**fixture())
        close = context.on_unload.call_args.args[0]
        close()
        close()  # Idempotent; no duplicate cleared count.
        self.assertIsNone(adapter.take_post_tool_observation())
        self.assertEqual(1, adapter.read_post_tool_observation_diagnostics()["records_cleared"])
        adapter._on_post_tool_call(**fixture(result="late synthetic result"))
        diagnostics = adapter.read_post_tool_observation_diagnostics()
        self.assertTrue(diagnostics["closed"])
        self.assertEqual(0, diagnostics["pending_bytes"])
        self.assertEqual(1, diagnostics["records_rejected_closed"])

    def test_parallel_producers_and_consumer_keep_capacity_and_accounting_consistent(self):
        buffer = adapter._PostObservationBuffer(limits=replace(TEST_LIMITS, max_records=4))
        producers_done = Event()

        def produce(index):
            buffer.capture(fixture(tool_call_id=f"call_{index}", result={"index": index}))

        def consume():
            seen = []
            while True:
                observation = buffer.take()
                if observation is not None:
                    seen.append(observation)
                    continue
                if producers_done.is_set():
                    # A producer may have queued its last item between the empty
                    # take and setting this event. Recheck after all producers stop.
                    observation = buffer.take()
                    if observation is None:
                        return seen
                    seen.append(observation)
                producers_done.wait(0.001)

        with ThreadPoolExecutor(max_workers=5) as pool:
            consumer = pool.submit(consume)
            try:
                list(pool.map(produce, range(48)))
            finally:
                producers_done.set()
            seen = consumer.result(timeout=5)
        diagnostics = buffer.diagnostics()
        self.assertEqual(48, len(seen) + diagnostics["records_rejected_count"])
        self.assertEqual(len(seen), diagnostics["records_stored"])
        self.assertEqual(0, diagnostics["pending_records"])
        self.assertEqual(0, diagnostics["pending_bytes"])
        self.assertEqual(len(seen), len({item.fields["tool_call_id"] for item in seen}))
        for item in seen:
            self.assertEqual(f"call_{item.fields['result']['index']}", item.fields["tool_call_id"])

    def test_parallel_unload_cannot_repopulate_closed_storage(self):
        buffer = adapter._PostObservationBuffer(limits=TEST_LIMITS)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(buffer.capture, fixture(tool_call_id=f"call_{index}"))
                       for index in range(12)]
            closed = pool.submit(buffer.close)
            futures += [pool.submit(buffer.capture, fixture(tool_call_id=f"call_{index}"))
                        for index in range(12, 24)]
            for future in futures:
                future.result(timeout=5)
            closed.result(timeout=5)
        diagnostics = buffer.diagnostics()
        self.assertTrue(diagnostics["closed"])
        self.assertEqual(24, diagnostics["records_stored"] + diagnostics["records_rejected_closed"])
        self.assertEqual(diagnostics["records_stored"], diagnostics["records_cleared"])
        self.assertEqual(0, diagnostics["pending_records"])
        self.assertEqual(0, diagnostics["pending_bytes"])

    def test_diagnostics_are_fixed_size_saturating_and_do_not_consume_records(self):
        buffer = adapter._PostObservationBuffer(limits=replace(TEST_LIMITS, max_records=1))
        buffer.capture(fixture())
        for _ in range(20):
            buffer.capture(fixture(result="SYNTHETIC_PRIVATE_REJECTED"))
        before = buffer.diagnostics()
        self.assertEqual(20, before["records_rejected_count"])
        self.assertEqual(dict(before), dict(buffer.diagnostics()))
        self.assertNotIn("SYNTHETIC_PRIVATE", repr(before))
        with self.assertRaises(TypeError):
            before["records_rejected_count"] = 0
        with buffer._lock:
            buffer._counts["records_rejected_count"] = sys.maxsize
        buffer.capture(fixture())
        self.assertEqual(sys.maxsize, buffer.diagnostics()["records_rejected_count"])
        self.assertEqual(set(before), set(buffer.diagnostics()))
        self.assertIsNotNone(buffer.take())

    def test_invalid_limits_are_rejected_and_unbounded_mode_requires_explicit_none(self):
        for invalid in (None, True, 0, -1, 1.5):
            with self.assertRaises(ValueError):
                replace(TEST_LIMITS, max_records=invalid)
        with self.assertRaises(ValueError):
            replace(TEST_LIMITS, max_result_bytes=TEST_LIMITS.max_record_bytes + 1)
        with self.assertRaises(ValueError):
            replace(TEST_LIMITS, max_total_bytes=TEST_LIMITS.max_record_bytes - 1)
        unbounded = adapter._PostObservationBuffer(limits=None)
        self.assertFalse(unbounded.diagnostics()["limits_configured"])
        unbounded.close()


class DefaultPostObservationTests(unittest.TestCase):
    """Fresh normal imports exercise the actual default, without buffer injection."""

    def setUp(self):
        self.socket = self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.process = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("process forbidden")))
        package = Path(adapter.__file__).resolve().parent
        name = "ctrlai_adapter_default_post_test"
        spec = importlib.util.spec_from_file_location(
            name, package / "__init__.py", submodule_search_locations=[str(package)])
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        self.adapter = importlib.util.module_from_spec(spec)
        self.enterContext(patch.dict(sys.modules, {name: self.adapter}))
        spec.loader.exec_module(self.adapter)
        self.addCleanup(self.adapter._post_tool_observations.close)

    def tearDown(self):
        self.socket.assert_not_called()
        self.process.assert_not_called()

    def capture(self, payload):
        self.assertIsNone(self.adapter._on_post_tool_call(**payload))
        observation = self.adapter.take_post_tool_observation()
        self.assertIsInstance(observation, self.adapter.PostToolObservation)
        self.assertIsNone(self.adapter.take_post_tool_observation())
        return observation

    def payload_for_record_size(self, size):
        # Measure fixed metadata on this interpreter, then grow only an ASCII
        # Argument value. The Hook, module buffer and limits remain unchanged.
        payload = fixture(result=None, args={"padding": ""})
        self.adapter._on_post_tool_call(**payload)
        baseline = self.adapter.read_post_tool_observation_diagnostics()["pending_bytes"]
        observation = self.adapter.take_post_tool_observation()
        self.assertEqual({}, dict(observation.capture_errors))
        self.assertIsNone(self.adapter.take_post_tool_observation())
        self.assertGreater(size, baseline)
        payload["args"]["padding"] = "x" * (size - baseline)
        return payload

    def test_module_default_has_all_six_approved_limits(self):
        self.assertEqual({
            "max_records": 64,
            "max_result_bytes": 1_048_576,
            "max_record_bytes": 2_097_152,
            "max_total_bytes": 16_777_216,
            "max_copy_depth": 64,
            "max_copy_nodes": 10_000,
        }, vars(self.adapter.DEFAULT_POST_OBSERVATION_LIMITS))
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertTrue(diagnostics["limits_configured"])
        self.assertEqual(0, diagnostics["pending_records"])
        self.assertEqual(0, diagnostics["pending_bytes"])
        self.assertIsNone(self.adapter.take_post_tool_observation())

    def test_default_count_limit_rejects_before_copy_and_preserves_fifo(self):
        for index in range(64):
            self.adapter._on_post_tool_call(**fixture(tool_call_id=f"call_{index}"))
        before = self.adapter.read_post_tool_observation_diagnostics()
        with patch.object(self.adapter, "_snapshot_post_field", side_effect=AssertionError("must not copy")) as copy:
            self.adapter._on_post_tool_call(**fixture(tool_call_id="rejected"))
        copy.assert_not_called()
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertTrue(diagnostics["limits_configured"])
        self.assertEqual(64, diagnostics["pending_records"])
        self.assertEqual(64, diagnostics["records_stored"])
        self.assertEqual(1, diagnostics["records_rejected_count"])
        self.assertEqual(before["pending_bytes"], diagnostics["pending_bytes"])
        self.assertEqual(0, diagnostics["records_capture_failed"])
        self.assertEqual(0, diagnostics["fields_capture_failed"])
        observed = [self.adapter.take_post_tool_observation().fields["tool_call_id"]
                    for _ in range(64)]
        self.assertEqual([f"call_{index}" for index in range(64)], observed)
        self.assertIsNone(self.adapter.take_post_tool_observation())
        self.assertEqual(0, self.adapter.read_post_tool_observation_diagnostics()["pending_bytes"])

    def test_default_result_byte_limit_preserves_boundary_and_isolates_overflow(self):
        boundary = "x" * (1_048_576 - sys.getsizeof(""))
        self.assertEqual(1_048_576, sys.getsizeof(boundary))
        for result, state in ((boundary, "CAPTURED"), (boundary + "x", "CAPTURE_FAILED")):
            with self.subTest(capture_state=state):
                payload = fixture(result=result, status="error", error_type="tool_error",
                                  error_message="SYNTHETIC_ERROR")
                observation = self.capture(payload)
                self.assertEqual("PRESENT", observation.field_states["result"])
                self.assertEqual(state, observation.capture_states["result"])
                if state == "CAPTURED":
                    self.assertEqual(result, observation.fields["result"])
                    self.assertEqual({}, dict(observation.capture_errors))
                else:
                    self.assertNotIn("result", observation.fields)
                    self.assertEqual({"result": "BYTE_LIMIT"}, dict(observation.capture_errors))
                for name, value in payload.items():
                    if name != "result":
                        self.assertEqual(value, observation.fields[name])
                        self.assertEqual("CAPTURED", observation.capture_states[name])
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertEqual(2, diagnostics["records_stored"])
        self.assertEqual(1, diagnostics["fields_capture_failed"])
        self.assertEqual(1, diagnostics["fields_budget_exceeded"])
        self.assertEqual(0, diagnostics["records_rejected_size"])

    def test_default_depth_and_node_boundaries_preserve_ids_status_and_errors(self):
        def nested(depth):
            result = {}
            for _ in range(depth):
                result = {"child": result}
            return result

        # Node visits include the root dict, its key, the list and its members.
        cases = (
            ("depth_boundary", nested(64), None),
            ("depth_overflow", nested(65), "DEPTH_LIMIT"),
            ("node_boundary", {"items": list(range(9_997))}, None),
            ("node_overflow", {"items": list(range(9_998))}, "NODE_LIMIT"),
        )
        for label, result, reason in cases:
            with self.subTest(case=label):
                payload = fixture(result=result, status="cancelled", error_type="synthetic_error",
                                  error_message="SYNTHETIC_ERROR")
                observation = self.capture(payload)
                self.assertEqual("PRESENT", observation.field_states["result"])
                self.assertEqual("CAPTURE_FAILED" if reason else "CAPTURED",
                                 observation.capture_states["result"])
                if reason:
                    self.assertNotIn("result", observation.fields)
                    self.assertEqual({"result": reason}, dict(observation.capture_errors))
                else:
                    self.assertEqual(result, observation.fields["result"])
                    self.assertEqual({}, dict(observation.capture_errors))
                for name, value in payload.items():
                    if name != "result":
                        self.assertEqual(value, observation.fields[name])
                        self.assertEqual("CAPTURED", observation.capture_states[name])
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertEqual(4, diagnostics["records_stored"])
        self.assertEqual(2, diagnostics["fields_capture_failed"])
        self.assertEqual(2, diagnostics["fields_budget_exceeded"])
        self.assertEqual(0, diagnostics["records_rejected_size"])

    def test_default_record_boundary_and_whole_record_overflow(self):
        payload = self.payload_for_record_size(2_097_152)
        self.adapter._on_post_tool_call(**payload)
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertEqual(1, diagnostics["pending_records"])
        self.assertEqual(2_097_152, diagnostics["pending_bytes"])
        observation = self.adapter.take_post_tool_observation()
        self.assertEqual(payload, dict(observation.fields))
        payload["args"]["padding"] += "x"
        self.adapter._on_post_tool_call(**payload)
        self.assertIsNone(self.adapter.take_post_tool_observation())
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertEqual(1, diagnostics["records_rejected_size"])
        self.assertEqual(0, diagnostics["fields_capture_failed"])
        self.assertEqual(0, diagnostics["pending_bytes"])

    def test_default_total_byte_limit_preserves_old_records_and_releases_capacity(self):
        payload = self.payload_for_record_size(2_097_152)
        # Reuse an immutable synthetic value: this verifies accounting, not RSS.
        for _ in range(8):
            self.adapter._on_post_tool_call(**payload)
        rejected = dict(payload, tool_call_id="r" * len(payload["tool_call_id"]))
        self.adapter._on_post_tool_call(**rejected)
        diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertEqual(8, diagnostics["pending_records"])
        self.assertEqual(16_777_216, diagnostics["pending_bytes"])
        self.assertEqual(1, diagnostics["records_rejected_bytes"])
        self.assertEqual(0, diagnostics["records_rejected_count"])
        self.assertEqual(0, diagnostics["records_rejected_size"])
        self.assertEqual(0, diagnostics["fields_capture_failed"])
        self.assertEqual(payload["tool_call_id"],
                         self.adapter.take_post_tool_observation().fields["tool_call_id"])
        self.adapter._on_post_tool_call(**rejected)
        self.assertEqual(16_777_216, self.adapter.read_post_tool_observation_diagnostics()["pending_bytes"])
        observed = [self.adapter.take_post_tool_observation().fields["tool_call_id"]
                    for _ in range(8)]
        self.assertEqual([payload["tool_call_id"]] * 7 + [rejected["tool_call_id"]], observed)
        self.assertIsNone(self.adapter.take_post_tool_observation())
        self.assertEqual(0, self.adapter.read_post_tool_observation_diagnostics()["pending_bytes"])

    def test_explicit_limit_injection_keeps_default_buffer_independent(self):
        limits = replace(self.adapter.DEFAULT_POST_OBSERVATION_LIMITS, max_records=1)
        custom = self.adapter._PostObservationBuffer(limits=limits)
        self.addCleanup(custom.close)
        custom.capture(fixture(tool_call_id="first"))
        custom.capture(fixture(tool_call_id="second"))
        self.assertEqual(1, custom.diagnostics()["records_rejected_count"])
        self.assertEqual("first", custom.take().fields["tool_call_id"])
        self.assertIsNone(custom.take())
        default_diagnostics = self.adapter.read_post_tool_observation_diagnostics()
        self.assertTrue(default_diagnostics["limits_configured"])
        self.assertEqual(0, default_diagnostics["records_stored"])
        self.assertEqual(0, default_diagnostics["pending_records"])


if __name__ == "__main__":
    unittest.main()
