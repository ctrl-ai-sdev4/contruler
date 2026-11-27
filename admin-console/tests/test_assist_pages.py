"""정책 도우미 화면 /policy/assist (설계 2026-11-28 v4 5.7)."""
import pytest

import factory as f
from test_app import client, login  # noqa: F401  (client = fixture)


@pytest.fixture()
def logged_in(client):
    login(client)
    return client


def test_assist_needs_login(client):
    assert client.get("/policy/assist", follow_redirects=False).status_code in (303, 401)


def test_assist_shows_fact_table(logged_in, rows):
    rows += [f.row(mcp_server_id="gw", actions=["COMMUNICATE"])]
    html = logged_in.get("/policy/assist").text
    assert "gw/send_gmail_message" in html and "호출 1건 · 업무 1건 · 실행 안 됨 0건" in html


def test_assist_empty_period(logged_in, rows):
    r = logged_in.get("/policy/assist")
    assert r.status_code == 200 and "이 기간에는 판정 기록이 없어요" in r.text


def test_assist_hides_model_button_without_model(logged_in, rows, monkeypatch):
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL", raising=False)
    rows += [f.row()]
    assert "업무 파악" not in logged_in.get("/policy/assist").text


def test_assist_bad_range_falls_back(logged_in, rows):
    r = logged_in.get("/policy/assist?range=999d")
    assert r.status_code == 200 and 'aria-pressed="true">30일' in r.text


def test_policy_tab_links_to_assist(logged_in, rows, policy):
    policy([], [])
    assert 'href="/policy/assist"' in logged_in.get("/policy").text
