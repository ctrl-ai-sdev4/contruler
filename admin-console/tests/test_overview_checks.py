"""11-16 Overview '지금 확인할 것' 3개: 기밀 반출 허용 · 실행 기록 확인 필요 · 판정 없이 끝난 호출."""

import re

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def cases():
    return {"odd": [row("DENY", rule_id="AUTH-HB-050", execution="EXECUTED"),
                    row("ESCALATE", execution="EXECUTED", user_decision="DENY"),
                    row("ESCALATE", execution="EXECUTED")],
            "not_run": [row("ESCALATE", execution="NOT_EXECUTED", user_decision="ALLOW")],
            "unknown": [row("ALLOW", execution=None), row("ESCALATE", execution="EXECUTION_UNKNOWN", user_decision="ALLOW")],
            "fine": [row("ALLOW", execution="EXECUTED"), row("ESCALATE", execution="EXECUTED", user_decision="ALLOW"),
                     row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"),
                     row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"), row("ESCALATE", execution="NOT_EXECUTED")]}


def test_execution_check_counts_each_kind(rows):
    c = cases()
    rows.extend(r for v in c.values() for r in v)
    got = store.overview("today")["checks"]["execution_check"]
    assert got == {"denied_run": 1, "unapproved_run": 2, "approved_not_run": 1, "unknown": 2, "total": 6}


def test_execution_check_filter_lists_same_rows(rows):
    c = cases()
    rows.extend(r for v in c.values() for r in v)
    got = {r["decision_id"] for r in store.list_decisions("today", decision=None, execution="check", n=50)["items"]}
    assert got == {r["decision_id"] for k in ("odd", "not_run", "unknown") for r in c[k]}


def card(page, title):
    i = page.find(f"<b>{title}</b>")
    if i < 0:
        return None
    c = page[page.rindex('<a class="ui-check"', 0, i):]
    return c[:c.index("</a>")]


def test_overview_has_three_cards(client, rows):
    login(client)
    rows.extend(r for v in cases().values() for r in v)
    page = client.get("/").text
    assert card(page, "확인 필요 세션") is None and card(page, "판단 보류 호출") is None
    assert card(page, "실행 결과 모르는 허용 호출") is None
    c = card(page, "실행 기록 확인 필요")
    assert c and '<b class="num n-deny">6</b>' in c and '<span class="ui-sev n-deny">높음</span>' in c
    assert "/decisions?decision=&amp;execution=check" in c
    words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))
    assert "차단됐는데 실행 1 · 승인 기록 없이 실행 2" in words and "승인했는데 실행 안 됨 1" in words and "결과 모름 2" in words


def test_card_is_check_level_without_odd_execution(client, rows):
    login(client)
    rows.append(row("ALLOW", execution=None))
    assert '<span class="ui-sev n-esc">확인</span>' in card(client.get("/").text, "실행 기록 확인 필요")


def test_card_hidden_in_file_mode(client, rows):
    login(client)
    rows.append(row("ALLOW"))
    assert card(client.get("/").text, "실행 기록 확인 필요") is None


def test_list_chip_for_execution_check(client, rows):
    login(client)
    rows.append(row("ALLOW", execution=None))
    page = client.get("/decisions?decision=&execution=check").text
    assert re.search(r'class="chip f-sess"[^>]*>실행 기록 확인 ×</a>', page)
