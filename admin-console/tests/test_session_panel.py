"""세션 화면 판정 패널 (11-27, 목업 F): 흐름 띠 아래 한 호출분 패널. 재료는 store.call_causes (test_session_cause).
호출마다 미리 그려 두고 하나만 보인다: 판정에서 넘어온 호출(focus) → 없으면 첫 멈춘 호출 → 멈춘 호출이 없으면 전부 숨김.
숨긴 패널은 재생에서 쓴다 (원을 누르면 그 호출 패널). 결말은 판정 상세와 같은 부품 (_reply.html)."""

import re

from factory import deny, escalate, row, unknown
from test_app import client, login  # noqa: F401  (client는 fixture)


def page(client, rows, calls, **query):
    login(client)
    for i, c in enumerate(calls):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    return client.get("/sessions", params={"flag": "all", "selected": "s-a", **query}).text


def panels(text):
    """[(호출 순서, 숨김 여부)]"""
    return [(int(n), bool(h)) for n, h in re.findall(r'<section class="cp" id="cp-(\d+)"( hidden)?', text)]


def panel(text, n):
    return re.search(rf'<section class="cp" id="cp-{n}"[\s\S]*?</section>', text).group(0)


def test_one_panel_per_call_and_first_stopped_is_shown(client, rows):
    text = page(client, rows, [row(), escalate(held_level="CONFIDENTIAL"), deny()])
    assert panels(text) == [(1, True), (2, False), (3, True)]


def test_focus_call_is_shown_instead(client, rows):
    calls = [row(), escalate(), deny()]
    text = page(client, rows, calls, focus=calls[2]["decision_id"])
    assert panels(text) == [(1, True), (2, True), (3, False)]


def test_all_allowed_session_shows_no_panel(client, rows):
    assert panels(page(client, rows, [row(), row()])) == [(1, True), (2, True)]


def test_cause_box_is_marked(client, rows):
    trj = escalate(held_level="CONFIDENTIAL", carried_ids=["msg-1"],   # msg-1 = 앞 호출(row)이 다룬 자료
                   rule_results={"TRJ-010": {"status": "MATCH", "recurrences": [{"from_index": 0}]}})
    text = page(client, rows, [row(), trj, deny(), unknown()])
    p2, p3, p4 = panel(text, 2), panel(text, 3), panel(text, 4)
    assert '<div class="cp-b prior why">' in p2 and '<div class="cp-b this blank">' in p2   # 원인 칸은 하나만
    assert "앞 결과 값 사용 · #1" in p2 and "가진 데이터 기밀 · #2부터" in p2 and "실린 자료 1건" in p2
    assert '<div class="cp-b this why">' in p3 and '<div class="cp-b prior blank">' in p3
    assert '<div class="cp-b this miss">' in p4 and '<span class="cp-miss">확인 못 함 · ' in p4
    assert "TRJ-010 · 일치" in p2 and "AUTH-HB-020 · 판단 보류" in p4


def test_allowed_call_says_no_rule_matched(client, rows):
    ok = row(rule_results={"AUTH-HB-010": {"status": "NOT_MATCH"}, "TRJ-010": {"status": "NOT_MATCH"}})
    p = panel(page(client, rows, [ok]), 1)
    assert "걸린 규칙 없음 · 2개 모두 통과" in p
    assert "why" not in p and "miss" not in p


def test_candidate_actions_are_not_shown_as_done(client, rows):
    text = page(client, rows, [row(action_candidates=["READ"]), row(actions=["READ"], action_candidates=["READ", "UPDATE"])])
    assert '<span class="cp-can">할 수 있는 일 · 읽기</span>' in panel(text, 1)
    p = panel(text, 2)
    assert "<span>읽기</span>" in p and "할 수 있는 일" not in p


def test_ending_is_the_same_part_as_decision_detail(client, rows):
    calls = [deny()]
    text = page(client, rows, calls)
    reply = re.search(r'<ol class="m-reply">[\s\S]*?</ol>', panel(text, 1)).group(0)
    detail = client.get(f"/decisions/{calls[0]['decision_id']}", follow_redirects=True).text
    assert reply == re.search(r'<ol class="m-reply">[\s\S]*?</ol>', detail).group(0)
    assert f'href="/decisions/{calls[0]["decision_id"]}"' in panel(text, 1)


def test_session_without_stopped_call_says_so(client, rows):
    # 11-27 "없을 때도 없다고, 자리 고정": 멈춘 호출이 없으면 패널 자리에 한 줄. 멈춘 호출이 있으면 이 줄은 없음
    text = page(client, rows, [row(), row()])
    assert '<section class="cp cp-none" id="cp-0"><p>이 세션에는 멈춘 호출이 없어요</p></section>' in text
    rows.clear()
    assert 'id="cp-0"' not in page(client, rows, [row(), deny()])


def test_empty_boxes_say_none(client, rows):
    p = panel(page(client, rows, [row()]), 1)
    assert '<div class="cp-b prior blank"><b>앞에서 온 것</b><span>없음</span></div>' in p
    assert '<div class="cp-b this blank"><b>이번 호출</b><span>확인된 값 없음</span></div>' in p


def test_summary_sentence_is_always_there(client, rows):
    # 외부로 보내려 한 호출이 없어도 문장 자리는 둔다
    assert '<p class="ss-say">외부로 보내려 한 호출이 없어요.</p>' in page(client, rows, [row(), row()])
