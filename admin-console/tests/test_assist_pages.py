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


# ---------- Task 3: 업무 요약 ----------

from test_app import csrf_of  # noqa: E402

from console import assist_model  # noqa: E402


def post(c, path, follow_redirects=True, **data):
    data["csrf"] = csrf_of(c.get("/policy").text)   # 세션 토큰 하나. 도우미 화면은 모델이 없으면 폼이 없다
    return c.post(path, data=data, follow_redirects=follow_redirects)


def test_model_button_shown_with_model(logged_in, rows, answers):
    rows += [f.row()]
    html = logged_in.get("/policy/assist").text
    assert 'action="/policy/assist/summary"' in html and "업무 파악" in html


def test_summary_page_shows_sentences(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"summary": [{"text": "메일을 보내요.", "evidence": ["T1"]}]})
    html = post(logged_in, "/policy/assist/summary", range="30d").text
    assert "메일을 보내요." in html and 'name="text"' in html and 'maxlength="500"' in html
    assert 'name="summary"' in html and "제안 받기" in html


def test_summary_model_failure_keeps_fact_table(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append(assist_model.ModelError("boom"))
    r = post(logged_in, "/policy/assist/summary", range="30d")
    assert r.status_code == 200 and "지금은 제안을 만들 수 없어요" in r.text and "gw/send_gmail_message" in r.text


def test_summary_needs_csrf(logged_in, rows, answers):
    assert logged_in.post("/policy/assist/summary", data={"range": "30d", "csrf": "x"}).status_code == 403


def test_summary_needs_login(client, answers):
    assert client.post("/policy/assist/summary", data={}, follow_redirects=False).status_code in (303, 401)


def test_summary_without_model_is_not_called(logged_in, rows, monkeypatch):
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL", raising=False)
    rows += [f.row()]
    r = post(logged_in, "/policy/assist/summary", range="30d")
    assert r.status_code == 409
