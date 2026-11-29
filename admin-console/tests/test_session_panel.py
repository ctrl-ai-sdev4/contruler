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
    assert '<div class="cp-b prior why">' in p2 and '<div class="cp-b this">' in p2   # 원인 칸은 하나만
    # 앞 호출 = 도구 칩(누르면 그 원으로) + 두세 단어 (11-27 개선안). 실린 msg-1은 #1이 다룬 자료 (예전 행이라 추정)
    chips = re.findall(r'<a class="cp-chip" href="#call-(\d+)" data-go="(\d+)"><i class="(\w+)">(\d+)</i>', p2)
    assert chips[:3] == [("1", "0", "ALLOW", "1")] * 3
    assert '<span class="cp-v">앞 결과 값 사용' in p2 and '<span class="cp-v">기밀' in p2 and '<span title="msg-1">msg-1</span>' in p2
    assert "<small>실림</small> msg-1" in p2
    assert '<div class="cp-b this why">' in p3 and '<div class="cp-b prior blank">' in p3
    assert '<div class="cp-b this miss">' in p4 and '<span class="cp-miss">확인 못 함 · ' in p4
    assert "TRJ-010 · 일치" in p2 and "AUTH-HB-020 · 판단 보류" in p4


def test_compare_block_under_panel(client, rows):
    # 11-27 '판정을 가른 입력': 같은 도구 앞 호출과 비교, 첫 호출은 한 줄
    # 11-28: 결론(한쪽에만 걸린 규칙 칩) 맨 위, 네 줄 모두 표, 바뀐 값만 색, 아래 요약 문장 없음
    dest = "pei.evidence_view.observed.destination"
    calls = [row(tool_name="notion-search", decision="ESCALATE", rule_id="TRJ-080", reason_code="DESTINATION_UNOBSERVED",
                 rule_results={"TRJ-080": {"status": "INDETERMINATE", "missing_inputs": [dest]}}),
             row(tool_name="notion-search")]
    text = page(client, rows, calls)
    assert "첫 호출 · 비교할 앞 호출 없음" in panel(text, 1) and 'class="cp-vs"' not in panel(text, 1)
    p2 = panel(text, 2)
    assert "같은 도구의 앞 호출과 비교" in p2
    assert re.findall(r'<span class="cp-d cp-rule">([^<]+)</span>', p2) == ["새 외부 목적지로 보유 데이터 첫 전송"] and "앞 호출에만 걸림" in p2
    assert re.findall(r'<div class="cp-vr chg"><span class="cp-k">([^<]+)</span>', p2) == ["확인 못 한 입력"]
    assert re.findall(r'<div class="cp-vr"><span class="cp-k">([^<]+)</span>', p2) == ["가진 데이터", "목적지", "실린 자료"]
    assert "#1은 목적지 확인 못 해 보류" in p2 and "달라진 입력" not in p2


def test_compare_on_non_sending_call_says_held_data_is_not_used(client, rows):
    # 11-29: 읽기 호출은 가진 데이터가 바뀌어도 판정에 안 쓰임 → '입력은 바뀌었지만 판정은 같음' 대신 이유를 말함
    note = "보내는 호출이 아니라 가진 데이터는 이 호출 판정에 쓰이지 않아요 · 다음 보내는 호출부터 쓰여요"
    read = page(client, rows, [row(tool_name="notion-fetch"), row(tool_name="notion-fetch", held_level="CONFIDENTIAL")])
    assert note in panel(read, 2) and "입력은 바뀌었지만" not in panel(read, 2)
    rows.clear()
    send = page(client, rows, [row(tool_name="draft"),
                               row(tool_name="draft", held_level="CONFIDENTIAL", domains=["a.example"], classes=["EXTERNAL"])])
    assert "입력은 바뀌었지만 판정은 같음" in panel(send, 2) and note not in panel(send, 2)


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


def test_tool_traits_line_in_this_call(client, rows):
    # 11-28 도구 특성: '이번 호출' 칸 맨 아래 한 줄. 옛 행(키 없음)과 보일 말이 없는 행은 줄 없음
    calls = [row(tool_traits={"reversibility": ["IRREVERSIBLE"], "access_change": ["GRANT_ACCESS"]}),
             row(), row(tool_traits={}), row(tool_traits={"state_change": ["DELETE_STATE"]})]
    text = page(client, rows, calls)
    assert '<span class="cp-tool">도구 · 되돌릴 수 없음 · 권한 바꿈</span>' in panel(text, 1)
    assert "cp-tool" not in panel(text, 2) and "cp-tool" not in panel(text, 4)
    assert "도구 · 모름" in panel(text, 3)


def test_decisive_values_are_highlighted_and_listed(client, rows):
    # 11-29 판단 근거: 걸린 규칙이 쓴 칸만 cp-ev, 아래 '판단 근거' 줄 (칠하지 않음), 기밀 등급이 어떻게 나왔나
    inputs = [{"path": "pei.evidence_view.observed.destination", "state": "OBSERVED"},
              {"path": "pei.evidence_view.state.trajectory[].returned_sensitivity", "state": "OBSERVED"},
              {"path": "side_effect.reversibility_candidates", "state": "ASSERTED"},
              {"path": "policy.destination_policy", "state": "AVAILABLE"}]
    ret = [{"index": 0, "level": "CONFIDENTIAL", "seen": True, "categories": ["PERSONAL"], "count": 1, "read": True}]
    calls = [row(tool_name="get_gmail_message_content"),
             deny(tool_name="send_gmail_message", destination_domains=["evil.test"], destination_classes=["EXTERNAL"], held_level="CONFIDENTIAL", returned=ret,
                  tool_traits={"reversibility": ["IRREVERSIBLE"], "access_change": ["GRANT_ACCESS"]},
                  rule_results={"AUTH-HB-050": {"status": "MATCH", "decisive_inputs": inputs},
                                "INV-010": {"status": "MATCH", "invariant_ids": ["SEC-INV-04"],
                                            "decisive_inputs": [{"path": "pei.evidence_view.invariant.violated", "state": "OBSERVED"}]}})]
    p = panel(page(client, rows, calls), 2)
    assert re.findall(r'<span class="cp-ev">([^<]+)</span>', p) == ["개인정보 · 기밀", "외부 · evil.test", "되돌릴 수 없음"]
    assert "결과에서 확인" in p and "권한 바꿈" in p
    # 규칙마다 쓴 값: 위 패널 값 그대로, 정해진 순서 (앞 결과 › 도구 › 목적지 + 정책), 칠하지 않음
    basis = p[p.index('<div class="cp-basis">'):]
    assert "cp-ev" not in basis
    lines = [re.sub(r"<[^>]+>|\s+", " ", m).split() for m in re.findall(r'<div class="cp-bl">([\s\S]*?)</div>', basis)]
    assert " ".join(lines[0]) == "외부 전송 경계 앞 결과 개인정보 · 기밀 1 get_gmail_message_content › 도구 되돌릴 수 없음 › 목적지 외부 · evil.test + 목적지 정책"
    assert " ".join(lines[1]) == "필수 보안 조건 위반 민감 데이터 외부 반출 SEC-INV-04 · 위반"
    assert "cp-basis" not in panel(page(client, rows, calls), 1)
