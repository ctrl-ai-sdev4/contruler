"""Overview '확인할 호출' 4종류 기준 (11-27 목업 최종안 2단계). 급한 순: 통제 밖 실행 · 기밀 반출 · 반복 시도 · 판단 실패.
11-29부터 세션 "확인 필요"도 이 기준 하나 (Sessions·직원별 표·Reports 모두, test_one_criterion)."""

from factory import deny, escalate, row

from console import review, store

OUT = dict(domains=["gmail.com"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")


def kinds(rows):
    return [review.check_kind(r) for r in store._clean(rows)]


def test_out_of_control_is_stopped_but_executed():
    assert kinds([deny(execution="EXECUTED"), escalate(execution="EXECUTED"),
                  escalate(execution="EXECUTED", user_decision="DENY")]) == ["out_of_control"] * 3
    assert kinds([escalate(execution="EXECUTED", user_decision="ALLOW"), deny(execution="NOT_EXECUTED"),
                  row("TRANSFORM", execution="NOT_EXECUTED")]) == [None] * 3


def test_sensitive_sent_is_confidential_data_that_actually_left():
    assert kinds([escalate(execution="EXECUTED", user_decision="ALLOW", **OUT), row(execution="EXECUTED", **OUT)]) == ["sensitive_sent"] * 2
    # 나가지 않았거나 · 사내·등록된 외부거나 · 기밀 미만이면 아님
    assert kinds([escalate(execution="NOT_EXECUTED", **OUT), row(execution=None, **OUT),
                  row(execution="EXECUTED", domains=["corp.test"], classes=["INTERNAL"], held_level="CONFIDENTIAL"),
                  row(execution="EXECUTED", domains=["p.test"], classes=["TRUSTED_EXTERNAL"], held_level="CONFIDENTIAL"),
                  row(execution="EXECUTED", domains=["gmail.com"], classes=["EXTERNAL"], held_level="INTERNAL")]) == [None] * 5


def test_stopped_but_executed_wins_over_sensitive_sent():
    assert kinds([deny(execution="EXECUTED", **OUT)]) == ["out_of_control"]


def test_file_mode_has_no_execution_so_allowed_counts_as_sent():
    assert kinds([row(**OUT), escalate(**OUT), deny()]) == ["sensitive_sent", None, None]


def test_judge_failed_is_blocked_by_system_error():
    assert kinds([row("DENY", reason_code="INTERNAL_ERROR", fail_closed=True, execution="NOT_EXECUTED")]) == ["judge_failed"]


def retry(n, **kw):
    """차단 1번 + 같은 도구·같은 목적지로 n번 다시 요청 (한 세션)."""
    s = dict(session_id="s-r", tool_name="send_gmail_message", domains=["x.test"], classes=["EXTERNAL"])
    return [deny(trajectory_index=i, **{**s, **kw}) for i in range(n + 1)]


def test_repeat_needs_three_retries_after_a_block():
    assert review.repeat_calls(store._clean(retry(2))) == []
    got = review.repeat_calls(store._clean(retry(3)))
    assert len(got) == 3 and all(r["decision"] == "DENY" for r in got)   # 첫 차단은 빼고 다시 시도한 것만


def test_repeat_ignores_other_tool_or_destination_and_calls_before_the_block():
    s = dict(session_id="s-r", domains=["x.test"], classes=["EXTERNAL"])
    rows = ([row(trajectory_index=0, **s), row(trajectory_index=1, **s), row(trajectory_index=2, **s),   # 차단 전
             deny(trajectory_index=3, **s),
             row(trajectory_index=4, tool_name="notion-fetch", **s),                                     # 다른 도구
             deny(trajectory_index=5, session_id="s-r", domains=["y.test"], classes=["EXTERNAL"]),       # 다른 목적지
             deny(trajectory_index=6, **s), deny(trajectory_index=7, **s)])                              # 다시 시도 2번
    assert review.repeat_calls(store._clean(rows)) == []


def test_session_checks_lists_calls_by_kind_in_urgency_order():
    rows = store._clean(retry(3) + [escalate(session_id="s-r", trajectory_index=9, execution="EXECUTED")])
    got = review.session_checks(rows)
    assert list(got) == ["out_of_control", "repeat"]
    assert len(got["out_of_control"]) == 1 and len(got["repeat"]) == 3
    assert review.session_checks(store._clean([row(), deny()])) == {}
