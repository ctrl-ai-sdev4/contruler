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


def test_db_apply_notice_sits_in_card_footer(client, rows, policy, monkeypatch):
    from console import app as app_module
    login(client)
    policy([], [])
    monkeypatch.setattr(app_module, "database", SimpleNamespace(enabled=lambda: True, company=lambda: "t"))
    page = client.get("/policy").text
    assert re.search(r'<p class="pc-foot">적용 기능은 Contruler의 DB 정책 연결을 확인한 뒤 활성화합니다', page)


def test_session_steps_have_column_names(client, rows):
    # 11-16: '기밀 · 미수집' 칸이 무엇인지 목록 위에 열 이름 (좁은 화면은 칸이 숨어 이름도 숨김)
    login(client)
    rows.append(r := row("ALLOW", execution="EXECUTED"))
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    th = re.search(r'<div class="ss-st ss-th"[^>]*>([\s\S]*?)</div>', page)
    assert th and re.findall(r"<span[^>]*>([^<]*)</span>", th.group(1)) == ["", "시각", "호출", "가진 데이터", "판정"]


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


def test_version_table_folds_old_previous_versions(client, rows, policy):
    from factory import apply, version
    login(client)
    policy([version(n, f"ent-{n}") for n in range(1, 6)], [apply(n, n, n) for n in range(1, 6)])   # 이전 4개
    page = client.get("/policy").text
    shown, old = page.split('<tbody class="pc-old" id="pc-old" hidden>')
    assert "ent-4" in shown and "ent-3" in shown and "ent-2" in old.split("</tbody>")[0] and "ent-1" in old.split("</tbody>")[0]
    assert "이전 버전 2개 더 보기" in page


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
    assert "설정 없이 동작하는 기본 보호" in card and "회사가 정한 금지선 0 / 7" in card
