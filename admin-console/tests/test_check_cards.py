"""Overview '지금 확인할 것' 카드 4장 (11-27 목업 최종안 3단계): 통제 밖 실행 · 기밀 반출 · 반복 시도 · 판단 실패.
카드 숫자와 누른 뒤 목록은 같은 호출이다. 예전 카드 3장(기밀 허용 · 실행 기록 확인 · 판정 없이 끝난 호출)은 없앴다."""

import html
import re
from urllib.parse import parse_qs, urlparse

from console import store
from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)
from test_check_kinds import OUT, retry


def words(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(page))).strip()


def data():
    return {"out_of_control": [deny(execution="EXECUTED", user_id="emp-042", tool_name="terminal", trajectory_index=31)],
            "sensitive_sent": [escalate(execution="EXECUTED", user_decision="ALLOW", user_id="emp-017", **OUT),
                               row(execution="EXECUTED", user_id="emp-008", **OUT)],
            "repeat": retry(4, user_id="emp-029")[1:],          # 첫 차단은 확인할 호출이 아님
            "judge_failed": [row("DENY", reason_code="INTERNAL_ERROR", fail_closed=True, execution="NOT_EXECUTED", user_id="emp-003")],
            "fine": [retry(4, user_id="emp-029")[0], row(execution="EXECUTED"), deny(execution="NOT_EXECUTED"),
                     escalate(execution="NOT_EXECUTED", user_decision="ALLOW"), row(execution=None)]}   # 예전 카드에만 걸리던 것


def fill(rows):
    d = data()
    first, again = retry(4, user_id="emp-029")[0], d["repeat"]
    for r in (first, *again):                                  # 같은 세션으로 다시 묶음 (data()를 두 번 불러 ID가 달라짐)
        r["session_id"] = "s-repeat"
    d["fine"][0] = first
    rows.extend(r for v in d.values() for r in v)
    return d


def cards(page):
    return re.findall(r'<a class="ck[^"]*" href="([^"]+)">([\s\S]*?)</a>', page[page.index("지금 확인할 것"):])


def test_overview_counts_each_kind(rows):
    fill(rows)
    got = store.overview("today")["checks"]["kinds"]
    assert [(k["kind"], k["n"]) for k in got] == [("out_of_control", 1), ("sensitive_sent", 2), ("repeat", 1), ("judge_failed", 1)]
    assert got[2]["calls"] == 4 and got[0]["last"]["user_id"] == "emp-042"


def test_four_cards_in_urgency_order(client, rows):
    login(client)
    fill(rows)
    got = cards(client.get("/").text)
    assert [re.search(r'class="ck-k [a-z]+">([^<]+)<', body).group(1) for _, body in got] == ["통제 밖 실행", "기밀 반출", "반복 시도", "판단 실패"]
    text = [words(body) for _, body in got]
    assert text[0].startswith("1 건 통제 밖 실행 멈췄는데 실행된 호출") and "emp-042 · #31 terminal" in text[0]
    assert text[1].startswith("2 건 기밀 반출") and "외 1건" in text[1]
    assert text[2].startswith("1 세션 반복 시도") and "emp-029 · send_gmail_message · 다시 시도 4번" in text[2]
    assert text[3].startswith("1 건 판단 실패") and "emp-003" in text[3]


def test_card_link_lists_the_same_calls(client, rows):
    login(client)
    d = fill(rows)
    for (href, _), kind in zip(cards(client.get("/").text), ("out_of_control", "sensitive_sent", "repeat", "judge_failed")):
        q = {k: v[0] for k, v in parse_qs(urlparse(html.unescape(href)).query, keep_blank_values=True).items()}
        assert q["needs"] == kind and q["decision"] == ""
        got = {r["decision_id"] for r in store.list_decisions("today", decision=None, needs=kind, n=50)["items"]}
        assert got == {r["decision_id"] for r in d[kind]}
        assert client.get(html.unescape(href)).status_code == 200


def test_decisions_page_shows_removable_chip(client, rows):
    login(client)
    fill(rows)
    page = html.unescape(client.get("/decisions?decision=&needs=repeat").text)
    assert re.search(r'title="확인할 호출 조건 빼기">확인할 호출 <b>반복 시도</b> ×</a>', page)
    assert store.list_decisions("today", decision=None, needs="no-such-kind", n=50)["total"] == len(rows)   # 모르는 값 = 조건 없음


def test_judge_failed_adds_calls_that_ended_without_a_decision(client, rows, monkeypatch):
    login(client)
    monkeypatch.setattr(store, "undecided", lambda period: {"not_executed": 5, "unknown": 1, "failed": 2, "total": 8})
    href, body = cards(client.get("/").text)[3]
    assert words(body).startswith("2 건 판단 실패") and "판정 없이 실패 2건" in words(body)
    assert html.unescape(href).startswith("/sessions?flag=undecided")   # 판정 행이 없어 판정 목록에는 없다


def test_empty_cards_stay_and_old_cards_are_gone(client, rows):
    login(client)
    rows.extend(data()["fine"][1:])
    page = client.get("/").text
    got = cards(page)
    assert len(got) == 4 and all(words(body).startswith("0 ") and "이 기간에 없어요" in words(body) for _, body in got)
    for old in ("기밀을 가진 채 회사 밖으로 보내려 한 호출", "실행 기록 확인 필요", "판정 없이 끝난 호출</b>", "ui-check"):
        assert old not in page


def test_tracked_mode_says_actually_left(client, rows):
    login(client)
    fill(rows)
    assert "기밀을 가진 채 회사 밖으로 실제 나간 호출" in words(cards(client.get("/").text)[1][1])


def test_waiting_line_counts_escalations_without_an_answer(client, rows):
    # 11-27: 카드 4장 아래 한 줄. 확인할 호출(급한 순 4종류)과 따로 센다 — 문제가 아니라 사용자 차례인 요청
    login(client)
    rows += [escalate(execution=None), escalate(execution=None), escalate(execution="EXECUTED", user_decision="ALLOW"),
             escalate(execution="NOT_EXECUTED", user_decision="DENY"), deny(execution="NOT_EXECUTED")]
    assert store.overview("today")["checks"]["waiting"] == 2
    page = html.unescape(client.get("/").text)
    m = re.search(r'<a class="wait-line" href="([^"]+)">([\s\S]*?)</a>', page)
    assert m.group(1) == "/decisions?decision=ESCALATE&answer=none&range=today"
    assert words(m.group(2)) == "사용자 응답 기록이 없는 승인 요청 2건 →"
    assert store.list_decisions("today", decision="ESCALATE", answer="none", n=50)["total"] == 2   # 숫자 = 누른 뒤 목록
    assert len(cards(page)) == 4


def test_waiting_line_hidden_without_answers_to_read(client, rows):
    login(client)
    rows += [escalate()]   # 실행 기록을 안 받는 모드: 응답도 모른다 → 전부 '응답 없음'으로 보이면 틀림
    assert store.overview("today")["checks"]["waiting"] is None
    assert "wait-line" not in client.get("/").text
    rows[:] = [escalate(execution="NOT_EXECUTED", user_decision="DENY")]   # 받는 모드인데 0건 → 줄 없음
    assert store.overview("today")["checks"]["waiting"] == 0 and "wait-line" not in client.get("/").text
