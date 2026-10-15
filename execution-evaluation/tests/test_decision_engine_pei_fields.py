"""The five fields the Decision Engine asked for, in the PEI it actually reads.

WHAT THESE TESTS ARE FOR. Adding a key to `RuntimeState.trajectory()` is not
the work; the work is that a Policy rule can read it out of the serialized
`PolicyEvaluationInput`. So every test here goes through
`build_evaluation_input` and `Field.as_record`, which is the form the Decision
Engine is handed, rather than through the in-memory dict.

WHAT THEY REFUSE TO LET DRIFT. Each of the five fields carries a distinction
that is easy to lose and expensive to lose:

    execution              NOT_EXECUTED is a fact about the world.
                           EXECUTION_UNKNOWN is a fact about this gateway's
                           visibility. Neither is a default for the other.
    static_action          what the tool CAN do, not what this call DID.
    returned_sensitivity   a CATEGORY is not a LEVEL, and a call-level reading
                           is not an identity-level one.
    static_cardinality     a CLASS of reach, not a count.
    returned_cardinality   a LOWER BOUND on what was extracted, not a total.
"""

from __future__ import annotations

import copy

import pytest

from enforcement.interface import EXECUTED, EXECUTION_UNKNOWN, NOT_EXECUTED
from evidence.field import (ASSERTED, DEFERRED, NO_EVIDENCE, OBSERVED,
                            SRC_ASSERTED)
from profiler.loader import default_config
from runtime.state import CallRecord, RuntimeState, build_evaluation_input, schema_namespace


# --------------------------------------------------------------------- setup
@pytest.fixture(scope="module")
def config():
    return default_config()


def _state(config, data_source: str = "SYNTHETIC") -> RuntimeState:
    return RuntimeState(data_source=data_source, taxonomy=config.taxonomy)


def _observation(tool: str, returned=(), arguments=None) -> dict:
    return {"tool": tool, "observed": {}, "arguments_supplied": list(arguments or [])}


def _result(identities=(), data=None, evidence=None, text: str = "x") -> dict:
    """A result in the shape `profiler.result.read_result` produces."""
    ids = [{"label": "message", "value": v, "shape": "labelled"} for v in identities]
    return {
        "stage": "post_execution",
        "returned_identity": ids or None,
        "returned_data": list(data) if data else None,
        "returned_cardinality": len({e["value"] for e in ids}),
        "returned_anything": bool(text.strip()),
        "sensitivity_evidence": list(evidence or []),
        "read": {},
    }


def _trajectory(state: RuntimeState) -> list[dict]:
    """The trajectory AS THE DECISION ENGINE READS IT -- through the Field."""
    record = state.state_namespace()["trajectory"].as_record("state.trajectory")
    assert record["field"] == "state.trajectory"
    return record["value"]


def _profile(action=None, cardinality="SINGLE", fill=None) -> dict:
    return {
        "tool": "t", "server": "s",
        "static_profile": {
            "action": action if action is not None else [{"category": "READ", "types": []}],
            "scope": {"cardinality": cardinality, "boundary": None},
            "side_effect": [],
        },
        "fill_state": {"action": "ASSERTED", "scope": "ASSERTED", **(fill or {})},
    }


def _schema(config, profile=None, tool=None) -> dict[str, dict]:
    ns = schema_namespace(tool or {"name": "t", "inputSchema": {}}, config, None,
                          profile=profile)
    return {name: f.as_record(f"schema.{name}") for name, f in ns.items()}


# ===================================================== P0-1  execution
def test_an_executed_call_reads_EXECUTED(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="search", observation=_observation("search"),
                             result=_result(["m1"]), execution=EXECUTED))
    assert _trajectory(state)[0]["execution"] == EXECUTED


def test_a_call_that_did_not_run_reads_NOT_EXECUTED(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="write", observation=_observation("write"),
                             result=None, execution=NOT_EXECUTED))
    assert _trajectory(state)[0]["execution"] == NOT_EXECUTED


def test_a_call_whose_execution_could_not_be_confirmed_reads_EXECUTION_UNKNOWN(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="write", observation=_observation("write"),
                             result=None, execution=EXECUTION_UNKNOWN))
    assert _trajectory(state)[0]["execution"] == EXECUTION_UNKNOWN


def test_the_three_execution_states_are_never_collapsed(config):
    """The whole point of the field. Three calls, three different answers."""
    state = _state(config)
    for i, status in enumerate((EXECUTED, NOT_EXECUTED, EXECUTION_UNKNOWN)):
        state.advance(CallRecord(index=i, tool=f"t{i}", observation=_observation(f"t{i}"),
                                 result=_result(["m1"]) if status == EXECUTED else None,
                                 execution=status))
    assert [e["execution"] for e in _trajectory(state)] == [
        EXECUTED, NOT_EXECUTED, EXECUTION_UNKNOWN]


def test_not_executed_leaves_executed_tools_and_held_identities_untouched(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="write", observation=_observation("write"),
                             result=_result(["m-never"]), execution=NOT_EXECUTED))
    fields = state.state_namespace()
    assert state.produced_so_far() == []
    assert fields["held_identities"].value == []
    assert all(not v for v in fields["capability"].value.values())
    # …and the attempt is still on the record.
    assert len(_trajectory(state)) == 1


def test_execution_unknown_is_given_no_execution_facts(config):
    """UNKNOWN must not be read as EXECUTED -- or as NOT_EXECUTED."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="write", observation=_observation("write"),
                             result=_result(["m-maybe"]), execution=EXECUTION_UNKNOWN))
    entry = _trajectory(state)[0]
    assert entry["execution"] == EXECUTION_UNKNOWN
    assert state.produced_so_far() == []
    # No result reading is published for it, and the reason names visibility,
    # not the world.
    assert entry["returned_cardinality"] is None
    assert entry["returned_sensitivity"] is None
    assert "could not confirm" in entry["returned_cardinality_why"]
    assert "not NOT_EXECUTED" in entry["returned_cardinality_why"]


def test_the_call_being_evaluated_is_not_in_its_own_trajectory(config):
    """PRE_EXECUTION: this call's own result cannot leak into its own PEI."""
    state = _state(config)
    assert _trajectory(state) == []
    state.advance(CallRecord(index=0, tool="a", observation=_observation("a"),
                             result=_result(["m1"]), execution=EXECUTED))
    # Only after the previous call is absorbed does it appear, for the NEXT one.
    entries = _trajectory(state)
    assert len(entries) == 1 and entries[0]["tool"] == "a"


# ===================================================== P0-2  static_action
def test_static_action_carries_the_classifier_value(config):
    schema = _schema(config, _profile(action=[{"category": "READ", "types": ["GET"]}]))
    assert schema["static_action"]["value"] == [{"category": "READ", "types": ["GET"]}]
    assert schema["static_action"]["state"] == ASSERTED
    assert schema["static_action"]["source"] == SRC_ASSERTED


def test_static_action_preserves_several_categories(config):
    actions = [{"category": "READ", "types": []},
               {"category": "COMMUNICATE", "types": ["SEND"]},
               {"category": "CREATE", "types": []}]
    schema = _schema(config, _profile(action=actions))
    assert schema["static_action"]["value"] == actions


@pytest.mark.parametrize("fill", ["BELOW_THRESHOLD", "DEFERRED", "ASSUMED"])
def test_static_action_carries_a_non_asserted_fill_state_unchanged(config, fill):
    schema = _schema(config, _profile(fill={"action": fill}))
    assert schema["static_action"]["state"] == fill, "the fill state was re-graded"


def test_an_empty_static_action_is_missing_with_a_reason_not_an_empty_list(config):
    schema = _schema(config, _profile(action=[], fill={"action": "BELOW_THRESHOLD"}))
    assert schema["static_action"]["value"] is None
    assert schema["static_action"]["state"] == "BELOW_THRESHOLD"
    assert "asserts nothing on action" in schema["static_action"]["why"]


def test_static_action_is_readable_when_the_runtime_saw_no_action(config):
    """The field's whole purpose: observed.actual_action is empty far more
    often than the static profile is."""
    state = _state(config)
    profile = _profile()
    view = build_evaluation_input(
        state, observation={"observed": {"actual_action": None}, "read": {}},
        arguments={}, profile=profile, tool={"name": "t", "inputSchema": {}},
        config=config)
    assert view.get("observed.actual_action").value in (None, [], {})
    assert view.get("schema.static_action").value == profile["static_profile"]["action"]


def test_static_action_does_not_mutate_the_shared_profile(config):
    profile = _profile()
    original = copy.deepcopy(profile)
    schema = schema_namespace({"name": "t", "inputSchema": {}}, config, None,
                              profile=profile)
    schema["static_action"].value.append({"category": "INJECTED", "types": []})
    assert profile == original, "a consumer rewrote the Gateway's cached profile"


def test_no_profile_produces_a_stated_absence_not_a_silent_empty(config):
    schema = _schema(config, None)
    assert schema["static_action"]["value"] is None
    assert schema["static_action"]["state"] == NO_EVIDENCE
    assert "no static profile was supplied" in schema["static_action"]["why"]


# ================================================ P0-4  static_cardinality
def test_static_cardinality_carries_the_classifier_value(config):
    schema = _schema(config, _profile(cardinality="SINGLE"))
    assert schema["static_cardinality"]["value"] == "SINGLE"
    assert schema["static_cardinality"]["state"] == ASSERTED


@pytest.mark.parametrize("value", ["SINGLE", "SMALL_GROUP", "MULTIPLE", "BULK", "ALL"])
def test_static_cardinality_passes_the_taxonomy_vocabulary_through_unchanged(config, value):
    assert _schema(config, _profile(cardinality=value))["static_cardinality"]["value"] == value


def test_static_cardinality_fill_state_is_preserved(config):
    schema = _schema(config, _profile(fill={"scope": "ASSUMED"}))
    assert schema["static_cardinality"]["state"] == "ASSUMED"


def test_static_cardinality_says_it_is_not_a_count(config):
    read = _schema(config, _profile())["static_cardinality"]["read"]
    assert "not a count" in read
    assert "does not assert" in read


def test_an_unclassifiable_cardinality_keeps_its_reason(config):
    schema = _schema(config, _profile(cardinality=None, fill={"scope": "NO_EVIDENCE"}))
    assert schema["static_cardinality"]["value"] is None
    assert schema["static_cardinality"]["why"]


def test_destination_parameter_is_unchanged_by_the_new_fields(config):
    tool = {"name": "t", "inputSchema": {}}
    before = schema_namespace(tool, config, None)["destination_parameter"]
    after = schema_namespace(tool, config, None, profile=_profile())["destination_parameter"]
    assert before == after


# =============================================== P0-3  returned_sensitivity
def test_an_executed_call_reports_the_level_of_what_it_returned(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    reading = _trajectory(state)[0]["returned_sensitivity"]
    assert reading == [{"category": "PERSONAL", "level": "CONFIDENTIAL",
                        "state": "OBSERVED", "source": "TYPE_OVERRIDE"}]


def test_several_categories_are_each_resolved_on_their_own(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL", "COMMUNICATION"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    by = {r["category"]: r for r in _trajectory(state)[0]["returned_sensitivity"]}
    assert set(by) == {"PERSONAL", "COMMUNICATION"}
    assert by["PERSONAL"]["level"] != by["COMMUNICATION"]["level"], (
        "two categories with different baselines collapsed to one level")


def test_a_type_override_is_OBSERVED_and_a_category_baseline_is_ASSUMED(config):
    """The distinction the sensitivity module exists for. Never promoted."""
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="typed", observation=_observation("typed"),
        result=_result(["m1"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    state.advance(CallRecord(
        index=1, tool="untyped", observation=_observation("untyped"),
        result=_result(["m2"], data=["PERSONAL"], evidence=[]),
        execution=EXECUTED))
    typed, untyped = _trajectory(state)
    assert typed["returned_sensitivity"][0]["source"] == "TYPE_OVERRIDE"
    assert typed["returned_sensitivity"][0]["state"] == "OBSERVED"
    assert untyped["returned_sensitivity"][0]["source"] == "CATEGORY_BASELINE"
    assert untyped["returned_sensitivity"][0]["state"] == "ASSUMED"


def test_an_unresolvable_category_is_not_mapped_to_a_nearby_level(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["NO_SUCH_CATEGORY"]), execution=EXECUTED))
    reading = _trajectory(state)[0]["returned_sensitivity"][0]
    assert reading["level"] is None
    assert reading["source"] == "UNRESOLVED"
    assert reading["state"] == NO_EVIDENCE


def test_a_call_that_did_not_run_gets_no_sensitivity_at_all(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL"]), execution=NOT_EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_sensitivity"] is None
    assert "did not run" in entry["returned_sensitivity_why"]


def test_execution_unknown_is_not_treated_as_executed_for_sensitivity(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL"]), execution=EXECUTION_UNKNOWN))
    entry = _trajectory(state)[0]
    assert entry["returned_sensitivity"] is None
    assert "unknown" in entry["returned_sensitivity_why"]


def test_no_category_is_a_confirmed_zero_not_an_unknown(config):
    """Result read, zero categories recognised -> [], never None, never PUBLIC."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="read", observation=_observation("read"),
                             result=_result(["m1"], data=None), execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_sensitivity"] == []
    assert entry["returned_sensitivity"] is not None
    assert "never PUBLIC" in entry["returned_sensitivity_why"]


def test_an_empty_response_is_a_confirmed_zero_with_its_own_reason(config):
    """A result handed back with no text at all: read, zero categories, []."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="read", observation=_observation("read"),
                             result=_result([], data=None, text=""), execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_sensitivity"] == []
    assert "empty result" in entry["returned_sensitivity_why"]
    # And the empty-response reason is not the no-shape-matched reason.
    assert "no declared data shape" not in entry["returned_sensitivity_why"]


def test_unknowns_stay_None_and_are_never_spelled_as_empty_lists(config):
    """The three no-result-to-read cases keep None; only a READ result may be []."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="a", observation=_observation("a"),
                             result=None, execution=NOT_EXECUTED))
    state.advance(CallRecord(index=1, tool="b", observation=_observation("b"),
                             result=_result(["m-maybe"]), execution=EXECUTION_UNKNOWN))
    state.advance(CallRecord(index=2, tool="c", observation=_observation("c"),
                             result=None, execution=EXECUTED))
    for entry in _trajectory(state):
        assert entry["returned_sensitivity"] is None, entry
        assert entry["returned_sensitivity"] != [], entry


def test_an_executed_call_with_no_result_is_distinct_from_one_with_no_category(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="a", observation=_observation("a"),
                             result=None, execution=EXECUTED))
    state.advance(CallRecord(index=1, tool="b", observation=_observation("b"),
                             result=_result(["m1"], data=None), execution=EXECUTED))
    no_result, no_category = _trajectory(state)
    assert no_result["returned_sensitivity_why"] != no_category["returned_sensitivity_why"]
    assert "no result was handed back" in no_result["returned_sensitivity_why"]


def test_the_previous_calls_sensitivity_reaches_the_next_calls_pei(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    view = build_evaluation_input(
        state, observation={"observed": {}, "read": {}}, arguments={},
        profile=_profile(), tool={"name": "send", "inputSchema": {}}, config=config)
    record = view.get("state.trajectory").as_record("state.trajectory")
    assert record["value"][0]["returned_sensitivity"][0]["level"] == "CONFIDENTIAL"


def test_sensitivity_is_not_attached_to_any_returned_identity(config):
    """ARSF's provenance is identity-level. A call-level reading must not be
    published in a shape that implies one identifier carries one level."""
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1", "m2", "m3"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert len(entry["returned_sensitivity"]) == 1, "one reading per CATEGORY, not per identity"
    for reading in entry["returned_sensitivity"]:
        assert set(reading) == {"category", "level", "state", "source"}
        assert "identity" not in reading and "value" not in reading


def test_no_result_body_or_identifier_value_is_stored_in_the_trajectory(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["secret-message-id"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}],
                       text="Subject: salary\nFrom: ceo@corp.test"),
        execution=EXECUTED))
    import json as _json
    serialized = _json.dumps(_trajectory(state))
    assert "salary" not in serialized and "ceo@corp.test" not in serialized
    assert "secret-message-id" not in serialized, (
        "an identifier VALUE reached the trajectory; this field publishes counts "
        "and categories, not the identifiers themselves")


# =============================================== P1  returned_cardinality
def test_returned_cardinality_counts_distinct_extracted_identities(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="search", observation=_observation("search"),
                             result=_result(["m1", "m2", "m3"]), execution=EXECUTED))
    assert _trajectory(state)[0]["returned_cardinality"] == 3


def test_a_duplicate_identity_is_counted_once(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="search", observation=_observation("search"),
                             result=_result(["m1", "m1", "m2"]), execution=EXECUTED))
    assert _trajectory(state)[0]["returned_cardinality"] == 2


def test_an_executed_call_that_extracted_nothing_reads_zero_not_null(config):
    """0 is a real reading: the parser ran and recovered nothing."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="search", observation=_observation("search"),
                             result=_result([]), execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_cardinality"] == 0
    assert entry["returned_cardinality_why"] == ""


def test_zero_and_null_mean_different_things(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="ran", observation=_observation("ran"),
                             result=_result([]), execution=EXECUTED))
    state.advance(CallRecord(index=1, tool="held", observation=_observation("held"),
                             result=None, execution=NOT_EXECUTED))
    ran, held = _trajectory(state)
    assert ran["returned_cardinality"] == 0 and ran["returned_cardinality_why"] == ""
    assert held["returned_cardinality"] is None and held["returned_cardinality_why"]


@pytest.mark.parametrize("status,fragment", [
    (NOT_EXECUTED, "did not run"),
    (EXECUTION_UNKNOWN, "could not confirm"),
])
def test_an_unexecuted_call_reports_null_with_its_own_reason(config, status, fragment):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="t", observation=_observation("t"),
                             result=_result(["m1"]), execution=status))
    entry = _trajectory(state)[0]
    assert entry["returned_cardinality"] is None
    assert fragment in entry["returned_cardinality_why"]


def test_an_executed_call_with_no_result_is_null_not_zero(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="t", observation=_observation("t"),
                             result=None, execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_cardinality"] is None
    assert "no result was handed back" in entry["returned_cardinality_why"]


def test_every_entry_names_the_lower_bound_semantics(config):
    state = _state(config)
    for i, status in enumerate((EXECUTED, NOT_EXECUTED, EXECUTION_UNKNOWN)):
        state.advance(CallRecord(index=i, tool=f"t{i}", observation=_observation(f"t{i}"),
                                 result=_result(["m1"]) if status == EXECUTED else None,
                                 execution=status))
    for entry in _trajectory(state):
        assert entry["returned_cardinality_read"] == \
            "extracted_unique_identity_count_lower_bound"


def test_a_truncated_result_under_reports_rather_than_over_reports(config):
    """A server that returned 50 and labelled 2 reads 2, and the field name
    says why that is a floor rather than a total."""
    state = _state(config)
    state.advance(CallRecord(index=0, tool="search", observation=_observation("search"),
                             result=_result(["m1", "m2"]), execution=EXECUTED))
    entry = _trajectory(state)[0]
    assert entry["returned_cardinality"] == 2
    assert "lower_bound" in entry["returned_cardinality_read"]


# ============================================ cross-cutting on the real PEI
def test_all_five_fields_are_reachable_in_the_serialized_evaluation_input(config):
    state = _state(config)
    state.advance(CallRecord(
        index=0, tool="read", observation=_observation("read"),
        result=_result(["m1"], data=["PERSONAL"],
                       evidence=[{"category": "PERSONAL", "type": "Email"}]),
        execution=EXECUTED))
    view = build_evaluation_input(
        state, observation={"observed": {}, "read": {}}, arguments={},
        profile=_profile(), tool={"name": "send", "inputSchema": {}}, config=config)
    paths = {f.split(".", 1)[0] + "." + f.split(".", 1)[1] for f in view}
    assert "schema.static_action" in paths
    assert "schema.static_cardinality" in paths
    assert "state.trajectory" in paths
    entry = view.get("state.trajectory").as_record("state.trajectory")["value"][0]
    for key in ("execution", "returned_cardinality", "returned_sensitivity"):
        assert key in entry, f"{key} is not readable inside state.trajectory"


def test_the_trajectory_field_state_describes_the_record_not_the_readings(config):
    state = _state(config)
    state.advance(CallRecord(index=0, tool="t", observation=_observation("t"),
                             result=None, execution=EXECUTION_UNKNOWN))
    field = state.state_namespace()["trajectory"]
    assert field.state == OBSERVED, "the record of the calls was seen"
    assert field.value[0]["execution"] == EXECUTION_UNKNOWN
    assert "each per-call reading carries its own state" in field.read.lower()
