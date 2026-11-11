"""Synthetic, offline M-0.3 request tests. No Hermes or receiver is run."""

import contextlib
import copy
import importlib
import io
import json
import logging
from pathlib import Path
import sys
import traceback
import unittest
from unittest.mock import patch
from uuid import UUID


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
request_module = importlib.import_module("ctrlai_adapter.request")
RequestError = request_module.RequestError
build_request = request_module.build_request
serialize_request = request_module.serialize_request
validate_request = request_module.validate_request

FIXED_ID = UUID("4a564a2a-c1ea-42e3-81dd-85bd518d4552")


def inputs(origin="built_in"):
    tool = {"origin": "built_in", "tool_name": "terminal_fixture"}
    if origin == "mcp":
        tool = {"origin": "mcp", "tool_name": "fixture_tool_alpha",
                "mcp_server_id": "mcp_server_fixture_A"}
    return {"session_id": "session_fixture_01", "call_id": "call_fixture_01",
            "tool": tool, "arguments": {}, "data_source": "SYNTHETIC"}


def body():
    # Independent complete object: not produced by the builder under test.
    return {"request_id": "request_fixture_01", "session_id": "session_fixture_01",
            "call_id": "call_fixture_01",
            "tool": {"origin": "built_in", "tool_name": "terminal_fixture"},
            "arguments": {}, "context": {"data_source": "SYNTHETIC"}}


class RequestTests(unittest.TestCase):
    def assert_rejected(self, candidate):
        for operation in (validate_request, serialize_request):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(RequestError):
                    operation(candidate)

    def test_t01_builtin_matches_independent_expected_object(self):
        expected = body()
        expected["request_id"] = str(FIXED_ID)
        with patch.object(request_module, "uuid4", return_value=FIXED_ID):
            actual = build_request(**inputs())
        self.assertEqual(expected, actual)
        self.assertNotIn("mcp_server_id", actual["tool"])
        self.assertIsNone(validate_request(actual))

    def test_t02_mcp_matches_independent_expected_object(self):
        expected = {"request_id": str(FIXED_ID), "session_id": "session_fixture_01",
                    "call_id": "call_fixture_01",
                    "tool": {"origin": "mcp", "tool_name": "fixture_tool_alpha",
                             "mcp_server_id": "mcp_server_fixture_A"},
                    "arguments": {}, "context": {"data_source": "SYNTHETIC"}}
        with patch.object(request_module, "uuid4", return_value=FIXED_ID):
            self.assertEqual(expected, build_request(**inputs("mcp")))

    def test_t03_builder_rejects_missing_and_invalid_source_ids(self):
        for name in ("session_id", "call_id"):
            missing = inputs()
            del missing[name]
            with self.subTest(field=name, case="missing"):
                with self.assertRaises(RequestError):
                    build_request(**missing)
            for bad in (None, "", " ", "\t\n", 0, False, [], {}):
                candidate = inputs()
                candidate[name] = bad
                with self.subTest(field=name, case=type(bad).__name__):
                    with self.assertRaises(RequestError):
                        build_request(**candidate)

    def test_t03_validator_rejects_missing_and_invalid_request_ids(self):
        for name in ("request_id", "session_id", "call_id"):
            missing = body()
            del missing[name]
            self.assert_rejected(missing)
            for bad in (None, "", " ", "\t\n", 1, False, [], {}):
                candidate = body()
                candidate[name] = bad
                self.assert_rejected(candidate)

    def test_ids_are_preserved_verbatim(self):
        source = inputs()
        source.update(session_id=" session_fixture ", call_id=" call_fixture ")
        actual = build_request(**source)
        self.assertEqual(" session_fixture ", actual["session_id"])
        self.assertEqual(" call_fixture ", actual["call_id"])
        candidate = body()
        candidate["request_id"] = " request_fixture "
        self.assertEqual(candidate, json.loads(serialize_request(candidate)))

    def test_missing_builder_inputs_are_rejected(self):
        for name in ("tool", "arguments", "data_source"):
            candidate = inputs()
            del candidate[name]
            with self.subTest(field=name):
                with self.assertRaises(RequestError):
                    build_request(**candidate)

    def test_t04_empty_arguments_are_allowed(self):
        actual = build_request(**inputs())
        self.assertEqual({}, actual["arguments"])
        self.assertEqual({}, json.loads(serialize_request(actual))["arguments"])

    def test_t04_nested_values_survive_utf8_serialization(self):
        expected = {"text": "합성 값\n문자열", "items": [None, True, False, 0,
                    -17, 1.25, {"empty": "", "list": [], "object": {}}],
                    "unknown_tool_parameter": {"keep": "value"}}
        source = inputs()
        source["arguments"] = copy.deepcopy(expected)
        actual = build_request(**source)
        encoded = serialize_request(actual)
        self.assertIs(type(encoded), bytes)
        self.assertIn("합성".encode("utf-8"), encoded)
        self.assertEqual(expected, actual["arguments"])
        self.assertEqual(expected, json.loads(encoded)["arguments"])
        self.assertIs(json.loads(encoded)["arguments"]["items"][1], True)

    def test_t04_nonobject_arguments_are_rejected(self):
        for bad in (None, [], "{}", 1, True, ()):
            source = inputs()
            source["arguments"] = bad
            with self.assertRaises(RequestError):
                build_request(**source)
            candidate = body()
            candidate["arguments"] = bad
            self.assert_rejected(candidate)

    def test_t05_invalid_nested_json_values_are_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf"), object(),
                    b"bytes", {1, 2}, (1, 2), 1j):
            source = inputs()
            source["arguments"] = {"nested": [bad]}
            with self.subTest(kind=type(bad).__name__):
                with self.assertRaises(RequestError):
                    build_request(**source)
                candidate = body()
                candidate["arguments"] = source["arguments"]
                self.assert_rejected(candidate)

    def test_t05_nonstring_keys_are_rejected_at_every_object_level(self):
        for key in (1, True, None, ("key",)):
            candidate = body()
            candidate["arguments"] = {"nested": [{key: "value"}]}
            self.assert_rejected(candidate)
            source = inputs()
            source["arguments"] = candidate["arguments"]
            with self.assertRaises(RequestError):
                build_request(**source)
        candidate = body()
        candidate[1] = "extra"
        self.assert_rejected(candidate)

    def test_t05_dict_and_list_cycles_are_rejected_without_mutation(self):
        for cyclic in ({}, []):
            if type(cyclic) is dict:
                cyclic["self"] = cyclic
            else:
                cyclic.append(cyclic)
            candidate = body()
            candidate["arguments"] = {"nested": cyclic}
            self.assert_rejected(candidate)
            source = inputs()
            source["arguments"] = candidate["arguments"]
            with self.assertRaises(RequestError):
                build_request(**source)
            self.assertIs(cyclic["self"] if type(cyclic) is dict else cyclic[0], cyclic)

    def test_shared_noncyclic_values_are_allowed(self):
        shared = {"items": [1, None]}
        source = inputs()
        source["arguments"] = {"left": shared, "right": shared}
        actual = build_request(**source)
        self.assertEqual({"left": {"items": [1, None]}, "right": {"items": [1, None]}},
                         actual["arguments"])

    def test_t06_invalid_tool_identity_is_rejected(self):
        invalid = [None, [], "terminal", {}, {"origin": "unknown", "tool_name": "x"},
                   {"origin": None, "tool_name": "x"},
                   {"origin": "mcp", "tool_name": "x"},
                   {"origin": "built_in", "tool_name": "x", "mcp_server_id": "fake"}]
        for origin in ("built_in", "mcp"):
            valid = inputs(origin)["tool"]
            for name in valid:
                missing = dict(valid)
                del missing[name]
                invalid.append(missing)
            for name in ("tool_name", "mcp_server_id"):
                if name in valid:
                    for bad in (None, "", " ", "\t", 1, False, []):
                        invalid.append({**valid, name: bad})
        for tool in invalid:
            source = inputs()
            source["tool"] = tool
            with self.assertRaises(RequestError):
                build_request(**source)
            candidate = body()
            candidate["tool"] = tool
            self.assert_rejected(candidate)

    def test_t07_missing_top_level_fields_are_rejected(self):
        for field in body():
            candidate = body()
            del candidate[field]
            self.assert_rejected(candidate)
        for candidate in (None, [], "{}", 1):
            self.assert_rejected(candidate)

    def test_t07_unknown_envelope_fields_are_rejected(self):
        extras = {"request": ("schema_version", "evaluation_id", "task_id", "turn_id",
                              "api_request_id", "metadata", "authorization", "unexpected"),
                  "tool": ("registered_name", "original_name", "mcp_server_version",
                           "tool_schema_hash", "unexpected"),
                  "context": ("requested_at", "unexpected")}
        for area, names in extras.items():
            for name in names:
                candidate = body()
                target = candidate if area == "request" else candidate[area]
                target[name] = "synthetic_extra"
                self.assert_rejected(candidate)
        for origin in ("built_in", "mcp"):
            source = inputs(origin)
            source["tool"]["unexpected"] = "extra"
            with self.assertRaises(RequestError):
                build_request(**source)

    def test_t08_source_must_be_explicit_and_supported(self):
        self.assertEqual({"data_source": "SYNTHETIC"}, build_request(**inputs())["context"])
        for bad in (None, "", " ", "OBSERVED", "REPLAY", "synthetic", 1, [], {}):
            source = inputs()
            source["data_source"] = bad
            with self.assertRaises(RequestError):
                build_request(**source)
            candidate = body()
            candidate["context"]["data_source"] = bad
            self.assert_rejected(candidate)
        for context in (None, [], "SYNTHETIC", {}, {"data_source": "SYNTHETIC", "extra": 1}):
            candidate = body()
            candidate["context"] = context
            self.assert_rejected(candidate)

    def test_t08b_continuity_is_optional_exact_and_validated(self):
        """2026-11-05 (restart protection): the ARSF intake declares session continuity; the
        legacy receiver contract (no continuity) is unchanged."""
        self.assertEqual({"data_source": "SYNTHETIC"}, build_request(**inputs())["context"])
        for good in ({"session_start": True}, {"state_epoch": "a" * 32}, {"state_epoch": "x"},
                     {"state_epoch": "!" * 128}):
            actual = build_request(**inputs(), continuity=good)
            self.assertEqual({"data_source": "SYNTHETIC", "continuity": good}, actual["context"])
            self.assertIsNone(validate_request(actual))
            self.assertEqual(actual, json.loads(serialize_request(actual)))
        for bad in (None, [], "start", {}, {"session_start": 1}, {"session_start": False},
                    {"session_start": "true"}, {"state_epoch": ""}, {"state_epoch": " "},
                    {"state_epoch": "a b"}, {"state_epoch": "x" * 129}, {"state_epoch": "\u00e9"},
                    {"state_epoch": 7}, {"session_start": True, "state_epoch": "x"}, {"generation": "x"},
                    {1: "x"}):
            with self.subTest(continuity=bad):
                with self.assertRaises(RequestError):
                    build_request(**inputs(), continuity=bad)
                candidate = body()
                candidate["context"]["continuity"] = bad
                self.assert_rejected(candidate)
        candidate = body()
        candidate["context"] = {"continuity": {"session_start": True}}         # continuity without data_source
        self.assert_rejected(candidate)

    def test_t08_live_is_syntax_only_not_proof_of_a_real_hook(self):
        source = inputs()
        source["data_source"] = "LIVE"
        self.assertEqual("LIVE", build_request(**source)["context"]["data_source"])

    def test_source_is_not_inferred_from_tool_or_arguments(self):
        source = inputs("mcp")
        source["arguments"] = {"data_source": "LIVE", "api_request_id": "llm_fixture"}
        actual = build_request(**source)
        self.assertEqual("SYNTHETIC", actual["context"]["data_source"])
        self.assertEqual(source["tool"], actual["tool"])
        self.assertEqual(source["arguments"], actual["arguments"])

    def test_request_id_is_new_and_separate_from_llm_api_request_id(self):
        hermes_api_request_id = "turn_fixture:api:1"
        first = build_request(**inputs())
        second = build_request(**inputs())
        for actual in (first, second):
            self.assertIs(type(actual["request_id"]), str)
            self.assertTrue(actual["request_id"].strip())
            self.assertNotEqual(hermes_api_request_id, actual["request_id"])
            self.assertNotIn("api_request_id", actual)
        self.assertNotEqual(first["request_id"], second["request_id"])
        with self.assertRaises(TypeError):
            build_request(**inputs(), api_request_id=hermes_api_request_id)

    def test_id_generation_failure_has_no_fallback(self):
        with patch.object(request_module, "uuid4", side_effect=RuntimeError("synthetic failure")) as generate:
            with self.assertRaises(RequestError) as caught:
                build_request(**inputs())
        self.assertEqual(("request_id", "generation_failed"),
                         (caught.exception.field, caught.exception.reason))
        self.assertEqual(1, generate.call_count)
        for malformed in (None, "", "not-a-uuid", object()):
            with patch.object(request_module, "uuid4", return_value=malformed):
                with self.assertRaises(RequestError):
                    build_request(**inputs())

    def test_invalid_inputs_are_rejected_before_id_generation(self):
        source = inputs()
        source["session_id"] = ""
        with patch.object(request_module, "uuid4") as generate:
            with self.assertRaises(RequestError):
                build_request(**source)
        generate.assert_not_called()

    def test_inputs_are_unchanged_and_built_request_is_detached(self):
        source = inputs("mcp")
        source["arguments"] = {"nested": [1, {"text": "fixture"}]}
        before = copy.deepcopy(source)
        actual = build_request(**source)
        serialize_request(actual)
        self.assertEqual(before, source)
        source["tool"]["tool_name"] = "changed"
        source["arguments"]["nested"][1]["text"] = "changed"
        self.assertEqual(before["tool"], actual["tool"])
        self.assertEqual(before["arguments"], actual["arguments"])
        actual["arguments"]["nested"].append(2)
        self.assertEqual(2, len(source["arguments"]["nested"]))

    def test_t17_errors_and_logs_do_not_disclose_synthetic_secrets(self):
        secret = "SYNTHETIC-DO-NOT-LOG-41"
        class ReprTrap:
            def __repr__(self):
                raise AssertionError(secret)
        candidates = []
        for value in (ReprTrap(), {secret: ReprTrap()}, {1: secret}):
            candidate = body()
            candidate["arguments"] = {"nested": [value]}
            candidates.append(candidate)
        candidate = body()
        candidate["tool"][secret] = secret
        candidates.append(candidate)
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                for candidate in candidates:
                    for operation in (validate_request, serialize_request):
                        try:
                            operation(candidate)
                        except RequestError as error:
                            output.write(str(error))
                            output.write(repr(error))
                            output.write("".join(traceback.format_exception(error)))
                        else:
                            self.fail("invalid input was accepted")
                with patch.object(request_module, "uuid4", side_effect=RuntimeError(secret)):
                    try:
                        build_request(**inputs())
                    except RequestError as error:
                        output.write("".join(traceback.format_exception(error)))
                    else:
                        self.fail("generation failure was accepted")
        finally:
            root.removeHandler(handler)
        self.assertNotIn(secret, output.getvalue())

    def test_invalid_utf8_is_a_safe_local_failure(self):
        for name in ("session_id", "call_id"):
            source = inputs()
            source[name] = "\ud800"
            with self.assertRaises(RequestError):
                build_request(**source)
        candidate = body()
        candidate["arguments"] = {"text": "\ud800"}
        self.assert_rejected(candidate)


if __name__ == "__main__":
    unittest.main()
