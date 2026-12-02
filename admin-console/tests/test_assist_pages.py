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
    assert re.search(r'name="pick" value="\w+-p1"', html)   # id 앞 그룹 표시 (11-29)
    assert not re.search(r'name="pick"[^>]*checked', html)   # 12-01 사용자: 조이기도 기본으로 담지 않음, 사람이 고른다
    assert "새로 막히거나 멈춤 3건" in html   # 서버 이름 없는 승인 호출 3건이 gw/ 허용 목록에 안 맞음
    assert "지난 기록에서 풀리는 호출이 없어 기준을 확인할 수 없어요" in html   # 등록만으로는 안 풀림 (11-28)
    assert "밤 10시 이후 차단" in html and "gw/run_script_function" in html
    assert "AI 제안은 틀릴 수 있어요" in html and 'name="state"' in html


def _card(html, pid):
    """제안 카드 하나 (12-01 목업 v6.1: 표 대신 카드)."""
    return next(a for a in re.findall(r'<article class="pa-card.*?</article>', html, re.S) if re.search(rf'value="\w+-{pid}"', a))


def test_proposal_card_shows_only_changed_values_and_check(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    card = _card(analyze(logged_in, answers).text, "p1")
    assert re.search(r'class="pa-v add">더함</span><span><span class="pa-k">[^<]*</span> gw/send_gmail_message', card)   # 12-01 v6.2: 더함 / 뺌 / 바꿈
    assert "검산 통과" in card


def test_add_tool_hidden_without_tool_proposal(logged_in, rows, policy, answers):
    """12-01 v6.2: 도구 허용 제안이 없으면 더할 도구 칸은 쓸 수 없으니 숨긴다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [dest_allow("partner.test")],
                       "review": [{"tool": "gw/run_script_function", "evidence": ["T1"], "why": "코드 실행"}]})
    html = analyze(logged_in, answers).text
    assert 'name="add_tool"' not in html


def test_add_tool_lives_in_tool_card_and_follows_its_pick(logged_in, rows, policy, answers):
    """12-01 사용자 "허용 목록에 담아도 초안 보기가 안 됨": 도구 더하기는 도구 허용 카드 안, 그 카드를 담아야 고를 수 있다."""
    setup_two(rows, policy, answers)
    html = analyze(logged_in, answers).text
    card = _card(html, "p1")
    assert re.search(r'name="add_tool" value="gw/run_script_function"[^>]*disabled', card)   # 기본 = 안 담김 → 잠김
    pick = re.search(r'name="pick" value="(\w+-p1)"', card).group(1)
    state = re.search(r'name="state" value="([^"]*)"', html).group(1)
    page = post(logged_in, "/policy/assist/draft", range="30d", state=_html.unescape(state), pick=pick).text
    assert re.search(r'name="add_tool" value="gw/run_script_function"(?![^>]*disabled)', _card(page, "p1"))


def test_dropped_proposal_says_code_blocked_it(logged_in, rows, policy, answers):
    setup_two(rows, policy, answers)
    html = analyze(logged_in, answers).text
    assert re.search(r'<details class="pa-blocked">.*?코드가 막은 제안 1개.*?등록된 외부.*?풀리는 호출이 없어', html, re.S)


def test_analyze_page_shows_steps_and_dropped_reasons(logged_in, rows, policy, answers):
    """11-28 화면: 빠진 제안은 제목 · 이유로, 근거 표는 접힘. (11-29: 순서 띠는 결과 전에만 → test_steps_strip_only_before_results)"""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [esc("ALLOW", "u1", domains=["partner.test"], classes=["EXTERNAL"]) for _ in range(3)]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"]), dest_allow("partner.test")]}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    assert "코드가 막은 제안" in html and "등록된 외부" in html and "풀리는 호출이 없어" in html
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
    assert '<span class="pa-tag">풀기</span>' in html and "풀림 3건 · 거부 0건" in html and not re.search(r'name="pick" value="\w+-pa"[^>]*checked', html)


def test_text_over_limit_rejected(logged_in, rows, answers):
    assert post(logged_in, "/policy/assist/request", range="30d", text="가" * 501).status_code == 400


APR = {"rule_id": "AUTH-HB-080", "code": "APPROVAL_REQUIRED",
       "rule_results": {"AUTH-HB-080": {"status": "MATCH", "requirement_ids": ["CORE-APR-EXEC"]}}}
DISABLE = {"id": "p2", "title": "실행 승인 끄기", "evidence": ["A1"], "reason": "r",
           "changes": {"approval_requirements": {**env([]), "relax": {"disable": ["CORE-APR-EXEC"], "reason": "r"}}}}


def test_draft_page_shows_preview_without_apply(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [f.escalate(user_decision="ALLOW", user_id=u, **APR) for u in ("u1", "u2", "u1")]
    props = state_of([tool_proposal(["gw/send_gmail_message"]), DISABLE])
    html = post(logged_in, "/policy/assist/draft", range="30d", state=props, pick=["p1", "p2"]).text
    assert "완화 포함" in html and "초안으로 저장" in html and 'action="/policy/apply"' not in html
    assert 'name="config"' in html and "허용 목록: gw/send_gmail_message" in html


def test_draft_refuses_relax_that_fails_gate_again(logged_in, rows, policy, answers):
    """미리보기에서도 풀기 관문을 다시 본다 (11-28): 숨은 칸으로 들어온 풀기라도 거부가 풀리면 초안을 안 만든다.
    11-29: 숨은 칸의 제안은 recheck에서 먼저 빠지므로 표에도 안 나온다."""
    policy([], [])
    rows += [f.escalate(user_decision=d, user_id=u, **APR) for d, u in (("ALLOW", "u1"), ("ALLOW", "u2"), ("ALLOW", "u1"), ("DENY", "u3"))]
    r = post(logged_in, "/policy/assist/draft", range="30d", state=state_of([DISABLE]), pick="p2")
    assert r.status_code == 400 and "초안으로 저장" not in r.text and "실행 승인 끄기" not in r.text


def test_draft_with_nothing_picked(logged_in, rows, policy):
    policy([], [])
    assert post(logged_in, "/policy/assist/draft", range="30d", proposals="[]").status_code == 400


@pytest.mark.parametrize("bad", ["{broken", "[1]", '[{"id": "p1", "changes": {"tool_policy": {"value": {"nope": 1}}}}]'])
def test_draft_rejects_tampered_field(logged_in, rows, policy, bad):
    policy([], [])
    assert post(logged_in, "/policy/assist/draft", range="30d", state=bad, pick="p1").status_code == 400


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


def test_preview_keeps_analyze_button(logged_in, rows, policy, answers):
    """11-29: 문장 → 초안 뒤에도 기록 분석을 할 수 있다 (결과가 쌓이므로 미리보기가 사라지지 않는다)."""
    setup_two(rows, policy, answers)
    html = post(logged_in, "/policy/assist/draft", range="30d", state=state_of([tool_proposal(["gw/send_gmail_message"])]), pick="p1").text
    assert 'formaction="/policy/assist/analyze"' in html and "초안 미리보기" in html


@pytest.mark.parametrize("summary", [SUMMARY, {"summary": []}])
def test_analyze_button_stays_after_analysis(logged_in, rows, policy, answers, summary):
    """12-01 사용자: 분석한 뒤에도 기록 분석 버튼이 사라지지 않는다 (캐시 유지: 기록 · 설정이 같으면 같은 결과)."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([summary, {"proposals": []}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    assert 'formaction="/policy/assist/analyze"' in html


# ---------- Task 8: 보고서 ----------

def trj(ans, user, **kw):
    return f.escalate(rule_id="TRJ-080", user_decision=ans, user_id=user, **kw)


def test_report_download(logged_in, rows, policy, answers):
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2")]
    answers[0].append({"candidates": []})
    st = json.dumps({"groups": [{"text": "", "proposals": [], "unexpressible": ["밤 10시 이후 차단"]}]}, ensure_ascii=False)
    r = post(logged_in, "/policy/assist/report", range="30d", state=st)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert "policy-assist-30d.md" in r.headers["content-disposition"] and "밤 10시 이후 차단" in r.text


def test_report_classifies_gaps_from_groups(logged_in, rows, policy, answers):
    """12-02: 숨은 칸의 gaps에서 분류 · 원문을 가져온다. 모르는 분류는 OTHER, gaps 없는 옛 state는 문장을 OTHER로."""
    policy([], [])
    rows += [f.row()]
    answers[0].append({"candidates": []})
    st = json.dumps({"groups": [
        {"text": "밤 10시 이후에는 외부로 보내지 않아요", "proposals": [], "unexpressible": ["밤 10시 이후 차단"],
         "gaps": [{"text": "밤 10시 이후 차단", "needs": "CONDITION"}, {"text": "조작", "needs": "EVIL"}]},
        {"text": "", "proposals": [], "unexpressible": ["옛 state 문장"]}]}, ensure_ascii=False)
    md = post(logged_in, "/policy/assist/report", range="30d", state=st).text
    assert '### 상황 조건 (언제 · 누가 · 어디서) (1건)' in md and '관리자 요청: "밤 10시 이후에는 외부로 보내지 않아요"' in md
    assert "### 그 밖 (2건)" in md and "- 조작 —" in md and "- 옛 state 문장 — 기록 분석" in md


def test_report_without_model_still_has_evidence_section(logged_in, rows, policy, answers):
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2"), f.unknown()]
    answers[0].append(assist_model.ModelError("boom"))
    r = post(logged_in, "/policy/assist/report", range="30d")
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
    assert "HR 폴더 금지" in html and re.search(r'더함</span><span><span class="pa-k">[^<]*</span> folder hr/\*', html) and "HR 폴더는 건드리면 안 돼요" in html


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


# ---------- 11-29 결과가 쌓이는 화면 (사용자: 문장 넣으면 기록 분석 · 초안이 사라짐) ----------

import html as _html  # noqa: E402


def state_in(page: str) -> str:
    """화면의 숨은 칸 state 값 (다음 요청에 그대로 넘긴다)."""
    return _html.unescape(re.search(r'name="state" value="([^"]*)"', page).group(1))


def state_of(props, text=""):
    return json.dumps({"groups": [{"text": text, "proposals": props}]}, ensure_ascii=False)


HR = {"id": "q", "title": "HR 폴더 금지", "evidence": ["Q1"], "reason": "r",
      "changes": {"resource_policy": env({"deny_resources": [{"entity": "folder", "id_pattern": "hr/*"}]})}}


def test_sentence_after_analyze_keeps_summary_and_record_group(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}, {"proposals": [HR]}])
    first = post(logged_in, "/policy/assist/analyze", range="30d").text
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더는 건드리면 안 돼요", state=state_in(first)).text
    assert "메일을 보내요." in html and "기록에서 찾은 제안" in html and re.search(r'더함</span><span><span class="pa-k">[^<]*</span> gw/send_gmail_message', html)
    assert "HR 폴더 금지" in html and "“HR 폴더는 건드리면 안 돼요”" in html


def test_second_sentence_adds_another_group(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    other = {**HR, "id": "q", "title": "급여 폴더 금지",
             "changes": {"resource_policy": env({"deny_resources": [{"entity": "folder", "id_pattern": "급여/*"}]})}}
    answers[0].extend([{"proposals": [HR]}, {"proposals": [other]}])
    first = post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더 금지").text
    html = post(logged_in, "/policy/assist/request", range="30d", text="급여 폴더 금지", state=state_in(first)).text
    assert "HR 폴더 금지" in html and "급여 폴더 금지" in html
    picks = re.findall(r'name="pick" value="([^"]+)"', html)
    assert len(picks) == 2 and len(set(picks)) == 2   # 두 그룹의 id가 겹치지 않는다


def test_draft_keeps_table_and_picks(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}])
    first = post(logged_in, "/policy/assist/analyze", range="30d").text
    pick = re.search(r'name="pick" value="([^"]+)"', first).group(1)
    html = post(logged_in, "/policy/assist/draft", range="30d", state=state_in(first), pick=pick).text
    assert "초안 미리보기" in html and "메일을 보내요." in html and "기록에서 찾은 제안" in html
    assert re.search(rf'name="pick" value="{re.escape(pick)}"[^>]*checked', html)


def test_sentence_after_draft_keeps_preview_and_picks(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([{"summary": []}, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}, {"proposals": [HR]}])
    first = post(logged_in, "/policy/assist/analyze", range="30d").text
    pick = re.search(r'name="pick" value="([^"]+)"', first).group(1)
    drafted = post(logged_in, "/policy/assist/draft", range="30d", state=state_in(first), pick=pick).text
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더 금지", state=state_in(drafted), pick=pick).text
    assert "초안 미리보기" in html and "허용 목록: gw/send_gmail_message" in html and "HR 폴더 금지" in html
    assert re.search(rf'name="pick" value="{re.escape(pick)}"[^>]*checked', html)


def test_tampered_state_proposal_is_dropped(logged_in, rows, policy, answers):
    """숨은 칸은 믿지 않는다: 검산을 다시 못 넘는 제안은 표에서 빠진다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    bad = {"id": "x", "title": "가짜", "evidence": ["Z9"], "changes": {"tool_policy": env({"deny": ["a/*"]})}}
    answers[0].append({"proposals": [HR]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR", state=state_of([bad])).text
    assert "가짜" not in html and "HR 폴더 금지" in html


def test_broken_state_rejected(logged_in, rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    assert post(logged_in, "/policy/assist/request", range="30d", text="x", state="{broken").status_code == 400


# ---------- 11-29 담당자 관점 개선 7개 ----------

def test_refresh_keeps_results(logged_in, rows, policy, answers):
    """1. 결과는 서버에 남는다: 새로고침 · 다른 메뉴 다녀와도 그대로. 성공한 POST는 GET으로 돌려보낸다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": []}, {"proposals": [HR]}])
    r = post(logged_in, "/policy/assist/analyze", range="30d", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/policy/assist?range=30d")
    first = logged_in.get("/policy/assist").text
    post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더는 건드리면 안 돼요", state=state_in(first))
    html = logged_in.get("/policy/assist").text
    assert "메일을 보내요." in html and "HR 폴더 금지" in html
    assert "HR 폴더 금지" not in logged_in.get("/policy/assist?range=7d").text   # 기간이 다르면 다른 기록


def test_reset_clears_results(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [HR]})
    post(logged_in, "/policy/assist/request", range="30d", text="HR")
    post(logged_in, "/policy/assist/reset", range="30d")
    html = logged_in.get("/policy/assist").text
    assert "HR 폴더 금지" not in html and "formaction=\"/policy/assist/analyze\"" in html


def test_remove_group(logged_in, rows, policy, answers):
    """2. 문장을 잘못 썼으면 그 그룹만 뺀다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    other = {**HR, "title": "급여 폴더 금지",
             "changes": {"resource_policy": env({"deny_resources": [{"entity": "folder", "id_pattern": "급여/*"}]})}}
    answers[0].extend([{"proposals": [HR]}, {"proposals": [other]}])
    first = post(logged_in, "/policy/assist/request", range="30d", text="HR").text
    two = post(logged_in, "/policy/assist/request", range="30d", text="급여", state=state_in(first)).text
    html = post(logged_in, "/policy/assist/remove", range="30d", state=state_in(two), group="0").text
    assert "HR 폴더 금지" not in html and "급여 폴더 금지" in html


def test_stuck_has_own_card(logged_in, rows, policy, answers):
    """3. PD 몫(못 고쳐요 · 보고서)은 제안 표 밖 카드로."""
    policy([], [])
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2"), f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": []})
    html = analyze(logged_in, answers).text
    card = html[html.index('id="pa-stuck"'):]
    assert "지금 설정으로는 못 고쳐요 2건" in card and 'formaction="/policy/assist/report"' in card
    table = html[html.index('id="pa-table"'):html.index('id="pa-stuck"')]
    assert "못 고쳐요" not in table


def test_request_group_shows_its_own_reason_not_model_notes(logged_in, rows, policy, answers):
    """11-29 사용자 '못 알아듣나': 요청 바로 아래에 그 요청의 결과. 코드 이유가 있으면 모델 메모는 숨긴다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{"id": "q", "title": "t", "evidence": ["Q1"], "reason": "r",
                                      "changes": {"retry_controls": env({})}}],
                       "unexpressible": ["데이터 분류 시스템에서 바꿔야 해요"]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="재시도 풀어 줘").text
    group = html[html.index('id="pa-g1"'):html.index("</tbody>", html.index('id="pa-g1"'))]
    assert "지금은 제안하지 않는 설정" in group and "검산을 통과한 제안이 없어요" not in group
    assert "데이터 분류 시스템" not in group and 'id="pa-stuck"' not in html   # 문장 그룹 메모는 PD 카드로도 안 간다


def test_requested_relax_is_marked(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["Q1"]}]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="partner.test를 협력사로 등록해 주세요").text
    assert "관리자 요청" in html and "검산을 통과한 제안이 없어요" not in html


def test_stuck_card_groups_rules_by_reason(logged_in, rows, policy, answers):
    """11-29 사용자 '가독성 개 떨어짐': 같은 이유 문장을 줄마다 되풀이하지 않고 이유별로 규칙을 묶는다."""
    policy([], [])
    rows += [f.unknown(), f.row("ESCALATE", reason_code="X", rule_id="TRJ-080", status="INDETERMINATE"), f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": []})
    card = analyze(logged_in, answers).text
    card = card[card.index('id="pa-stuck"'):]
    assert card.count("판단에 필요한 정보가 기록에 없어") == 1


def test_uncounted_impact_is_not_zero(logged_in, rows, policy, answers):
    """4. 세지 못한 영향을 '기록상 0건'으로 보이지 않는다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [HR]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR").text
    row = html[html.index("HR 폴더 금지"):html.index('name="pick"')]
    assert "영향 못 셈" in row and "기록상 0건" not in row


def test_steps_strip_only_before_results(logged_in, rows, policy, answers):
    """5. 순서 띠는 결과가 없을 때만. 기다림 카드는 늘 있다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    assert 'id="pa-steps"' in logged_in.get("/policy/assist").text
    answers[0].append({"proposals": [HR]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR").text
    assert 'id="pa-steps"' not in html and 'id="pa-loading"' in html


def test_preview_has_stale_note(logged_in, rows, policy, answers):
    """6. 체크가 바뀌면 미리보기가 옛것임을 알린다 (스크립트가 보이게 함)."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    html = post(logged_in, "/policy/assist/draft", range="30d", state=state_of([HR]), pick="q").text
    assert re.search(r'id="pa-stale"[^>]*hidden', html)


def test_chip_links_to_fact_row(logged_in, rows, answers):
    """7. 근거 칩을 누르면 근거 표의 그 줄로."""
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": []}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    assert 'href="#line-T1"' in html and 'id="line-T1"' in html


def test_summary_sentence_links_related_proposal_and_shows_held(logged_in, rows, policy, answers):
    """12-02: 요약 문장 옆에 관련 제안 링크(카드 id로 이동)와 절반 넘게 막힌 근거 줄의 건수."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw"), f.deny(mcp_server_id="gw"), f.deny(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}])
    html = post(logged_in, "/policy/assist/analyze", range="30d").text
    link = re.search(r'<a href="#(pa-p-[^"]+)">업무 도구만 허용</a>', html)
    assert link and f'id="{link.group(1)}"' in html
    assert "절반 넘게 막힘" in html and "3건 중 2건" in html


# ---------- 12-02: 기록 제안과 문장 제안을 나눠 보여 준다 ----------

def test_record_and_sentence_proposals_in_separate_cards(logged_in, rows, policy, answers):
    """기록 제안은 제 카드에, 문장 제안은 문장 입력칸 바로 아래에."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].extend([SUMMARY, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}, {"proposals": [HR]}])
    first = post(logged_in, "/policy/assist/analyze", range="30d").text
    html = post(logged_in, "/policy/assist/request", range="30d", text="HR 폴더는 건드리면 안 돼요", state=state_in(first)).text
    rec, ask = html.index('id="pa-table"'), html.index('id="pa-ask"')
    assert rec < ask   # 기록 카드가 위
    record, sentence = html[rec:ask], html[ask:html.index("</section>", html.index('id="pa-g2"'))]
    assert "gw/send_gmail_message" in record and "HR 폴더 금지" not in record
    assert sentence.index('name="text"') < sentence.index("HR 폴더 금지")   # 입력칸 → 그 결과
    assert html.count("제안이 지나는 순서") == 1 and html.count('formaction="/policy/assist/reset"') == 1


def test_newest_sentence_group_comes_first(logged_in, rows, policy, answers):
    """방금 넣은 문장의 결과가 입력칸 바로 아래. 빼기 번호는 쌓인 순서 그대로."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    other = {**HR, "title": "급여 폴더 금지",
             "changes": {"resource_policy": env({"deny_resources": [{"entity": "folder", "id_pattern": "pay/*"}]})}}
    answers[0].extend([{"proposals": [HR]}, {"proposals": [other]}])
    first = post(logged_in, "/policy/assist/request", range="30d", text="HR").text
    html = post(logged_in, "/policy/assist/request", range="30d", text="pay 폴더 금지", state=state_in(first)).text
    assert html.index('id="pa-g2"') < html.index('id="pa-g1"')
    newest = html[html.index('id="pa-g2"'):html.index('id="pa-g1"')]
    assert "급여 폴더 금지" in newest and 'name="group" value="1"' in newest
    assert 'id="pa-table"' not in html   # 기록 분석을 안 했으면 기록 카드가 없다
    assert html.count("제안이 지나는 순서") == 1 and html.count('formaction="/policy/assist/reset"') == 1


# ---------- 12-02: 목록 항목 하나씩 고르기 ----------

TWO = {"id": "q", "title": "협력사 등록", "evidence": ["Q1"], "reason": "r",
       "changes": {"destination_policy": env({"allow": ["sookmyung.ac.kr", "gmail.com"]})}}


def test_card_has_one_check_per_added_entry(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [TWO]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="둘 다 등록해 줘").text
    card = _card(html, "q")
    items = re.findall(r'name="item" value="([^"]+)"[^>]*disabled', card)   # 카드를 담기 전에는 잠김
    assert len(items) == 2 and "sookmyung.ac.kr" in card and "gmail.com" in card


def test_draft_uses_only_checked_entries(logged_in, rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [TWO]})
    html = post(logged_in, "/policy/assist/request", range="30d", text="둘 다 등록해 줘").text
    card = _card(html, "q")
    pick = re.search(r'name="pick" value="([^"]+)"', card).group(1)
    first, second = re.findall(r'name="item" value="([^"]+)"', card)
    page = post(logged_in, "/policy/assist/draft", range="30d", state=state_in(html), pick=pick, item=first).text
    config = json.loads(_html.unescape(re.search(r'name="config" value="([^"]*)"', page).group(1)))
    assert config["policy"]["destination_policy"]["value"]["allow"] == ["sookmyung.ac.kr"]
    card = _card(page, "q")   # 체크가 그대로 남는다
    assert re.search(rf'value="{re.escape(first)}"[^>]*checked', card) and not re.search(rf'value="{re.escape(second)}"[^>]*checked', card)


def test_card_says_how_many_rejected_calls_it_would_block(logged_in, rows, policy, answers):
    """12-02 "의미 있는 제안": 직원이 거부한 호출을 앞으로 막는 제안은 그 수를 보여 준다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw"), esc("DENY", domains=["evil.test"], classes=["EXTERNAL"])]
    answers[0].append({"proposals": [{"id": "p1", "title": "evil.test 금지", "evidence": ["T1"], "reason": "r",
                                      "changes": {"destination_policy": env({"deny": ["evil.test"]})}}]})
    html = analyze(logged_in, answers).text
    assert "직원이 거부한 호출 1건을 막아요" in _card(html, "p1") and "바꾸는 게 많은 제안부터" in html
