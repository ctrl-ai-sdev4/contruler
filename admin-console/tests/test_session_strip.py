"""세션 흐름 띠 (11-26): 호출 순서 위 가로 한 줄. 칸 = 판정 색 번호 + 가진 데이터 계단, 누르면 아래 그 호출 줄로."""

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)


def session(rows, *calls):
    for i, c in enumerate(calls):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})


def strip(client):
    page = client.get("/sessions?flag=all&selected=s-a").text
    return page, re.search(r'<ol class="sf[ "][\s\S]*?</ol>', page).group(0)


def test_strip_has_one_cell_per_call_linking_to_its_row(client, rows):
    login(client)
    session(rows, row(tool_name="search_gmail_messages"), row(tool_name="get_gmail_message_content", held_level="INTERNAL"),
            escalate(held_level="CONFIDENTIAL"))
    page, s = strip(client)
    links = re.findall(r'<a class="sf-c" href="#call-(\d+)"', s)
    assert links == ["1", "2", "3"]
    for n in links:   # 아래 호출 줄에 같은 id
        assert f'id="call-{n}"' in page
    # 판정 색은 목록 번호와 같은 class
    assert re.findall(r'<span class="ss-no ?(\w*)">', s) == ["ALLOW", "ALLOW", "ESCALATE"]


def test_stair_labels_only_where_level_changes(client, rows):
    login(client)
    session(rows, row(), row(held_level="INTERNAL"), row(held_level="INTERNAL"), escalate(held_level="CONFIDENTIAL"))
    _, s = strip(client)
    assert re.findall(r'<span class="sf-lv">([^<]*)</span>', s) == ["없음", "사내", "", "기밀"]
    # 등급 글씨는 막대 안 (목업). 기밀 = hi, 민감 이상 = top(더 진함), 등급 없음 = none(막대 위에 글씨)
    assert re.findall(r'<span class="sf-b ?(\w*)"[^>]*><span class="sf-lv">', s) == ["none", "", "", "hi"]


def test_sensitive_and_above_is_darker_than_confidential(client, rows):
    login(client)
    session(rows, row(held_level="CONFIDENTIAL"), row(held_level="SENSITIVE"), row(held_level="CRITICAL"))
    _, s = strip(client)
    assert re.findall(r'<span class="sf-b ?(\w*)"', s) == ["hi", "top", "top"]


def test_single_call_session_also_has_strip(client, rows):
    # 11-26: 줄 고정 → 호출 1번 세션도 같은 모양 (전엔 아래 줄과 같다고 뺐음)
    login(client)
    session(rows, escalate())
    assert len(re.findall(r'<a class="sf-c"', strip(client)[1])) == 1


def test_stair_height_grows_with_level(client, rows):
    login(client)
    session(rows, row(), row(held_level="PUBLIC"), row(held_level="CONFIDENTIAL"))
    _, s = strip(client)
    h = [int(x) for x in re.findall(r'--h:(\d+)px', s)]
    assert h[0] < h[1] < h[2]


def test_one_play_button_steps_calls(client, rows):
    # 11-26 목업 '실행 흐름': N / M · 이전 · 다음 호출 · 처음부터 재생. 평소엔 다 칠한 띠 (M / M). 아치는 도착 칸 차례 (data-to)
    login(client)
    session(rows, row(tool_name="manage_gmail_label"),
            deny(tool_name="manage_gmail_label", rule_results={"TRJ-050": {"status": "MATCH", "change_indexes": [0]}}))
    page, s = strip(client)
    # 11-26: 버튼 하나. 누를 때마다 다음 호출 (회색에서 1번부터), 마지막 뒤엔 다 칠한 띠로
    assert re.findall(r'<button type="button" class="btn pri sf-play"[^>]*aria-controls="sf">([^<]*)</button>', page) == ["재생"]
    assert "data-sf=" not in page
    assert re.search(r'<ol class="sf" id="sf"', s)
    assert re.findall(r'<span class="sf-arc" data-to="(\d+)"', s) == ["1"]
