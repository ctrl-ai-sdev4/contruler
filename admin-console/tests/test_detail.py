"""Decisions 상세 패널 (설계 6.4절 + 11-04 결정). 데이터 흐름의 출처 호출은 store가 계산한다."""

from __future__ import annotations

from factory import row
from test_app import client, login  # noqa: F401  (client = fixture)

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


# ---------- 11-25 함께 검사한 규칙: 판단 보류 전부 + 규칙 모두 보기 ----------

TWO_IND = {"AUTH-HB-080": {"status": "INDETERMINATE", "reason_code": "SENSITIVITY_UNKNOWN",
                           "missing_inputs": ["pei.evidence_view.observed.actual_action"]},
           "UNC-ES-010": {"status": "INDETERMINATE", "reason_code": "SCOPE_UNKNOWN",
                          "missing_inputs": ["pei.evidence_view.observed.actual_action", "x.unknown.path"]},
           "TRJ-080": {"status": "NOT_MATCH", "reason_code": "EGRESS_ALREADY_OPEN"},
           "AUTH-HB-010": {"status": "NOT_MATCH", "reason_code": None}}


def two_ind():
    return row("ESCALATE", reason_code="SENSITIVITY_UNKNOWN", rule_id="AUTH-HB-080", tool_name="read_file",
               rule_results=TWO_IND)


def test_every_indeterminate_rule_is_listed(rows):
    # 실제 사례: read_file 승인 요청에서 대표(AUTH-HB-080)만 나오고 UNC-ES-010이 빠졌다
    rows += [r := two_ind()]
    assert rules_of(r) == [("AUTH-HB-080", "SENSITIVITY_UNKNOWN", True), ("UNC-ES-010", "SCOPE_UNKNOWN", False)]


def test_rules_follow_bar_order_after_representative(rows):
    rows += [r := row("ESCALATE", reason_code="C", rule_id="TRJ-010", rule_results={
        "TRJ-010": {"status": "MATCH", "reason_code": "C"}, "AUTH-HB-020": {"status": "INDETERMINATE", "reason_code": "B"},
        "TRJ-080": {"status": "MATCH", "reason_code": "A"}})]
    assert [x[0] for x in rules_of(r)] == ["TRJ-010", "TRJ-080", "AUTH-HB-020"]   # 대표 → 일치 → 판단 보류


def test_checked_rows_have_every_rule_with_reason_and_readable_missing(rows):
    rows += [r := two_ind()]
    got = store.get_decision(r["decision_id"])["checked"]["rows"]
    assert [(x["rule_id"], x["status"], x["reason_code"]) for x in got] == [
        ("AUTH-HB-080", "INDETERMINATE", "SENSITIVITY_UNKNOWN"), ("UNC-ES-010", "INDETERMINATE", "SCOPE_UNKNOWN"),
        ("AUTH-HB-010", "NOT_MATCH", None), ("TRJ-080", "NOT_MATCH", "EGRESS_ALREADY_OPEN")]
    assert got[1]["missing"] == ["실제 행동", "x.unknown.path"]   # 이름 없는 경로는 원문 그대로
    assert got[2]["missing"] == []


def _panel(client, did) -> str:
    return client.get(f"/decisions?decision=&selected={did}").text.split('aria-label="판정 상세"')[1]


def test_detail_shows_both_indeterminate_and_folds_passed_rules(client, rows):
    login(client)
    rows += [r := two_ind()]
    html = _panel(client, r["decision_id"])
    sec = html.split("함께 검사한 규칙")[1].split("같은 패턴")[0]
    head, fold = sec.split('class="rk-bar"')[1].split("</div>", 1)[1].split("<details", 1)   # 막대 title(통과 포함)은 뺌
    assert "AUTH-HB-080" in head and "UNC-ES-010" in head and "함께 판단 보류" in head and "SCOPE_UNKNOWN" in head
    assert "TRJ-080" not in head                                   # 통과는 토글 안에만
    assert fold.lstrip().startswith('class="ids"') and "규칙 4개 모두 보기" in fold   # 기본 닫힘 (open 없음)
    assert "TRJ-080" in fold and "EGRESS_ALREADY_OPEN" in fold and "통과" in fold
    assert "빠진 근거: 실제 행동 · x.unknown.path" in fold
    assert "빠진 근거" not in head


def test_no_checked_section_without_rule_results(client, rows):
    login(client)
    rows += [r := row("ESCALATE", reason_code="SYSTEM_ERROR", fail_closed=True)]
    assert "함께 검사한 규칙" not in _panel(client, r["decision_id"])
