"""화면 주소: 로그인 보호, 각 화면 표시, 내보내기."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from console import auth, store

EMAIL, PASSWORD = "admin@sample.test", "test-only-password"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("CONSOLE_EMAIL", EMAIL)
    monkeypatch.setenv("CONSOLE_PASSWORD_HASH", auth.hash_password(PASSWORD))
    from console.app import app
    return TestClient(app, base_url="https://testserver")


def login(client):
    r = client.post("/login", data={"email": EMAIL, "password": PASSWORD, "next": "/sessions"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/sessions")


def test_pages_require_login(client):
    for path in ("/", "/decisions", "/sessions", "/decisions.csv"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


def test_wrong_password_and_open_redirect(client):
    assert client.post("/login", data={"email": EMAIL, "password": "nope"}).status_code == 401
    r = client.post("/login", data={"email": EMAIL, "password": PASSWORD, "next": "//evil.test"},
                    follow_redirects=False)
    assert r.headers["location"] == "/"


def test_screens_render_with_fixture(client):
    login(client)
    home = client.get("/").text
    assert "오늘 실행 전에 멈춘 호출" in home and "지금 확인할 것" in home and "보내면 안 되는 곳으로 발송" in home
    page = client.get("/decisions").text
    assert "DESTINATION_DENYLISTED" in page
    did = store.list_decisions("today", reason_code="DESTINATION_DENYLISTED")["items"][0]["decision_id"]
    assert "전송이 금지된 도메인" in client.get(f"/decisions?selected={did}").text
    assert client.get("/decisions?range=week").status_code == 400
    sid = store.list_sessions("today", flag="all")["items"][0]["session_id"]
    assert sid in client.get(f"/sessions?flag=all&selected={sid}").text
    assert client.get(f"/sessions/{sid}.json").json()["session_id"] == sid


def test_csv_has_every_row_without_grouping(client):
    login(client)
    lines = client.get("/decisions.csv?decision=").text.strip().splitlines()
    assert len(lines) - 1 == store.list_decisions("today", decision=None)["total"]


def test_logout(client):
    login(client)
    client.post("/logout")
    assert client.get("/", follow_redirects=False).status_code == 303
