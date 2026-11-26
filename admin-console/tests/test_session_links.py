"""흐름 띠 '판정 근거' 아치 (11-26): 이 판정을 만든 앞 호출 → 판정 받은 호출. 동적 판단(세션 흐름을 본 판정)을 보이게.
근거 = 허용이 아닌 호출의 일치 · 판단 보류 규칙 결과에 PD가 남긴 앞 호출 번호 (trajectory_index, 0부터).
규칙별 코드를 두지 않고 필드 표 하나 (CAUSE_FIELDS): 필드 → 앞 호출 번호 · 이유 이름.
같은 두 호출 사이 이유는 한 아치에 모음. level = 겹치는 아치 높이 층 (짧은 것이 아래)."""

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store


def step(i, decision="ALLOW", results=None, **kw):
    return {"trajectory_index": i, "decision": decision, "rule_results": results or {}, "target_count": 1, **kw}


def arcs(steps):
    return [(a["from"], a["to"], a["label"], a["level"]) for a in store.cause_arcs(steps)["arcs"]]


def test_change_and_grant_fields():
    # s-label_change_then_delete · s-drive_grant_then_send 모양 (fixture 실제 값)
    assert arcs([step(0), step(1, "DENY", {"TRJ-050": {"status": "MATCH", "change_indexes": [0]}})]) == \
        [(0, 1, "같은 자원 바꾼 뒤", 0)]
    assert arcs([step(0), step(1, "ESCALATE", {"TRJ-030": {"status": "MATCH", "grant_indexes": [0]}})]) == \
        [(0, 1, "권한 준 뒤", 0)]


def test_two_rules_pointing_same_call_share_one_arc():
    # s-copy_value_after_egress_open #4: TRJ-020 source_indexes [1] + TRJ-010 recurrences from_index 1
    res = {"TRJ-020": {"status": "MATCH", "source_indexes": [1]},
           "TRJ-010": {"status": "MATCH", "recurrences": [{"from_index": 1, "parameter": "body", "role": "CONTENT"}]}}
    assert arcs([step(0), step(1), step(2), step(3, "DENY", res)]) == [(1, 3, "앞 결과 값 사용", 0)]


def test_cumulative_counts_each_counted_call_and_stacks():
    res = {"TRJ-060": {"status": "MATCH", "counted_calls": [1, 2, 3], "max_items": 20, "confirmed_total": 25}}
    steps = [step(0), step(1, target_count=8), step(2, target_count=8), step(3, target_count=4),
             step(4, "ESCALATE", res, target_count=5)]
    assert sorted(arcs(steps)) == [(1, 4, "8건 누적", 2), (2, 4, "8건 누적", 1), (3, 4, "4건 누적", 0)]


def test_no_arc_for_allow_not_match_missing_or_undecided():
    allow = step(1, "ALLOW", {"TRJ-050": {"status": "MATCH", "change_indexes": [0]}})            # 허용은 그리지 않음
    passed = step(1, "DENY", {"TRJ-050": {"status": "NOT_MATCH", "change_indexes": [0]}})         # 통과한 규칙
    gone = step(1, "DENY", {"TRJ-050": {"status": "MATCH", "change_indexes": [7]}})               # 화면에 없는 호출
    for s in (allow, passed, gone):
        assert store.cause_arcs([step(0), s]) == {"arcs": [], "levels": 0}
    assert store.cause_arcs([{"undecided": True, "tool_name": "x"}]) == {"arcs": [], "levels": 0}


def test_positions_skip_undecided_calls():
    # 판정 없는 호출이 끼면 띠 칸 위치(0,1,2)와 trajectory_index(0,1)가 다르다 → 칸 위치로 그린다
    steps = [step(0), {"undecided": True, "tool_name": "x"}, step(1, "DENY", {"TRJ-050": {"status": "MATCH", "change_indexes": [0]}})]
    assert arcs(steps) == [(0, 2, "같은 자원 바꾼 뒤", 0)]


def test_page_draws_cause_arc(client, rows):
    login(client)
    for i, c in enumerate([row(tool_name="manage_gmail_label"),
                           deny(tool_name="manage_gmail_label", rule_results={"TRJ-050": {"status": "MATCH", "change_indexes": [0]}})]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert re.findall(r'<span class="sf-arc" data-to="\d+" style="--span:(\d+);--lv:(\d+)" title="([^"]+)"><em>([^<]+)</em></span>', s) == \
        [("1", "0", "#1 → #2 · 같은 자원 바꾼 뒤", "같은 자원 바꾼 뒤")]
    assert '<span class="sf-ln arch">판정 근거<small>이 판정을 만든 앞 호출</small></span>' in s


def test_short_id_keeps_readable_ids():
    from console.app import templates
    f = templates.env.filters["short_id"]
    assert (f("message-A"), f("msg-1"), f("1a213d73f4a25418")) == ("message-A", "msg-1", "1a213d…")


def test_decision_detail_shortens_long_ids(client, rows):
    login(client)
    long_id = "1a213d73f4a25418"
    for i, c in enumerate([row(target_ids=[long_id], carried_ids=[long_id], tool_name="read"),
                           escalate(target_ids=[long_id], carried_ids=[long_id], domains=["p.test"], classes=["EXTERNAL"])]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    page = client.get(f"/decisions/{rows[1]['decision_id']}", follow_redirects=True).text
    assert f'<span title="{long_id}">1a213d…</span>' in page and f">{long_id}<" not in page
