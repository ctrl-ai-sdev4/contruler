"""도구 특성 (11-28): EV가 도구 프로필에서 보낸 side_effect.*_candidates를 projection이 summary.tool_traits로 남김.
값 = {차원: [후보 값]}. EV가 NO_EVIDENCE로 비운 차원은 넣지 않음 (모름 ≠ NONE). 옛 행은 키 자체가 없음.
화면 (explain.tool_traits): 할 수 있는 일과 겹치지 않는 셋만 사람 말로.
  reversibility     = 가장 나쁜 후보 하나 (되돌릴 수 없음 · 되돌리기 어려움 · 일부만 되돌림 · 되돌릴 수 있음)
  access_change     = NONE 아닌 후보가 있으면 '권한 바꿈'
  automation_effect = SCHEDULED · EVENT_DRIVEN · PERSISTENT_AUTOMATION 후보가 있으면 '나중에 다시 실행됨'
키 없음(옛 행) = None, 키는 있는데 비었음 = ['모름'], 보일 말이 없음 = [] (둘 다 줄 안 그림).
패널: '이번 호출' 칸 맨 아래 '도구 · …' 한 줄."""

from __future__ import annotations

from types import SimpleNamespace

from console import explain
from console.projection import normalize, row_shape

OWNER = {"company_id": "c", "user_id": "u", "device_id": "d"}


def field(dim, value, state="ASSERTED"):
    return {"field": f"side_effect.{dim}_candidates", "value": value, "state": state}


def traits(*fields):
    rec = SimpleNamespace(evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o",
                          mcp_server_id=None, profile_ref=None, d1_context={"trajectory_index": 0}, request={},
                          pei={"fields": list(fields)})
    res = {"decision": "ALLOW", "decision_id": "d", "decided_at": "2026-11-28T00:00:00Z", "policy_version": "p",
           "evaluation_id": "e", "session_id": "s", "call_id": "c", "detail": {"rule_results": {}}}
    return normalize(rec, res, OWNER)["summary"]["tool_traits"]


def test_projection_keeps_asserted_candidates_only():
    # 배포 DB 11-28: reversibility [IRREVERSIBLE] · access_change [NONE] 모두 ASSERTED
    got = traits(field("reversibility", ["IRREVERSIBLE"]), field("access_change", ["NONE"]),
                 field("automation_effect", None, "NO_EVIDENCE"), field("config_change", ["NONE", 3]))
    assert got == {"reversibility": ["IRREVERSIBLE"], "access_change": ["NONE"], "config_change": ["NONE"]}
    assert traits() == {}


def test_row_shape_cleans_bad_traits_and_leaves_old_rows_alone():
    assert "tool_traits" not in row_shape({})
    out = row_shape({"tool_traits": {"reversibility": ["IRREVERSIBLE", 1], "x": "NONE"}})
    assert out["tool_traits"] == {"reversibility": ["IRREVERSIBLE"]} and out["shape_fixed"]
    assert row_shape({"tool_traits": "bad"})["tool_traits"] == {}


def words(row, used=()):
    out = explain.tool_traits(row, set(used))
    return out if out is None else [w["text"] for w in out]


def test_words():
    # 11-29: 판정 규칙이 읽는 차원은 모두 (config_change만 어떤 규칙도 안 읽음). state_change는 할 수 있는 일과 겹쳐서 판단 근거일 때만
    assert words({}) is None                          # 옛 행
    assert words({"tool_traits": {}}) == ["모름"]       # EV가 아무것도 못 알려 줌
    assert words({"tool_traits": {"state_change": ["DELETE_STATE"]}}) == []
    assert words({"tool_traits": {"state_change": ["CREATE_STATE", "DELETE_STATE"]}}, ["tool:state_change"]) == ["삭제"]
    t = {"reversibility": ["REVERSIBLE", "IRREVERSIBLE"], "access_change": ["NONE", "GRANT_ACCESS"],
         "automation_effect": ["ONE_TIME", "EVENT_DRIVEN"], "execution_effect": ["NONE", "RUN_CODE"],
         "config_change": ["SECURITY_CONFIG"]}
    assert words({"tool_traits": t}) == ["되돌릴 수 없음", "권한 바꿈", "나중에 다시 실행됨", "실행 일으킴"]
    t = {"reversibility": ["REVERSIBLE"], "access_change": ["NONE"], "automation_effect": ["ONE_TIME"], "execution_effect": ["NONE"]}
    assert words({"tool_traits": t}) == ["되돌릴 수 있음"]


def test_words_carry_dimension_for_highlight():
    out = explain.tool_traits({"tool_traits": {"reversibility": ["IRREVERSIBLE"]}}, set())
    assert out == [{"text": "되돌릴 수 없음", "dim": "reversibility"}]
