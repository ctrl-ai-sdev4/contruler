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
    assert after(decision="ESCALATE", user_decision="DENY", execution="NOT_EXECUTED") == ("거부됨 · 실행 안 됨", "rej")   # 목업: 거부 = 빨강
    assert after(decision="ESCALATE", user_decision="ALLOW", execution="EXECUTED") == ("승인됨 · 실행됨", "")
    assert after(decision="ESCALATE", user_decision=None, execution="EXECUTED") == ("응답 없음 · 실행됨", "odd")
    assert after(decision="ALLOW", execution=None) == ("결과 모름", "unk")


def test_after_call_untracked_and_undecided():
    assert after(decision="ALLOW", execution_tracked=False) == ("", "")                    # 파일 모드: 비움
    assert after(decision="ESCALATE", user_decision="DENY", execution_tracked=False) == ("거부됨", "rej")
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
    # 줄 이름 + 작은 설명 (목업). 다섯 줄 고정 (11-26): 선이 없어도 맨 위 줄 자리는 그대로 (11-27 판정 근거 → 자료 연결)
    assert [(n, sub) for n, sub in re.findall(r'<span class="sf-ln ?\w*">([^<]+)<small>([^<]*)</small></span>', s)] == \
        [("자료 연결", "같은 ID가 이어진 호출"), ("호출", "도구 · 확인된 행동"), ("판정 뒤", "응답 · 실행"), ("목적지", "보내는 호출만"), ("가진 데이터", "호출 전 등급")]
    assert '<ol class="sf" ' in s   # 두 줄 다 값이 있어 접지 않음
    # 줄바꿈은 ' · ' 사이에서만: 조각마다 안 끊기는 span (목업처럼 '실행 안 / 됨'으로 끊기지 않게)
    af = re.findall(r'<span class="sf-af ?(\w*)"[^>]*>((?:<span class="nw">[^<]*</span>)*)</span>', s)
    assert [(t, re.findall(r'<span class="nw">([^<]*)</span>', h)) for t, h in af] == [("", []), ("rej", ["거부됨 ·", "실행 안 됨"])]   # 값 없으면 빈 칸
    ds = re.findall(r'<span class="sf-ds ?(\w*)"[^>]*>((?:<span class="nw">[^<]*</span>)*)</span>', s)
    assert [(t, re.findall(r'<span class="nw">([^<]*)</span>', h)) for t, h in ds] == [("", []), ("ext", ["외부 ·", "p.test"])]


def test_lanes_are_fixed_even_when_empty(client, rows):
    # 11-26: 줄은 접지 않고 고정, 값이 없으면 칸만 비움 (파일 모드 · 목적지 없음 · 근거 없음)
    login(client)
    for i, c in enumerate([row(execution_tracked=False), deny(execution_tracked=False)]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert s.startswith('<ol class="sf"') and "no-af" not in s and "no-ds" not in s
    assert '<span class="sf-ln arch">자료 연결' in s and 'class="sf-ar"' in s


def test_action_line_under_tool(client, rows):
    login(client)
    for i, c in enumerate([row(actions=["READ"]), row(actions=[], action_candidates=["UPDATE", "DELETE"]), row()]):
        rows.append({**c, "session_id": "s-a", "trajectory_index": i})
    s = re.search(r'<ol class="sf[ "][\s\S]*?</ol>', client.get("/sessions?flag=all&selected=s-a").text).group(0)
    assert re.findall(r'<span class="sf-act">([^<]*)</span>', s) == ["읽기", "행동 확인 안 됨", ""]   # 값 없으면 빈 칸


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


def test_action_line_adds_target_count_like_decision_list():
    # 11-26: 흐름 띠 행동 줄에 대상 N건 (Decisions 목록과 같은 기준: 2건 이상만, action_line.count)
    act = lambda **kw: store._act({"decision": "ALLOW", "rule_results": {}, **kw})
    assert act(actions=["UPDATE"], target_count=5) == "수정 · 대상 5건"
    assert act(actions=[], action_candidates=["UPDATE", "DELETE"], target_count=150) == "행동 확인 안 됨 · 대상 150건"
    assert act(actions=["READ"], target_count=1) == "읽기"
    assert act(target_count=8) == "대상 8건"          # 행동 기록이 없어도 건수는
    assert act(undecided=True, target_count=3) == ""
