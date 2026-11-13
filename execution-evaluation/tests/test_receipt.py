"""GET /v1/runtime/evaluations/{id}/receipt -- per-call capability receipt (2026-11-12).

Real Runtime API + the real Enforcement module + a TEST-ONLY synthetic Decision source
(the same harness as test_runtime_api_control.py). Pinned:
  * auth like /control (503 without a token, 401 wrong token, 404 unknown id) and no
    Decision is triggered by a receipt read;
  * a receipt links ids, source, profile, S(t) (as the D1 carried it), PD, EN and settlement;
  * the second call's receipt shows the first call's row in `state_before.trajectory`
    (execution + returned sensitivity) -- the session link;
  * no argument, result content or held identifier value is in a receipt.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_runtime_api_control import (CONTROL_TOKEN, ENDPOINT, ENFORCEMENT, H, RESULT_TOKEN,  # noqa: F401
                                      catalogues, cores, mock, tools)

pytestmark = pytest.mark.skipif(not ENFORCEMENT.is_file(), reason="real Enforcement module not found")

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = json.loads((ROOT / "examples" / "scenarios" / "gmail_protected_egress_direct.json").read_text("utf-8"))
SEARCH = SCENARIO["calls"][0]


class R(H):
    def receipt(self, eid, token=CONTROL_TOKEN):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return self.client.get(f"{ENDPOINT}/{eid}/receipt", headers=headers)

    def result(self, eid, session, call_id, execution, result):
        body = {"request_id": f"res-{session}-{call_id}", "session_id": session, "call_id": call_id,
                "execution": execution, "result": result}
        return self.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(body).encode(),
                                headers={"Content-Type": "application/json",
                                         "Authorization": f"Bearer {RESULT_TOKEN}"})


def _pd(decision):
    return lambda d1: {"decision": decision, "decision_id": "dec-syn-r", "reason_code": "SYN",
                       "matched_rule_ids": ["SYN-001"], "policy_version": "syn-0"}


def test_auth_and_unknown_and_no_decision_is_triggered(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert h.receipt(eid, token=None).status_code == 401
    assert h.receipt(eid, token="wrong").status_code == 401
    assert h.receipt("eval-unknown").status_code == 404
    body = h.receipt(eid).json()
    assert body["decision"] == {"control_status": "not_read"}
    assert h.source.calls == 0                       # the receipt read decided nothing


def test_disabled_without_a_control_token(mock):
    h = R(mock.url, choose=_pd("ALLOW"), control_token=None)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert h.receipt(eid).status_code == 503


def test_one_receipt_links_ids_source_profile_decision_and_settlement(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    eid = h.pre("s1", "c1", "search_gmail_messages", SEARCH["arguments"]).json()["evaluation_id"]
    assert h.control_read(eid).json()["control_status"] == "READY"
    assert h.result(eid, "s1", "c1", "EXECUTED", SEARCH["result"]).status_code == 200
    r = h.receipt(eid).json()
    assert (r["receipt_schema_version"], r["evaluation_id"], r["session_id"], r["call_id"]) == ("1.0", eid, "s1", "c1")
    assert r["tool"] == {"origin": "mcp", "tool_name": "search_gmail_messages", "mcp_server_id": "google_workspace"}
    assert r["profile"]["profile_id"].startswith("cap-") and r["profile"]["catalogue_id"].startswith("cat-")
    assert r["state_before"]["trajectory_index"] == 0 and r["state_before"]["trajectory"] == []
    assert r["d1_sha256"].startswith("sha256:")
    assert r["decision"]["pd"] == {"decision": "ALLOW", "decision_id": "dec-syn-r", "reason_code": "SYN",
                                   "matched_rule_ids": ["SYN-001"], "policy_version": "syn-0"}
    assert r["decision"]["en"] == {"decision": "ALLOW", "directive": "CONTINUE", "decision_id": "dec-syn-r"}
    assert (r["settlement"]["execution"], r["settlement"]["call_index"], r["settlement"]["next_state_index"]) == \
        ("EXECUTED", 0, 1)


def test_the_next_receipt_shows_what_the_first_call_left(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    a = h.pre("s1", "c1", "search_gmail_messages", SEARCH["arguments"]).json()["evaluation_id"]
    h.control_read(a)
    h.result(a, "s1", "c1", "EXECUTED", SEARCH["result"])
    b = h.pre("s1", "c2").json()["evaluation_id"]
    rb = h.receipt(b).json()
    rows = rb["state_before"]["trajectory"]
    assert [(row["index"], row["tool"], row["execution"]) for row in rows] == [(0, "search_gmail_messages", "EXECUTED")]
    assert "returned_sensitivity" in rows[0]
    assert rb["state_before"]["trajectory_index"] == 1
    assert rb["state_before"]["held_identities"]["count"] >= 1
    # what the D1 really carried: same row in the authenticated D1
    d1 = h.read(b, "d1").json()["policy_evaluation_input"]
    carried = d1["evidence_view"]["state"]["trajectory"]["value"][0]
    assert carried["returned_sensitivity"] == rows[0]["returned_sensitivity"]


def test_a_not_executed_call_is_carried_as_not_executed(mock):
    h = R(mock.url, choose=_pd("DENY"))
    a = h.pre("s1", "c1", "search_gmail_messages", SEARCH["arguments"]).json()["evaluation_id"]
    assert h.control_read(a).json()["result"]["directive"] == "BLOCK"
    h.result(a, "s1", "c1", "NOT_EXECUTED", None)
    ra = h.receipt(a).json()
    assert ra["decision"]["en"]["directive"] == "BLOCK" and ra["settlement"]["execution"] == "NOT_EXECUTED"
    b = h.pre("s1", "c2").json()["evaluation_id"]
    row = h.receipt(b).json()["state_before"]["trajectory"][0]
    assert (row["execution"], row["returned_sensitivity"]) == ("NOT_EXECUTED", None)


def test_no_argument_result_or_identifier_value_is_in_a_receipt(mock):
    h = R(mock.url, choose=_pd("ALLOW"))
    a = h.pre("s1", "c1", "search_gmail_messages", SEARCH["arguments"]).json()["evaluation_id"]
    h.control_read(a)
    h.result(a, "s1", "c1", "EXECUTED", SEARCH["result"])
    b = h.pre("s1", "c2").json()["evaluation_id"]
    text = json.dumps([h.receipt(a).json(), h.receipt(b).json()])
    secrets = {v for v in SEARCH["arguments"].values() if isinstance(v, str) and len(v) > 3}
    held = h.read(b, "d1").json()["policy_evaluation_input"]["evidence_view"]["state"]["held_identities"]["value"]
    secrets |= {v for v in (held if isinstance(held, list) else []) if isinstance(v, str)}
    assert secrets and not [s for s in secrets if s in text]
    assert "observation" not in text and "arguments" not in text
