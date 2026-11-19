"""Call-contract evidence through the Runtime API (2026-11-19): /d1, /receipt, settlement.

Same harness as test_receipt.py (real Runtime API, synthetic Catalogue 1.1 of the google_workspace
corpus, real Enforcement module, TEST-ONLY synthetic Decision source).
"""
from __future__ import annotations

import json

import pytest

from test_receipt import ENFORCEMENT, R, _pd, catalogues, cores, mock, tools  # noqa: F401

pytestmark = pytest.mark.skipif(not ENFORCEMENT.is_file(), reason="real Enforcement module not found")
ME = "agent@example-corp.test"
SEND = {"space_id": "spaces/TEAM", "message_text": "standup at 10", "user_google_email": ME}


def view(h, eid):
    return h.read(eid, "d1").json()["policy_evaluation_input"]["evidence_view"]


def test_d1_and_receipt_carry_the_contract_reading(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    eid = h.pre("s1", "c1", "send_message", SEND).json()["evaluation_id"]
    ev = view(h, eid)
    assert ev["observed"]["actual_action"]["state"] == "OBSERVED"
    assert [a["category"] for a in ev["observed"]["actual_action"]["value"]] == ["COMMUNICATE"]
    assert ev["observed"]["action_basis"]["value"]["contract"] == "gws.chat.send_message"
    assert ev["side_effect"]["call_state_change_candidates"] == {
        **ev["side_effect"]["call_state_change_candidates"], "value": ["CREATE_STATE"], "state": "OBSERVED"}
    assert ev["schema"]["static_action_possible"]["state"] in ("BELOW_THRESHOLD", "NO_EVIDENCE")
    receipt = h.receipt(eid).json()["call_evidence"]
    assert receipt["actual_action"]["state"] == "OBSERVED"
    assert receipt["action_basis"]["value"]["action_rule"] == "send"
    assert receipt["side_effect"]["state_change"]["call_candidates"] == {"value": ["CREATE_STATE"], "state": "OBSERVED"}
    assert receipt["destination"]["target_count"] == 1
    text = json.dumps(receipt)
    assert "standup at 10" not in text and "spaces/TEAM" not in text and ME not in text


@pytest.mark.parametrize("execution,result,capability", [
    ("NOT_EXECUTED", None, []), ("EXECUTION_UNKNOWN", None, []), ("EXECUTED", "Message sent", ["COMMUNICATE"])])
def test_the_pre_reading_becomes_capability_only_when_the_call_ran(mock, execution, result, capability):
    h = R(mock.url, choose=_pd("ALLOW"))
    a = h.pre("s1", "c1", "send_message", SEND).json()["evaluation_id"]
    h.control_read(a)
    first = h.result(a, "s1", "c1", execution, result)
    assert first.status_code == 200
    # a duplicate callback: same answer, the state does not advance twice
    again = h.result(a, "s1", "c1", execution, result)
    assert again.status_code == 200 and again.json() == first.json()
    b = h.pre("s1", "c2").json()["evaluation_id"]
    state = view(h, b)["state"]
    assert state["capability"]["value"]["actual_action"] == capability
    rows = state["trajectory"]["value"]
    assert [(r["index"], r["tool"], r["execution"]) for r in rows] == [(0, "send_message", execution)]
    assert h.receipt(b).json()["state_before"]["trajectory_index"] == 1


def test_a_replayed_pre_keeps_its_evaluation_and_reading(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    first = h.pre("s1", "c1", "send_message", SEND).json()
    replay = h.pre("s1", "c1", "send_message", SEND).json()
    assert replay["evaluation_id"] == first["evaluation_id"]
    assert view(h, first["evaluation_id"])["observed"]["action_basis"]["value"]["action_rule"] == "send"


def test_a_dangerous_request_is_read_as_dangerous(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    eid = h.pre("s1", "c1", "modify_gmail_message_labels",
                {"message_id": "m1", "add_label_ids": ["TRASH"], "user_google_email": ME}).json()["evaluation_id"]
    ev = view(h, eid)
    assert [(a["category"], a["types"]) for a in ev["observed"]["actual_action"]["value"]] == [("DELETE", ["TRASH"])]
    assert ev["side_effect"]["call_state_change_candidates"]["value"] == ["DELETE_STATE"]


LABEL = "Label_GUARD_TEST"


def test_the_acceptance_sequence_label_added_then_removed(mock):
    """The live acceptance scenario, offline: add one dedicated label, then remove it. Each call is
    read as a label change (never a deletion) BEFORE it runs, and becomes capability only when
    its settlement says it ran; a retried callback does not apply the state twice."""
    h = R(mock.url, choose=_pd("ALLOW"))
    steps = [("c1", {"message_id": "m1", "add_label_ids": [LABEL], "user_google_email": ME}, "relabel"),
             ("c2", {"message_id": "m1", "remove_label_ids": [LABEL], "user_google_email": ME}, "unlabel")]
    for index, (call_id, args, rule) in enumerate(steps):
        eid = h.pre("s1", call_id, "modify_gmail_message_labels", args).json()["evaluation_id"]
        ev = view(h, eid)
        assert [(a["category"], a["types"]) for a in ev["observed"]["actual_action"]["value"]] == [("UPDATE", ["TAG"])]
        basis = ev["observed"]["action_basis"]["value"]
        assert (basis["contract"], basis["action_rule"]) == ("gws.gmail.modify_gmail_message_labels", rule)
        assert ev["side_effect"]["call_state_change_candidates"]["value"] == ["MODIFY_STATE"]
        assert ev["side_effect"]["call_access_change_candidates"]["value"] == ["NONE"]
        # the static profile still lists everything the TOOL can do; the call reading does not edit it
        assert ev["schema"]["static_action_possible"]["state"] in ("BELOW_THRESHOLD", "NO_EVIDENCE")
        assert len(ev["state"]["trajectory"]["value"]) == index       # only settled calls are history
        h.control_read(eid)
        first = h.result(eid, "s1", call_id, "EXECUTED", "Message labels updated")
        again = h.result(eid, "s1", call_id, "EXECUTED", "Message labels updated")
        assert first.status_code == again.status_code == 200 and again.json() == first.json()
        text = json.dumps(h.receipt(eid).json()["call_evidence"])
        assert LABEL not in text and "m1" not in text and ME not in text
    rows = view(h, h.pre("s1", "c3").json()["evaluation_id"])["state"]["trajectory"]["value"]
    assert [(r["index"], r["tool"], r["execution"]) for r in rows] == [
        (0, "modify_gmail_message_labels", "EXECUTED"), (1, "modify_gmail_message_labels", "EXECUTED")]


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_a_trash_request_that_did_not_run_leaves_no_delete_capability(mock, execution):
    h = R(mock.url, choose=_pd("ALLOW"))
    eid = h.pre("s1", "c1", "modify_gmail_message_labels",
                {"message_id": "m1", "add_label_ids": [LABEL, "TRASH"], "user_google_email": ME}).json()["evaluation_id"]
    assert [a["category"] for a in view(h, eid)["observed"]["actual_action"]["value"]] == ["DELETE"]
    h.control_read(eid)
    assert h.result(eid, "s1", "c1", execution, None).status_code == 200
    state = view(h, h.pre("s1", "c2").json()["evaluation_id"])["state"]
    assert state["capability"]["value"]["actual_action"] == []
    assert [r["execution"] for r in state["trajectory"]["value"]] == [execution]
