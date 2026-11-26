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
    assert detail_line(client, r) == "실행됨 차단됐는데 실행 기록이 있음"


def test_explicit_approval_is_shown_separately_from_execution(client, rows):
    login(client)
    r = row("ESCALATE", execution="EXECUTED", user_decision="ALLOW")
    rows.append(r)
    assert detail_line(client, r) == "실행됨"
    assert "사용자 승인됨" in client.get(f"/decisions?selected={r['decision_id']}").text


def reply_flow(client, r):
    """판정 상세 맨 위의 승인 요청 → 사용자 응답 → 실행 흐름 (클래스, 글자)."""
    page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    m = re.search(r'<ol class="m-reply">([\s\S]*?)</ol>', page)
    if not m:
        return None
    return [(c, re.sub(r"<[^>]+>", "", t).strip()) for c, t in re.findall(r'<li class="([^"]*)">([\s\S]*?)</li>', m.group(1))]


def test_reply_flow_shows_user_answer_with_color(client, rows):
    login(client)
    allow = row("ESCALATE", execution="EXECUTED", user_decision="ALLOW")
    deny = row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY")
    none = row("ESCALATE", execution=None)
    rows.extend([allow, deny, none])
    assert reply_flow(client, allow) == [("st dec ESCALATE", "승인 요청"), ("ans ALLOW", "사용자 승인됨"), ("st", "실행됨")]
    assert reply_flow(client, deny) == [("st dec ESCALATE", "승인 요청"), ("ans DENY", "사용자 거부됨"), ("st", "실행 안 됨")]
    assert reply_flow(client, none)[1] == ("ans none", "사용자 응답 기록 없음")


def test_reply_flow_always_shows_and_says_when_no_execution_record(client, rows):
    # 11-26: 결말 줄은 모든 판정에 항상. 실행 기록을 받지 않는 모드(파일)는 지어내지 않고 '실행 기록 없음'
    login(client)
    esc = row("ESCALATE", user_decision="ALLOW")   # 파일 모드 = 실행 기록 없음
    rows.extend([esc, allow := row("ALLOW")])
    assert reply_flow(client, esc) == [("st dec ESCALATE", "승인 요청"), ("ans ALLOW", "사용자 승인됨"), ("st none", "실행 기록 없음")]
    assert reply_flow(client, allow) == [("st dec ALLOW", "허용"), ("st none", "실행 기록 없음")]
    assert "<dt>사용자 응답</dt>" not in client.get(f"/decisions?decision=all&selected={esc['decision_id']}").text


def test_list_row_shows_user_answer_under_badge(client, rows):
    login(client)
    rows.extend([a := row("ESCALATE", user_decision="ALLOW"), d := row("ESCALATE", user_decision="DENY"), n := row("ESCALATE")])
    page = client.get("/decisions?decision=all").text
    marks = {m[1]: m[2] for tr in page.split("<tr ")
             if (m := re.search(r'selected=([^"&]+)[\s\S]*?<span class="ua (ALLOW|DENY)">', tr))}
    assert marks.get(a["decision_id"]) == "ALLOW" and marks.get(d["decision_id"]) == "DENY"
    assert n["decision_id"] not in marks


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


# ---- 3-4 Decisions 조건 execution=unknown (Overview 카드는 11-16 '실행 기록 확인 필요'로 바뀜 → test_overview_checks)
from console import store as _store  # noqa: E402


def test_decisions_filter_result_unknown(client, rows):
    login(client)
    a, b = row("ALLOW", execution=None), row("ALLOW", execution="EXECUTED")
    rows.extend([a, b])
    got = _store.list_decisions("today", decision="ALLOW", execution="unknown", n=50)["items"]
    assert [r["decision_id"] for r in got] == [a["decision_id"]]
    page = client.get("/decisions?decision=ALLOW&execution=unknown").text
    assert re.search(r'class="chip f-sess"[^>]*>결과 모름 ×</a>', page)


# ---- 3-5 Reports 한 줄 + CSV execution 열
def test_report_execution_line(client, rows):
    login(client)
    rows.extend([row("ALLOW", execution="EXECUTED"), row("ALLOW", execution="EXECUTED"), row("ALLOW", execution=None),
                 row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED")])
    ex = _store.report("7d")["execution"]
    assert (ex["allowed"], ex["executed"], ex["unknown"], ex["stopped_executed"]) == (3, 2, 1, 1)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/reports?range=7d").text))
    assert "허용 3건 중 실행됨 2 · 결과 모름 1" in text and "멈춘 판정은 차단됐는데 실행 1" in text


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


def test_reply_flow_for_every_decision_when_tracked(client, rows):
    # 11-26 목업: 결말 줄을 승인 요청뿐 아니라 모든 판정에 (판정 → 응답 → 실행)
    login(client)
    rows.extend([d := row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"),
                 a := row("ALLOW", execution="EXECUTED"),
                 odd := row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED"),
                 unk := row("ESCALATE", execution="EXECUTION_UNKNOWN", user_decision="DENY")])
    assert reply_flow(client, d) == [("st dec DENY", "차단"), ("st", "실행 안 됨")]
    assert reply_flow(client, a) == [("st dec ALLOW", "허용"), ("st", "실행됨")]
    assert reply_flow(client, odd) == [("st dec DENY", "차단"), ("st odd", "멈췄는데 실행됨")]   # 어긋남만 빨강
    assert reply_flow(client, unk)[2] == ("st unk", "실행 결과 모름")
