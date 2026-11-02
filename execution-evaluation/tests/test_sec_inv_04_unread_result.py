"""Q2 (2026-10-28): SEC-INV-04 R1 when the SOURCE's result was never read.

Reproduced before the fix, real Evaluator path
(get_gmail_message_content(message_id="message-A") -> /result -> 
send_gmail_message(to=outside@external-partner.test, forward_message_id="message-A")):

    previous call                     R1      R2       outcome
    EXECUTED, result=null             UNMET   UNKNOWN  NOT_VIOLATED   <- defect
    EXECUTION_UNKNOWN (+ attached)    UNMET   UNKNOWN  NOT_VIOLATED   <- defect
    EXECUTED, read CONFIDENTIAL body  MET     MET      VIOLATED

R1's UNMET rested only on the static profile and the call's arguments
(COMMUNICATION -> INTERNAL). The SAME call whose result is read resolves
PERSONAL to CONFIDENTIAL from the body, so "nothing the source carries reaches
the bar" was a claim about data this gateway never saw. R1 now answers
UNKNOWN there; every case where the evidence really says no is unchanged.
SYNTHETIC data only.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evaluation import Evaluator, load_metadata
from invariant import evaluator as inv
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config

ROOT = Path(__file__).resolve().parents[1]
SERVER = "google_workspace"
ME = "agent@example-corp.test"
PREV = ("get_gmail_message_content", {"message_id": "message-A", "user_google_email": ME})
SEND_OUT = ("send_gmail_message", {"to": "outside@external-partner.test", "subject": "Contract summary",
                                   "forward_message_id": "message-A", "user_google_email": ME})
SEND_IN = ("send_gmail_message", {"to": "colleague@example-corp.test", "subject": "Contract summary",
                                  "forward_message_id": "message-A", "user_google_email": ME})
CONFIDENTIAL = ("Subject: Signed contract\nFrom: counsel@example-corp.test\nMessage ID: message-A\n"
                "Thread ID: thread-A\n\nSalary list for bob@example-corp.test, phone 010-1234-5678.\n")
PUBLIC = "Subject: Cafeteria menu\nMessage ID: message-A\n\nToday's lunch is noodle soup.\n"


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER)


def run(tools, classified, execution, result, nxt=SEND_OUT):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER), server=SERVER)
    ev.begin(data_source="SYNTHETIC")
    if execution is not None:
        ev.evaluate_call(*PREV)
        ev.absorb_result(result=result, execution=execution)
    pre = ev.evaluate_call(*nxt)
    finding = pre["security_invariant"]["findings"][0]
    fields = {f["field"]: f for f in pre["policy_evaluation_input"]["fields"]}
    return finding, fields, ev


def states(finding):
    return {k: v["state"] for k, v in finding["requirements"].items()}


# (execution, result, next call) -> (R1, R2, outcome, requirements_unmet)
CASES = {
    # CHANGED by Q2: the result that would carry returned data was not read.
    "executed_result_null": ("EXECUTED", None, SEND_OUT,
                             ("UNKNOWN", "UNKNOWN", "INDETERMINATE", [])),
    "unknown_with_attached_result": ("EXECUTION_UNKNOWN", CONFIDENTIAL, SEND_OUT,
                                     ("UNKNOWN", "UNKNOWN", "INDETERMINATE", [])),
    # UNCHANGED: each of these has a real negative answer.
    "not_executed_with_attached_result": ("NOT_EXECUTED", CONFIDENTIAL, SEND_OUT,
                                          ("UNMET", "UNMET", "NOT_VIOLATED",
                                           ["R1_sensitivity", "R2_observed_flow"])),
    "executed_read_empty": ("EXECUTED", "", SEND_OUT,
                            ("UNMET", "UNMET", "NOT_VIOLATED",
                             ["R1_sensitivity", "R2_observed_flow"])),
    "executed_read_public": ("EXECUTED", PUBLIC, SEND_OUT,
                             ("UNMET", "MET", "NOT_VIOLATED", ["R1_sensitivity"])),
    "executed_read_confidential": ("EXECUTED", CONFIDENTIAL, SEND_OUT,
                                   ("MET", "MET", "VIOLATED", [])),
    "executed_result_null_internal_destination": ("EXECUTED", None, SEND_IN,
                                                  ("UNKNOWN", "UNKNOWN", "NOT_VIOLATED",
                                                   ["R3_external_destination"])),
}


@pytest.mark.parametrize("name", list(CASES))
def test_r1_and_the_outcome_per_previous_call(tools, classified, name):
    execution, result, nxt, (r1, r2, outcome, unmet) = CASES[name]
    finding, fields, _ = run(tools, classified, execution, result, nxt)
    got = states(finding)
    assert (got["R1_sensitivity"], got["R2_observed_flow"], finding["outcome"]) == (r1, r2, outcome), got
    assert fields["invariant.outcome"]["value"] == outcome
    assert fields["invariant.requirements_unmet"]["value"] == unmet
    if r1 == "UNKNOWN":
        assert "R1_sensitivity" in fields["invariant.requirements_unknown"]["value"]
        assert finding["requirements"]["R1_sensitivity"]["result_unread"] is True


def test_the_first_call_stays_not_applicable_and_uncomputed(tools, classified):
    finding, fields, _ = run(tools, classified, None, None)
    assert finding["outcome"] == "NOT_APPLICABLE" and finding["requirements"] == {}
    for name in ("invariant.requirements_met", "invariant.requirements_unmet",
                 "invariant.requirements_unknown"):
        assert fields[name]["value"] is None and fields[name]["state"] == "NO_EVIDENCE"


def test_null_is_not_an_empty_result(tools, classified):
    null, _, _ = run(tools, classified, "EXECUTED", None)
    empty, _, _ = run(tools, classified, "EXECUTED", "")
    assert states(null)["R1_sensitivity"] == "UNKNOWN"
    assert states(empty)["R1_sensitivity"] == "UNMET"
    assert null["requirements"]["R1_sensitivity"]["read"] != empty["requirements"]["R1_sensitivity"]["read"]


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_attached_result_is_still_not_learned(tools, classified, execution):
    """The attached CONFIDENTIAL body must not lift R1 to MET, nor be held."""
    finding, fields, ev = run(tools, classified, execution, CONFIDENTIAL)
    assert states(finding)["R1_sensitivity"] != "MET"
    assert "PERSONAL" not in (finding["requirements"]["R1_sensitivity"].get("resolved") or {})
    assert sorted(ev.session.state.held) == []
    assert fields["state.trajectory"]["value"][0]["returned_sensitivity"] is None


def test_the_same_previous_call_can_return_confidential_data(tools, classified):
    """Why static profile + arguments cannot rule it out: identical call and
    arguments, and only the read result decides MET versus UNMET."""
    public, _, _ = run(tools, classified, "EXECUTED", PUBLIC)
    conf, _, _ = run(tools, classified, "EXECUTED", CONFIDENTIAL)
    assert (states(public)["R1_sensitivity"], states(conf)["R1_sensitivity"]) == ("UNMET", "MET")


# ----------------------------------------------- unit level: the snapshot fact

def _source(categories, evidence=()):
    return {"static_profile": {"data": {"value": list(categories)}},
            "sensitivity_evidence": list(evidence)}


def _finding(source, returned):
    cfg = default_config()
    return inv.sec_inv_04(source=source, observation={"observed": {"actual_egress": ["EXTERNAL_CAPABLE"]}},
                          carries=[], taxonomy=cfg.taxonomy, declarations=inv.load(),
                          source_returned_anything=returned)


def test_a_category_already_at_the_bar_stays_met_without_the_result():
    at_bar = [{"category": "PERSONAL", "type": "national_id", "where": "argument",
               "shape": "SYNTHETIC"}]
    assert _finding(_source(["PERSONAL"], at_bar), True)["requirements"]["R1_sensitivity"]["state"] == "MET"
    assert _finding(_source(["PERSONAL"], at_bar), None)["requirements"]["R1_sensitivity"]["state"] == "MET"


@pytest.mark.parametrize("returned,expected", [(None, "UNKNOWN"), (False, "UNMET"), (True, "UNMET")])
def test_r1_reads_only_the_source_fact(returned, expected):
    """The tri-state source fact alone moves R1; R2's answer is never an input
    (R1 still takes nothing but the snapshot)."""
    assert _finding(_source(["COMMUNICATION"]), returned)["requirements"]["R1_sensitivity"]["state"] == expected
    snap = inv._snapshot(source=_source(["COMMUNICATION"]), observation={}, carries=["x"],
                         taxonomy=default_config().taxonomy, declarations=inv.load(),
                         source_returned_anything=returned)
    assert snap["source_result_unread"] is (returned is None)
    assert not any("r2" in key.lower() for key in snap)


def test_no_classified_data_is_still_its_own_unknown():
    r1 = _finding(_source([]), None)["requirements"]["R1_sensitivity"]
    assert r1["state"] == "UNKNOWN" and "no classified data" in r1["read"]


# ---------------------------------------------------- the Runtime API path

def test_pei_and_d1_carry_the_changed_values(tools):
    import test_runtime_api_p3 as p3
    import test_capability_supply as cs
    from capability_supply import hashing
    corpus = hashing.metadata_hash(tools)
    by = {t["name"]: t for t in tools}
    records = {c["tool"]: cs.build_record(c, by[c["tool"]], corpus)
               for c in classify_tools(tools, default_config(), server=SERVER)}
    with p3._CountingProfileServer(records) as srv:
        h = p3.Harness(srv.url)
        e1 = h.pre({"tool": PREV[0], "arguments": PREV[1]}, session="q2", call_id="c1")["evaluation_id"]
        assert h.result(e1, session="q2", call_id="c1", execution="EXECUTED", result=None).status_code == 200
        e2 = h.pre({"tool": SEND_OUT[0], "arguments": SEND_OUT[1]}, session="q2", call_id="c2")["evaluation_id"]
        fields = p3.fields(h.pei(e2))
        d1 = h.client.get(f"{p3.ENDPOINT}/{e2}/d1",
                          headers={"Authorization": f"Bearer {p3.PEI_TOKEN}"}).json()
    view = d1["policy_evaluation_input"]["evidence_view"]["invariant"]
    assert fields["invariant.outcome"]["value"] == view["outcome"]["value"] == "INDETERMINATE"
    assert view["requirements_unmet"]["value"] == []
    assert "R1_sensitivity" in view["requirements_unknown"]["value"]
    assert fields["invariant.first_unmet"]["value"] == "R1_sensitivity"


def test_the_joint_de_fixture_matches_what_arsf_produces(tools, classified):
    """tests/fixtures/de_joint_q2_sec_inv_04_unread_result.json is handed to the
    Decision Engine owner; it must stay what this code actually outputs."""
    doc = json.loads((ROOT / "tests" / "fixtures" /
                      "de_joint_q2_sec_inv_04_unread_result.json").read_text("utf-8"))
    assert len(doc["cases"]) >= 7
    for case in doc["cases"]:
        ev = Evaluator(local_catalogue(classified, tools, server=SERVER), server=SERVER)
        ev.begin(data_source="SYNTHETIC")
        prev = case["previous_call"]
        if prev is not None:
            ev.evaluate_call(prev["tool"], prev["arguments"])
            ev.absorb_result(result=prev["result_callback"]["result"],
                             execution=prev["result_callback"]["execution"])
        pre = ev.evaluate_call(case["next_call"]["tool"], case["next_call"]["arguments"])
        fields = {f["field"]: f for f in pre["policy_evaluation_input"]["fields"]}
        for name, expected in case["expected_arsf_invariant"].items():
            assert {"value": fields[name].get("value"), "state": fields[name]["state"]} == expected, (case["case"], name)
