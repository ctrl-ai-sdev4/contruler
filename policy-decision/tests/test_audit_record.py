"""Audit 판정 기록 1행 (audit/record.py). Console 화면이 쓰는 칸이 실제 판정 결과로 채워지는지 본다."""

from __future__ import annotations

import copy
import json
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


def test_service_writes_one_line_per_decision_and_not_on_retry(tmp_path):
    path = tmp_path / "audit.jsonl"
    svc = DecisionService(Settings(enterprise_path=ROOT / "data" / "enterprise.demo-1.json", audit_path=path))
    try:
        first, second = step("gmail_normal", 0), step("gmail_normal", 1)
        svc.decide_for_enforcement(first)
        svc.decide_for_enforcement(second)
        svc.decide_for_enforcement(copy.deepcopy(first))          # 같은 evaluation_id 재시도: 다시 남기지 않음
        bad = copy.deepcopy(second)
        bad["policy_evaluation_input"]["schema_version"] = "9.9"  # 판정 없는 오류: 남기지 않음
        assert svc.decide_for_enforcement(bad)["decision"] is None
    finally:
        svc.close()
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["evaluation_id"] for r in rows] == [
        first["policy_evaluation_input"]["evaluation_id"], second["policy_evaluation_input"]["evaluation_id"]]
    assert all(r["decision"] == "ALLOW" for r in rows)


def test_audit_write_failure_still_returns_the_decision(tmp_path):
    svc = DecisionService(Settings(audit_path=tmp_path))      # 폴더라 파일로 열 수 없음
    try:
        assert svc.decide_for_enforcement(step("gmail_normal", 0))["decision"] == "ALLOW"
    finally:
        svc.close()


def test_service_inserts_the_same_row_into_the_db(monkeypatch):
    svc = DecisionService(Settings(audit_dsn="host=db.invalid dbname=policy user=pd_writer"))
    inserted = []
    monkeypatch.setattr(svc, "_insert_audit", lambda dsn, row: inserted.append((dsn, row)))
    try:
        body = step("gmail_normal", 0)
        result = svc.decide_for_enforcement(body)
    finally:
        svc.close()
    assert inserted == [("host=db.invalid dbname=policy user=pd_writer",
                         build_row(body["policy_evaluation_input"], result))]


def test_db_down_still_returns_the_decision_and_logs(caplog):
    svc = DecisionService(Settings(audit_dsn="host=127.0.0.1 port=1 dbname=policy user=pd_writer"))
    try:
        assert svc.decide_for_enforcement(step("gmail_normal", 0))["decision"] == "ALLOW"
    finally:
        svc.close()
    assert "Audit 기록 실패" in caplog.text
