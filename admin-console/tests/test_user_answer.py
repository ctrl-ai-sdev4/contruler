"""11-16 승인 요청의 사용자 응답: 같은 말(사용자 승인됨·사용자 거부됨·사용자 응답 기록 없음), 응답 조건, 실행 줄은 어긋날 때만."""

import csv
import io
import re

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def test_detail_uses_same_words_as_lists(client, rows):
    login(client)
    rows.extend([a := row("ESCALATE", execution="EXECUTED", user_decision="ALLOW"),
                 d := row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY")])
    for r, word in ((a, "사용자 승인됨"), (d, "사용자 거부됨")):
        page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
        assert re.search(rf'<li class="ans {r["user_decision"]}"><span>{word}</span>', page)
        assert "이번 호출 승인" not in page


def test_runtime_screen_uses_same_words():
    src = (store.Path(__file__).resolve().parents[1] / "console/templates/runtime.html").read_text(encoding="utf-8")
    assert "사용자 승인됨" in src and "사용자 거부됨" in src and "이번 호출 승인" not in src


def test_answer_condition_keeps_only_matching_escalations(rows):
    rows.extend([a := row("ESCALATE", execution="EXECUTED", user_decision="ALLOW"),
                 d := row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"),
                 n := row("ESCALATE", execution="NOT_EXECUTED"),
                 row("DENY", rule_id="AUTH-HB-050", execution="NOT_EXECUTED"),
                 row("ALLOW", execution="EXECUTED")])
    got = {k: [r["decision_id"] for r in store.list_decisions("today", decision=None, answer=k, n=50)["items"]]
           for k in ("ALLOW", "DENY", "none")}
    assert got == {"ALLOW": [a["decision_id"]], "DENY": [d["decision_id"]], "none": [n["decision_id"]]}


def test_answer_select_and_chip_on_list(client, rows):
    login(client)
    rows.extend([row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"), row("ALLOW", execution="EXECUTED")])
    page = client.get("/decisions?decision=&answer=DENY").text
    assert re.search(r'<select name="answer"[\s\S]*?<option selected value="DENY">사용자 거부됨</option>', page)
    assert "1건" in text(re.search(r'<div class="t-count">[\s\S]*?</div>', page).group(0))
    assert client.get("/decisions?decision=&answer=bogus").status_code == 200   # 모르는 값 = 조건 없음


def test_csv_respects_answer_condition(client, rows):
    login(client)
    rows.extend([row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"),
                 row("ESCALATE", execution="EXECUTED", user_decision="ALLOW")])
    got = list(csv.DictReader(io.StringIO(client.get("/decisions.csv?decision=&answer=ALLOW").text.lstrip("﻿"))))
    assert len(got) == 1


def test_different_answers_are_not_merged_into_one_line(client, rows):
    login(client)
    same = dict(session_id="s-same", tool_name="send_email", reason_code="R", rule_id=None)
    rows.extend([row("ESCALATE", execution="EXECUTED", user_decision="ALLOW", **same),
                 row("ESCALATE", execution="EXECUTED", user_decision="ALLOW", **same),
                 row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY", **same)])
    page = text(client.get("/decisions?decision=ESCALATE").text)
    assert "×2" in page and "×3" not in page   # 같은 응답끼리만 묶음


def step_ex(client, r):
    page = client.get(f"/sessions?flag=all&selected={r['session_id']}").text
    li = re.search(r'<li class="ss-st[\s\S]*?</li>', page).group(0)
    m = re.search(r'<span class="ss-ex[^"]*">([\s\S]*?)</span>', li)
    return m and text(m.group(1))


def test_execution_line_only_when_it_disagrees_with_answer(client, rows):
    login(client)
    cases = [(row("ESCALATE", execution="EXECUTED", user_decision="ALLOW"), None),
             (row("ESCALATE", execution="NOT_EXECUTED", user_decision="ALLOW"), "실행 안 됨"),   # 새로: 승인했는데 안 됨
             (row("ESCALATE", execution=None, user_decision="ALLOW"), "결과 모름"),
             (row("ESCALATE", execution="NOT_EXECUTED", user_decision="DENY"), None),
             (row("ESCALATE", execution="EXECUTED", user_decision="DENY"), "실행됨"),
             (row("ESCALATE", execution="NOT_EXECUTED"), None),
             (row("ESCALATE", execution="EXECUTED"), "실행됨")]
    rows.extend(r for r, _ in cases)
    assert [step_ex(client, r) for r, _ in cases] == [w for _, w in cases]


def test_different_decisions_are_not_merged_into_one_line(client, rows):
    login(client)
    same = dict(session_id="s-same", tool_name="send_email", reason_code="R", rule_id=None)
    rows.extend([row("ALLOW", **same), row("DENY", **same)])
    assert "×2" not in text(client.get("/decisions?decision=").text)   # 차단이 허용 줄에 숨지 않게
