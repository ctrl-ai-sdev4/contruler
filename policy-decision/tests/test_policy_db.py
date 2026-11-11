"""적용 중 Enterprise 설정을 DB(Admin Console policy.*)에서 시작 때 읽기 (DECISION_POLICY_DSN)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent
DEMO = json.loads((ROOT / "data" / "enterprise.demo-1.json").read_text())
pytestmark = pytest.mark.opa


def sha(cfg: dict) -> str:   # Admin Console store.create_version과 같은 계산
    return "sha256:" + hashlib.sha256(
        json.dumps(cfg, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def service_with(monkeypatch, fetched) -> DecisionService:
    monkeypatch.setattr(DecisionService, "_fetch_active_policy", staticmethod(lambda dsn: fetched))
    return DecisionService(Settings(policy_dsn="host=db.invalid dbname=policy user=pd_writer"))


def test_active_version_from_db_is_used(monkeypatch):
    svc = service_with(monkeypatch, (DEMO, sha(DEMO)))
    try:
        assert svc.policy_version == "core-0.1.0+demo-1" and svc.readiness()[0]
    finally:
        svc.close()


def test_digest_mismatch_is_not_ready(monkeypatch):
    svc = service_with(monkeypatch, (DEMO, "sha256:" + "0" * 64))
    try:
        assert svc.checks["enterprise_config"] == "LOAD_FAILED" and not svc.readiness()[0]
    finally:
        svc.close()


def test_db_down_is_not_ready_not_core_only():
    svc = DecisionService(Settings(policy_dsn="host=127.0.0.1 port=1 dbname=policy user=pd_writer"))
    try:
        assert svc.checks["enterprise_config"] == "LOAD_FAILED" and svc.policy_version is None   # ADR-023
    finally:
        svc.close()
