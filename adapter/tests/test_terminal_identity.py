"""Synthetic scoped Registry snapshots; no Hermes, Tool execution or sockets."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError, replace
import importlib
import io
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
identity = importlib.import_module("ctrlai_adapter.terminal_identity")
SCOPE_A = "/synthetic/profile_a"
SCOPE_B = "/synthetic/profile_b"


def builtin_handler(*args, **kwargs):
    raise AssertionError("fixture handler must never execute")


def other_handler(*args, **kwargs):
    raise AssertionError("fixture handler must never execute")


class SyntheticRegistry:
    def __init__(self):
        self.entries = {}
        self.global_entries = {}
        self.queries = []

    def lookup_entry(self, name, *, scope):
        self.queries.append((name, scope))
        entry = self.entries.get((scope, name), self.global_entries.get(name))
        if entry is None:
            return None
        return identity.ScopedToolRegistration(scope, entry.name, entry.toolset, entry.handler)


def entry(handler=builtin_handler):
    return SimpleNamespace(name="terminal", toolset="terminal", handler=handler)


class TerminalIdentityTests(unittest.TestCase):
    def setUp(self):
        self.registry = SyntheticRegistry()
        self.registry.entries[(SCOPE_A, "terminal")] = entry()

    def observe(self, **overrides):
        options = {"lookup_entry": self.registry.lookup_entry, "scope": SCOPE_A,
                   "reference_handler": builtin_handler}
        options.update(overrides)
        return identity.observe_terminal_identity(**options)

    def test_matching_scope_entry_and_independent_reference(self):
        result = self.observe()
        self.assertTrue(result.matches_at_lookup)
        self.assertEqual("matched_at_lookup", result.reason)
        self.assertIs(False, result.dispatch_identity_guaranteed)
        self.assertEqual([("terminal", SCOPE_A)], self.registry.queries)

    def test_same_name_but_different_handler_is_not_a_match(self):
        self.registry.entries[(SCOPE_A, "terminal")] = entry(other_handler)
        result = self.observe()
        self.assertFalse(result.matches_at_lookup)
        self.assertEqual("handler_mismatch", result.reason)

    def test_other_scope_does_not_supply_missing_registration(self):
        self.registry.entries = {(SCOPE_B, "terminal"): entry()}
        self.assertEqual("not_registered", self.observe().reason)
        self.assertTrue(self.observe(scope=SCOPE_B).matches_at_lookup)

    def test_effective_overlay_is_used_before_global_fallback(self):
        self.registry.global_entries["terminal"] = entry()
        self.registry.entries[(SCOPE_A, "terminal")] = entry(other_handler)
        self.assertFalse(self.observe().matches_at_lookup)
        self.assertTrue(self.observe(scope=SCOPE_B).matches_at_lookup)

    def test_lookup_reported_scope_must_match_requested_scope(self):
        lookup = Mock(return_value=identity.ScopedToolRegistration(
            SCOPE_B, "terminal", "terminal", builtin_handler))
        self.assertEqual("scope_mismatch", self.observe(lookup_entry=lookup).reason)
        lookup.assert_called_once_with("terminal", scope=SCOPE_A)

    def test_missing_registration_is_not_a_match(self):
        self.registry.entries.clear()
        self.assertEqual("not_registered", self.observe().reason)

    def test_override_reregistration_and_removal_change_later_observations(self):
        first = self.observe()
        self.registry.entries[(SCOPE_A, "terminal")] = entry(other_handler)
        self.assertEqual("handler_mismatch", self.observe().reason)
        self.registry.entries[(SCOPE_A, "terminal")] = entry()
        self.assertTrue(self.observe().matches_at_lookup)
        self.registry.entries.clear()
        self.assertEqual("not_registered", self.observe().reason)
        self.assertTrue(first.matches_at_lookup)
        self.assertFalse(first.dispatch_identity_guaranteed)

    def test_lookup_match_does_not_pin_future_handler(self):
        first = self.observe()
        selected = self.registry.entries[(SCOPE_A, "terminal")]
        selected.handler = other_handler
        self.assertTrue(first.matches_at_lookup)
        self.assertIs(other_handler, self.registry.entries[(SCOPE_A, "terminal")].handler)
        self.assertFalse(self.observe().matches_at_lookup)
        self.assertFalse(first.dispatch_identity_guaranteed)

    def test_missing_or_invalid_injected_values_do_not_lookup(self):
        for field, invalids in (
            ("scope", (None, "", " ", "\t", 1, False, [], {}, "\ud800")),
            ("lookup_entry", (None, "lookup", 1, False, [], {})),
            ("reference_handler", (None, "handler", 1, False, [], {})),
        ):
            for invalid in invalids:
                self.registry.queries.clear()
                with self.subTest(field=field, kind=type(invalid).__name__):
                    self.assertFalse(self.observe(**{field: invalid}).matches_at_lookup)
                    self.assertEqual([], self.registry.queries)
        self.assertFalse(identity.observe_terminal_identity().matches_at_lookup)

    def test_reference_is_not_taken_from_current_registration(self):
        self.assertEqual("invalid_reference_handler", self.observe(reference_handler=None).reason)
        self.assertEqual([], self.registry.queries)

    def test_unknown_or_malformed_registration_is_not_accepted(self):
        valid = identity.ScopedToolRegistration(SCOPE_A, "terminal", "terminal", builtin_handler)
        invalids = [True, "terminal", {}, entry(),
                    replace(valid, name="mcp__server__terminal"),
                    replace(valid, name=None), replace(valid, name=1),
                    replace(valid, toolset="mcp-server"), replace(valid, toolset=None),
                    replace(valid, handler=None), replace(valid, scope=None)]
        for invalid in invalids:
            with self.subTest(kind=type(invalid).__name__):
                result = self.observe(lookup_entry=Mock(return_value=invalid))
                self.assertFalse(result.matches_at_lookup)
                self.assertFalse(result.dispatch_identity_guaranteed)

    def test_spoofed_handler_names_and_equality_cannot_match(self):
        def spoof(*args, **kwargs):
            raise AssertionError("must not execute")
        spoof.__name__ = builtin_handler.__name__
        spoof.__module__ = builtin_handler.__module__
        self.registry.entries[(SCOPE_A, "terminal")] = entry(spoof)
        self.assertFalse(self.observe().matches_at_lookup)
        class EqualCallable:
            def __eq__(self, other):
                raise AssertionError("identity comparison must not use equality")
            def __call__(self, *args, **kwargs):
                raise AssertionError("must not execute")
        self.registry.entries[(SCOPE_A, "terminal")] = entry(EqualCallable())
        self.assertFalse(self.observe().matches_at_lookup)

    def test_lookup_errors_have_safe_local_diagnostics(self):
        result = self.observe(lookup_entry=Mock(side_effect=RuntimeError("synthetic lookup detail")))
        self.assertEqual(identity.TerminalIdentityObservation(False, "lookup_failed"), result)

    def test_snapshot_and_result_are_immutable_and_do_not_retain_registry(self):
        snapshot = self.registry.lookup_entry("terminal", scope=SCOPE_A)
        result = self.observe()
        with self.assertRaises(FrozenInstanceError):
            snapshot.handler = other_handler
        with self.assertRaises(FrozenInstanceError):
            result.matches_at_lookup = False
        with self.assertRaises(AttributeError):
            result.dispatch_identity_guaranteed = True
        self.assertEqual({"matches_at_lookup", "reason"}, set(vars(result)))

    def test_scope_is_preserved_without_silent_normalization(self):
        scope = " /synthetic/profile_with_spaces "
        self.registry.entries[(scope, "terminal")] = entry()
        self.assertTrue(self.observe(scope=scope).matches_at_lookup)
        self.assertEqual(("terminal", scope), self.registry.queries[-1])

    def test_observation_never_calls_either_handler_or_changes_registry(self):
        expected = Mock(side_effect=AssertionError("must not execute"))
        selected = entry(expected)
        self.registry.entries[(SCOPE_A, "terminal")] = selected
        self.assertTrue(self.observe(reference_handler=expected).matches_at_lookup)
        expected.assert_not_called()
        self.assertIs(selected, self.registry.entries[(SCOPE_A, "terminal")])
        self.assertIs(expected, selected.handler)

    def test_import_and_observation_have_no_process_or_socket_activity(self):
        with patch("socket.socket", side_effect=AssertionError("socket forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("process forbidden")), \
             patch("os.system", side_effect=AssertionError("execution forbidden")):
            importlib.import_module("ctrlai_adapter.terminal_identity")
            self.assertTrue(self.observe().matches_at_lookup)

    def test_synthetic_secrets_are_not_logged_or_returned(self):
        secret = "SYNTHETIC-G3-2-DO-NOT-LOG"
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                callbacks = [Mock(side_effect=RuntimeError(secret)), Mock(return_value=secret),
                             Mock(return_value=identity.ScopedToolRegistration(
                                 secret, "terminal", "terminal", builtin_handler)),
                             Mock(return_value=identity.ScopedToolRegistration(
                                 SCOPE_A, secret, "terminal", builtin_handler))]
                for lookup in callbacks:
                    result = self.observe(lookup_entry=lookup)
                    self.assertFalse(result.matches_at_lookup)
                    output.write(str(result))
                    output.write(repr(result))
                result = self.observe(scope={"synthetic_token": secret})
                output.write(repr(result))
                result = self.observe(lookup_entry=Mock(return_value=None), scope=secret)
                output.write(repr(result))
                output.write(repr(identity.ScopedToolRegistration(secret, secret, secret, builtin_handler)))
        finally:
            root.removeHandler(handler)
        self.assertNotIn(secret, output.getvalue())


if __name__ == "__main__":
    unittest.main()
