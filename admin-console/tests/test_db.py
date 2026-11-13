"""DB에서 판정·정책 읽기 (CONSOLE_DB_DSN, 스키마 = migrations/001_console.sql).
읽기 테스트는 CONSOLE_TEST_DB_DSN이 있을 때만 (README "DB로 실행하기": migration + tools.load_fixture_db를 한 DB)."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from console import store
from tests.test_app import client, login  # noqa: F401  (client는 pytest fixture)
from tests.test_policy import DEMO

TEST_DSN = os.environ.get("CONSOLE_TEST_DB_DSN")
TEST_COMPANY = os.environ.get("CONSOLE_TEST_COMPANY_ID", "demo-company")   # tools.load_fixture_db 기본 회사
needs_db = pytest.mark.skipif(not TEST_DSN, reason="CONSOLE_TEST_DB_DSN 없음 (migration + tools.load_fixture_db를 넣은 DB)")


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setattr(store, "DB_DSN", TEST_DSN)
    monkeypatch.setattr(store, "COMPANY_ID", TEST_COMPANY)
    store._db_rows.cache_clear()
    store._db_policy.cache_clear()
    yield
    store._db_rows.cache_clear()
    store._db_policy.cache_clear()


def test_mode_is_chosen_by_console_backend():
    """모드는 CONSOLE_BACKEND로 직접 정한다 (팀원 방식, 11-13). 접속 정보는 CONSOLE_DB_DSN 그대로."""
    assert store.db_settings({}) == (None, None)                                         # 기본 = demo
    assert store.db_settings({"CONSOLE_DB_DSN": "x"}) == (None, None)                    # demo면 DSN이 있어도 안 읽음
    assert store.db_settings({"CONSOLE_BACKEND": "demo", "CONSOLE_DB_DSN": "x"}) == (None, None)
    assert store.db_settings({"CONSOLE_BACKEND": "postgres", "CONSOLE_DB_DSN": "x",
                              "CONSOLE_COMPANY_ID": " acme "}) == ("x", "acme")


def test_postgres_mode_refuses_to_start_half_configured():
    """postgres라고 적었는데 접속 정보·회사가 없으면 시연 데이터로 바꾸지 않고 켜지지 않는다."""
    with pytest.raises(RuntimeError, match="CONSOLE_DB_DSN"):
        store.db_settings({"CONSOLE_BACKEND": "postgres", "CONSOLE_COMPANY_ID": "acme"})
    with pytest.raises(RuntimeError, match="CONSOLE_COMPANY_ID"):
        store.db_settings({"CONSOLE_BACKEND": "postgres", "CONSOLE_DB_DSN": "x"})
    with pytest.raises(RuntimeError, match="CONSOLE_BACKEND"):
        store.db_settings({"CONSOLE_BACKEND": "pg"})                                     # 오타도 켜지지 않음


@needs_db
def test_rows_come_from_db_in_the_same_shape(db):
    rows = store._rows()
    assert {r["decision_id"] for r in rows} == {r["decision_id"] for r in store._fixture_rows()}
    r = rows[0]
    assert "summary" not in r                                                 # 화면은 예전 칸 이름 그대로 받는다
    assert isinstance(r["decided_at"], datetime) and r["decided_at"].tzinfo is not None
    assert isinstance(r["actions"], list) and isinstance(r["rule_results"], dict)
    assert isinstance(r["held_unknown"], bool)


@needs_db
def test_other_company_sees_nothing(db, monkeypatch):
    monkeypatch.setattr(store, "COMPANY_ID", "other-company")
    assert store._rows() == ()
    assert store._read("policy_versions.json") == [] and store._read("policy_applies.json") == []


@needs_db
def test_policy_comes_from_db_like_the_json_files(db, monkeypatch):
    monkeypatch.setattr(store, "DB_DSN", None)
    files = {name: store._read(name) for name in ("policy_versions.json", "policy_applies.json")}
    monkeypatch.setattr(store, "DB_DSN", TEST_DSN)
    versions, applies = store._read("policy_versions.json"), store._read("policy_applies.json")
    assert versions[:len(files["policy_versions.json"])] == files["policy_versions.json"]   # 화면에서 올린 초안이 뒤에 더 있을 수 있음
    drop_id = lambda rows: [{k: v for k, v in a.items() if k != "id"} for a in rows]   # id는 DB가 매김
    assert drop_id(applies) == drop_id(files["policy_applies.json"])


def test_upload_inserts_one_row_in_db_mode(rows, policy, tmp_path, monkeypatch):
    policy([], [])
    monkeypatch.setattr(store, "DB_DSN", "unused")
    monkeypatch.setattr(store, "_read", lambda name: [{"version_no": 2}] if name == "policy_versions.json" else [])
    inserted = []
    monkeypatch.setattr(store, "_insert_version", inserted.append)
    v = store.create_version(DEMO, note="메모", by="a@b.test")
    assert inserted == [v] and v["version_no"] == 3
    assert (tmp_path / "policy_versions.json").read_text() == "[]"   # DB 모드에서는 파일을 쓰지 않는다


def test_db_down_shows_503(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "DB_DSN", "host=127.0.0.1 port=1 dbname=x user=x connect_timeout=1")
    monkeypatch.setattr(store, "COMPANY_ID", "demo-company")
    login(client)
    r = client.get("/")
    assert r.status_code == 503 and "잠시 후" in r.text


def test_fixture_sessions_spread_over_demo_employees():
    """시연 데이터: 세션째 직원·기기에 나눈다 (한 세션은 한 직원·한 기기). 직원 3명, 기기 4대."""
    from tools.load_fixture_db import owners
    sessions = sorted({r["session_id"] for r in store._fixture_rows()})
    got = owners(sessions)
    assert set(got) == set(sessions)
    assert len({u for u, _ in got.values()}) == 3 and len({d for _, d in got.values()}) == 4
    assert owners(list(reversed(sessions))) == got                      # 넣는 순서와 상관없이 같은 결과


def test_rows_without_owner_have_empty_owner(rows):
    """파일 모드 행에는 직원·기기가 없다 → 칸은 있고 값은 None (화면은 숨김)."""
    got = store._clean([{"session_id": "s-1", "held_unknown": False, "reason_code": "X"}])[0]
    assert got["user_id"] is None and got["device_id"] is None


@needs_db
def test_db_rows_carry_owner(db):
    r = store._rows()[0]
    assert r["user_id"] and r["device_id"]
