"""Audit 판정 기록 1행 (audit/record.py). Console 화면이 쓰는 칸이 실제 판정 결과로 채워지는지 본다."""

from __future__ import annotations

from pathlib import Path

import pytest

from audit.record import build_row
from pei_util import step
from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.opa


@pytest.fixture(scope="module")
def service() -> DecisionService:
    return DecisionService(Settings(enterprise_path=ROOT / "data" / "enterprise.demo-1.json"))


def row_of(service: DecisionService, body: dict) -> dict:
    return build_row(body["policy_evaluation_input"], service.decide_for_enforcement(body))


def test_escalate_row_has_summary_and_user_message(service):
    body = step("gmail_protected_egress", 5)
    row = row_of(service, body)
    pei = body["policy_evaluation_input"]
    assert row["decision"] == "ESCALATE"
    assert (row["session_id"], row["trajectory_index"], row["tool_name"]) == (
        pei["session_id"], pei["trajectory_index"], pei["tool"]["tool_name"])
    assert (row["held_level"], row["held_unknown"]) == ("CONFIDENTIAL", True)
    assert row["destination_domains"] and row["destination_classes"]
    assert row["message"]["title"]
    assert row["rule_id"] == row["rule_results"][row["rule_id"]]["rule_id"]


def test_allow_row_still_has_summary_and_no_message(service):
    row = row_of(service, step("gmail_normal", 0))
    assert row["decision"] == "ALLOW"
    assert row["message"] is None
    assert set(row) >= {"held_level", "held_unknown", "destination_classes", "target_count"}
