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
    assert "gw/send_gmail_message" in html and "호출 1건 · 업무 1건 · 막힘 0건" in html


def test_assist_empty_period(logged_in, rows):
    r = logged_in.get("/policy/assist")
    assert r.status_code == 200 and "이 기간에는 판정 기록이 없어요" in r.text


def test_assist_hides_model_button_without_model(logged_in, rows, monkeypatch):
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL", raising=False)
    rows += [f.row()]
    assert "기록 분석" not in logged_in.get("/policy/assist").text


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
    assert 'action="/policy/assist/analyze"' in html and "기록 분석" in html


SUMMARY = {"summary": [{"text": "메일을 보내요.", "evidence": ["T1"]}]}


def test_analyze_runs_summary_then_proposals(logged_in, rows, answers):
    """기록 분석 버튼 하나 = 요약 → 제안 (11-28 사용자). 요약 문장이 제안 모델 입력으로 넘어간다."""
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": []}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    assert "메일을 보내요." in html and 'name="text"' in html and 'maxlength="500"' in html
    assert "근거를 댈 수 있는 문장이 없었어요" not in html
    assert [c[1].get("summary") for c in answers[1]] == [None, SUMMARY["summary"]]


def test_analyze_summary_failure_keeps_fact_table(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append(assist_model.ModelError("boom"))
    r = post(logged_in, "/policy/assist/analyze", range="30d")
    assert r.status_code == 200 and "지금은 제안을 만들 수 없어요" in r.text and "gw/send_gmail_message" in r.text
    assert len(answers[1]) == 1   # 요약이 실패하면 제안을 부르지 않는다


def test_analyze_proposal_failure_keeps_summary(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, assist_model.ModelError("boom")])
    r = post(logged_in, "/policy/assist/analyze", range="30d")
    assert r.status_code == 200 and "메일을 보내요." in r.text and "지금은 제안을 만들 수 없어요" in r.text


def test_analyze_needs_csrf(logged_in, rows, answers):
    assert logged_in.post("/policy/assist/analyze", data={"range": "30d", "csrf": "x"}).status_code == 403


def test_analyze_needs_login(client, answers):
    assert client.post("/policy/assist/analyze", data={}, follow_redirects=False).status_code in (303, 401)


def test_analyze_without_model_is_not_called(logged_in, rows, monkeypatch):
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL", raising=False)
    rows += [f.row()]
    assert post(logged_in, "/policy/assist/analyze", range="30d").status_code == 409


def test_old_two_step_routes_are_gone(logged_in, rows, answers):
    for path in ("/policy/assist/summary", "/policy/assist/proposals"):
        assert post(logged_in, path, range="30d").status_code in (404, 405)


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


def analyze(c, answers):
    """기록 분석: 요약 답(빈 목록)을 제안 답 앞에 넣고 부른다."""
    answers[0].insert(0, {"summary": []})
    return post(c, "/policy/assist/analyze", range="30d")


def test_proposals_page_groups_and_defaults(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    html = analyze(logged_in, answers).text
    assert re.search(r'name="pick" value="p1"[^>]*checked', html)
    assert "새로 막히거나 멈춤 3건" in html   # 서버 이름 없는 승인 호출 3건이 gw/ 허용 목록에 안 맞음
    assert "지난 기록에서 풀리는 호출이 없어 기준을 확인할 수 없어요" in html   # 등록만으로는 안 풀림 (11-28)
    assert "밤 10시 이후 차단" in html and "gw/run_script_function" in html
    assert "AI 제안은 틀릴 수 있어요" in html and 'name="proposals"' in html


def test_analyze_page_shows_steps_and_dropped_reasons(logged_in, rows, policy, answers):
    """11-28 화면: 순서 띠에 실제 숫자, 빠진 제안은 제목 · 이유로, 근거 표는 접힘."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [esc("ALLOW", "u1", domains=["partner.test"], classes=["EXTERNAL"]) for _ in range(3)]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"]), dest_allow("partner.test")]}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    assert "업무 문장 1개 · 제안 2개" in html and "통과 1 · 빠짐 1" in html
    assert "검산에서 빠진 제안" in html and "등록된 외부" in html and "풀리는 호출이 없어" in html
    assert re.search(r"<details[^>]*pa-facts", html) and "근거 표" in html


def test_page_before_analyze_has_no_proposal_table(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    html = logged_in.get("/policy/assist").text
    assert 'action="/policy/assist/draft"' not in html and "기록 분석" in html


def test_relax_row_is_not_picked_by_default(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.escalate(rule_id="AUTH-HB-080", code="APPROVAL_REQUIRED", user_decision="ALLOW", user_id=u,
                        rule_results={"AUTH-HB-080": {"status": "MATCH", "requirement_ids": ["CORE-APR-EXEC"]}}) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [{"id": "pa", "title": "실행 승인 끄기", "evidence": ["A1"], "reason": "r",
                       "changes": {"approval_requirements": {**env([]), "relax": {"disable": ["CORE-APR-EXEC"], "reason": "r"}}}}]})
    html = analyze(logged_in, answers).text
    assert "풀기 · " in html and "풀림 3건 · 거부 0건" in html and not re.search(r'name="pick" value="pa"[^>]*checked', html)


def test_text_over_limit_rejected(logged_in, rows, answers):
    assert post(logged_in, "/policy/assist/request", range="30d", text="가" * 501).status_code == 400


APR = {"rule_id": "AUTH-HB-080", "code": "APPROVAL_REQUIRED",
       "rule_results": {"AUTH-HB-080": {"status": "MATCH", "requirement_ids": ["CORE-APR-EXEC"]}}}
DISABLE = {"id": "p2", "title": "실행 승인 끄기", "evidence": ["A1"], "reason": "r",
           "changes": {"approval_requirements": {**env([]), "relax": {"disable": ["CORE-APR-EXEC"], "reason": "r"}}}}


def test_draft_page_shows_preview_without_apply(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [f.escalate(user_decision="ALLOW", user_id=u, **APR) for u in ("u1", "u2", "u1")]
    props = json.dumps([tool_proposal(["gw/send_gmail_message"]), DISABLE], ensure_ascii=False)
    html = post(logged_in, "/policy/assist/draft", range="30d", proposals=props, pick=["p1", "p2"]).text
    assert "완화 포함" in html and "초안으로 저장" in html and 'action="/policy/apply"' not in html
    assert 'name="config"' in html and "허용 목록: gw/send_gmail_message" in html


def test_draft_refuses_relax_that_fails_gate_again(logged_in, rows, policy, answers):
    """미리보기에서도 풀기 관문을 다시 본다 (11-28): 숨은 칸으로 들어온 풀기라도 거부가 풀리면 초안을 안 만든다."""
    policy([], [])
    rows += [f.escalate(user_decision=d, user_id=u, **APR) for d, u in (("ALLOW", "u1"), ("ALLOW", "u2"), ("ALLOW", "u1"), ("DENY", "u3"))]
    r = post(logged_in, "/policy/assist/draft", range="30d", proposals=json.dumps([DISABLE], ensure_ascii=False), pick="p2")
    assert r.status_code == 400 and "직원이 거부한 호출 1건이 풀려요" in r.text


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


@pytest.mark.parametrize("path", ["/policy/assist/analyze", "/policy/assist/draft", "/policy/assist/save"])
def test_posts_need_login_and_csrf(client, path):
    assert client.post(path, data={}, follow_redirects=False).status_code in (303, 401)
    login(client)
    assert client.post(path, data={"csrf": "wrong"}).status_code == 403


def test_preview_hides_summary_button(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    props = json.dumps([tool_proposal(["gw/send_gmail_message"])], ensure_ascii=False)
    html = post(logged_in, "/policy/assist/draft", range="30d", proposals=props, pick="p1").text
    assert 'action="/policy/assist/analyze"' not in html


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
    html = analyze(logged_in, answers).text
    assert "지금 설정으로는 못 고쳐요 2건" in html and "승인과 거부가 섞여 있어" in html and "held_level" not in html
    assert 'action="/policy/assist/report"' in html


def test_customer_page_merges_lines_of_one_rule(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.unknown(), f.unknown(code="ACTION_CANDIDATES_PARTIALLY_FORBIDDEN"), f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": []})
    html = analyze(logged_in, answers).text
    assert html.count("행동 유형 제한 ·") == 1 and "지금 설정으로는 못 고쳐요 2건" in html


def test_admin_text_label_mentions_rules(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": []}])
    assert "꼭 지켜야 할 것" in post(logged_in, "/policy/assist/analyze", range="30d").text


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


# ---------- D: 설정 · 버전 화면의 정책 도우미 카드 (11-28) ----------

def test_policy_page_has_assist_card(logged_in, rows, policy, answers):
    """문장 입력은 정책 도우미 화면의 문장 경로로 보낸다 (결과는 그 화면에서 봄). 기록 분석은 링크만."""
    policy([], [])
    rows += [f.row()]
    html = logged_in.get("/policy").text
    card = html[html.index('id="pa-card"'):html.index('id="versions"')]
    assert 'action="/policy/assist/request"' in card and 'name="text"' in card and 'href="/policy/assist"' in card
    assert "질문에 답하거나 문장으로 만들기" in html


def test_policy_page_card_hidden_without_model(logged_in, rows, policy, monkeypatch):
    monkeypatch.delenv("CONSOLE_ASSIST_MODEL", raising=False)
    policy([], [])
    assert 'id="pa-card"' not in logged_in.get("/policy").text


def test_side_menu_has_assist_under_policy(logged_in, rows):
    """11-28 사용자: 왼쪽 메뉴 Policy 아래에도 AI 정책 도우미."""
    html = logged_in.get("/policy/assist").text
    assert re.search(r'<a class="sub" href="/policy/assist" aria-current="page">AI Policy Assistant</a>', html)
