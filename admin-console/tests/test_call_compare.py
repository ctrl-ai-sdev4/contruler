"""판정 패널 '판정을 가른 입력' (11-27 Sessions 개선안, 목업 11번): 이 호출을 앞 호출 하나와 줄마다 비교.
비교 대상 = 같은 도구의 바로 앞 호출. 없으면 바로 앞 호출 (same_tool=False). 판정 없는 호출은 건너뜀. 첫 호출 = None.
줄 = 가진 데이터 · 목적지 · 실린 자료 · 확인 못 한 입력. 값은 화면 글 그대로라 같음/다름을 여기서 정한다.
why (달라진 줄만):
  held          = 비교 대상 뒤 가진 데이터가 처음 바뀐 호출의 바로 앞 호출 (그 결과 뒤 바뀜, 칩으로 이동)
  prev_missing  = 비교 대상은 그 입력을 확인 못 해 보류했고 이 호출은 확인함"""

from console import store

MSG = "1a213d73f4a25418"
DEST = "pei.evidence_view.observed.destination"


def step(i, decision="ALLOW", results=None, tool=None, **kw):
    return {"trajectory_index": i, "decision": decision, "rule_results": results or {}, "rule_id": None,
            "reason_code": "NO_MATCHING_RULE", "fail_closed": False, "tool_name": tool or f"tool-{i}", "target_count": 1,
            "held_level": None, "held_unknown": False, "carried_ids": [], "actions": [], "action_candidates": [],
            "destination_domains": [], "destination_classes": [], **kw}


def demo():
    # 시연 세션 sr-92e7… (배포 DB 11-27)
    held = {"held_level": "CONFIDENTIAL"}
    return [step(0, tool="search_gmail_messages"),
            step(1, tool="get_gmail_message_content", carried_ids=[MSG], **held),
            step(2, "ESCALATE", {"TRJ-080": {"status": "INDETERMINATE", "missing_inputs": [DEST]}}, tool="notion-search",
                 rule_id="TRJ-080", destination_classes=["UNKNOWN"], **held),
            step(3, tool="notion-search", destination_classes=["UNKNOWN"], **held),
            *[step(i, tool=f"notion-{i}", **held) for i in (4, 5)],
            step(6, tool="notion-fetch", **held),
            step(7, "ESCALATE", {"TRJ-010": {"status": "MATCH"}}, tool="send_gmail_message", rule_id="TRJ-010",
                 held_level="CONFIDENTIAL", held_unknown=True, carried_ids=[MSG],
                 destination_domains=["garam.example"], destination_classes=["UNKNOWN"])]


def table(c):
    return [(r["name"], r["prev"], r["cur"], r["changed"], r["why"] and r["why"]["kind"]) for r in c["rows"]]


def test_same_tool_compare_finds_the_one_changed_input():
    c = store.call_compare(demo(), 3)
    assert (c["at"], c["pos"], c["tool"], c["same_tool"]) == (2, 2, "notion-search", True)
    assert table(c) == [("가진 데이터", "기밀", "기밀", False, None), ("목적지", "", "", False, None),
                        ("실린 자료", [], [], False, None), ("확인 못 한 입력", ["목적지"], [], True, "prev_missing")]
    assert (c["prev_decision"], c["cur_decision"], c["changed"]) == ("ESCALATE", "ALLOW", 1)


def test_first_use_of_tool_compares_with_call_just_before():
    c = store.call_compare(demo(), 7)
    assert (c["at"], c["tool"], c["same_tool"]) == (6, "notion-fetch", False)
    rows = {r["name"]: r for r in c["rows"]}
    assert (rows["가진 데이터"]["prev"], rows["가진 데이터"]["cur"]) == ("기밀", "기밀 (일부 미확인)")
    assert rows["가진 데이터"]["why"] == {"kind": "held", "at": 6, "pos": 6, "tool": "notion-fetch"}
    assert (rows["목적지"]["cur"], rows["목적지"]["changed"]) == ("모름 · garam.example", True)
    assert (rows["실린 자료"]["cur"], rows["실린 자료"]["changed"]) == ([MSG], True)
    assert c["changed"] == 3


def test_held_change_points_at_call_before_first_change():
    # 비교 대상 #1(없음) 뒤 #2부터 기밀 → 바뀐 원인 = #2 바로 앞 호출 #1
    s = [step(0, tool="t"), step(1, tool="u", held_level="CONFIDENTIAL"), step(2, tool="t", held_level="CONFIDENTIAL")]
    c = store.call_compare(s, 2)
    assert (c["at"], c["rows"][0]["why"]) == (0, {"kind": "held", "at": 0, "pos": 0, "tool": "t"})


def test_first_call_and_undecided_have_no_compare():
    s = demo()
    assert store.call_compare(s, 0) is None
    s2 = [step(0, tool="t"), {"undecided": True, "tool_name": "x"}, step(1, tool="u")]
    assert store.call_compare(s2, 1) is None
    assert store.call_compare(s2, 2)["at"] == 0          # 판정 없는 호출은 건너뛰고 비교


def test_session_steps_carry_compare():
    from factory import row  # noqa: F401  (factory가 store를 먼저 불러옴)
    steps = store._lanes([{**t, "reason_name": ""} for t in demo()])
    out = store.call_causes(steps, store.cause_arcs(steps)["arcs"])
    assert out[0]["compare"] is None and out[3]["compare"]["at"] == 2
