"""판정 패널 '앞에서 온 것' 줄 (11-27 Sessions 개선안): 앞 호출 하나 = 한 줄 (도구 칩 + 두세 단어).
줄 종류:
  rule = PD가 규칙 결과에 남긴 앞 호출 (판정 근거, cause_arcs와 같은 값). 같은 이유는 첫 호출 + 그 뒤 N개
  held = 가진 데이터를 준 앞 호출. projection returned(EV state.trajectory)에서 그 등급을 처음 돌려준 호출 +
         같은 등급을 돌려준 나머지 N개. returned가 없는 예전 행은 등급이 처음 그 값이 된 호출의 바로 앞 호출 (guess)
  data = 실린 자료를 넘겨준 앞 호출. 같은 ID를 바로 앞에서 실은 호출, 없으면 carries_from(그 ID를 돌려준 호출).
         흐름 띠 자료 연결(id_arcs)과 같은 기준. 같은 호출이 넘긴 ID는 한 줄
줄 순서 = 앞 호출 번호 순. pos = 띠 칸 위치 (칩을 누르면 그 칸으로)."""

from console import store

MSG = "1a213d73f4a25418"


def step(i, decision="ALLOW", results=None, tool=None, **kw):
    return {"trajectory_index": i, "decision": decision, "rule_results": results or {}, "rule_id": None,
            "reason_code": "NO_MATCHING_RULE", "fail_closed": False, "tool_name": tool or f"tool-{i}", "target_count": 1,
            "held_level": None, "held_unknown": False, "carried_ids": [], "actions": [], "action_candidates": [],
            "destination_domains": [], "destination_classes": [], **kw}


def rows(steps, k):
    c = store.call_causes(steps, store.cause_arcs(steps)["arcs"])[k]
    return [(r["kind"], r["at"], r["tool"], r["text"], r["ids"], r["more"], r["guess"]) for r in c["prior"]["rows"]]


def ret(i, level, cats=("PERSONAL",), n=0):
    return {"index": i, "level": level, "categories": list(cats), "count": n, "read": True}


def demo():
    # 시연 세션 sr-92e7… (배포 DB 11-27): #1 검색 → #2 메일 읽기 → … → #8 답장. #1~#6이 기밀 결과
    returned = [ret(i, "CONFIDENTIAL", n=1 if i == 0 else 0) for i in range(6)] + [ret(6, None, (), 0)]
    s = [step(0, tool="search_gmail_messages"),
         step(1, tool="get_gmail_message_content", held_level="CONFIDENTIAL", carried_ids=[MSG], carries_from={MSG: 0},
              returned=returned[:1]),
         *[step(i, tool=f"notion-{i}", held_level="CONFIDENTIAL", returned=returned[:i]) for i in range(2, 7)],
         step(7, "ESCALATE", {"TRJ-010": {"status": "MATCH"}}, tool="send_gmail_message", rule_id="TRJ-010",
              held_level="CONFIDENTIAL", carried_ids=[MSG], carries_from={MSG: 0}, returned=returned)]
    return s


def test_send_shows_first_confidential_call_and_who_passed_the_id():
    assert rows(demo(), 7) == [
        ("held", 0, "search_gmail_messages", "개인정보 · 기밀", [], 5, False),
        ("data", 1, "get_gmail_message_content", None, [MSG], 0, False)]


def test_read_shows_search_twice_held_and_found_id():
    # #2: 기밀은 #1 결과에서 · 실은 ID도 #1이 돌려줌 (앞에서 실은 호출 없음 → carries_from)
    assert rows(demo(), 1) == [
        ("held", 0, "search_gmail_messages", "개인정보 · 기밀", [], 0, False),
        ("data", 0, "search_gmail_messages", None, [MSG], 0, False)]


def test_first_call_has_nothing_before():
    assert rows(demo(), 0) == []


def test_old_row_without_returned_guesses_call_before_level_change():
    s = [step(0, tool="read"), step(1, held_level="CONFIDENTIAL"), step(2, held_level="CONFIDENTIAL")]
    assert rows(s, 2) == [("held", 0, "read", "기밀", [], 0, True)]
    assert rows([step(0, held_level="CONFIDENTIAL")], 0) == []       # 앞 호출이 없으면 줄 없음


def test_returned_level_must_match_held_level():
    # 돌려준 기록에 지금 가진 등급이 없으면 (예: 세션 밖에서 옴) 추정으로
    s = [step(0, tool="read"), step(1, held_level="SENSITIVE", returned=[ret(0, "CONFIDENTIAL")])]
    assert rows(s, 1) == [("held", 0, "read", "민감", [], 0, True)]


def test_rule_rows_group_same_reason():
    res = {"TRJ-060": {"status": "MATCH", "counted_calls": [1, 2, 3]}}
    s = [step(0), step(1, target_count=8), step(2, target_count=8), step(3, target_count=8), step(4, "ESCALATE", res, rule_id="TRJ-060")]
    assert rows(s, 4) == [("rule", 1, "tool-1", "8건 누적", [], 2, False)]


def test_unknown_category_keeps_code_and_many_ids_share_row():
    s = [step(0, tool="read", carried_ids=["a", "b"]), step(1, held_level="CONFIDENTIAL", carried_ids=["a", "b"],
                                                          returned=[ret(0, "CONFIDENTIAL", ("NEW_KIND",))])]
    assert rows(s, 1) == [("held", 0, "read", "NEW_KIND · 기밀", [], 0, False), ("data", 0, "read", None, ["a", "b"], 0, False)]


def test_positions_skip_undecided_calls():
    s = [step(0, tool="read"), {"undecided": True, "tool_name": "x"}, step(1, carried_ids=[MSG], carries_from={MSG: 0})]
    c = store.call_causes(s, store.cause_arcs(s)["arcs"])[2]
    assert [(r["at"], r["pos"]) for r in c["prior"]["rows"]] == [(0, 0)]
