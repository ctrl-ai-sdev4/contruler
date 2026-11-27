"""흐름 띠 '자료 연결' 아치 (11-27, Sessions 목업 '실행 흐름'): 같은 자료 ID가 이어진 호출.
실선(carry) = 이 호출이 실은 ID를 바로 앞에서 실은 호출 → 이 호출.
점선(found) = 앞에서 실은 호출이 없을 때, 그 ID를 결과로 처음 돌려준 호출 → 이 호출 (EV provenance.carries_origin).
projection은 carries_origin을 summary.carries_from {ID: 돌려준 호출 trajectory_index}으로 남긴다."""

from __future__ import annotations

import re
from types import SimpleNamespace

from factory import escalate, row
from test_app import client, login  # noqa: F401  (client = fixture)

from console import store
from console.projection import normalize, row_shape

OWNER = {"company_id": "c", "user_id": "u", "device_id": "d"}
MSG = "1a213d73f4a25418"


def step(i, carried=(), found=None, decision="ALLOW"):
    return {"trajectory_index": i, "decision": decision, "carried_ids": list(carried), "carries_from": found or {}}


def arcs(steps):
    return [(a["from"], a["to"], a["ids"], a["kind"], a["level"]) for a in store.id_arcs(steps)["arcs"]]


# ---------- projection ----------


def record(carries_origin):
    f = {"field": "provenance.carries_origin", "value": carries_origin, "state": "OBSERVED"}
    return SimpleNamespace(evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o",
                           mcp_server_id=None, profile_ref=None, d1_context={"trajectory_index": 1}, request={},
                           pei={"fields": [f]})


def result():
    return {"decision": "ALLOW", "decision_id": "d", "decided_at": "2026-11-27T00:00:00Z", "policy_version": "p",
            "evaluation_id": "e", "session_id": "s", "call_id": "c", "detail": {"rule_results": {}}}


def test_projection_keeps_where_each_carried_id_was_returned():
    # 배포 DB 실제 모양 (11-27 runtime_evaluations.payload)
    origin = [{"value": MSG, "produced_at": 0, "by_tool": "search_gmail_messages", "by_server": "google_workspace"}]
    assert normalize(record(origin), result(), OWNER)["summary"]["carries_from"] == {MSG: 0}


def test_projection_carries_from_empty_when_missing_or_odd():
    assert normalize(record([]), result(), OWNER)["summary"]["carries_from"] == {}
    odd = [{"value": MSG}, {"value": 3, "produced_at": 0}, {"value": "x", "produced_at": "0"}, "y", {"value": "z", "produced_at": True}]
    assert normalize(record(odd), result(), OWNER)["summary"]["carries_from"] == {}


def test_row_shape_blanks_odd_carries_from():
    assert row_shape({**row(), "carries_from": {MSG: 0}})["carries_from"] == {MSG: 0}
    assert "carries_from" not in row_shape(row())                       # 예전 행 = 기록 없음 (그대로 둠)
    shaped = row_shape({**row(), "carries_from": {MSG: "0", "ok": 2}})
    assert shaped["carries_from"] == {"ok": 2} and shaped["shape_fixed"]
    assert row_shape({**row(), "carries_from": [MSG]})["carries_from"] == {}


# ---------- 아치 ----------


def test_demo_session_search_then_read_then_send():
    # sr-92e7… : #1 검색이 돌려준 메일 ID → #2 읽기가 실음 → #8 답장이 실음
    steps = [step(0), step(1, [MSG], {MSG: 0}), *[step(i) for i in range(2, 7)], step(7, [MSG], {MSG: 0}, "ESCALATE"), step(8)]
    assert arcs(steps) == [(0, 1, [MSG], "found", 0), (1, 7, [MSG], "carry", 0)]


def test_no_found_arc_without_carries_from():
    # 예전 행 (carries_from 없음): 실선만
    assert arcs([step(0), step(1, [MSG]), step(2, [MSG])]) == [(1, 2, [MSG], "carry", 0)]


def test_found_arc_skips_unknown_or_later_call():
    assert arcs([step(0), step(1, [MSG], {MSG: 9})]) == []     # 화면에 없는 호출
    assert arcs([step(0), step(1, [MSG], {MSG: 1})]) == []     # 자기 자신 · 뒤 호출은 출처가 아님


def test_same_pair_ids_share_one_arc_and_limit():
    steps = [step(0, ["a", "b"]), step(1, ["a", "b"])]
    assert arcs(steps) == [(0, 1, ["a", "b"], "carry", 0)]
    many = [step(0, list("abcde")), step(1, list("abcde"))]
    got = store.id_arcs(many)
    assert got["arcs"][0]["ids"] == ["a", "b", "c"] and got["more"] == 2


def test_positions_skip_undecided_calls():
    steps = [step(0), {"undecided": True, "tool_name": "x"}, step(1, [MSG], {MSG: 0})]
    assert arcs(steps) == [(0, 2, [MSG], "found", 0)]


def test_page_draws_id_arcs_not_cause_arcs(client, rows):
    login(client)
    calls = [row(tool_name="search_gmail_messages"),
             row(tool_name="get_gmail_message_content", target_ids=[MSG], carried_ids=[MSG], carries_from={MSG: 0}),
             escalate(tool_name="send_gmail_message", target_ids=[MSG], carried_ids=[MSG], carries_from={MSG: 0},
                      domains=["garam.example"], classes=["UNKNOWN"])]
    for i, c in enumerate(calls):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert re.findall(r'<span class="sf-arc (found|carry)" data-to="\d+" style="--span:(\d+);--lv:(\d+)" title="([^"]+)"><em>([^<]+)</em></span>', s) == \
        [("found", "1", "0", f"#1 → #2 · {MSG}", "1a213d…"), ("carry", "1", "0", f"#2 → #3 · {MSG}", "1a213d…")]
    assert '<span class="sf-ln arch">자료 연결<small>같은 ID가 이어진 호출</small></span>' in s
