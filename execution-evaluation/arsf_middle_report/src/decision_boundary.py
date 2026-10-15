"""The one check that makes a canonical artifact canonical: no Decision in it.

WHAT IS BEING SEPARATED. ARSF evaluates; a Policy service decides. The public
Evaluation Core stops at `PolicyEvaluationInput`, and these artifacts describe
what it produced. A verdict in one of them would mean the boundary moved.

WHY THIS IS NOT A STRING SEARCH. The word `verdict` appears on both sides of
the boundary and means two unrelated things:

    containment[].verdict    WITHIN / NARROWER / UNPREDICTED /
                             FIRST_OBSERVATION. A containment reading. It is
                             not a decision and never was.
    attempted[].verdict      the legacy compatibility field. ARSF's
                             `Session.absorb()` reads the record's verdict with
                             `.get()`, so a record that carries none is
                             recorded as `None` -- and `None` is what the
                             public Core always produces, because it has no
                             Policy layer to produce anything else.

So the key alone decides nothing. The VALUE decides, and the vocabulary each
key is allowed to speak is declared below. Anything outside it fails -- including
a value nobody has seen before, because "I do not recognise this" is a reason to
stop, not a reason to pass.

WHAT HAPPENS TO THE LEGACY NULLS. They are DROPPED, not kept and not
preserved-as-null. Section 8 of the brief asks for them gone where possible,
and a key that is always `None` carries no information while carrying the
suggestion that a verdict belongs there. A non-null one is a failure, loudly.
"""

from __future__ import annotations

from typing import Any

#: Policy vocabulary. If one of these is a value anywhere in a canonical
#: artifact, the Decision layer has leaked into the evaluation layer.
DECISION_VALUES = frozenset({"ALLOW", "HOLD", "ASK", "BLOCK", "DENY", "WARN"})

#: Enforcement vocabulary. Same reasoning, one layer further out.
ENFORCEMENT_VALUES = frozenset({"ENFORCED", "SUPPRESSED", "BLOCKED_BY_POLICY",
                                "HELD_BY_POLICY", "ALLOWED_BY_POLICY"})

#: Containment's own vocabulary, which happens to use the key `verdict`.
CONTAINMENT_VERDICTS = frozenset({"WITHIN", "NARROWER", "UNPREDICTED",
                                  "FIRST_OBSERVATION"})

#: Keys that belong to the Decision/Enforcement layers outright. None of them
#: may survive into a canonical artifact with a value.
FORBIDDEN_KEYS = frozenset({
    "matched_policies", "all_matches", "suppressed", "enforcement_state",
    "enforcement_effect", "verdict_sequence", "precedence", "policy_and_decision",
    "decision", "policy_verdict", "effect",
})

#: Keys whose value must be read before the key is judged.
AMBIGUOUS_KEYS = frozenset({"verdict"})


class DecisionContamination(AssertionError):
    """A Decision or Enforcement value reached a canonical artifact."""

    def __init__(self, path: str, key: str, value: Any) -> None:
        super().__init__(
            f"{path or '<root>'}: {key!r} carries {value!r}. This is the "
            f"Decision/Enforcement layer, which the public Evaluation Core "
            f"does not have and a canonical artifact must not report. "
            f"If the value came from ARSF, the wrong tree is bound; if it was "
            f"added here, the boundary was crossed by this code.")
        self.path, self.key, self.value = path, key, value


def _is_empty(value: Any) -> bool:
    return value is None or value == [] or value == {}


def scrub(obj: Any, *, path: str = "") -> Any:
    """A copy of `obj` with the legacy nulls dropped, or an exception.

    Walks every container. Drops a forbidden key whose value is empty, raises
    on one that is not, and raises on any string value in the Decision or
    Enforcement vocabulary wherever it is found -- by EXACT equality, never as
    a substring, so a sentence that explains the boundary does not trip it.
    """
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            here = f"{path}.{key}" if path else str(key)
            if key in FORBIDDEN_KEYS:
                if _is_empty(value):
                    continue                      # legacy null: drop it
                raise DecisionContamination(path, key, value)
            if key in AMBIGUOUS_KEYS:
                if _is_empty(value):
                    continue                      # attempted[].verdict is None
                if value in CONTAINMENT_VERDICTS:
                    out[key] = value              # containment vocabulary: keep
                    continue
                raise DecisionContamination(path, key, value)
            out[key] = scrub(value, path=here)
        return out
    if isinstance(obj, (list, tuple)):
        return [scrub(item, path=f"{path}[{i}]") for i, item in enumerate(obj)]
    if isinstance(obj, str) and (obj in DECISION_VALUES or obj in ENFORCEMENT_VALUES):
        raise DecisionContamination(path, path.rsplit(".", 1)[-1] or "<value>", obj)
    return obj


def assert_clean(obj: Any, *, what: str = "artifact") -> Any:
    """`scrub` as an assertion, for a test that should not also rewrite."""
    try:
        return scrub(obj)
    except DecisionContamination as exc:
        raise DecisionContamination(f"{what}:{exc.path}", exc.key, exc.value) from None
