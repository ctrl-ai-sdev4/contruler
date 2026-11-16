"""3단계 (11-13): 실제 실행 여부 = audit.runtime_status.execution (evaluation_id로 판정에 붙음).
값: EXECUTED · NOT_EXECUTED · EXECUTION_UNKNOWN · 없음(결과 미보고). 파일 모드는 실행 기록 자체가 없다 → 화면 숨김."""

from console import store

def test_file_rows_are_not_tracked():
    got = store._clean([{"session_id": "s-1"}])[0]
    assert got["execution_tracked"] is False and got["execution"] is None


def test_db_rows_are_tracked_even_when_unreported():
    got = store._clean([{"session_id": "s-1", "execution": None}, {"session_id": "s-2", "execution": "EXECUTED"}])
    assert [(g["execution_tracked"], g["execution"]) for g in got] == [(True, None), (True, "EXECUTED")]


# ---- 3-2 판정 상세 '실제 실행' 한 줄 (짧은 설명 없음, 11-13)
import re  # noqa: E402

from factory import row  # noqa: E402
from test_app import client, login  # noqa: E402,F401  (client는 fixture)


def detail_line(client, r):
    page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    m = re.search(r"<dt>실제 실행</dt><dd>([\s\S]*?)</dd>", page)
    return m and re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()


def test_detail_shows_execution_words(client, rows):
    login(client)
    cases = [(row("ALLOW", execution="EXECUTED"), "실행됨"),
             (row("ALLOW", execution="EXECUTION_UNKNOWN"), "실행 결과를 확인하지 못함"),
             (row("ALLOW", execution=None), "결과 미보고"),
             (row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"), "실행 안 됨")]
    rows.extend(r for r, _ in cases)
    assert [detail_line(client, r) for r, _ in cases] == [w for _, w in cases]


def test_stopped_but_executed_is_flagged(client, rows):
    login(client)
    r = row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED")
    rows.append(r)
    assert detail_line(client, r) == "실행됨 멈춘 판정인데 실행 기록이 있음"


def test_explicit_approval_is_shown_separately_from_execution(client, rows):
    login(client)
    r = row("ESCALATE", execution="EXECUTED", user_decision="ALLOW")
    rows.append(r)
    assert detail_line(client, r) == "실행됨"
    assert "이번 호출 승인" in client.get(f"/decisions?selected={r['decision_id']}").text


def test_file_mode_has_no_execution_line(client, rows):
    login(client)
    r = row("ALLOW")
    rows.append(r)
    assert detail_line(client, r) is None


# ---- 3-3 세션 호출 순서: 봐야 할 때만 (11-13, 글씨 최소)
def step_mark(client, r):
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    li = re.search(r'<li class="ss-st[\s\S]*?</li>', page).group(0)
    m = re.search(r'<span class="ss-ex[^"]*">([\s\S]*?)</span>', li)
    return m and re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()


def test_step_marks_only_what_needs_a_look(client, rows):
    login(client)
    cases = [(row("ALLOW", execution="EXECUTED"), None),
             (row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"), None),
             (row("ALLOW", execution="EXECUTION_UNKNOWN"), "결과 모름"),      # 둘은 목록에선 하나로 (11-13)
             (row("ALLOW", execution=None), "결과 모름"),
             (row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED"), "실행됨")]
    rows.extend(r for r, _ in cases)
    assert [step_mark(client, r) for r, _ in cases] == [w for _, w in cases]


def test_unknown_results_are_plain_muted_text(client, rows):
    """배경·굵은 글씨 배지 없이 연한 글씨 (11-13 사용자: 무겁게 보임)."""
    login(client)
    r = row("ALLOW", execution=None)
    rows.append(r)
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    assert '<span class="ss-ex ex-unk">결과 모름</span>' in page
    detail = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    assert '<dt>실제 실행</dt><dd><span class="ex-unk">결과 미보고</span></dd>' in detail


def test_step_has_no_mark_in_file_mode(client, rows):
    login(client)
    r = row("ALLOW")
    rows.append(r)
    assert step_mark(client, r) is None


# ---- 3-4 Overview 카드 '실행 결과 모르는 허용 호출' (설명 줄 없음) + Decisions 조건 execution=unknown
from console import store as _store  # noqa: E402


def test_overview_counts_allowed_with_unknown_result(rows):
    rows.extend([row("ALLOW", execution=None), row("ALLOW", execution="EXECUTION_UNKNOWN"),
                 row("ALLOW", execution="EXECUTED"), row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED")])
    assert _store.overview("today")["checks"]["allowed_result_unknown"] == 2


def test_decisions_filter_result_unknown(client, rows):
    login(client)
    a, b = row("ALLOW", execution=None), row("ALLOW", execution="EXECUTED")
    rows.extend([a, b])
    got = _store.list_decisions("today", decision="ALLOW", execution="unknown", n=50)["items"]
    assert [r["decision_id"] for r in got] == [a["decision_id"]]
    page = client.get("/decisions?decision=ALLOW&execution=unknown").text
    assert re.search(r'class="chip f-sess"[^>]*>결과 모름 ×</a>', page)


def test_overview_card_links_and_hides_in_file_mode(client, rows):
    login(client)
    rows.append(row("ALLOW", execution=None))
    page = client.get("/").text
    assert re.search(r"실행 결과 모르는 허용 호출", page)
    assert "/decisions?decision=ALLOW&amp;execution=unknown" in page
    rows.clear()
    rows.append(row("ALLOW"))                                   # 파일 모드 행
    assert "실행 결과 모르는 허용 호출" not in client.get("/").text


# ---- 3-5 Reports 한 줄 + CSV execution 열
def test_report_execution_line(client, rows):
    login(client)
    rows.extend([row("ALLOW", execution="EXECUTED"), row("ALLOW", execution="EXECUTED"), row("ALLOW", execution=None),
                 row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED")])
    ex = _store.report("7d")["execution"]
    assert (ex["allowed"], ex["executed"], ex["unknown"], ex["stopped_executed"]) == (3, 2, 1, 1)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/reports?range=7d").text))
    assert "허용 3건 중 실행됨 2 · 결과 모름 1" in text and "멈춘 판정 중 실행 기록 1건" in text


def test_report_has_no_execution_line_in_file_mode(client, rows):
    login(client)
    rows.append(row("ALLOW"))
    assert _store.report("7d")["execution"] is None
    assert "결과 모름" not in client.get("/reports?range=7d").text


def test_csv_execution_column_only_in_db_mode(client, rows):
    """main 기준 (11-13 병합): 실행 칸은 DB 모드 CSV에만."""
    login(client)
    rows.extend([row("ALLOW", execution="EXECUTION_UNKNOWN"), row("ALLOW")])
    import csv as _csv, io as _io
    got = list(_csv.DictReader(_io.StringIO(client.get("/decisions.csv?decision=all").text.lstrip("﻿"))))
    assert len(got) == 2 and "execution" not in got[0]
