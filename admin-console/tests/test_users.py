"""Users 화면 (1차): 관리자 계정 1개만 보여 주고, 초대·역할 변경은 잠가 둔다 (11-07 적용안 목업)."""

from __future__ import annotations

import re

from test_app import EMAIL, client, login  # noqa: F401  (client는 fixture)


def _text(html_: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_))


def test_users_requires_login(client):
    r = client.get("/users", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


def test_users_shows_single_admin_account(client):
    login(client)
    page = client.get("/users").text
    body = page.split('<main class="content">')[1]
    text = _text(body)
    assert "관리자 계정 1개로 운영 중이에요" in text
    rows = re.findall(r'<tr class="us-row">', body)
    assert len(rows) == 1
    assert EMAIL in text and "관리자" in text and "사용 중" in text and "관리자 지정 계정" in text
    assert "환경변수" not in text and "해시" not in text   # 계정 보관 방식은 화면에 쓰지 않는다 (11-08)


def test_users_shows_this_login_time(client):
    login(client)
    body = client.get("/users").text.split('<main class="content">')[1]
    # 로그인할 때 세션에 남긴 시각 (KST, 월/일 시:분)
    assert re.search(r'class="us-login">\d\d/\d\d \d\d:\d\d<', body)


def test_add_user_button_is_locked(client):
    login(client)
    header = client.get("/users").text.split('<main class="content">')[0]
    button = re.search(r"<button[^>]*>\s*사용자 추가\s*</button>", header).group(0)
    assert "disabled" in button and "여러 개" in button


def test_users_menu_item_is_active(client):
    login(client)
    nav = client.get("/users").text.split("</nav>")[0]
    assert re.search(r'<a href="/users" class="on"', nav)
    assert '<a href="/users" class=""' in client.get("/policy").text.split("</nav>")[0]


def test_log_tab_lists_policy_history_newest_first(client):
    login(client)
    body = client.get("/users?tab=log").text.split('<main class="content">')[1]
    text = _text(body)
    assert "지금은 정책 기록(초안 올리기 · 적용)만 남아요" in text
    times = re.findall(r'class="us-at">([^<]+)<', body)
    assert times and times == sorted(times, reverse=True)
    # fixtures: 초안 2개 + 적용 2번, 모두 admin@sample.test
    assert len(times) == 4 and text.count("admin@sample.test") >= 4
    assert "demo-1 적용 (sample-0.1.0 → demo-1)" in text and "초안 demo-1 올림" in text


def test_unknown_tab_falls_back_to_accounts(client):
    login(client)
    body = client.get("/users?tab=zzz").text.split('<main class="content">')[1]
    assert '<tr class="us-row">' in body
