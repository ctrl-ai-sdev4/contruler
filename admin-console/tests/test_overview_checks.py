"""실행 기록 확인 필요 (11-16): 판정 목록의 execution=check 조건과 그 건수.
Overview 카드는 11-27에 4종류로 바뀌었다 (test_check_cards). 이 조건은 주소·보고서 기준으로 남는다."""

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



def test_list_chip_for_execution_check(client, rows):
    login(client)
    rows.append(row("ALLOW", execution=None))
    page = client.get("/decisions?decision=&execution=check").text
    assert re.search(r'class="chip f-sess"[^>]*>실행 기록 확인 ×</a>', page)
