"""흐름 띠 '판정 뒤' · '목적지' 줄 (11-26 목업). 칸마다 응답·실행 결과와 목적지 한 줄.
판정 뒤: 승인 요청은 사용자 응답 + 실행, 나머지는 실행만. 실행 기록을 받지 않는 모드는 지어내지 않고 비움.
tone: odd = 멈춘 판정인데 실행됨(목록의 ex-odd와 같은 기준), unk = 결과 모름."""

import re

from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

from console import store


def after(**kw):
    return store.after_call(kw)


def test_after_call_wording():
    assert after(decision="ALLOW", execution="EXECUTED") == ("실행됨", "")
    assert after(decision="DENY", execution="NOT_EXECUTED") == ("실행 안 됨", "")
    assert after(decision="DENY", execution="EXECUTED") == ("실행됨", "odd")
    assert after(decision="ESCALATE", user_decision="DENY", execution="NOT_EXECUTED") == ("거부됨 · 실행 안 됨", "")
    assert after(decision="ESCALATE", user_decision="ALLOW", execution="EXECUTED") == ("승인됨 · 실행됨", "")
    assert after(decision="ESCALATE", user_decision=None, execution="EXECUTED") == ("응답 없음 · 실행됨", "odd")
    assert after(decision="ALLOW", execution=None) == ("결과 모름", "unk")


def test_after_call_untracked_and_undecided():
    assert after(decision="ALLOW", execution_tracked=False) == ("", "")                    # 파일 모드: 비움
    assert after(decision="ESCALATE", user_decision="DENY", execution_tracked=False) == ("거부됨", "")
    assert after(undecided=True, execution="NOT_EXECUTED") == ("실행 안 됨", "")
    assert after(undecided=True, execution=None) == ("결과 미보고", "unk")


def test_dest_short():
    assert store.dest_short({"destination_domains": [], "destination_classes": []}) == ("", False)
    assert store.dest_short({"destination_domains": ["a.test"], "destination_classes": ["EXTERNAL"]}) == ("외부 · a.test", True)
    assert store.dest_short({"destination_domains": ["in.test", "b.test"],
                             "destination_classes": ["INTERNAL", "UNKNOWN"]}) == ("모름 · in.test 외 1", True)
    assert store.dest_short({"destination_domains": ["in.test"], "destination_classes": ["INTERNAL"]}) == ("사내 · in.test", False)


def test_strip_has_lane_labels_and_values(client, rows):
    login(client)
    for i, c in enumerate([row(), escalate(domains=["p.test"], classes=["EXTERNAL"], user_decision="DENY",
                                         execution="NOT_EXECUTED")]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert re.findall(r'<span class="sf-ln ?\w*">([^<]+)</span>', s) == ["호출", "판정 뒤", "목적지", "가진 데이터"]   # 근거 필드가 없어 판정 근거 줄은 없음
    assert '<ol class="sf" ' in s   # 두 줄 다 값이 있어 접지 않음
    assert re.findall(r'<span class="sf-af ?\w*">([^<]*)</span>', s)[1] == "거부됨 · 실행 안 됨"
    assert re.findall(r'<span class="sf-ds ?\w*">([^<]*)</span>', s) == ["", "외부 · p.test"]


def test_empty_lanes_fold(client, rows):
    login(client)
    for i, c in enumerate([row(execution_tracked=False), deny(execution_tracked=False)]):   # 파일 모드 · 목적지 없음
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    assert '<ol class="sf no-af no-ds"' in client.get("/sessions?flag=all&selected=s-a").text


def test_action_line_under_tool(client, rows):
    login(client)
    for i, c in enumerate([row(actions=["READ"]), row(actions=[], action_candidates=["UPDATE", "DELETE"]), row()]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert re.findall(r'<span class="sf-act">([^<]*)</span>', s) == ["읽기", "행동 확인 안 됨", ""]


def test_focus_call_has_ring(client, rows):
    login(client)
    for i, c in enumerate([row(), escalate()]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    focus = rows[1]["decision_id"]
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get(f"/sessions?flag=all&selected=s-a&focus={focus}").text).group(0)
    assert re.findall(r'<span class="ss-no (\w+)( cur)?">', s) == [("ALLOW", ""), ("ESCALATE", " cur")]


def test_call_list_has_carried_column(client, rows):
    login(client)
    long_id = "1a213d73f4a25418"
    for i, c in enumerate([row(carried_ids=[]), row(carried_ids=["message-A", long_id]),
                           row(carried_ids=["a", "b", "c", "d"])]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    page = client.get("/sessions?flag=all&selected=s-a").text
    assert re.search(r'<div class="ss-st ss-th"[^>]*><span></span><span>시각</span><span>호출</span><span>실린 자료</span><span>가진 데이터</span>', page)
    cells = re.findall(r'<span class="ss-cr"( title="[^"]*")?>([^<]*)</span>', page)
    assert cells == [("", "—"), (f' title="message-A, {long_id}"', "message-A, 1a213d…"), (' title="a, b, c, d"', "4건")]
