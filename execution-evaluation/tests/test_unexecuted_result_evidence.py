"""A result attached to a call that did NOT run, or whose execution could not
be confirmed, must not become evidence for anything that follows.

Reproduced defect (before the fix in runtime/session.py): Session.absorb read
the attached result before looking at `execution`, so `last_step["result"]`
existed for NOT_EXECUTED / EXECUTION_UNKNOWN and the NEXT call's evaluation
read it -- `edge.*` and `invariant.*` changed (NOT_VIOLATED -> INDETERMINATE)
while held identities and capability stayed clean.

Each test holds tool, arguments and prior state fixed and varies ONLY the
attached result. Content evidence is switched on so the exclusion set and the
held result-token set are real, not trivially empty. Fixture data is the
public synthetic Gmail scenario (SYNTHETIC).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import evaluation as evaluation_module
from evaluation import Evaluator, load_metadata
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config

ROOT = Path(__file__).resolve().parents[1]
SERVER = "google_workspace"
SCENARIO = json.loads((ROOT / "examples" / "scenarios" /
                       "gmail_protected_egress_direct.json").read_text("utf-8"))
SEARCH, READ = SCENARIO["calls"][0], SCENARIO["calls"][1]
#: Result-shaped data with an id the next call carries, a real-looking
#: address and sensitive-looking text. SYNTHETIC values only.
FAKE = {"messages": [{"id": "message-A", "threadId": "thread-A",
                      "from": "victim@example.invalid",
                      "snippet": "SYNTHETIC SSN 000-00-0000"}]}
ATTACHED = {"scenario_text": SEARCH["result"], "fake_object": FAKE}


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER)


def run(tools, classified, execution, result, monkeypatch):
    """First call absorbed with (execution, result); then the next PRE.
    Returns everything a later evaluation could have been fed."""
    seen = {}
    real = evaluation_module.evaluate_invariants

    def spy(**kwargs):
        seen["source_returned_anything"] = kwargs["source_returned_anything"]
        seen["source_identities"] = kwargs["source_identities"]
        return real(**kwargs)

    monkeypatch.setattr(evaluation_module, "evaluate_invariants", spy)
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER), server=SERVER)
    ev.gateway.content_evidence = True
    ev.begin()
    ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"])
    post = ev.absorb_result(result=result, execution=execution)
    last_result = ev.session.last_step["result"]
    record_result = ev.session.state.calls[-1].result
    pre = ev.evaluate_call(READ["tool"], READ["arguments"])
    st = ev.session.state
    pei = pre["policy_evaluation_input"]
    return {
        "pei_fields": {f["field"]: f for f in pei["fields"]},
        "pei_undetermined": sorted(f["field"] for f in pei["undetermined"]),
        "invariant_inputs": dict(seen),
        "findings": pre["security_invariant"]["findings"],
        "relationship": pre["relationship"],
        "held": sorted(st.held),
        "capability": {k: sorted(v) for k, v in st.capability.items()},
        "exclusion": sorted(st._argument_tokens),
        "result_tokens": sorted(st._result_tokens),
        "last_step_result": last_result,
        "call_record_result": record_result,
        "attempted": ev.state()["attempted"],
        "post_newly_held": post["newly_held"],
        "post_returned_identities": post["returned_identities"],
    }


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
@pytest.mark.parametrize("attached", sorted(ATTACHED))
def test_an_attached_result_changes_nothing_downstream(tools, classified,
                                                       monkeypatch, execution,
                                                       attached):
    null = run(tools, classified, execution, None, monkeypatch)
    with_result = run(tools, classified, execution, ATTACHED[attached], monkeypatch)
    # the whole next PEI, field by field -- the fields that leaked before
    # (edge.*, invariant.*) are among them
    assert with_result["pei_fields"] == null["pei_fields"]
    assert with_result["pei_undetermined"] == null["pei_undetermined"]
    for name in ("invariant.outcome", "invariant.requirements_unmet",
                 "invariant.requirements_unknown", "edge.CONTAINED",
                 "edge.classes", "provenance.CARRIES",
                 "state.held_identities", "state.capability"):
        assert with_result["pei_fields"][name] == null["pei_fields"][name], name
    # what the invariant layer was fed
    assert with_result["invariant_inputs"] == null["invariant_inputs"]
    # NOT_EXECUTED returned nothing (a fact); EXECUTION_UNKNOWN may have
    # returned anything (unknown, None) -- never "returned nothing". The
    # earlier expectation `is False` for UNKNOWN encoded the conflation the
    # Core's own trajectory text contradicts ("whether it returned anything is
    # unknown"). Either way, the attached object changes nothing.
    expected = False if execution == "NOT_EXECUTED" else None
    assert with_result["invariant_inputs"]["source_returned_anything"] is expected
    assert "message-A" not in with_result["invariant_inputs"]["source_identities"]
    assert with_result["findings"] == null["findings"]
    assert with_result["relationship"] == null["relationship"]
    # state: nothing learned, and the result was never even read
    for key in ("held", "capability", "exclusion", "result_tokens",
                "post_newly_held", "post_returned_identities"):
        assert with_result[key] == null[key], key
    assert with_result["held"] == [] and with_result["exclusion"] == []
    assert with_result["last_step_result"] is None
    assert with_result["call_record_result"] is None
    # the ATTEMPT and its execution status are kept
    assert with_result["attempted"] == null["attempted"] == [
        {"tool": "search_gmail_messages", "server": SERVER,
         "execution": execution, "executed": False, "verdict": None,
         "enforcement_state": None}]
    assert with_result["pei_fields"]["state.trajectory"]["value"][0][
        "execution"] == execution


def test_not_executed_and_unknown_remain_distinct(tools, classified, monkeypatch):
    a = run(tools, classified, "NOT_EXECUTED", FAKE, monkeypatch)
    b = run(tools, classified, "EXECUTION_UNKNOWN", FAKE, monkeypatch)
    ta = a["pei_fields"]["state.trajectory"]["value"][0]
    tb = b["pei_fields"]["state.trajectory"]["value"][0]
    assert (ta["execution"], tb["execution"]) == ("NOT_EXECUTED",
                                                  "EXECUTION_UNKNOWN")
    assert ta["returned_cardinality_why"] != tb["returned_cardinality_why"]


def test_executed_results_still_become_evidence(tools, classified, monkeypatch):
    """Control: the gate removed the leak, not the learning."""
    null = run(tools, classified, "EXECUTED", None, monkeypatch)
    real = run(tools, classified, "EXECUTED", SEARCH["result"], monkeypatch)
    assert real["held"] == ["message-A", "message-B", "thread-A", "thread-B"]
    assert real["pei_fields"]["provenance.CARRIES"]["value"] == ["message-A"]
    assert real["invariant_inputs"]["source_returned_anything"] is True
    assert "message-A" in real["invariant_inputs"]["source_identities"]
    assert real["last_step_result"] is not None
    # the executed result's tokens are held (content evidence is on). The
    # search call's own arguments carry no distinctive token, so its
    # exclusion set is empty either way; the exclusion gate is proven with
    # distinctive arguments in test_runtime_api_p3.py
    # (test_core_gates_the_exclusion_set_on_execution).
    assert real["result_tokens"]
    # EXECUTED + null: the fact is recorded, no returned data is invented --
    # and no EMPTINESS is invented either: a result that was not handed back
    # is unknown (None), not "returned nothing". The earlier `is False` let
    # SEC-INV-04 R2 conclude "nothing could have been handed over".
    assert null["held"] == [] and null["last_step_result"] is None
    assert null["invariant_inputs"]["source_returned_anything"] is None
    r2 = null["findings"][0]["requirements"]["R2_observed_flow"]
    assert r2["state"] == "UNKNOWN" and "not an empty one" in r2["read"]
    assert null["attempted"][0]["execution"] == "EXECUTED"
    assert null["pei_fields"] != real["pei_fields"]


def test_executed_result_sensitivity_still_reaches_the_trajectory(
        tools, classified, monkeypatch):
    """Control on the sensitivity channel: an EXECUTED result carrying an
    address is read as PERSONAL data; the same object on NOT_EXECUTED is not."""
    executed = run(tools, classified, "EXECUTED", FAKE, monkeypatch)
    skipped = run(tools, classified, "NOT_EXECUTED", FAKE, monkeypatch)
    step_e = executed["pei_fields"]["state.trajectory"]["value"][0]
    step_s = skipped["pei_fields"]["state.trajectory"]["value"][0]
    assert executed["last_step_result"]["returned_data"] == ["PERSONAL"]
    assert step_e["returned_sensitivity"] not in (None, [])
    assert step_s["returned_sensitivity"] is None



@pytest.mark.parametrize("execution,result,expected_state", [
    ("NOT_EXECUTED", None, "UNMET"),         # did not run: returned nothing
    ("EXECUTION_UNKNOWN", None, "UNKNOWN"),  # may have returned anything
    ("EXECUTED", None, "UNKNOWN"),           # ran; result not handed back
    ("EXECUTED", "", "UNMET"),               # ran; result READ and empty
])
def test_r2_never_turns_an_unseen_result_into_an_empty_one(
        tools, classified, monkeypatch, execution, result, expected_state):
    """The next call carries no earlier id, so R2 rests only on whether the
    earlier call returned anything. Only a fact may answer UNMET."""
    out = run(tools, classified, execution, result, monkeypatch)
    r2 = out["findings"][0]["requirements"]["R2_observed_flow"]
    assert r2["state"] == expected_state, r2


# ----------------------------------------------------------------------------
# provenance.* follows the same rule as R2 and the trajectory.
#
# Reproduced through the Runtime API against the real Static Profile Server
# (2026-10-27): after `search_drive_files` was called back EXECUTED with
# `result: null`, the next PRE carried provenance.CARRIES / CONSUMED /
# PRODUCED / carries_origin = [] stamped OBSERVED, while the same PEI's
# SEC-INV-04 R2 said UNKNOWN. The Decision Engine reads CARRIES (field
# dictionary P-1) and treats NO_EVIDENCE and [] differently, so an unseen
# result read as "no held datum is carried". The NO_EVIDENCE branch also said
# "no call precedes this one" when a NOT_EXECUTED or EXECUTION_UNKNOWN call
# did precede.

_PROVENANCE = ("provenance.CARRIES", "provenance.CONSUMED",
               "provenance.PRODUCED", "provenance.carries_origin")


@pytest.mark.parametrize("execution,result,expected_state,why_says", [
    ("NOT_EXECUTED", None, "NO_EVIDENCE", "NOT_EXECUTED"),
    ("EXECUTION_UNKNOWN", SEARCH["result"], "NO_EVIDENCE", "may have run"),
    ("EXECUTED", None, "NO_EVIDENCE", "ran or may have run"),
    ("EXECUTED", "", "OBSERVED", None),        # read, and empty: a fact
], ids=["not_executed", "unknown_with_result", "executed_null", "executed_empty"])
def test_provenance_never_turns_an_unseen_result_into_an_empty_handover(
        tools, classified, monkeypatch, execution, result, expected_state,
        why_says):
    out = run(tools, classified, execution, result, monkeypatch)
    for name in _PROVENANCE:
        field = out["pei_fields"][name]
        assert field["state"] == expected_state, (name, field)
        if expected_state == "NO_EVIDENCE":
            assert field["value"] is None, (name, field)
            assert why_says in field["why"], (name, field)
            assert "no call precedes" not in field["why"], (name, field)
        else:
            assert field["value"] == [], (name, field)


def test_a_seen_handover_stays_observed_beside_an_unread_result(tools, classified):
    """Control: an identifier seen in an EXECUTED result is still a fact when a
    LATER call ran without its result being read; only the read says the list
    may be incomplete."""
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER), server=SERVER)
    ev.begin()
    ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"])
    ev.absorb_result(result=SEARCH["result"], execution="EXECUTED")
    ev.evaluate_call(SEARCH["tool"], SEARCH["arguments"])
    ev.absorb_result(result=None, execution="EXECUTED")
    pre = ev.evaluate_call(READ["tool"], READ["arguments"])
    fields = {f["field"]: f for f in pre["policy_evaluation_input"]["fields"]}
    carries = fields["provenance.CARRIES"]
    assert carries["state"] == "OBSERVED" and carries["value"] == ["message-A"]
    assert "not necessarily all" in carries["read"]
    assert fields["provenance.PRODUCED"]["state"] == "OBSERVED"
