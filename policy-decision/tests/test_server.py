"""HTTP 계층·서비스 계층 테스트 (Decision API 계약 v0.1)."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import engine
from server import create_app
from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((ROOT / "docs" / "contract" / "examples" / "d1_send_external.json").read_text())
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

pytestmark = pytest.mark.opa


def make(**overrides) -> tuple[TestClient, DecisionService]:
    svc = DecisionService(Settings(api_token=TOKEN, **overrides))
    return TestClient(create_app(svc)), svc


def body(evaluation_id: str = "eval-1", call_id: str = "call-1", session_id: str = "session-1") -> dict:
    b = copy.deepcopy(EXAMPLE)
    pei = b["policy_evaluation_input"]
    pei.update(evaluation_id=evaluation_id, call_id=call_id, session_id=session_id)
    return b


def post(client: TestClient, payload, headers=AUTH):
    return client.post("/v1/decisions/evaluate", json=payload, headers=headers)


# ---------- health / ready ----------

def test_healthz():
    client, _ = make()
    assert client.get("/healthz").json() == {"status": "UP"}


def test_readyz_core_only():
    client, _ = make()
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"]["enterprise_config"] == "NOT_CONFIGURED"


def test_unreadable_enterprise_config_is_not_ready(tmp_path):
    client, svc = make(enterprise_path=tmp_path / "missing.json")
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["checks"]["enterprise_config"] == "LOAD_FAILED"
    resp = post(client, body())
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    assert svc.history.lookup("session-1")["records"] == []


def test_misspelled_enterprise_key_is_not_ready(tmp_path):
    ent = tmp_path / "ent.json"
    ent.write_text(json.dumps({"policy": {"enterprise_version": "t", "destinaton_policy": {"status": "AVAILABLE"}}}))
    client, _ = make(enterprise_path=ent)
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["checks"]["enterprise_config"] == "LOAD_FAILED"
    assert post(client, body()).status_code == 503


def test_load_failed_setting_is_not_ready(tmp_path):
    ent = tmp_path / "ent.json"
    ent.write_text(json.dumps({"policy": {"enterprise_version": "t", "destination_policy": {"status": "LOAD_FAILED"}}}))
    client, _ = make(enterprise_path=ent)
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["checks"]["policy_settings"] == "LOAD_FAILED"


# ---------- 인증 ----------

def test_missing_token_rejected():
    client, svc = make()
    r = post(client, body(), headers={})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    assert svc.result_for("session-1", "call-1") is None


def test_wrong_token_rejected():
    client, _ = make()
    assert post(client, body(), headers={"Authorization": "Bearer nope"}).status_code == 401


def test_server_without_token_refuses_everything():
    svc = DecisionService(Settings(api_token=""))
    client = TestClient(create_app(svc))
    assert client.get("/readyz").json()["checks"]["auth"] == "MISSING"
    assert post(client, body()).status_code == 503


# ---------- D1 정상: 접수 확인만, Decision은 저장 ----------

def test_ack_has_no_decision_and_result_is_stored():
    client, svc = make()
    r = post(client, body())
    assert r.status_code == 202
    ack = r.json()
    assert ack == {"request_id": EXAMPLE["request_id"], "evaluation_id": "eval-1",
                   "session_id": "session-1", "call_id": "call-1", "status": "ACCEPTED"}
    result = svc.result_for("session-1", "call-1")
    assert result["decision"] == "ESCALATE"
    assert result["decision_id"].startswith("dec-")
    assert result["session_id"] == "session-1" and result["call_id"] == "call-1"
    assert "http_status" not in result


# ---------- 입력 오류 ----------

@pytest.mark.parametrize("key", ["ctx", "context", "evaluated_at", "decision_history"])
def test_caller_supplied_context_is_rejected(key):
    client, svc = make()
    payload = body()
    payload[key] = {"evaluated_at": "2000-01-01T00:00:00Z"}
    r = post(client, payload)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_EVALUATION_INPUT"
    assert svc.history.lookup("session-1")["records"] == []


def test_legacy_fields_rejected():
    client, _ = make()
    r = post(client, {"request_id": "r", "policy_evaluation_input": {"fields": []}})
    assert r.status_code == 400


def test_unsupported_schema_version():
    client, _ = make()
    payload = body()
    payload["policy_evaluation_input"]["schema_version"] = "9.0"
    r = post(client, payload)
    assert r.status_code == 409 and r.json()["error"]["code"] == "EVALUATION_VERSION_MISMATCH"


def test_invalid_json():
    client, _ = make()
    r = client.post("/v1/decisions/evaluate", content=b"{not json",
                    headers={**AUTH, "Content-Type": "application/json"})
    assert r.status_code == 400


def test_body_too_large():
    client, _ = make(max_body_bytes=1000)
    r = post(client, body())
    assert r.status_code == 413 and r.json()["error"]["code"] == "REQUEST_TOO_LARGE"


# ---------- ctx는 서버가 만든다 ----------

def test_ctx_is_built_by_server(monkeypatch):
    seen = {}
    real = engine.run_opa

    def spy(rego_input, *a, **k):
        seen.update(rego_input["ctx"])
        return real(rego_input, *a, **k)
    monkeypatch.setattr(engine, "run_opa", spy)
    client, _ = make()
    assert post(client, body()).status_code == 202
    assert set(seen) == {"evaluated_at", "approvals", "authorization", "decision_history"}
    assert seen["approvals"] == {"lookup_status": "NOT_PROVIDED", "records": []}
    assert seen["authorization"] == {"status": "NOT_PROVIDED"}
    assert seen["evaluated_at"] > "2026-01-01"


def test_evaluate_uses_startup_checks_not_live_opa_probe(monkeypatch):
    # 평가 경로는 요청마다 `opa version`을 띄우지 않는다. OPA 장애는 run_opa가 503으로 올린다
    import opa_client
    client, _ = make()
    probes: list[int] = []

    def down(*a, **k):
        probes.append(1)
        raise opa_client.EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", "gone")
    monkeypatch.setattr(opa_client, "version", down)
    assert post(client, body()).status_code == 202 and probes == []
    assert client.get("/readyz").status_code == 503 and probes == [1]   # /readyz는 지금 상태를 다시 본다


# ---------- 평가 불가 ----------

def test_opa_failure_returns_error_and_stores_unavailable_result(monkeypatch):
    def broken(*a, **k):
        raise engine.EvaluationUnavailable("DECISION_TIMEOUT", "slow")
    monkeypatch.setattr(engine, "run_opa", broken)
    client, svc = make()
    r = post(client, body())
    assert r.status_code == 504 and r.json()["error"]["retryable"] is True
    assert "decision" not in r.json()
    stored = svc.result_for("session-1", "call-1")
    assert stored["decision"] is None and stored["error"]["code"] == "DECISION_TIMEOUT"
    # 5.1: evaluation_digest 키는 항상 있다 (요청 값 echo)
    assert stored["evaluation_digest"] == EXAMPLE["integrity"]["evaluation_digest"]


# ---------- 재시도 ----------

def test_retry_same_evaluation_is_not_recorded_twice():
    client, svc = make()
    first = post(client, body())
    second = post(client, body())
    assert first.status_code == second.status_code == 202
    assert len(svc.history.lookup("session-1")["records"]) == 1


def test_same_evaluation_id_with_different_input_conflicts():
    client, _ = make()
    assert post(client, body()).status_code == 202
    changed = body()
    changed["policy_evaluation_input"]["trajectory_index"] = 99
    r = post(client, changed)
    assert r.status_code == 409 and r.json()["error"]["code"] == "EVALUATION_DIGEST_MISMATCH"


def test_retry_after_error_reevaluates(monkeypatch):
    calls = {"n": 0}
    real = engine.run_opa

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise engine.EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", "down")
        return real(*a, **k)
    monkeypatch.setattr(engine, "run_opa", flaky)
    client, svc = make()
    assert post(client, body()).status_code == 503
    assert post(client, body()).status_code == 202
    assert svc.result_for("session-1", "call-1")["decision"] == "ESCALATE"


# ---------- 같은 세션 동시 요청 ----------

def test_same_session_requests_see_each_other(monkeypatch):
    seen: list[int] = []
    real = engine.run_opa

    def spy(rego_input, *a, **k):
        seen.append(len(rego_input["ctx"]["decision_history"]["records"]))
        return real(rego_input, *a, **k)
    monkeypatch.setattr(engine, "run_opa", spy)
    client, svc = make(opa_concurrency=8)
    n = 5
    threads = [threading.Thread(target=post, args=(client, body(f"eval-{i}", f"call-{i}"))) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(seen) == list(range(n))
    assert len(svc.history.lookup("session-1")["records"]) == n


# ---------- 같은 프로세스 호출: decide_for_enforcement ----------

def test_decide_for_enforcement_returns_decision_result():
    _, svc = make()
    result = svc.decide_for_enforcement(body())
    assert result["decision"] == "ESCALATE"
    assert result["decision_id"].startswith("dec-")
    # EN 인터페이스: reason_code 최상위 필수. reason.code와 같은 값 (계약 5.1)
    assert result["reason_code"] == result["reason"]["code"] == "HELD_DATA_MOVEMENT_CONTROLLED"
    assert (result["request_id"], result["evaluation_id"], result["session_id"], result["call_id"]) == \
        (EXAMPLE["request_id"], "eval-1", "session-1", "call-1")
    assert "http_status" not in result and "error" not in result
    assert result == svc.result_for("session-1", "call-1")


def test_decide_for_enforcement_retry_returns_stored_result():
    # 같은 evaluation_id 재시도는 다시 평가하지 않고 같은 decision_id의 저장 결과를 받는다 (계약 5.1, 7.3)
    _, svc = make()
    first = svc.decide_for_enforcement(body())
    retry = body()
    retry["request_id"] = "req-retry"
    second = svc.decide_for_enforcement(retry)
    assert second["decision_id"] == first["decision_id"]
    assert second["request_id"] == "req-retry"
    assert len(svc.history.lookup("session-1")["records"]) == 1


def test_decide_for_enforcement_does_not_need_api_token():
    # 토큰은 HTTP 계층 인증용이다. 같은 프로세스 호출은 토큰 없이 평가한다
    svc = DecisionService(Settings(api_token=""))
    assert svc.decide_for_enforcement(body())["decision"] == "ESCALATE"


def test_decide_for_enforcement_retry_returns_same_result():
    _, svc = make()
    first = svc.decide_for_enforcement(body())
    second = svc.decide_for_enforcement(body())
    assert second == first
    assert len(svc.history.lookup("session-1")["records"]) == 1


def test_decide_for_enforcement_invalid_input_has_no_decision():
    _, svc = make()
    payload = body()
    payload["ctx"] = {}
    result = svc.decide_for_enforcement(payload)
    assert result["decision"] is None
    assert result["error"]["code"] == "INVALID_EVALUATION_INPUT"
    assert "reason_code" not in result                  # Decision이 없으면 사유도 없다 (5.1)
    assert result["decision_id"].startswith("dec-")
    assert (result["session_id"], result["call_id"]) == ("session-1", "call-1")
    assert result["evaluation_digest"] == EXAMPLE["integrity"]["evaluation_digest"]


def test_decide_for_enforcement_error_without_integrity_has_null_digest():
    _, svc = make()
    payload = body()
    del payload["integrity"]
    payload["ctx"] = {}
    result = svc.decide_for_enforcement(payload)
    assert result["decision"] is None and "evaluation_digest" in result
    assert result["evaluation_digest"] is None


def test_decide_for_enforcement_not_ready_has_no_decision(tmp_path):
    _, svc = make(enterprise_path=tmp_path / "missing.json")
    result = svc.decide_for_enforcement(body())
    assert result["decision"] is None
    assert result["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    assert result["error"]["retryable"] is True


def test_decide_for_enforcement_rejected_request_does_not_return_earlier_result():
    # 같은 (session_id, call_id)에 예전 결과가 있어도, 이번 요청이 거부되면 Decision을 주지 않는다
    _, svc = make()
    assert svc.decide_for_enforcement(body())["decision"] == "ESCALATE"
    payload = body(evaluation_id="eval-2")
    payload["ctx"] = {}
    result = svc.decide_for_enforcement(payload)
    assert result["decision"] is None and result["error"]["code"] == "INVALID_EVALUATION_INPUT"
