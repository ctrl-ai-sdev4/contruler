"""The whole pipeline, in one repository, with nothing private behind it.

    metadata -> static profile -> runtime event -> observation -> containment
    -> relationship -> Bel/Pl/Ignorance -> provenance/CARRIES -> invariant
    -> reach/projection -> runtime state transition -> PolicyEvaluationInput

If any link in that chain needed something outside this checkout, these tests
would not run.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

LAYERS = ("static_capability", "runtime_observation", "containment",
          "runtime_state", "relationship", "provenance", "security_invariant",
          "reach", "policy_evaluation_input")


def test_every_layer_is_produced_for_every_call(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress"])
    assert out["call_count"] == 6
    for step in out["steps"]:
        for layer in LAYERS:
            assert layer in step, f"{step['tool']} produced no {layer}"


def test_the_pipeline_ends_in_a_policy_evaluation_input(ev, scenarios):
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    for step in out["steps"]:
        pin = step["policy_evaluation_input"]
        assert pin["fields"], "the evaluation input carries no field"
        assert set(pin["namespaces"]) == {
            "containment", "edge", "invariant", "observed", "provenance",
            "schema", "side_effect", "state"}
        for field in pin["fields"]:
            assert set(field) >= {"field", "value", "state", "source"}
            assert field["state"] in {
                "ASSERTED", "OBSERVED", "ASSUMED", "INFERRED",
                "BELOW_THRESHOLD", "DEFERRED", "NO_EVIDENCE"}


def test_a_field_with_no_evidence_carries_the_reason_it_is_missing(ev, scenarios):
    """The contract that makes UNKNOWN != SAFE enforceable: an absent value
    appears WITH its reason, never omitted and never defaulted."""
    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    missing = [f for step in out["steps"]
               for f in step["policy_evaluation_input"]["fields"]
               if f["state"] == "NO_EVIDENCE"]
    assert missing, "no NO_EVIDENCE field reached the output at all"
    for field in missing:
        assert field.get("why"), f"{field['field']} is missing with no reason"


def test_the_repository_refuses_to_produce_a_verdict(ev, scenarios):
    """THE BOUNDARY, ASSERTED. No layer carries a verdict, and asking the
    session for one raises rather than returning something verdict-shaped."""
    from runtime.session import Session
    from runtime.trace import RuntimeEvent

    out = ev.run_scenario(scenarios["gmail_protected_egress_direct"])
    flat = str(out["steps"])
    for word in ("'ALLOW'", "'HOLD'", "'ASK'", "'BLOCK'"):
        assert word not in flat, f"a verdict value {word} reached the output"
    for step in out["steps"]:
        assert "verdict" not in step

    session = Session(ev.gateway, data_source="SYNTHETIC")
    event = RuntimeEvent(tool="search_gmail_messages", arguments={"query": "x"},
                         data_source="SYNTHETIC", server="google_workspace")
    with pytest.raises(NotImplementedError) as exc:
        session.decide(event)
    assert "Evaluation Core" in str(exc.value)


def test_nothing_outside_this_repository_is_read(ev, scenarios):
    """Every path the core resolves lives inside the checkout."""
    import arsf_paths

    for name in dir(arsf_paths):
        value = getattr(arsf_paths, name)
        if isinstance(value, Path) and name.isupper():
            assert ROOT in value.parents or value == ROOT, (
                f"arsf_paths.{name} points outside the repository: {value}")


def test_the_same_final_call_evaluates_differently_after_a_different_history(
        catalogue, scenarios):
    """The claim, end to end, across every layer at once.

    `gmail_protected_egress_direct` and `gmail_protected_egress` end in a
    byte-identical `send_gmail_message`. Static capability is the same, because
    it is a property of the tool. Everything downstream of the trajectory is
    not.
    """
    short = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress_direct"])
    long_ = catalogue.begin(data_source="SYNTHETIC").run_scenario(
        scenarios["gmail_protected_egress"])
    a, b = short["steps"][-1], long_["steps"][-1]

    # the call itself is identical
    assert a["tool"] == b["tool"] == "send_gmail_message"
    assert (a["runtime_observation"]["arguments_supplied"]
            == b["runtime_observation"]["arguments_supplied"])
    assert a["destination_observed"] == b["destination_observed"]

    # a property of the TOOL does not move
    assert a["static_capability"] == b["static_capability"]

    # properties of the TRAJECTORY do
    assert (a["runtime_state"]["before"]["held_identities"]
            != b["runtime_state"]["before"]["held_identities"])
    assert a["reach"]["c_current"] != b["reach"]["c_current"]
    assert (a["security_invariant"]["findings"][0]["outcome"]
            != b["security_invariant"]["findings"][0]["outcome"])
    assert a["relationship"]["edge_belief"] != b["relationship"]["edge_belief"]


def test_the_example_script_runs(tmp_path):
    """`examples/run_evaluation.py` is part of the deliverable, so it is run."""
    import subprocess

    done = subprocess.run([sys.executable, str(ROOT / "examples" / "run_evaluation.py"),
                           "--scenario", "gmail_protected_egress_direct",
                           "--json", str(tmp_path / "out.json")],
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "POLICY EVALUATION INPUT READY" in done.stdout
    assert (tmp_path / "out.json").is_file()
