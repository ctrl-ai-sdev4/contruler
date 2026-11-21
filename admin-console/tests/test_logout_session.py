"""ISSUE-01·12 (TC-074): 로그아웃·재시작 뒤에는 예전 세션 쿠키로 들어올 수 없다."""

from __future__ import annotations

from fastapi.testclient import TestClient

from test_app import client, login  # noqa: F401  (client = fixture)

PROTECTED = ("/decisions", "/decisions.csv", "/sessions", "/reports/audit.zip?range=7d&end=2026-11-22T00:00:00%2B09:00")


def _with_cookie(client, cookie):
    other = TestClient(client.app, base_url="https://testserver")
    other.cookies.set("console", cookie)
    return other


def _blocked(c, path):
    r = c.get(path, follow_redirects=False)
    return r.status_code == 303 and r.headers["location"].startswith("/login")


def test_copied_cookie_dies_on_logout(client):
    login(client)
    copied = client.cookies.get("console")
    assert not _blocked(_with_cookie(client, copied), "/decisions")   # 로그아웃 전에는 같은 쿠키로 들어감
    client.post("/logout", follow_redirects=False)
    old = _with_cookie(client, copied)
    for path in PROTECTED:
        assert _blocked(old, path), path
    login(client)                                                       # 다시 로그인하면 정상
    assert client.get("/decisions", follow_redirects=False).status_code == 200


def test_restart_forgets_sessions(client):
    from console import auth
    login(client)
    copied = client.cookies.get("console")
    auth.SESSIONS.clear()                                               # Console 재시작 = 메모리 비움
    assert _blocked(_with_cookie(client, copied), "/decisions")


def test_error_page_after_logout_has_no_signed_in_frame(client):
    # ISSUE-12: 로그아웃한 쿠키로 없는 주소를 열면 로그인된 화면 틀(메뉴·Log out)이 보였다
    login(client)
    copied = client.cookies.get("console")
    client.post("/logout", follow_redirects=False)
    page = _with_cookie(client, copied).get("/no-such-page").text
    assert "Log out" not in page and "logout" not in page
