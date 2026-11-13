"""3단계 (11-13): 실제 실행 여부 = audit.runtime_status.execution (evaluation_id로 판정에 붙음).
값: EXECUTED · NOT_EXECUTED · EXECUTION_UNKNOWN · 없음(결과 미보고). 파일 모드는 실행 기록 자체가 없다 → 화면 숨김."""

import os

import pytest

from console import store

TEST_DSN = os.environ.get("CONSOLE_TEST_DB_DSN")


def test_file_rows_are_not_tracked():
    got = store._clean([{"session_id": "s-1"}])[0]
    assert got["execution_tracked"] is False and got["execution"] is None


def test_db_rows_are_tracked_even_when_unreported():
    got = store._clean([{"session_id": "s-1", "execution": None}, {"session_id": "s-2", "execution": "EXECUTED"}])
    assert [(g["execution_tracked"], g["execution"]) for g in got] == [(True, None), (True, "EXECUTED")]


def test_demo_execution_follows_decision():
    from tools.load_fixture_db import demo_execution
    rows = store._fixture_rows()
    got = demo_execution(rows)
    stopped = [r for r in rows if r["decision"] in ("DENY", "ESCALATE")]
    assert all(got[r["evaluation_id"]] == "NOT_EXECUTED" for r in stopped)          # 멈춘 호출은 실행 안 됨
    allowed = {got[r["evaluation_id"]] for r in rows if r["decision"] == "ALLOW"}
    assert allowed == {"EXECUTED", "EXECUTION_UNKNOWN", None}                       # 허용 = 실행됨 + 일부 모름·미보고
    assert demo_execution(list(reversed(rows))) == got                               # 넣는 순서와 상관없이 같음


@pytest.mark.skipif(not TEST_DSN, reason="CONSOLE_TEST_DB_DSN 없음")
def test_db_rows_carry_execution(monkeypatch):
    monkeypatch.setattr(store, "DB_DSN", TEST_DSN)
    monkeypatch.setattr(store, "COMPANY_ID", os.environ.get("CONSOLE_TEST_COMPANY_ID", "demo-company"))
    store._db_rows.cache_clear()
    rows = store._rows()
    store._db_rows.cache_clear()
    assert all(r["execution_tracked"] for r in rows)
    assert {r["execution"] for r in rows} == {"EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN", None}
