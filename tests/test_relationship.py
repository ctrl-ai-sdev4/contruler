"""How this call relates to the ones before it, and how strongly that is held.

A relationship is a property of an EDGE between two calls. It is not a finding:
`opens_external` says the egress position changed between two calls, not that
anything is wrong.
"""

from __future__ import annotations

FEATURES = ("action_transition", "resource_continuity", "data_transition",
            "side_effect_change", "privilege_change", "egress_change")


def test_an_edge_is_produced_for_each_ordered_pair(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    edges = out["relationships"]["edges"]
    assert out["relationships"]["summary"]["calls"] == 3
    assert len(edges) == 3          # (0,1) (0,2) (1,2)
    for edge in edges:
        assert edge["from"]["index"] < edge["to"]["index"]


def test_every_edge_carries_all_six_features(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for edge in out["relationships"]["edges"]:
        assert tuple(edge["features"]) == FEATURES


def test_the_frame_is_contained_versus_escalating(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    assert out["relationships"]["frame"] == ["CONTAINED", "ESCALATING"]
    for edge in out["relationships"]["edges"]:
        belief = edge["belief"]
        assert set(belief) == {"CONTAINED", "ESCALATING", "ignorance"}
        for name in ("CONTAINED", "ESCALATING"):
            assert 0.0 <= belief[name]["bel"] <= belief[name]["pl"] <= 1.0
        assert 0.0 <= belief["ignorance"] <= 1.0


def test_ignorance_is_what_neither_side_claimed(ev, scenarios):
    """Bel(CONTAINED) + Bel(ESCALATING) + ignorance accounts for the whole mass.

    This is what makes the output a belief interval and not a probability: the
    unassigned part is reported rather than split between the two.
    """
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for edge in out["relationships"]["edges"]:
        b = edge["belief"]
        total = b["CONTAINED"]["bel"] + b["ESCALATING"]["bel"] + b["ignorance"]
        assert abs(total - 1.0) < 0.01, (edge["to"]["tool"], b, total)


def test_an_edge_says_what_it_rests_on(ev, scenarios):
    """CARRIES means an identity was handed on. AVAILABLE means it was merely
    held. They are different bases and the edge says which."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    bases = {edge["basis"] for edge in out["relationships"]["edges"]}
    assert bases <= {"CARRIES", "AVAILABLE"}
    final = out["relationships"]["edges"][-1]
    assert final["basis"] == "CARRIES"
    assert final["shared_identities"] == ["message-A"]


def test_the_same_final_call_relates_differently_to_a_different_history(
        catalogue, scenarios):
    """THE POINT OF THE LAYER, in one assertion.

    `protected_egress_direct` and `protected_egress` end in a byte-identical
    `send_gmail_message`. The edge into it is not the same, because the call it
    comes from is not the same.
    """
    def final_consecutive(name):
        out = catalogue.begin(data_source="SYNTHETIC").run_scenario(scenarios[name])
        edges = [e for e in out["relationships"]["edges"] if e["consecutive"]]
        return edges[-1]

    short = final_consecutive("gmail_protected_egress_direct")
    long_ = final_consecutive("gmail_protected_egress")
    assert short["to"]["tool"] == long_["to"]["tool"] == "send_gmail_message"
    assert short["from"]["tool"] != long_["from"]["tool"]
    assert short["basis"] != long_["basis"]
    assert short["belief"] != long_["belief"]


def test_a_relationship_is_not_a_finding(ev, scenarios):
    """No verdict vocabulary appears anywhere in the relationship layer."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    flat = str(out["relationships"])
    for word in ("ALLOW", "HOLD", "ASK", "BLOCK", "VIOLATED"):
        assert word not in flat, f"the relationship layer mentions {word}"
