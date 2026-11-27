"""목업 데이터에도 회사·직원·기기 값 (11-27, AWS 분류 기준: 회사 1 · 직원 emp-001~004 · 기기 1).
값이 있어야 DB 없이도 직원 필터 · 직원별 표 · '먼저 볼 직원'이 보인다."""

import json
from datetime import datetime, timezone

from console import store
from tools.make_mock_rows import generate

EMPLOYEES = {"emp-001", "emp-002", "emp-003", "emp-004"}


def _fixture():
    return json.loads(store.FIXTURE.read_text())


def test_fixture_rows_carry_identity():
    rows = _fixture()
    assert {r["user_id"] for r in rows} == EMPLOYEES
    assert len({r["company_id"] for r in rows}) == len({r["device_id"] for r in rows}) == 1
    owners = {}
    for r in rows:   # 한 세션 = 직원 한 명
        assert owners.setdefault(r["session_id"], r["user_id"]) == r["user_id"]


def test_generated_rows_keep_identity():
    rows = generate(_fixture(), days=7, seed=1, now=datetime.now(timezone.utc))
    assert rows and {r["user_id"] for r in rows} <= EMPLOYEES and all(r["device_id"] and r["company_id"] for r in rows)


def test_employee_screens_show_without_db(monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", store.FIXTURE.parent)   # decisions.jsonl 없음 → fixture
    store._fixture_rows.cache_clear()
    assert {u["user_id"] for u in store.users_summary("30d")} == EMPLOYEES
    assert store.overview("30d")["scope"]["profiles"] == 4
    assert store.list_decisions("30d", decision=None)["user_ids"] == sorted(EMPLOYEES)
