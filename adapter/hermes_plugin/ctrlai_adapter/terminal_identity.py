"""Injected, lookup-time terminal identity observations; no Hermes imports or I/O.

The trusted caller supplies a read-only scoped lookup and an independently
obtained built-in handler reference. Neither their provenance nor the actual
runtime scope can be discovered by this helper. No live wiring is provided.
"""

from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class ScopedToolRegistration:
    """Lookup provider's snapshot of the effective entry and actual query scope.

    The provider must resolve overlays/global fallback in the supplied scope and
    capture these fields coherently. A missing registration is returned as None.
    Reporting scope is not proof that an untrusted provider actually used it.
    No underlying mutable ToolEntry or runtime lookup is retained here.
    """

    scope: str
    name: str
    toolset: str
    handler: object


@dataclass(frozen=True)
class TerminalIdentityObservation:
    """Local diagnostic only, never an API response or Enforcement Decision.

    A match is historical: replacement, in-place mutation or a scope change
    after lookup can change dispatch. No registration is pinned or reserved.
    """

    matches_at_lookup: bool
    reason: str

    @property
    def dispatch_identity_guaranteed(self) -> bool:
        return False


def observe_terminal_identity(*, lookup_entry=None, scope=None,
                              reference_handler=None) -> TerminalIdentityObservation:
    """Compare one scoped terminal snapshot with a separately trusted callable.

    lookup_entry("terminal", scope=scope) returns ScopedToolRegistration or None.
    The callback must only observe registrations; its implementation is trusted.
    Scope strings are preserved, not normalized or inferred. No handler is run.
    Unknown inputs/errors produce safe local diagnostics without input values.
    """
    if type(scope) is not str or not scope.strip():
        return TerminalIdentityObservation(False, "invalid_scope")
    try:
        scope.encode("utf-8")
    except UnicodeError:
        return TerminalIdentityObservation(False, "invalid_scope")
    if not callable(lookup_entry):
        return TerminalIdentityObservation(False, "invalid_lookup")
    if not callable(reference_handler):
        return TerminalIdentityObservation(False, "invalid_reference_handler")
    try:
        registration = lookup_entry("terminal", scope=scope)
    except Exception:
        return TerminalIdentityObservation(False, "lookup_failed")
    if registration is None:
        return TerminalIdentityObservation(False, "not_registered")
    if type(registration) is not ScopedToolRegistration:
        return TerminalIdentityObservation(False, "invalid_registration")
    if type(registration.scope) is not str or registration.scope != scope:
        return TerminalIdentityObservation(False, "scope_mismatch")
    if (type(registration.name) is not str or registration.name != "terminal"
            or type(registration.toolset) is not str or registration.toolset != "terminal"
            or not callable(registration.handler)):
        return TerminalIdentityObservation(False, "invalid_registration")
    if registration.handler is not reference_handler:
        return TerminalIdentityObservation(False, "handler_mismatch")
    return TerminalIdentityObservation(True, "matched_at_lookup")
