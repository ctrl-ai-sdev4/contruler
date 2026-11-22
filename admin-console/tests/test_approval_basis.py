"""ISSUE-14 (TC-078): 승인 요청 상세에 근거가 기본 규칙인지 회사 정책인지 한 줄.

승인 이유·확인 못 한 것은 PD message 점 목록이 이미 보여 주므로 더하지 않는다.
출처는 HB-080 결과의 requirement_ids: CORE- = 기본 규칙, 그 밖 = 회사 정책.
"""

from __future__ import annotations

import re

from console import explain
from factory import row
from test_app import client, login  # noqa: F401  (client = fixture)


def hb080(*ids, status="MATCH"):
    return {"AUTH-HB-080": {"status": status, "reason_code": "APPROVAL_REQUIRED", "requirement_ids": list(ids)},
            "TRJ-010": {"status": "NOT_APPLICABLE", "requirement_ids": ["ENT-IGNORED"]}}


def test_basis_from_requirement_ids():
    assert explain.approval_basis({"rule_results": hb080("CORE-APR-EXEC")}) == ["기본 규칙"]
    assert explain.approval_basis({"rule_results": hb080("ENT-APR-1")}) == ["회사 정책"]
    assert explain.approval_basis({"rule_results": hb080("CORE-APR-BULK", "ENT-APR-1", "CORE-APR-EXEC")}) == ["기본 규칙", "회사 정책"]
    assert explain.approval_basis({"rule_results": hb080("CORE-APR-EXEC", status="INDETERMINATE")}) == ["기본 규칙"]
    # 승인 요구 ID가 없거나, 걸리지 않은 규칙의 ID는 세지 않음
    assert explain.approval_basis({"rule_results": {"TRJ-010": {"status": "MATCH"}}}) == []
    assert explain.approval_basis({"rule_results": hb080()}) == []


def basis_line(client, r):
    page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    m = re.search(r'<p class="m-basis">([\s\S]*?)</p>', page)
    return m and re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()


def test_detail_shows_basis_for_escalate_only(client, rows):
    login(client)
    core = row("ESCALATE", reason_code="APPROVAL_REQUIRED", rule_id="AUTH-HB-080", rule_results=hb080("CORE-APR-EXEC"))
    both = row("ESCALATE", reason_code="APPROVAL_REQUIRED", rule_id="AUTH-HB-080", rule_results=hb080("CORE-APR-EXEC", "ENT-APR-1"))
    none = row("ESCALATE", reason_code="HELD_DATA_MOVEMENT_CONTROLLED", rule_id="TRJ-010")
    rows.extend([core, both, none])
    assert basis_line(client, core) == "근거: 기본 규칙"
    assert basis_line(client, both) == "근거: 기본 규칙 · 회사 정책"
    assert basis_line(client, none) is None
