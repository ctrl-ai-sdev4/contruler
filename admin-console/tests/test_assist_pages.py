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


# ---------- Task 6: 제안 목록 · 미리보기 · 저장 ----------

import json  # noqa: E402
import re  # noqa: E402

from factory import dest_allow, env, esc, tool_proposal  # noqa: E402

from console import store  # noqa: E402


def setup_two(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [esc("ALLOW", u, domains=["partner.test"], classes=["EXTERNAL"], rule_id="TRJ-080")
                                           for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"]), dest_allow("partner.test")],
                       "review": [{"tool": "gw/run_script_function", "evidence": ["T1"], "why": "코드 실행"}],
                       "unexpressible": ["밤 10시 이후 차단"]})


def test_proposals_page_groups_and_defaults(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    html = post(logged_in, "/policy/assist/proposals", range="30d", summary="[]", text="").text
    assert html.index("조이기") < html.index("풀기")
    assert re.search(r'name="pick" value="p1"[^>]*checked', html) and not re.search(r'name="pick" value="p2"[^>]*checked', html)
    assert "새로 막힘 3건" in html   # 서버 이름 없는 승인 호출 3건이 gw/ 허용 목록에 안 맞음
    assert "풀림 0건 · 거부 0건" in html and "밤 10시 이후 차단" in html and "gw/run_script_function" in html
    assert "AI 제안은 틀릴 수 있어요" in html and 'name="proposals"' in html


def test_text_over_limit_rejected(logged_in, rows, answers):
    assert post(logged_in, "/policy/assist/request", range="30d", text="가" * 501).status_code == 400


def test_proposals_model_failure_keeps_fact_table(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append(assist_model.ModelError("boom"))
    r = post(logged_in, "/policy/assist/proposals", range="30d", summary="[]", text="")
    assert r.status_code == 200 and "지금은 제안을 만들 수 없어요" in r.text and "gw/send_gmail_message" in r.text


def test_draft_page_shows_preview_without_apply(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    props = json.dumps([tool_proposal(["gw/send_gmail_message"]), dest_allow("partner.test")], ensure_ascii=False)
    html = post(logged_in, "/policy/assist/draft", range="30d", proposals=props, pick=["p1", "p2"]).text
    assert "완화 포함" in html and "초안으로 저장" in html and 'action="/policy/apply"' not in html
    assert 'name="config"' in html and "허용 목록: gw/send_gmail_message" in html


def test_draft_with_nothing_picked(logged_in, rows, policy):
    policy([], [])
    assert post(logged_in, "/policy/assist/draft", range="30d", proposals="[]").status_code == 400


@pytest.mark.parametrize("bad", ["{broken", "[1]", '[{"id": "p1", "changes": {"tool_policy": {"value": {"nope": 1}}}}]'])
def test_draft_rejects_tampered_field(logged_in, rows, policy, bad):
    policy([], [])
    assert post(logged_in, "/policy/assist/draft", range="30d", proposals=bad, pick="p1").status_code == 400


def test_save_creates_draft_version_and_does_not_apply(logged_in, rows, policy):
    policy([], [])
    cfg = {"policy": {"tool_policy": env({"deny": ["shell/*"]})}}
    r = post(logged_in, "/policy/assist/save", config=json.dumps(cfg), note="AI 제안 · 테스트", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/policy?v=1")
    assert len(store.list_versions()) == 1 and store.policy_state()["active_version"] is None


def test_save_rejects_invalid_config(logged_in, rows, policy):
    policy([], [])
    r = post(logged_in, "/policy/assist/save", config='{"policy": {"tool_policy": {"value": {"nope": 1}}}}', note="x")
    assert r.status_code == 400 and store.list_versions() == []


@pytest.mark.parametrize("path", ["/policy/assist/summary", "/policy/assist/proposals", "/policy/assist/draft", "/policy/assist/save"])
def test_posts_need_login_and_csrf(client, path):
    assert client.post(path, data={}, follow_redirects=False).status_code in (303, 401)
    login(client)
    assert client.post(path, data={"csrf": "wrong"}).status_code == 403


def test_preview_hides_summary_button(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    props = json.dumps([tool_proposal(["gw/send_gmail_message"])], ensure_ascii=False)
    html = post(logged_in, "/policy/assist/draft", range="30d", proposals=props, pick="p1").text
    assert 'action="/policy/assist/summary"' not in html


# ---------- Task 8: 보고서 ----------

def trj(ans, user, **kw):
    return f.escalate(rule_id="TRJ-080", user_decision=ans, user_id=user, **kw)


def test_report_download(logged_in, rows, policy, answers):
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2")]
    answers[0].append({"candidates": []})
    r = post(logged_in, "/policy/assist/report", range="30d", proposals="[]", unexpressible='["밤 10시 이후 차단"]')
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert "policy-assist-30d.md" in r.headers["content-disposition"] and "밤 10시 이후 차단" in r.text


def test_report_without_model_still_has_evidence_section(logged_in, rows, policy, answers):
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2"), f.unknown()]
    answers[0].append(assist_model.ModelError("boom"))
    r = post(logged_in, "/policy/assist/report", range="30d", proposals="[]", unexpressible="[]")
    assert r.status_code == 200 and "AUTH-HB-020" in r.text


def test_customer_page_shows_count_not_conditions(logged_in, rows, policy, answers):
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2"), f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": []})
    html = post(logged_in, "/policy/assist/proposals", range="30d", summary="[]", text="").text
    assert "지금 설정으로는 못 고쳐요 2건" in html and "승인과 거부가 섞여 있어" in html and "held_level" not in html
    assert 'action="/policy/assist/report"' in html


def test_customer_page_merges_lines_of_one_rule(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.unknown(), f.unknown(code="ACTION_CANDIDATES_PARTIALLY_FORBIDDEN"), f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": []})
    html = post(logged_in, "/policy/assist/proposals", range="30d", summary="[]", text="").text
    assert html.count("행동 유형 제한 ·") == 1 and "지금 설정으로는 못 고쳐요 2건" in html


def test_admin_text_label_mentions_rules(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"summary": [{"text": "메일을 보내요.", "evidence": ["T1"]}]})
    assert "꼭 지켜야 할 것" in post(logged_in, "/policy/assist/summary", range="30d").text


# ---------- 자연어 경로 화면 ----------

def test_request_card_shows_before_summary(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    html = logged_in.get("/policy/assist").text
    assert 'action="/policy/assist/request"' in html and 'name="text"' in html


def test_request_route_shows_proposals(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{"id": "q", "title": "HR 폴더 금지", "evidence": ["Q1"], "reason": "r",
                       "changes": {"resource_policy": env({"deny_resources": [{"entity": "folder", "id_pattern": "hr/*"}]})}}]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더는 건드리면 안 돼요").text
    assert "HR 폴더 금지" in html and "접근 금지 자원: folder hr/*" in html and "HR 폴더는 건드리면 안 돼요" in html


def test_request_route_needs_text_and_model(logged_in, rows, monkeypatch):
    rows += [f.row()]
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", "m")
    assert post(logged_in, "/policy/assist/request", range="30d", text="  ").status_code == 400
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL")
    assert post(logged_in, "/policy/assist/request", range="30d", text="x").status_code == 409


def test_request_route_needs_login_and_csrf(client):
    assert client.post("/policy/assist/request", data={}, follow_redirects=False).status_code in (303, 401)
    login(client)
    assert client.post("/policy/assist/request", data={"csrf": "wrong"}).status_code == 403
