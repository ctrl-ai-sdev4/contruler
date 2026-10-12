"""One test per canonical artifact: it is present, it is populated, and the
thing it is NAMED for is actually in it.

Each test asserts the artifact's OWN claim rather than its shape. Artifact 07
is called a Bel/Pl report, so the test demands numeric masses and refuses a
file that only counts evidence sources -- which is exactly the defect the
canonical definition replaced.
"""

from __future__ import annotations

import pytest

from .conftest import walk

AXES = ("action", "resource", "data", "scope", "side_effect", "egress",
        "privilege", "impact")
SIX_FEATURES = ("action_transition", "resource_continuity", "data_transition",
                "side_effect_change", "privilege_change", "egress_change")
REQUIREMENTS = ("R1_sensitivity", "R2_observed_flow", "R3_external_destination",
                "R4_evidence_state", "R5_same_datum")


def test_artifact_01_static_capability(artifacts):
    a = artifacts[1]
    assert a["artifact"] == "01"
    assert len(a["tools"]) >= 5, "the brief asks for about five Gmail tools"
    for tool in a["tools"]:
        assert tool["tool"] and tool["server"] and tool["identity"]
        assert set(tool["axes"]) == set(AXES), "all eight axes, named"
        assert tool["fill_state"], "a tool-level fill state"
        with_belief = [ax for ax, d in tool["axes"].items() if d.get("belief")]
        assert with_belief, f"{tool['tool']} carries no belief on any axis"
        for ax in with_belief:
            detail = tool["axes"][ax]
            assert detail["fill_state"], f"{tool['tool']}.{ax} has no fill_state"
            assert detail["ignorance"] is not None
            assert detail["evidence_sources"], f"{tool['tool']}.{ax} names no source"


def test_artifact_02_scenario_definition(artifacts):
    a = artifacts[2]
    assert a["scenarios"], "no scenario defined"
    for s in a["scenarios"]:
        assert s["scenario_id"] and s["title"] and s["purpose"]
        assert s["source_file"].endswith(".json")
        assert s["call_count"] == len(s["calls"]) > 0
        for i, c in enumerate(s["calls"]):
            assert c["order"] == i, "calls are in order and the order is stated"
            assert c["tool"] and isinstance(c["arguments"], dict)
            assert c["execution_status"], "execution status is declared, not derived"


def test_artifact_03_scenario_replay(artifacts):
    a = artifacts[3]
    for s in a["scenarios"]:
        for i, c in enumerate(s["calls"]):
            assert c["label"] == f"CALL {i}", "call order is shown as CALL n"
            ev, post = c["evaluation_stage"], c["post_execution_transition"]
            assert ev["stage"] == "PRE_EXECUTION"
            assert post["stage"] == "POST_EXECUTION"
            assert ev["state_read"].startswith("S("), "the evaluation names S(t)"
            assert "->" in post["state"], "the transition is shown as S(t) -> S(t+1)"
            assert ev["policy_evaluation_input_fields"] > 0


def test_artifact_04_call_evaluation(artifacts):
    a = artifacts[4]
    required = ("01_static_capability_reference", "02_runtime_observation",
                "03_containment", "04_runtime_state_s_t", "05_relationship",
                "06_evidence", "07_provenance", "08_security_invariant",
                "09_reach", "10_policy_evaluation_input")
    for s in a["scenarios"]:
        for c in s["calls"]:
            for section in required:
                assert section in c, f"{c['label']} is missing {section}"
                assert c[section] not in (None, {}, []), f"{section} is empty"
            assert c["10_policy_evaluation_input"]["fields"]


def test_artifact_05_runtime_state_timeline(artifacts):
    a = artifacts[5]
    for s in a["scenarios"]:
        timeline = s["timeline"]
        assert len(timeline) == s["state_count"]
        indices = [st["state_index"] for st in timeline]
        assert indices == sorted(indices), "states are in order"
        assert indices[0] == 0, "the timeline starts at S(0)"
        for st in timeline[1:]:
            for key in ("attempted", "executed_tools", "held_identities",
                        "c_current", "state_advanced_as_executed_fact",
                        "before", "after"):
                assert key in st, f"{st['state']} is missing {key}"


def test_artifact_06_relationship(artifacts):
    a = artifacts[6]
    assert tuple(a["feature_ids"]) == SIX_FEATURES
    for s in a["scenarios"]:
        assert s["edges"], f"{s['scenario_id']} produced no edge"
        for e in s["edges"]:
            assert set(e["features"]) == set(SIX_FEATURES), "all six, named"
            assert e["classes"] == e["features"], "a feature's value IS its class"
            assert e["basis"], "every edge states its basis"
            belief = e["belief"] or {}
            assert "CONTAINED" in belief and "ESCALATING" in belief
            assert belief["ignorance"] is not None
            # The Core does not publish the per-feature masses; the artifact
            # must SAY so rather than quietly omitting the field.
            assert e["contributions"]["status"] == "NOT_AVAILABLE"
            assert e["contributions"]["reason"]


def test_artifact_07_is_a_belief_report_not_a_source_count(artifacts):
    """The defect this artifact replaced: counting sources and calling it Bel."""
    a = artifacts[7]
    masses = []
    for _, key, value in walk(a):
        if key == "bel" and isinstance(value, (int, float)):
            masses.append(value)
    assert len(masses) >= 20, (
        "artifact 07 is named a Bel/Pl report and carries only "
        f"{len(masses)} numeric Bel value(s). A count of evidence sources is "
        "not a belief.")
    assert any(0.0 < m < 1.0 for m in masses), "no mass is a real degree"
    pl = [v for _, k, v in walk(a) if k == "pl" and isinstance(v, (int, float))]
    ign = [v for _, k, v in walk(a) if k == "ignorance" and isinstance(v, (int, float))]
    assert pl and ign, "Pl and ignorance are both reported"
    assert a["belief_interpretation"]["interpretation"] == "not a risk probability"
    for s in a["scenarios"]:
        assert s["edge_belief"], "no edge belief"
        for e in s["edge_belief"]:
            assert e["bel_contained"] is not None
            assert e["bel_escalating"] is not None
            assert e["frame"] == ["CONTAINED", "ESCALATING"]


def test_artifact_08_provenance_carries(artifacts):
    a = artifacts[8]
    assert a["level"] == "IDENTITY"
    seen_carries = False
    for s in a["scenarios"]:
        for c in s["calls"]:
            for key in ("input_identities", "returned_identities",
                        "held_identities_before", "held_identities_after",
                        "consumed", "produced", "carries", "recurrences",
                        "same_datum_correlation", "traced_data_flow"):
                assert key in c, f"{c['call']} is missing {key}"
            assert c["traced_data_flow"], "traced_data_flow is never omitted"
            # UNKNOWN is the Core's own answer and must survive unpromoted.
            assert all(t in ("UNKNOWN", "NOT_AVAILABLE", "ESTABLISHED", "TRACED")
                       for t in c["traced_data_flow"])
            if c["carries"]:
                seen_carries = True
    assert seen_carries, "no CARRIES anywhere; the fixtures do produce them"
    assert "payload" in a["read"].lower()


def test_artifact_09_invariant_matrix(artifacts):
    a = artifacts[9]
    assert tuple(a["requirement_ids"]) == REQUIREMENTS
    assert set(a["outcomes"]) == {"VIOLATED", "NOT_VIOLATED", "INDETERMINATE",
                                  "NOT_APPLICABLE"}
    outcomes = set()
    for s in a["scenarios"]:
        assert s["findings"], f"{s['scenario_id']} produced no finding"
        for f in s["findings"]:
            assert f["invariant_id"] == "SEC-INV-04"
            assert set(f["requirements"]) == set(REQUIREMENTS)
            for r in REQUIREMENTS:
                assert f["requirements"][r]["state"] in a["requirement_states"]
            assert f["outcome"] in a["outcomes"]
            outcomes.add(f["outcome"])
    assert {"VIOLATED", "INDETERMINATE"} <= outcomes, (
        "the fixtures exercise more than one outcome; a matrix that only ever "
        "says one thing is not a matrix")


def test_artifact_10_reach_projection(artifacts):
    a = artifacts[10]
    assert a["c_base"]["constrained_axes"], "C_base constrains something"
    for s in a["scenarios"]:
        for c in s["calls"]:
            for key in ("c_current", "c_projected", "would_add", "diff",
                        "authorization", "unknown_dimensions"):
                assert key in c, f"{c['call']} is missing {key}"
            assert c["authorization"]["relation"] in a["authorization_states"]
            for axis, d in c["diff"].items():
                assert set(d["added"]) == set(d["projected"]) - set(d["current"])


def test_artifact_11_trajectory_comparison(artifacts):
    a = artifacts[11]
    assert len(a["pairs"]) >= 2, "the brief asks for at least two trajectories"
    identical = [p for p in a["pairs"] if p.get("final_call_is_identical")]
    assert identical, (
        "no pair shares a verbatim final call; requirement E asks for one so "
        "that every difference belongs to the trajectory")
    for p in a["pairs"]:
        if p.get("status"):
            continue
        assert p["left"]["scenario_id"] != p["right"]["scenario_id"]
        assert p["differs_in"] or p["identical_in"]
        for side in ("left", "right"):
            s = p[side]
            for key in ("final_tool", "arguments", "previous_call", "state",
                        "carries", "relationship", "belief", "same_datum",
                        "invariant", "reach", "containment"):
                assert key in s, f"{side} is missing {key}"


def test_artifact_12_policy_evaluation_input(artifacts):
    a = artifacts[12]
    for s in a["scenarios"]:
        for c in s["calls"]:
            ev = c["evidence_view"]
            assert ev["field_count"] == len(ev["fields"]) > 0
            assert ev["namespaces"], "the EvidenceView names its namespaces"
            for field in ev["fields"]:
                assert "field" in field and "state" in field
            assert c["status"] == "POLICY EVALUATION INPUT READY"
            for key in ("tool_identity", "static_profile_reference",
                        "runtime_observation", "containment",
                        "relationship_edge", "invariant", "provenance",
                        "runtime_state", "authorization_c_base", "reach",
                        "c_current", "c_projected"):
                assert key in c, f"{c['call']} is missing {key}"


def test_artifact_13_summary(artifacts):
    a = artifacts[13]
    assert a["catalogue"]["tools_classified"] > 0
    assert a["scenarios"]
    for s in a["scenarios"]:
        for key in ("calls", "static_capability", "runtime_observation",
                    "state_evolution", "relationship", "carries", "evidence",
                    "invariant", "reach", "policy_evaluation_input_ready"):
            assert key in s, f"{s['scenario_id']} is missing {key}"
        assert s["policy_evaluation_input_ready"] is True
        assert s["policy_evaluation_input_fields"] > 0


@pytest.mark.parametrize("number", range(1, 14))
def test_every_artifact_is_written_and_reloadable(written, number):
    from .conftest import load
    data = load(written, number)
    assert data["artifact"] == f"{number:02d}"
    assert data["produced_by"]["core"] == "ARSF public Evaluation Core"
    assert data["read"], "every artifact says what it is"
