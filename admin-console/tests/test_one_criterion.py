"""11-29: '확인 필요' 기준 하나 = Overview '확인할 호출' 4종류 (review.session_checks).
Sessions 목록·직원별 표·Reports도 같은 기준. 차단만 있는 세션, 기밀이 등록된 외부로 간 세션은 확인 필요 아님."""

from console import store
from factory import deny, row

OUT = dict(domains=["gmail.com"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")
PARTNER = dict(domains=["p.test"], classes=["TRUSTED_EXTERNAL"], held_level="CONFIDENTIAL")


def call(user, sid, make=row, *args, **kw):
    return make(*args, session_id=sid, session_ref=f"sr-{user}-{sid}", user_id=user, device_id=f"dev-{user}", **kw)


def data():
    return [
        call("emp-a", "s-deny", deny),                       # 차단 1건 = 시스템이 막음, 할 일 없음
        call("emp-b", "s-partner", row, **PARTNER),          # 기밀 → 등록된 외부 (허용)
        call("emp-c", "s-out", row, **OUT),                  # 기밀 → 등록 안 된 외부 (허용, 파일 모드 = 나감)
    ]


def needs(period="today"):
    return [s["session_ref"] for s in store.list_sessions(period, flag="needs_review")["items"]]


def test_sessions_needs_review_is_check_kinds(rows):
    rows.extend(data())
    assert needs() == ["sr-emp-c-s-out"]
    assert store.list_sessions("today", flag="all")["counts"]["needs_review"] == 1


def test_same_employees_on_overview_and_by_user(rows):
    rows.extend(data())
    overview = {u["user_id"] for u in store.users_first("today")["rows"] if u["needs"]}
    by_user = {u["user_id"] for u in store.users_summary("today") if u["needs_review"]}
    assert overview == by_user == {"emp-c"}


def test_reports_review_sessions_same_criterion(rows):
    rows.extend(data())
    assert store._report_kpis(store._clean(rows))["review_sessions"] == 1
