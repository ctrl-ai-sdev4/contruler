"""PEI v1.1 absence semantics: NOT KNOWN is never spelled as KNOWN-EMPTY.

Ported from the development tree's pins for the two v1.1 output changes.
The trajectory-side pins (returned_sensitivity [] vs None, execution,
returned_cardinality) live in test_decision_engine_pei_fields.py; this file
pins the side-effect candidate side.
"""

from __future__ import annotations

from evidence.field import NO_EVIDENCE, SRC_SYNTHETIC
from runtime.state import side_effect_namespace

DIMENSIONS = ("state_change", "access_change", "config_change",
              "execution_effect", "automation_effect", "reversibility")


def _profile(vectors, fill="ASSERTED"):
    return {"tool": "t", "server": "s",
            "static_profile": {"side_effect": list(vectors)},
            "fill_state": {"side_effect": fill}}


def test_no_side_effect_vector_means_candidates_are_NO_EVIDENCE_with_null():
    """A profile with no side-effect vector gives `_candidates` nothing to
    report. That absence used to be spelled `value: []` with NO_EVIDENCE -- an
    empty list a consumer could read as "a confirmed zero candidates". The
    unknown is now spelled the way every other unknown is: value None,
    NO_EVIDENCE, with the reason preserved in `why`.
    """
    fields = side_effect_namespace(_profile([]), SRC_SYNTHETIC)
    for dimension in DIMENSIONS:
        candidates = fields[f"{dimension}_candidates"]
        assert candidates.value is None, dimension
        assert candidates.state == NO_EVIDENCE, dimension
        assert "holds no side-effect vector" in candidates.why, dimension
        assert fields[dimension].value is None
        assert fields[dimension].state == NO_EVIDENCE


def test_vectors_that_skip_a_dimension_leave_that_dimension_unknown_not_empty():
    """Vectors exist, but none speaks to this dimension: still None, not []."""
    fields = side_effect_namespace(
        _profile([{"automation_effect": "EVENT_DRIVEN"}]), SRC_SYNTHETIC)
    reversibility = fields["reversibility_candidates"]
    assert reversibility.value is None
    assert reversibility.state == NO_EVIDENCE
    assert "no candidate side-effect vector carries a value" in reversibility.why
    assert fields["automation_effect_candidates"].value == ["EVENT_DRIVEN"]
