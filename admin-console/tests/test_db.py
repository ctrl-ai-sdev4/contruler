"""DB에서 판정 읽기 (CONSOLE_DB_DSN). 읽기 테스트는 CONSOLE_TEST_DB_DSN이 있을 때만 (README "DB로 실행하기")."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from console import store
from tests.test_app import client, login  # noqa: F401  (client는 pytest fixture)

TEST_DSN = os.environ.get("CONSOLE_TEST_DB_DSN")


@pytest.mark.skipif(not TEST_DSN, reason="CONSOLE_TEST_DB_DSN 없음 (tools/load_fixture_db로 fixture를 넣은 DB)")
def test_rows_come_from_db_in_the_same_shape(monkeypatch):
    monkeypatch.setattr(store, "DB_DSN", TEST_DSN)
    rows = store._rows()
    assert {r["decision_id"] for r in rows} == {r["decision_id"] for r in store._fixture_rows()}
    r = rows[0]
    assert isinstance(r["decided_at"], datetime) and r["decided_at"].tzinfo is not None
    assert isinstance(r["actions"], list) and isinstance(r["rule_results"], dict)


def test_db_down_shows_503(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "DB_DSN", "host=127.0.0.1 port=1 dbname=x user=x connect_timeout=1")
    login(client)
    r = client.get("/")
    assert r.status_code == 503 and "잠시 후" in r.text
