"""R3 (11-22): 개요 '어떤 방식으로 잡았나'의 규칙 종류 → 그 종류로 거른 판정 목록.

종류 = 대표 사유 규칙 ID 앞부분 (AUTH·TRJ·INV·UNC). 시스템 오류(fail_closed)는 종류에 안 셈 — 개요와 같은 기준.
기존 '대표 사유 규칙' 선택 상자에 종류 4개를 같이 넣는다 (rule_id=TRJ).
"""

from __future__ import annotations

from console import store
from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client = fixture)


def sample():
    return [deny(), row("DENY", reason_code="X", rule_id="AUTH-HB-080"), escalate(), row("ESCALATE", reason_code="X", rule_id="TRJ-080"),
            row("ESCALATE", reason_code="X", rule_id="UNC-ES-010"),
            row("DENY", reason_code="X", rule_id="TRJ-010", fail_closed=True),   # 시스템 오류: 종류 아님
            row("ALLOW", rule_id="AUTH-HB-050")]                                  # 허용: 멈춘 판정 아님


def test_method_counts_match_overview(rows):
    rows.extend(sample())
    methods = store.overview("today")["methods"]
    for kind in ("AUTH", "TRJ", "INV", "UNC"):
        got = store.list_decisions("today", decision="stopped", rule_id=kind)["total"]
        assert got == methods[kind], kind
    assert methods == {"AUTH": 2, "TRJ": 2, "INV": 0, "UNC": 1, "NONE": 1}


def test_exact_rule_id_still_matches_one_rule(rows):
    rows.extend(sample())
    assert store.list_decisions("today", decision="stopped", rule_id="TRJ-080")["total"] == 1


def test_overview_kinds_link_to_filtered_list(client, rows):
    login(client)
    rows.extend(sample())
    page = client.get("/?range=today").text.replace("&amp;", "&")
    for kind in ("AUTH", "TRJ", "INV", "UNC"):
        assert f'href="/decisions?decision=stopped&rule_id={kind}&range=today"' in page, kind


def test_rule_select_offers_kinds(client, rows):
    login(client)
    rows.extend(sample())
    page = client.get("/decisions?decision=stopped&rule_id=TRJ&range=today").text
    assert '<option selected value="TRJ">TRJ 전체 · 세션 흐름 분석</option>' in page
    assert '<option value="AUTH">AUTH 전체 · 단일 호출 검사</option>' in page
