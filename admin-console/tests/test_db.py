"""DB에서 판정 읽기 (CONSOLE_DB_DSN). 읽기 테스트는 CONSOLE_TEST_DB_DSN이 있을 때만 (README "DB로 실행하기")."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from console import store
from tests.test_app import client, login  # noqa: F401  (client는 pytest fixture)
from tests.test_policy import DEMO

TEST_DSN = os.environ.get("CONSOLE_TEST_DB_DSN")


@pytest.mark.skipif(not TEST_DSN, reason="CONSOLE_TEST_DB_DSN 없음 (tools/load_fixture_db로 fixture를 넣은 DB)")
def test_rows_come_from_db_in_the_same_shape(monkeypatch):
    monkeypatch.setattr(store, "DB_DSN", TEST_DSN)
    rows = store._rows()
    assert {r["decision_id"] for r in rows} == {r["decision_id"] for r in store._fixture_rows()}
    r = rows[0]
    assert isinstance(r["decided_at"], datetime) and r["decided_at"].tzinfo is not None
    assert isinstance(r["actions"], list) and isinstance(r["rule_results"], dict)


@pytest.mark.skipif(not TEST_DSN, reason="CONSOLE_TEST_DB_DSN 없음 (tools/load_fixture_db policy로 시드를 넣은 DB)")
def test_policy_comes_from_db_like_the_json_files(monkeypatch):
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
    login(client)
    r = client.get("/")
    assert r.status_code == 503 and "잠시 후" in r.text
