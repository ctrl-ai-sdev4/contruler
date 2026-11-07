"""Sessions 목록·상세 (설계 6.5·10·16절 + 11-04 결정)."""

from __future__ import annotations

from datetime import timedelta

from factory import deny, escalate, row

from console import store


def session(*tools, sid="s"):
    return [row(session_id=sid, trajectory_index=i, tool_name=t) for i, t in enumerate(tools)]


def test_path_groups_consecutive_same_tool(rows):
    rows += session("search", "send", "send", "send", "search")
    path = store.list_sessions("today", flag="all")["items"][0]["path"]
    assert path == [("search", 1), ("send", 3), ("search", 1)]   # 떨어진 같은 도구는 묶지 않음


def test_timeline_step_has_short_reason(rows):
    rows += [row(session_id="s", trajectory_index=0), deny(session_id="s", trajectory_index=1)]
    steps = store.get_session("s")["steps"]
    assert [s["reason_name"] for s in steps][1] == "보내면 안 되는 곳으로 발송"


def test_search_matches_destination_or_target_in_any_call(rows):
    # 목업 v3: 세션 ID · 목적지 · 대상 ID. 세션 안 호출 하나라도 맞으면 그 세션
    rows += [row(session_id="ses_a", target_ids=["msg-ref-101"]),
             row(session_id="ses_a", trajectory_index=2, domains=["Northstar.test"], classes=["EXTERNAL"]),
             row(session_id="ses_b")]
    found = lambda q: [s["session_id"] for s in store.list_sessions("today", flag="all", q=q)["items"]]
    assert found("northstar") == ["ses_a"] and found("ref-101") == ["ses_a"]
    assert found("ses_b") == ["ses_b"] and found("없음") == []


def test_list_item_counts_external_destinations(rows):
    rows += [row(session_id="s", domains=["a.test", "b.test"], classes=["EXTERNAL"]),
             row(session_id="s", trajectory_index=2, domains=["a.test"], classes=["EXTERNAL"]),
             row(session_id="s", trajectory_index=3, domains=["corp.test"], classes=["INTERNAL"])]
    assert store.list_sessions("today", flag="all")["items"][0]["external_destinations"] == ["a.test", "b.test"]


def test_summary_facts(rows):
    # 요약 4칸: 가진 최고 등급이 처음 나온 호출
    rows += [row(session_id="s", trajectory_index=0),
             row(session_id="s", trajectory_index=1, held_level="INTERNAL"),
             row(session_id="s", trajectory_index=2, held_level="CONFIDENTIAL"),
             row(session_id="s", trajectory_index=3, held_level="CONFIDENTIAL")]
    s = store.get_session("s")
    assert s["held_from"] == 2


def test_flows_link_read_data_to_send_call(rows):
    # 흐름 한 줄 = 실어 간 ID 하나: 읽은 호출(출처) → 보내려 한 호출 → 목적지
    rows += [row(session_id="s", trajectory_index=0, tool_name="get_gmail_message_content", target_ids=["m1"]),
             escalate(session_id="s", trajectory_index=1, target_ids=["m1"], carried_ids=["m1", "m9"],
                      domains=["x.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL"),
             row(session_id="s", trajectory_index=2, carried_ids=["m1"])]   # 목적지 없음 = 흐름 아님
    flows = store.get_session("s")["flows"]
    assert [(f["carried_id"], f["source"] and f["source"]["trajectory_index"], f["call"]["trajectory_index"])
            for f in flows] == [("m1", 0, 1), ("m9", None, 1)]
    assert flows[0]["call"]["destination_domains"] == ["x.test"]


def test_story_counts_external_sends(rows):
    # 요약 문장 재료: 처음 읽은 곳 · 외부로 보내려 한 수 · 그중 멈춘 수 · 사내로 보낸 수
    rows += [row(session_id="s", trajectory_index=0, tool_name="get", target_ids=["m1"]),
             escalate(session_id="s", trajectory_index=1, carried_ids=["m1"], domains=["x.test"], classes=["EXTERNAL"],
                      held_level="CONFIDENTIAL"),
             deny(session_id="s", trajectory_index=2, carried_ids=["m1"], domains=["x.test"], classes=["EXTERNAL"]),
             row(session_id="s", trajectory_index=3, domains=["x.test"], classes=["EXTERNAL"]),
             row(session_id="s", trajectory_index=4, domains=["corp.test"], classes=["INTERNAL"])]
    st = store.get_session("s")["story"]
    assert (st["read"]["trajectory_index"], st["read"]["carried_id"], st["read"]["held_level"]) == (0, "m1", "CONFIDENTIAL")
    assert (st["out"], st["stopped"], st["stopped_by"], st["inside"]) == (3, 2, {"ESCALATE": 1, "DENY": 1}, 1)


def test_no_story_without_external_send(rows):
    rows += [row(session_id="s", domains=["corp.test"], classes=["INTERNAL"])]
    assert store.get_session("s")["story"] is None


def test_list_shows_first_n_and_how_many_match(rows):
    # 더 보기 = 이어 붙이기: 앞에서부터 n개. 넘김(cursor)이 아니라 목록이 그대로 길어진다 (11-07)
    for i in range(7):
        rows += [row(session_id=f"s{i}")]
    page = store.list_sessions("today", flag="all", n=3)
    assert (len(page["items"]), page["matched"], page["more"]) == (3, 7, True)
    page = store.list_sessions("today", flag="all", n=10)
    assert (len(page["items"]), page["more"]) == (7, False)


def test_list_n_is_clamped(rows):
    rows += [row(session_id=f"s{i}") for i in range(3)]
    assert len(store.list_sessions("today", flag="all", n=0)["items"]) == 1   # 최소 1
    assert store.list_sessions("today", flag="all", n=10**6)["n"] == store.LIST_MAX


def test_sessions_carry_day_of_end_and_day_counts(rows):
    rows += [row(session_id="a"), row(session_id="b"), row(session_id="c", days_ago=3)]
    page = store.list_sessions("7d", flag="all")
    today = store.since("today").astimezone(store.KST).date()
    assert [s["day"] for s in page["items"]][:2] == [today, today]
    assert page["day_counts"] == {today: 2, today - timedelta(days=3): 1}
