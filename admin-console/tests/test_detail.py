"""Decisions 상세 패널 (설계 6.4절 + 11-04 결정). 데이터 흐름의 출처 호출은 store가 계산한다."""

from __future__ import annotations

from factory import row

from console import store


def call(session, index, *, targets=(), carried=(), **kw):
    return row(session_id=session, trajectory_index=index, target_ids=list(targets), carried_ids=list(carried), **kw)


def sources(decision_id) -> dict:
    return {f["carried_id"]: f["source"] for f in store.get_decision(decision_id)["flows"]}


def test_source_is_earlier_call_that_targeted_the_id(rows):
    rows += [read := call("s", 1, targets=["msg-A"], tool_name="get_gmail_message_content"),
             send := call("s", 2, targets=["msg-A"], carried=["msg-A"])]
    src = sources(send["decision_id"])["msg-A"]
    assert (src["trajectory_index"], src["tool_name"], src["decision_id"]) == (1, "get_gmail_message_content",
                                                                               read["decision_id"])


def test_first_source_wins_over_later_send_attempts(rows):
    # 앞의 보내기 시도도 같은 ID를 대상으로 가진다. 출처는 처음 읽은 곳
    rows += [call("s", 1, targets=["msg-A"]), call("s", 2, targets=["msg-A"], carried=["msg-A"]),
             last := call("s", 3, targets=["msg-A"], carried=["msg-A"])]
    assert sources(last["decision_id"])["msg-A"]["trajectory_index"] == 1


def origins(decision_id) -> dict:
    return {f["carried_id"]: f["origin"] for f in store.get_decision(decision_id)["flows"]}


def test_first_read_here_is_not_a_missing_source(rows):
    # 읽기 호출은 자기가 처음 다룬 데이터를 싣는다. "못 찾음"이 아니라 "여기서 처음"
    rows += [first := call("s", 1, targets=["msg-A"], carried=["msg-A"])]
    assert sources(first["decision_id"]) == {"msg-A": None}
    assert origins(first["decision_id"]) == {"msg-A": "here"}


def test_source_not_found(rows):
    rows += [send := call("s", 1, carried=["msg-A"])]   # 자기 대상도 아니고 앞 호출에도 없음
    assert origins(send["decision_id"]) == {"msg-A": "unknown"}


def test_source_found_origin(rows):
    rows += [call("s", 1, targets=["msg-A"]), send := call("s", 2, carried=["msg-A"])]
    assert origins(send["decision_id"]) == {"msg-A": "earlier"}


def test_other_sessions_and_later_calls_are_not_sources(rows):
    rows += [call("other", 0, targets=["msg-A"]), now := call("s", 2, carried=["msg-A"]),
             call("s", 3, targets=["msg-A"])]
    assert sources(now["decision_id"]) == {"msg-A": None}


def test_each_carried_id_gets_its_own_source(rows):
    rows += [call("s", 1, targets=["msg-A"]), call("s", 2, targets=["msg-B"]),
             now := call("s", 3, carried=["msg-B", "msg-A", "msg-C"])]
    got = sources(now["decision_id"])
    assert [k for k in got] == ["msg-B", "msg-A", "msg-C"]   # 실어 간 순서 그대로
    assert (got["msg-B"]["trajectory_index"], got["msg-A"]["trajectory_index"], got["msg-C"]) == (2, 1, None)


def rules_of(r) -> list[tuple]:
    return [(x["rule_id"], x["reason_code"], x["representative"]) for x in store.get_decision(r["decision_id"])["rules"]]


def test_rules_put_representative_first(rows):
    rows += [r := row("ESCALATE", reason_code="HELD_DATA_MOVEMENT_CONTROLLED", rule_id="TRJ-010", rule_results={
        "TRJ-080": {"status": "MATCH", "reason_code": "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"},
        "TRJ-010": {"status": "MATCH", "reason_code": "HELD_DATA_MOVEMENT_CONTROLLED"},
        "AUTH-HB-050": {"status": "NOT_MATCH", "reason_code": None}})]
    assert rules_of(r) == [("TRJ-010", "HELD_DATA_MOVEMENT_CONTROLLED", True),
                           ("TRJ-080", "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA", False)]   # 걸리지 않은 규칙은 뺌


def test_indeterminate_representative_is_listed(rows):
    rows += [r := row("ESCALATE", reason_code="ACTION_UNKNOWN", rule_id="AUTH-HB-020", status="INDETERMINATE")]
    assert rules_of(r) == [("AUTH-HB-020", "ACTION_UNKNOWN", True)]


def test_allow_without_rule_has_no_rules(rows):
    rows += [r := row()]
    assert rules_of(r) == []
