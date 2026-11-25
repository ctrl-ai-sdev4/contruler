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
