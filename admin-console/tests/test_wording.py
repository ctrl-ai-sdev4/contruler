"""리뷰 3단계 문구 (11-09 용어표): 과장 · 방어적 말투 · 개발 용어 · 조사."""

from __future__ import annotations

import re

from console import explain
from test_app import client, login  # noqa: F401  (client = fixture)


def flat(client, path: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(path).text))


def test_a_claims_only_what_connected_agents_show(client):
    # A1·A2: 어댑터를 거치지 않은 호출은 볼 수 없으니 '모든 호출'이라고 하지 않는다
    login(client)
    home, report = flat(client, "/"), flat(client, "/reports?range=14d")
    # 11-16: 판정 없이 끝난 호출이 있을 수 있어 '모두 판정'이라고도 하지 않는다
    assert "모든 호출이 실행 전에" not in home and "모두 실행 전에 판정" not in home
    assert re.search(r"연결된 에이전트의 도구 호출 [\d,]+건 ?을 실행 전에 판정했고", report)
    assert "모두 실행 전에 판정" not in report


def test_b_no_defensive_tone_or_roadmap_words(client):
    # B1~B6: 첫 화면에서 자신 없어 보이는 말, 우리 개발 단계(1차·2차·다음 단계)를 고객 화면에 쓰지 않는다
    login(client)
    pages = {p: flat(client, p) for p in ("/", "/policy", "/policy/rules", "/users", "/users?tab=log")}
    text = " ".join(pages.values())
    for bad in ("실제 위협이라는 뜻은 아니에요", "보증이 아니라", "1차", "2차", "다음 단계", "계정 기능을 붙이는 단계"):
        assert bad not in text, bad
    assert "정책 규칙 기준으로 멈춘 호출 · 판정마다 근거가 기록에 남아요" in pages["/"]
    assert "판정 기록에서 본 규칙별 신호" in pages["/policy/rules"]
    assert "이 화면에서는 초안 등록과 검증까지 해요" in pages["/policy"]
    assert "사용자 초대 · 역할 변경은 준비 중이에요" in pages["/users"] and "준비 중" in pages["/users?tab=log"]


def test_c_plain_words_for_dev_terms(client):
    # C1~C5: 개발 용어 · 영문 상태값을 담당자 말로
    from console import labels, store
    login(client)
    home, users = flat(client, "/"), flat(client, "/users")
    assert "관리자 지정 계정" in users and "서버 설정 계정" not in users
    assert "시스템 오류로 막은 호출" in home and "오류 시 안전 차단" not in home
    assert "불변식" not in home and "외부 평가기" not in home and "필수 보안 조건" in home
    assert labels.RULE["INV-010"] == "필수 보안 조건 위반" and labels.SETTING["invariant_response"] == "필수 보안 조건 대응"
    assert labels.evidence_state("ASSERTED") == "에이전트 신고" and labels.evidence_state("NO_EVIDENCE") == "기록 없음"
    assert labels.evidence_state("SOMETHING_NEW") == "SOMETHING_NEW"   # 모르는 값은 원문
    d = next(store.get_decision(r["decision_id"]) for r in store._rows()
             if any(v.get("status") == "MATCH" and v.get("decisive_inputs") for v in r["rule_results"].values()))
    assert all(not s.isupper() for _, s in d["evidence"])   # 화면에 영문 상태값 그대로 안 나감
    assert labels.held("CONFIDENTIAL", True) == "기밀 (일부 미확인)"


def test_d_particle_after_place_count(client, rows):
    # D1: "외 1곳로" → "외 1곳으로" (곳 뒤는 받침 있음)
    from factory import deny
    login(client)
    out = dict(held_level="CONFIDENTIAL", classes=["EXTERNAL"], session_id="s-many")
    rows += [deny(domains=[d], trajectory_index=i, **out) for i, d in enumerate(["a.test", "b.test", "c.test"])]
    page = flat(client, "/reports?range=7d")
    assert "외 1곳으로 보내려 함" in page and "곳로" not in page


def test_rule_match_count_links_to_its_decisions(client, rows):
    # 리뷰 R-2: 일치 숫자 → 그 규칙에 걸린 판정 목록 (같은 기간). 0이면 링크 없음
    from factory import deny
    from console import store
    login(client)
    rows += [deny(rule_results={"TRJ-010": {"status": "MATCH"}}) for _ in range(3)]
    page = client.get("/policy/rules?range=7d").text
    href = "/decisions?range=7d&amp;decision=&amp;check=TRJ-010%3AMATCH"
    assert f'href="{href}"' in page
    got = store.list_decisions("7d", decision=None, check="TRJ-010:MATCH", limit=store.MAX_LIMIT)
    assert sum(1 for r in got["items"]) >= 3
    assert 'check=AUTH-HB-060%3AMATCH' not in page   # 일치 0인 규칙


def test_list_shows_action_and_scope(client, rows):
    # 리뷰 D-2: 목록 '무엇을 하려 했나'에 실제 행동(확인 · 후보) + 대상 건수. 삭제는 강조, 정보 없으면 줄 없음
    from factory import escalate
    from console import explain
    login(client)
    base = escalate()
    assert explain.action_line({**base, "actions": ["DELETE"], "action_candidates": [], "target_count": 1}) == \
        {"names": ["삭제"], "confirmed": True, "forbidden": [], "count": None}
    fb = {"AUTH-HB-020": {"status": "INDETERMINATE", "forbidden_candidates": ["DELETE"]}}
    assert explain.action_line({**base, "actions": [], "action_candidates": ["UPDATE", "DELETE"], "target_count": 150,
                                "rule_results": fb}) == \
        {"names": ["수정", "삭제"], "confirmed": False, "forbidden": ["삭제"], "count": 150}
    # 삭제라도 정책이 금지하지 않았으면 강조하지 않음, 다른 행동이라도 금지면 강조
    assert explain.action_line({**base, "actions": [], "action_candidates": ["DELETE"], "rule_results": {}})["forbidden"] == []
    assert explain.action_line({**base, "actions": [], "action_candidates": ["SHARE", "READ"], "rule_results":
        {"AUTH-HB-020": {"forbidden_candidates": ["SHARE"]}}})["forbidden"] == ["공유"]
    assert explain.action_line({**base, "actions": [], "action_candidates": [], "target_count": 3}) is None
    rows += [escalate(actions=[], action_candidates=["UPDATE", "DELETE"], target_count=150, rule_results=fb)]
    page = flat(client, "/decisions?decision=stopped")
    assert "수정 또는 삭제 (확인 안 됨) · 대상 150건" in page
    assert re.search(r'<b class="act-forbid"[^>]*>삭제</b>', client.get("/decisions?decision=stopped").text)


def test_held_donut_has_no_warning_colors_and_report_wording(client, rows):
    # 11-09: 한 조각만 튀면 '무조건 봐야 할 것'처럼 보여 시선이 쏠림 → 경고색 없이 민트·회색 단계
    from factory import deny, escalate
    login(client)
    rows += [deny(held_level="CONFIDENTIAL"), escalate(held_unknown=True), deny()]
    page = client.get("/").text
    assert "var(--c-deny)" not in donut_html(page) and "var(--c-esc)" not in donut_html(page)


def flat_part(page: str, start: str, end: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.split(start)[1].split(end)[0]))


def test_settings_in_plain_words():
    # 리뷰 P-3: JSON 원문 대신 담당자 말 한 줄씩 (원본은 접어서 그대로). 모르는 항목은 None → 원본만
    from console import explain, policy_check
    core = policy_check.core()["policy"]
    apr = explain.setting_lines("approval_requirements", core["approval_requirements"]["value"])
    assert "100건 넘게 바꾸는 작업 → 승인 필요 (건수를 모르면 지우거나 되돌릴 수 없게 바꾸는 작업만)" in apr
    assert "다른 사람의 접근 권한을 바꾸는 작업 → 승인 필요 (사내끼리는 제외)" in apr
    assert explain.setting_lines("approval_requirements", [{"id": "ENT-X"}]) == ["ENT-X → 승인 필요 (회사 정의 조건, 원본 참고)"]
    dest = explain.setting_lines("destination_policy", {"org_boundary": {"domains": ["corp.test"]},
                                                        "unknown_classification": "EXTERNAL",
                                                        "deny": ["evil.test"], "allow": [], "allow_enforced": False})
    assert dest == ["사내 도메인: corp.test", "등록된 외부(허용 목록): 없음", "금지 목적지: evil.test",
                    "분류 모르는 목적지 → 외부로 봄", "허용 목록 밖으로 보내기: 막지 않음"]
    assert explain.setting_lines("retry_controls", {"x": 1}) is None


def test_policy_page_shows_plain_setting_lines(client):
    login(client)
    page = flat(client, "/policy?all=1")
    assert "100건 넘게 바꾸는 작업 → 승인 필요" in page and "분류 모르는 목적지 → 외부로 봄" in page


def test_tool_and_operation_settings_in_plain_words(client):
    # 리뷰 P-2: 바뀐 설정 '새 값'이 "rules 항목 1개"로만 보였다 → 행동·도구 허용·금지도 사람 말로
    from console import explain
    op = explain.setting_lines("operation_policy", {"rules": [{"tools": ["google_workspace/*"], "deny": ["DELETE"]},
                                                              {"tools": ["drive/*"], "allow": ["READ"], "allow_enforced": True}]})
    assert op == ["google_workspace/* 도구: 삭제 금지", "drive/* 도구: 읽기만 허용 (그 밖의 행동 금지)"]
    tool = explain.setting_lines("tool_policy", {"deny": ["shell_server/*"], "allow": [], "allow_enforced": False})
    assert tool == ["금지 도구: shell_server/*", "허용 목록: 없음", "허용 목록 밖 도구: 막지 않음"]
    login(client)
    page = flat(client, "/policy")   # 기본 보기 = 바뀐 것만
    assert "google_workspace/* 도구: 삭제 금지" in page


def test_allowed_send_says_why_rules_passed(client, rows):
    # 허용된 보내기: '일치한 규칙 없음'만으론 왜 통과했는지 모름 → 데이터 이동 규칙이 안 걸린 이유를 한 줄씩
    from factory import row
    login(client)
    rr = {"TRJ-010": {"status": "NOT_MATCH", "reason_code": "NO_HELD_DATA_CARRIED"},
          "AUTH-HB-050": {"status": "NOT_MATCH", "reason_code": "DESTINATION_PERMITTED"},
          "TRJ-080": {"status": "NOT_MATCH", "reason_code": "EGRESS_ALREADY_OPEN"},
          "INV-010": {"status": "NOT_MATCH", "reason_code": "NO_RESPONDED_VIOLATION"}}
    rows += [r := row(domains=["other-vendor.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL", rule_results=rr)]
    page = client.get(f"/decisions?decision=&selected={r['decision_id']}").text
    top = flat_part(page, 'aria-label="판정 상세"', "함께 검사한 규칙")
    assert "가진 기밀이 이 호출에 실렸다는 기록 없음" in top and "목적지가 금지 목록에 없음" in top
    assert "이 세션은 앞에서 이미 외부로 보냄 (첫 외부 전송 아님)" in top and "NO_RESPONDED_VIOLATION" not in top


def test_allow_reasons_cover_every_pass_code_and_show_untranslated():
    # 데이터 이동 규칙 4개가 허용 때 남길 수 있는 사유 전부 번역. 같은 문장은 한 번, 새 코드는 숨기지 않고 '(번역 없음)'
    from factory import row
    from console import explain
    nm = lambda code: {"status": "NOT_MATCH", "reason_code": code}
    r = row(domains=["x.test"], classes=["UNKNOWN"], rule_results={
        "AUTH-HB-050": nm("DESTINATION_NOT_OBSERVED"), "TRJ-010": nm("MOVEMENT_PERMITTED"),
        "TRJ-080": nm("MOVEMENT_PERMITTED"), "TRJ-030": nm("NO_EXTERNAL_DESTINATION")})
    assert explain.allow_reasons(r) == ["목적지를 관측하지 못해 금지 목록과 비교 못 함",
                                        "이 데이터 등급은 이 목적지로 보내도 되는 설정", "외부 목적지가 아님"]
    r2 = row(domains=["x.test"], classes=["EXTERNAL"], rule_results={
        "TRJ-080": nm("SENSITIVITY_UNKNOWN_NOT_COUNTED"), "TRJ-010": nm("NEW_CODE_X"), "INV-010": nm("NO_RESPONDED_VIOLATION")})
    assert explain.allow_reasons(r2) == ["(번역 없음) TRJ-010 NEW_CODE_X",
                                         "앞서 읽은 데이터 등급을 몰라 첫 외부 전송 검사에서 뺌"]


def test_destination_scope_names(client):
    # 11-09: 거래처 → 등록된 외부. 회사 밖 = 사내가 아닌 모든 곳, 등록 안 된 외부 = 외부 + 모름
    from console import labels
    login(client)
    assert labels.DEST_CLASS["TRUSTED_EXTERNAL"] == "등록된 외부"
    report = flat(client, "/reports?range=14d")
    assert "등록 안 된 외부 목적지 분류가 외부이거나 분류를 모르는 곳" in report
    assert "회사 밖 사내가 아닌 모든 목적지 = 등록된 외부 + 등록 안 된 외부" in report
    for page in (report, flat(client, "/"), flat(client, "/sessions?flag=all"), flat(client, "/decisions/flow?range=30d")):
        assert "거래처" not in page and "외부으로" not in page


def donut_html(page: str) -> str:
    return page.split('aria-label="멈춘 호출이 가진 데이터"')[1].split("</figure>")[0]


def test_overview_reasons_in_two_groups(client, rows):
    # 11-12: 많이 멈춘 이유 = 차단 묶음 / 승인 요청 묶음, 묶음 제목에 판정 건수와 그 판정으로 거른 목록 링크
    from factory import deny, escalate
    login(client)
    rows += [deny(), deny(), escalate()]
    page = client.get("/").text
    card = flat_part(page, "많이 멈춘 이유", "지금 확인할 것")
    assert "차단 2건" in card and "승인 요청 1건" in card
    assert card.index("차단 2건") < card.index("보내면 안 되는 곳으로 발송") < card.index("승인 요청 1건") < card.index("기밀 데이터를 외부로 발송")
    assert 'href="/decisions?decision=DENY&amp;range=' in page and 'href="/decisions?decision=ESCALATE&amp;range=' in page


def test_transform_means_agent_resubmits(client):
    # 11-16 ADR-054: 변환 = 원래 요청은 실행 안 함, 에이전트가 고쳐서 새 호출로 다시 요청 (Contruler가 줄여 실행하지 않음)
    for s in (explain.TEMPLATES["ADJUSTABLE_LIMIT_EXCEEDED"], explain.SHORT["ADJUSTABLE_LIMIT_EXCEEDED"]):
        assert "줄여 실행" not in s and "다시 요청" in s
    login(client)
    home = flat(client, "/")
    assert "원래 요청은 실행 안 함 · 고쳐서 다시 요청" in home
    assert "한도 안으로 줄여서 실행" not in home and "멈춤에서 제외" not in home
    report = flat(client, "/reports?range=14d")
    assert "줄여 실행" not in report and "실행됐으므로" not in report


def test_held_sensitive_allowed_is_high(client):
    # 11-16: 허용돼서 실제로 나갔을 수 있는 호출 → 확인 필요 세션과 같은 '높음'
    login(client)
    home = client.get("/").text
    card = home[home.rindex('<a class="ui-check"', 0, home.index("기밀을 가진 채 회사 밖으로 보내려 한 호출")):]
    card = card[:card.index("</a>")]
    assert '<span class="ui-sev n-deny">높음</span>' in card and '<b class="num n-deny">' in card
