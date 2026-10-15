"""D1 wrapping is a re-spelling, never a re-computation.

What is pinned here:

  * the legacy fields[] -> evidence_view mapping is 1:1, lossless, and keeps
    `state.trajectory` as ONE field whose value holds the array;
  * every identifier the D1 shape needs comes from the caller, and the
    serializer refuses to run without them rather than inventing one;
  * a subject can only arrive whole and Host-authenticated -- there is no
    path from tool arguments to `subject`;
  * no digest is computed: `integrity` exists only when the caller passed one;
  * no Decision/Enforcement vocabulary enters the request body.
"""

from __future__ import annotations

import inspect

import pytest

from runtime import pei_d1
from runtime.pei_d1 import D1Context, D1ContextError, evidence_view_of, to_d1

FIELDS = [
    {"field": "observed.destination", "value": ["external-partner.test"],
     "state": "OBSERVED", "source": "SYNTHETIC",
     "read": "the domains named by this call's destination arguments"},
    {"field": "schema.static_cardinality", "value": "SMALL_GROUP",
     "state": "ASSERTED", "source": "ASSERTED"},
    {"field": "state.trajectory",
     "value": [{"index": 0, "server": "s", "tool": "t",
                "execution": "EXECUTED", "returned_cardinality": 1,
                "returned_sensitivity": []}],
     "state": "OBSERVED", "source": "SYNTHETIC"},
    {"field": "provenance.CARRIES", "value": None, "state": "NO_EVIDENCE",
     "source": "DEFAULT", "why": "no call precedes this one"},
]


def _context(**overrides) -> D1Context:
    base = dict(request_id="req-1", evaluation_id="eval-1", session_id="sess-1",
                call_id="call-1", mcp_server_id="some_server", tool_name="t",
                profile_id="profile-1", profile_version="2026.10")
    base.update(overrides)
    return D1Context(**base)


# ---------------------------------------------------------------- mapping

def test_the_mapping_is_one_to_one_and_lossless():
    view = evidence_view_of(FIELDS)
    for record in FIELDS:
        area, name = record["field"].split(".", 1)
        shell = view[area][name]
        for key in ("value", "state", "source", "read", "why"):
            if key in record:
                assert shell[key] == record[key], (record["field"], key)
            else:
                assert key not in shell, (record["field"], key)
        assert "field" not in shell, "the nesting spells the path; no field key"


def test_trajectory_stays_one_field_with_the_array_inside_value():
    view = evidence_view_of(FIELDS)
    trajectory = view["state"]["trajectory"]
    assert isinstance(trajectory["value"], list)
    assert trajectory["value"][0]["execution"] == "EXECUTED"
    # The agreed reading of `state.trajectory[].x`: item keys are plain values,
    # not shells of their own.
    assert "state" not in trajectory["value"][0]


def test_duplicate_paths_are_refused_not_silently_merged():
    doubled = FIELDS + [dict(FIELDS[0])]
    with pytest.raises(D1ContextError, match="duplicate"):
        evidence_view_of(doubled)


def test_a_path_outside_the_eight_namespaces_is_refused():
    with pytest.raises(D1ContextError, match="namespace"):
        evidence_view_of([{"field": "decision.verdict", "value": 1,
                           "state": "OBSERVED", "source": "OBSERVED"}])


# ---------------------------------------------------------------- context

def test_missing_identifiers_are_refused_never_invented():
    with pytest.raises(D1ContextError, match="evaluation_id"):
        _context(evaluation_id="")


def test_the_body_carries_exactly_what_the_caller_said():
    body = to_d1(FIELDS, _context(trajectory_index=3,
                                  reach={"c_current": {}, "unknown_dimensions": []}))
    pei = body["policy_evaluation_input"]
    assert body["request_id"] == "req-1"
    assert pei["schema_version"] == "1.1"
    assert pei["tool"] == {"mcp_server_id": "some_server", "tool_name": "t"}
    assert pei["static_profile_ref"] == {"profile_id": "profile-1",
                                         "profile_version": "2026.10"}
    assert pei["trajectory_index"] == 3
    # The contract wants the authorization KEYS even when the values are null.
    assert pei["authorization"] == {"boundary_id": None, "boundary_version": None}
    assert pei["reach"] == {"c_current": {}, "unknown_dimensions": []}


def test_reach_defaults_to_an_empty_object_not_an_absence():
    pei = to_d1(FIELDS, _context())["policy_evaluation_input"]
    assert pei["reach"] == {}


# ---------------------------------------------------------------- subject

def test_subject_must_be_host_authenticated_or_absent():
    with pytest.raises(D1ContextError, match="HOST"):
        _context(subject={"principal_id": "user-123", "source": "ARGUMENTS",
                          "state": "VERIFIED"})
    body = to_d1(FIELDS, _context(subject={"principal_id": "user-123",
                                           "source": "HOST", "state": "VERIFIED"}))
    assert body["policy_evaluation_input"]["subject"]["source"] == "HOST"
    assert "subject" not in to_d1(FIELDS, _context())["policy_evaluation_input"]


def test_there_is_no_argument_path_into_subject():
    """The constructor exposes no parameter that could carry tool arguments."""
    parameters = set(inspect.signature(D1Context).parameters)
    assert "arguments" not in parameters
    assert "tool_arguments" not in parameters


# ---------------------------------------------------------------- integrity

def test_no_digest_is_computed_only_passed_through():
    assert "integrity" not in to_d1(FIELDS, _context())
    body = to_d1(FIELDS, _context(evaluation_digest="sha256:" + "0" * 64))
    assert body["integrity"] == {"evaluation_digest": "sha256:" + "0" * 64}
    source = inspect.getsource(pei_d1)
    assert "hashlib" not in source, "the byte rule is not agreed; no digest here"


# ---------------------------------------------------------------- boundary

def test_no_decision_vocabulary_enters_the_body():
    body = to_d1(FIELDS, _context())
    assert "decision" not in body
    assert "decision" not in body["policy_evaluation_input"]
    flat = repr(body)
    for word in ("matched_policies", "enforcement_state", "verdict_sequence"):
        assert word not in flat
