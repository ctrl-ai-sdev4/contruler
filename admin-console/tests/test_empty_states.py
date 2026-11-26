"""11-16 빈 DB에서도 화면 모양 유지 + 세션 목록 사용자 응답 표시 (판정 목록과 같은 모양)."""

import re
from types import SimpleNamespace

from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def step_answer(client, r):
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    li = re.search(r'<li class="ss-st[\s\S]*?</li>', page).group(0)
    m = re.search(r'<span class="ua ([^"]+)">([^<]*)</span>', li)
    return m and (m.group(1), m.group(2))


def test_session_step_shows_answer_like_decision_list(client, rows):
    login(client)
    cases = [(row("ESCALATE", execution="EXECUTED", user_decision="ALLOW"), ("ALLOW", "사용자 승인됨")),
             (row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"), ("DENY", "사용자 거부됨")),
             (row("ESCALATE", execution="NOT_EXECUTED"), ("none", "사용자 응답 기록 없음")),   # DB 모드: 봐야 할 상태
             (row("ESCALATE"), None),                                               # 파일 모드: 기록 자체가 없음
             (row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"), None)]
    rows.extend(r for r, _ in cases)
    assert [step_answer(client, r) for r, _ in cases] == [w for _, w in cases]


def test_decision_list_marks_missing_answer_only_in_db_mode(client, rows):
    login(client)
    rows.extend([db := row("ESCALATE", execution="NOT_EXECUTED"), file := row("ESCALATE")])
    page = client.get("/decisions?decision=all").text
    marks = {m[1]: m[2] for tr in page.split("<tr ")
             if (m := re.search(r'selected=([^"&]+)[\s\S]*?<span class="ua ([^"]+)">', tr))}
    assert marks.get(db["decision_id"]) == "none" and file["decision_id"] not in marks


def test_policy_without_active_version_is_quiet_line(client, rows, policy):
    login(client)
    policy([], [])
    page = client.get("/policy").text
    assert '<b class="pc-n">없음</b>' not in page
    assert '<div class="pc-none-v">적용된 버전 없음</div>' in page


def test_policy_history_takes_full_width_without_settings(client, rows, policy):
    login(client)
    policy([], [])
    assert '<div class="pc-bottom solo">' in client.get("/policy").text


def test_db_footer_speaks_plainly(client, rows, policy, monkeypatch):
    # 11-25 리뷰: 'PD context'·'Task' 같은 개발자 말 대신 한 문장. 적용 꺼짐 안내는 단계 띠 4칸에 한 번만
    from console import app as app_module
    login(client)
    policy([], [])
    monkeypatch.setattr(app_module, "database", SimpleNamespace(enabled=lambda: True, company=lambda: "t"))
    page = client.get("/policy").text
    assert '<p class="pc-foot">적용하면 그 뒤에 시작하는 판정부터 새 정책을 써요' in page
    assert "PD context" not in page and "Task" not in page and page.count("적용 기능이 꺼져 있어요") == 1


def test_session_steps_have_column_names(client, rows):
    # 11-16: '기밀 · 미수집' 칸이 무엇인지 목록 위에 열 이름 (좁은 화면은 칸이 숨어 이름도 숨김)
    login(client)
    rows.append(r := row("ALLOW", execution="EXECUTED"))
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    th = re.search(r'<div class="ss-st ss-th"[^>]*>([\s\S]*?)</div>', page)
    assert th and re.findall(r"<span[^>]*>([^<]*)</span>", th.group(1)) == ["", "시각", "호출", "실린 자료", "가진 데이터", "판정"]


def test_policy_history_folds_after_three(client, rows, policy):
    # 11-25 목업: 적용 기록은 최근 3개만, 나머지는 접어서 화면이 계속 길어지지 않게
    from factory import apply, version
    login(client)
    policy([version(n, f"ent-{n}") for n in (1, 2, 3)], [apply(n, n, n) for n in (1, 2, 3)])   # 기록 6개
    hist = client.get("/policy").text.split('aria-label="적용 기록"')[1]
    shown, folded = hist.split('<details class="pc-more">')
    assert shown.count("<li") == 3 and "이전 기록 3개 더 보기" in folded and folded.count("<li") == 3


def test_policy_history_not_folded_when_short(client, rows, policy):
    from factory import apply, version
    login(client)
    policy([version(1, "ent-1")], [apply(1, 1, 1)])
    assert 'class="pc-more"' not in client.get("/policy").text


def _version_rows(page):
    table = page.split('class="pc-tb pc-vers"')[1].split("</table>")[0]
    return re.findall(r'<a class="rowlink pc-vn"[^>]*>([^<]+)</a>|<tr class="pc-gh"><td colspan="6">([^<]+)</td>', table)


def test_version_table_groups_active_drafts_then_previous(client, rows, policy):
    # 11-25 목업: 번호 순이면 적용 중이 묻힘 → 적용 중 · 초안(최근 등록부터) · 이전(최근 적용부터)
    from factory import apply, version
    login(client)
    policy([version(n, f"ent-{n}") for n in range(1, 6)], [apply(1, 1, 1), apply(2, 3, 2), apply(3, 2, 3)])
    names = [a or b.strip() for a, b in _version_rows(client.get("/policy").text)]
    assert names == ["ent-2", "초안 2", "ent-5", "ent-4", "이전 2", "ent-3", "ent-1"]


def test_version_table_keeps_six_rows_and_links_full_list(client, rows, policy):
    # 11-25: 버전이 쌓여도 기본 표는 적용 중 1 + 초안 3 + 이전 2. 나머지는 '전체 버전' 목록으로
    from factory import apply, version
    login(client)
    policy([version(n, f"ent-{n}") for n in range(1, 11)], [apply(n, n, n) for n in range(1, 6)])   # 이전 4 · 초안 5
    page = client.get("/policy").text
    names = [a or b.strip() for a, b in _version_rows(page)]
    assert names == ["ent-5", "초안 5", "ent-10", "ent-9", "ent-8", "이전 4", "ent-4", "ent-3"]
    assert 'href="?vers=all#versions"' in page and "전체 버전 10개 보기" in page


def test_stale_draft_leaves_default_table_and_is_marked_in_full_list(client, rows, policy):
    # 지금 적용 중인 버전보다 먼저 만든 초안 = 지난 기준. 기본 표·단계 띠의 '적용 대기'에서 빠짐
    from factory import apply, version
    login(client)
    policy([version(1, "ent-1"), version(2, "ent-2"), version(3, "ent-3")], [apply(1, 1, 1), apply(2, 3, 5)])
    page = client.get("/policy").text
    assert [a or b.strip() for a, b in _version_rows(page)] == ["ent-3", "이전 1", "ent-1"]
    assert "ent-2 적용 대기" not in _band(page)
    full = client.get("/policy?vers=all").text
    row = full.split('id="ver-2"')[1].split("</tr>")[0]
    assert "지난 기준" in row


def test_full_version_list_filters_and_pages(client, rows, policy):
    from factory import apply, version
    login(client)
    policy([version(n, f"ent-{n}") for n in range(1, 26)], [apply(1, 1, 1)])   # 적용 중 1 · 초안 24
    page = client.get("/policy?vers=all").text
    names = [a for a, _ in _version_rows(page) if a]
    assert names == [f"ent-{n}" for n in range(25, 5, -1)]   # 20개씩, 최근 번호부터
    assert "1 / 2" in page and 'href="?vers=all&amp;page=2#versions"' in page
    assert [a for a, _ in _version_rows(client.get("/policy?vers=all&page=2").text) if a] == [f"ent-{n}" for n in range(5, 0, -1)]
    assert "ent-1" not in [a for a, _ in _version_rows(client.get("/policy?vers=draft").text) if a]
    assert [a for a, _ in _version_rows(client.get("/policy?vers=previous").text) if a] == []
    assert client.get("/policy?vers=nope").status_code == 404


def test_version_memo_lists_changed_setting_names(client, rows, policy):
    from factory import version
    login(client)
    policy([version(1, "ent-1", tool_policy={"status": "AVAILABLE", "source": "enterprise", "value": {"deny": ["x/*"]}})], [])
    row = client.get("/policy").text.split('data-href="/policy?v=1#settings"')[1].split("</tr>")[0]
    assert "바뀐 설정: 도구 허용·금지" in row


def test_version_rows_open_comparison_against_active(client, rows, policy):
    from factory import apply, version
    login(client)
    tool = {"status": "AVAILABLE", "source": "enterprise", "value": {"deny": ["x/*"]}}
    policy([version(1, "ent-1"), version(2, "ent-2", tool_policy=tool)], [apply(1, 1, 1)])
    page = client.get("/policy").text
    cmp = page.split('<tr class="pc-cmp" id="cmp-2" hidden>')[1].split("</tr>")[0]
    assert "적용하면 지금(ent-1)과 달라지는 설정 1개" in cmp and "도구 허용·금지" in cmp and "새로 설정" in cmp
    assert 'id="cmp-1"' not in page   # 적용 중 줄은 비교할 게 없음
    assert 'aria-controls="cmp-2"' in page and ">지금과 비교</button>" in page   # 파일 모드: 적용 버튼 없음


def test_comparison_warns_when_draft_removes_protection(client, rows, policy):
    # 11-25 리뷰: 설정을 지워 규칙이 멈추는 변경은 일반 '변경'과 다르게 + 적용 전 한 줄 경고
    from factory import apply, version
    login(client)
    tool = {"status": "AVAILABLE", "source": "enterprise", "value": {"deny": ["x/*"]}}
    policy([version(1, "ent-1", tool_policy=tool), version(2, "ent-2")], [apply(1, 1, 1)])
    page = client.get("/policy").text
    cmp = page.split('<tr class="pc-cmp" id="cmp-2" hidden>')[1].split("</tr>")[0]
    assert "보호 해제" in cmp and "적용하면 보호가 빠지는 설정 1개: 도구 허용·금지" in cmp
    row = client.get("/policy?v=2").text.split('id="set-tool_policy"')[1].split("</tr>")[0]
    assert 'pc-pill off">보호 해제' in row and "설정 없음" in row


def test_apply_form_moves_into_version_row(client, rows, policy, monkeypatch):
    from factory import apply, version
    from console import app as app_module
    login(client)
    policy([version(1, "ent-1"), version(2, "ent-2"), version(3, "ent-3")], [apply(7, 1, 1), apply(8, 2, 2)])
    monkeypatch.setattr(app_module, "database", SimpleNamespace(enabled=lambda: True, company=lambda: "t"))
    monkeypatch.setenv("CONSOLE_POLICY_APPLY_ENABLED", "1")
    page = client.get("/policy").text
    assert "<select" not in page.split('class="pc-tb pc-vers"')[1].split('class="pc-bottom')[0]   # 아래 버전 고르기 폼은 없어짐
    draft = page.split('id="cmp-3"')[1].split("</tr>")[0]
    assert '<input type="hidden" name="version_no" value="3">' in draft and 'name="expected_apply_id" value="8"' in draft
    assert "ent-2 → ent-3로 적용" in draft and ">적용</button>" in page and ">되돌리기</button>" in page


def test_active_card_explains_three_outcomes_without_policy(client, rows, policy):
    login(client)
    policy([], [])
    card = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy").text.split('aria-label="지금 적용 중"')[1].split("</section>")[0]))
    assert "기본 정책만 · 회사 설정 0개" in card
    assert "허용" in card and "승인 요청" in card and "차단" in card
    assert "설정 없이 동작하는 기본 보호 11개" in card and "회사가 정한 금지선 0 / 5" in card
    # 11-25 피드백: 결과를 합치는 순서, 회사 정책은 자동으로 만들어지지 않음
    assert "가장 센 결과를 따라요" in card and "자동으로 만들어지지 않고" in card


def _rule_rows(page):
    return re.findall(r'<details class="pr-more">\s*<summary>(.*?)</summary>(.*?)</details>', page, re.S)


def test_rule_status_shows_short_reason_and_adjust_link(client, rows):
    # 11-25: 접힌 줄에도 이유 한 줄 (배지만으로는 뭔 소리인지 모름). 펼치면 조정하는 설정으로 바로
    from factory import row
    login(client)
    rows += [row(rule_results={"TRJ-020": {"status": "INDETERMINATE"}}) for _ in range(6)]
    page = client.get("/policy/rules").text
    folds = _rule_rows(page)
    assert len(folds) == 19 and all('class="pr-short"' in s for s, _ in folds)
    flat = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))
    assert any("판단 보류 6건" in flat(s) for s, _ in folds)   # 빠진 입력 기록이 없으면 건수
    assert any("privilege_policy 설정 없음" in flat(s) for s, _ in folds)   # 키 이름은 그대로 (11-25 사용자)
    assert re.search(r'href="/policy\?all=1#set-external_content_controls"[^>]*>조정하는 설정 보기 →', page)


def test_rule_status_cards_name_rules_in_that_state(client, rows):
    from factory import row
    login(client)
    rows += [row(rule_results={"TRJ-020": {"status": "INDETERMINATE"}}) for _ in range(6)]
    card = client.get("/policy/rules").text.split('class="pr-card k-esc')[1].split("</a>")[0]   # 판단 보류 많음
    assert "외부 내용으로 실행·변경" in card


def test_settings_rows_are_link_targets(client):
    login(client)
    assert '<tr id="set-destination_policy">' in client.get("/policy?all=1").text


def test_indeterminate_short_reason_names_missing_input(client, rows):
    from factory import row
    login(client)
    miss = {"status": "INDETERMINATE", "missing_inputs": ["pei.evidence_view.observed.destination"]}
    rows += [row(rule_results={"TRJ-020": miss}) for _ in range(6)]
    summaries = [re.sub(r"<[^>]+>", " ", s) for s, _ in _rule_rows(client.get("/policy/rules").text)]
    assert any("목적지 값이 자주 빠짐" in s for s in summaries)


def test_decision_rule_names_link_to_rule_status(client):
    # 11-25: 판정 상세의 규칙 이름 → 규칙 상태의 그 줄 (뜻·조정하는 설정을 거기서). 설명 문구는 아직 안 넣음
    login(client)
    page = client.get("/decisions?range=30d&decision=DENY").text
    sel = re.search(r'selected=([^"&]+)"', page).group(1)
    detail = client.get("/decisions?range=30d&decision=DENY&selected=" + sel).text
    links = re.findall(r'<a class="rk-n" href="/policy/rules#rule-([A-Z0-9-]+)">', detail)
    assert links
    rules = client.get("/policy/rules").text
    assert all(f'<tr id="rule-{rid}">' in rules for rid in links)


def _band(page):
    return page.split('aria-label="정책을 설정하는 순서"')[1].split("</ol>")[0]


def test_step_band_starts_at_writing_without_draft(client, rows, policy):
    from factory import apply, version
    login(client)
    policy([version(1, "ent-1")], [apply(1, 1, 1)])
    band = _band(client.get("/policy").text)
    assert band.split('<li class="cur">')[1].startswith("<b>1 작성</b>")
    assert 'href="/policy?new=1" data-open-draft' in band and "ent-2로 보관" in band


def test_step_band_points_to_apply_when_draft_waits(client, rows, policy):
    from factory import apply, version
    login(client)
    policy([version(1, "ent-1"), version(2, "ent-2")], [apply(1, 1, 1)])
    page = client.get("/policy").text
    band = _band(page)
    assert band.split('<li class="cur">')[1].startswith("<b>4 적용</b>") and "ent-2 적용 대기" in band
    assert '<tr id="ver-2"' in page   # 적용 링크는 적용 가능 모드에서만 (test_step_band_apply_cell_matches_apply_mode)
    assert 'class="pc-draft"' not in page   # 노란 초안 띠는 단계 띠로 합침


def test_step_band_apply_cell_matches_apply_mode(client, rows, policy, monkeypatch):
    # 적용 버튼은 DB 모드 + CONSOLE_POLICY_APPLY_ENABLED=1에서만. 그 밖에는 '버전 줄에서 적용'이라고 안내하지 않는다
    from factory import apply, version
    from console import app as app_module
    login(client)
    policy([version(1, "ent-1"), version(2, "ent-2")], [apply(1, 1, 1)])
    band = _band(client.get("/policy").text)
    assert "버전 줄에서 적용" not in band and "적용은 배포 때 반영" in band
    monkeypatch.setattr(app_module, "database", SimpleNamespace(enabled=lambda: True, company=lambda: "t"))
    assert "적용 기능이 꺼져 있어요" in _band(client.get("/policy").text)
    monkeypatch.setenv("CONSOLE_POLICY_APPLY_ENABLED", "1")
    assert 'href="#ver-2">버전 줄에서 적용 →' in _band(client.get("/policy").text)


def test_step_band_cells_have_at_most_one_link_and_empty_text_names_real_button(client, rows, policy):
    # 11-25 리뷰: 링크가 칸마다 다르게 쌓여 줄이 어긋남. 칸당 0~1개 (JSON 양식은 모달 JSON 탭에)
    login(client)
    policy([], [])
    page = client.get("/policy").text
    assert all(cell.count("<a ") <= 1 for cell in _band(page).split("<li")[1:])
    assert "새 초안 올리기" not in page and '"새 초안 만들기"로 시작하세요' in page
