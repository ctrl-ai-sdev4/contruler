"""Overview 허용 카드 (11-27): 허용 = 실행 허락. 실제 실행은 execution으로 따로 센다 (실행됨 · 결과 미보고 · 모름).
실행 기록이 없는 파일 모드는 숫자 없이 말만."""

import html
import re

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def data():
    return [row(execution="EXECUTED"), row(execution="EXECUTED"), row(execution=None),
            row(execution="EXECUTION_UNKNOWN"), row(execution="NOT_EXECUTED"),
            row("DENY", execution="EXECUTED")]   # 허용이 아닌 판정은 세지 않는다


def card(page):
    return re.search(r'<a class="card ui-kpi k-allow"[\s\S]*?</a>', html.unescape(page)).group(0)


def test_allow_split_counts_only_allowed(rows):
    rows.extend(data())
    assert store.overview("today")["allow_exec"] == {"executed": 2, "not_run": 1, "not_reported": 1, "unknown": 1}


def test_allow_split_is_none_without_execution_records(rows):
    rows.extend([row(), row()])   # 파일 모드: execution 칸 자체가 없다
    assert store.overview("today")["allow_exec"] is None


def test_allow_card_shows_execution(client, rows):
    login(client)
    rows.extend(data())
    got = card(client.get("/").text)
    assert re.search(r"<b>5</b>", got) and "/decisions?decision=ALLOW" in got
    assert "실행됨 2 · 실행 안 됨 1 · 결과 미보고 1 · 모름 1" in got


def test_allow_card_in_file_mode_has_no_numbers(client, rows):
    login(client)
    rows.extend([row(), row()])
    got = card(client.get("/").text)
    assert "실행됨" not in got and "실제 실행은 따로 기록" in got


def test_allow_card_comes_right_after_total(client, rows):
    login(client)
    rows.extend(data())
    names = re.findall(r'<a class="card ui-kpi [^"]+"[^>]*>\s*<span class="dot [^"]+">([^<]+)<', client.get("/").text)
    assert names == ["전체 판정", "허용", "차단", "승인 요청", "변환"]
