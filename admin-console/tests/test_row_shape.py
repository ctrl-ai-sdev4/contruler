"""판정 행 모양: EV의 확인된 행동 읽기, 모양이 다른 행 1건이 화면 전체를 멈추지 않게 하기."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from factory import escalate, row, unknown
from test_app import client, login  # noqa: F401  (client = fixture)

from console import store
from console.projection import action_names, normalize, row_shape

# ---------- 1. 확인된 행동 ----------


def test_action_names_take_category_from_ev_objects():
    assert action_names([{"category": "DELETE", "types": ["TRASH"]}]) == ["DELETE"]
    assert action_names([{"category": "UPDATE", "types": ["TAG"]}, {"category": "UPDATE", "types": ["MOVE"]},
                         {"category": "DELETE"}]) == ["UPDATE", "DELETE"]   # 같은 행동은 한 번
    assert action_names(["DELETE"]) == ["DELETE"]     # 예전 형태 (문자열 목록)
    assert action_names("DELETE") == ["DELETE"]
    assert action_names(None) == []
    assert action_names([{"types": ["TRASH"]}, {"category": 3}, 7]) == []   # 행동 이름 없음 = 모름


def test_projection_keeps_observed_action():
    f = lambda name, value, state="OBSERVED": {"field": name, "value": value, "state": state}  # noqa: E731
    record = SimpleNamespace(
        evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o", mcp_server_id=None,
        profile_ref=None, d1_context={}, request={},
        pei={"fields": [f("observed.actual_action", [{"category": "DELETE", "types": ["TRASH"]}]),
                        f("schema.static_action", [{"category": "DELETE"}, {"category": "UPDATE"}], "ASSERTED")]})
    result = {"decision": "ALLOW", "decision_id": "d", "decided_at": "2026-11-22T00:00:00Z", "policy_version": "p",
              "evaluation_id": "e", "session_id": "s", "call_id": "c"}
    summary = normalize(record, result, {"company_id": "c", "user_id": "u", "device_id": "d"})["summary"]
    assert summary["actions"] == ["DELETE"]
    assert summary["action_candidates"] == ["DELETE", "UPDATE"]


# ---------- 2. 모양이 다른 행 ----------

def test_row_shape_leaves_a_normal_row_alone():
    r = escalate(domains=["x.test"], classes=["EXTERNAL"], actions=["DELETE"], action_candidates=[])
    assert row_shape(r) == r and "shape_fixed" not in row_shape(r)


def test_row_shape_fills_what_was_never_recorded_without_flagging():
    r = row()
    for k in ("target_ids", "destination_domains", "carried_ids", "rule_results", "held_level", "held_unknown", "message"):
        del r[k]
    out = row_shape(r)
    assert (out["target_ids"], out["destination_domains"], out["carried_ids"], out["actions"]) == ([], [], [], [])
    assert out["rule_results"] == {} and out["held_level"] is None and out["message"] is None
    assert "shape_fixed" not in out


def test_row_shape_blanks_what_it_cannot_read_and_flags_it():
    out = row_shape(row(target_ids="msg-1", carried_ids=[{"id": 1}, "c-1"],
                        rule_results={"A": None, "B": "ERROR", "C": {"status": "MATCH", "actions": None},
                                      "D": {"status": "INDETERMINATE", "missing_inputs": [{"p": 1}, "x"]}}))
    assert out["target_ids"] == [] and out["carried_ids"] == ["c-1"]
    assert out["rule_results"] == {"C": {"status": "MATCH", "actions": []},
                                   "D": {"status": "INDETERMINATE", "missing_inputs": ["x"]}}
    assert out["shape_fixed"] is True
    assert row_shape(row(rule_results=[1]))["rule_results"] == {}


def test_row_shape_does_not_change_the_row_it_was_given():
    rules = {"A": {"status": "MATCH", "actions": None}}
    r = row(rule_results=rules)
    row_shape(r)
    assert r["rule_results"] is rules and rules["A"]["actions"] is None


ODD = {
    "rule_results null": lambda: escalate(rule_results=None),
    "rule_results list": lambda: escalate(rule_results=["x"]),
    "rule null": lambda: escalate(rule_results={"TRJ-010": None}),
    "other rule null": lambda: escalate(rule_results={"TRJ-010": {"status": "MATCH"}, "AUTH-HB-020": None}),
    "rule str": lambda: escalate(rule_results={"TRJ-010": {"status": "MATCH"}, "X-1": "ERROR"}),
    "missing_inputs null": lambda: unknown(rule_results={"AUTH-HB-020": {"status": "INDETERMINATE", "missing_inputs": None}}),
    "missing_inputs objects": lambda: unknown(rule_results={"AUTH-HB-020": {"status": "INDETERMINATE", "missing_inputs": [{"p": 1}]}}),
    "rule actions null": lambda: row("DENY", reason_code="ACTION_DENYLISTED", rule_id="AUTH-HB-020",
                                     rule_results={"AUTH-HB-020": {"status": "MATCH", "actions": None}}),
    "target_ids str": lambda: escalate(target_ids="msg-1"),
    "domains null": lambda: escalate(destination_domains=None),
    "carried_ids objects": lambda: escalate(carried_ids=[{"id": 1}]),
    "actions objects": lambda: escalate(actions=[{"category": "DELETE"}]),
}
SCREENS = ("/", "/decisions?range=7d", "/decisions?decision=stopped", "/decisions?execution=check", "/decisions?q=x",
           "/decisions/flow", "/decisions.csv?range=7d", "/sessions?range=7d&flag=all", "/sessions?flag=needs_review",
           "/reports", "/policy/rules")


@pytest.mark.parametrize("name", ODD)
def test_one_odd_row_does_not_break_any_screen(client, rows, name):
    # 2026-11-21 AWS: target_count 1건 때문에 판정 목록·CSV 전체가 500이었다. 같은 일이 다른 칸에서 나지 않게
    login(client)
    odd = ODD[name]()
    rows += [row(), escalate(domains=["x.test"], classes=["EXTERNAL"]), odd]
    for path in (*SCREENS, f"/decisions?selected={odd['decision_id']}", f"/sessions?flag=all&selected={odd['session_id']}"):
        assert client.get(path).status_code == 200, path
    assert store.list_decisions("7d")["counts"]["all"] == 3                    # 행을 빼지 않는다
    assert odd["decision_id"] in client.get("/decisions.csv?range=7d").text


def test_keys_missing_from_a_row_do_not_break_screens(client, rows):
    login(client)
    odd = escalate(domains=["x.test"], classes=["EXTERNAL"])
    for k in ("target_ids", "carried_ids", "rule_results", "held_level", "held_unknown", "message"):
        del odd[k]
    rows += [row(), odd]
    for path in (*SCREENS, f"/decisions?selected={odd['decision_id']}"):
        assert client.get(path).status_code == 200, path


# ---------- 3. 고쳐 읽은 사실을 알린다 ----------

def test_overview_and_detail_say_part_of_a_record_was_not_read(client, rows):
    login(client)
    odd = escalate(rule_results={"TRJ-010": {"status": "MATCH"}, "X-1": "ERROR"})
    rows += [row(), odd]
    assert store.overview("today")["shape_fixed"] == 1
    assert "판정 1건은 일부 항목을 읽지 못함" in client.get("/").text
    assert "일부 항목은 형식이 달라 표시하지 못했습니다" in client.get(f"/decisions?selected={odd['decision_id']}").text


def test_no_notice_when_every_record_reads_fine(client, rows):
    login(client)
    ok = escalate(domains=["x.test"], classes=["EXTERNAL"])
    rows += [row(), ok]
    assert "일부 항목을 읽지 못함" not in client.get("/").text
    assert "형식이 달라 표시하지 못했습니다" not in client.get(f"/decisions?selected={ok['decision_id']}").text
