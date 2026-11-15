"""HTTP protocol/failure tests; real OPA integration is opt-in via URL."""
import copy
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import opa_client
import opa_http
from adapter import config
from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("CTRLAI_TEST_OPA_URL")
POLICY = {"policy": {"bundle_version": "test"}}


def test_policy_and_evidence_are_bound_to_one_query(monkeypatch):
    calls = []
    def transport(url, path, **kwargs):
        calls.append((url, path, kwargs))
        return {"result": [{"result": {"ok": True}}]}
    monkeypatch.setattr(opa_http, "request", transport)
    assert opa_client.run_opa({"pei": {}}, POLICY, opa_bin="http://127.0.0.1:8181") == {"ok": True}
    _, path, args = calls[0]
    assert path == "/v1/query"
    assert args["payload"]["input"] == {"evaluation": {"pei": {}}, "policy": POLICY["policy"]}
    assert "with data.policy as input.policy" in args["payload"]["query"]


@pytest.mark.parametrize("payload", [{}, {"result": []}, {"result": [{}, {}]}, {"result": [{}]}, []])
def test_undefined_or_invalid_response_is_evaluation_unavailable(monkeypatch, payload):
    monkeypatch.setattr(opa_http, "request", lambda *a, **k: payload)
    with pytest.raises(opa_client.EvaluationUnavailable) as caught:
        opa_client.run_opa({}, POLICY, opa_bin="http://127.0.0.1:8181")
    assert caught.value.code == "DECISION_SERVICE_UNAVAILABLE"


@pytest.mark.parametrize("timed_out, code", [(True, "DECISION_TIMEOUT"), (False, "DECISION_SERVICE_UNAVAILABLE")])
def test_transport_failure_never_produces_decision(monkeypatch, timed_out, code):
    def unavailable(*args, **kwargs):
        raise opa_http.HttpFailure("unavailable", timeout=timed_out)
    monkeypatch.setattr(opa_http, "request", unavailable)
    with pytest.raises(opa_client.EvaluationUnavailable) as caught:
        opa_client.run_opa({}, POLICY, opa_bin="http://127.0.0.1:8181")
    assert caught.value.code == code


@pytest.mark.parametrize("value", ["file:///tmp/opa", "http://user:password@localhost:8181", "http://localhost:8181/x", "http://localhost:8181?x=1"])
def test_invalid_endpoint_rejected(value):
    with pytest.raises(opa_http.HttpFailure):
        opa_http.base_url(value)


def test_settings_capture_http_endpoint_and_keep_cli_default(monkeypatch):
    monkeypatch.setenv("DECISION_OPA_URL", "http://127.0.0.1:8181")
    settings = Settings.from_env()
    monkeypatch.setenv("DECISION_OPA_URL", "http://different:8181")
    assert settings.opa_target == "http://127.0.0.1:8181"
    assert Settings().opa_target == "opa"


def test_missing_or_different_rules_rejected(monkeypatch):
    monkeypatch.setattr(opa_http, "request", lambda *a, **k: {"result": []})
    with pytest.raises(opa_http.HttpFailure):
        opa_http.verify_rules("http://127.0.0.1:8181", ROOT / "policy")


@pytest.mark.skipif(not URL, reason="Set CTRLAI_TEST_OPA_URL for a local OPA with project rules loaded")
def test_real_opa_parallel_settings_do_not_leak_and_shared_data_unchanged():
    before = opa_http.request(URL, "/v1/data/policy")
    core = config.load(ROOT / "data/core-0.1.0.json")
    def evaluate(index):
        merged = config.merge(copy.deepcopy(core), None)
        marker = f"http-isolation-{index}"
        merged["policy"]["enterprise_version"] = marker
        result = opa_client.run_opa({}, merged, opa_bin=URL)
        return result["enterprise_version"] == marker
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(pool.map(evaluate, range(24)))
    assert opa_http.request(URL, "/v1/data/policy") == before


@pytest.mark.skipif(not URL, reason="Set CTRLAI_TEST_OPA_URL for real OPA")
def test_real_pd_http_enforcement_and_retry():
    service = DecisionService(Settings(opa_url=URL, enterprise_path=ROOT / "data/enterprise.demo-1.json"))
    try:
        assert all(v in ("OK", "NOT_CONFIGURED") for v in service.checks.values())
        assert service.readiness()[0] is True
        body = json.loads((ROOT / "docs/contract/examples/d1_send_external.json").read_text(encoding="utf-8"))
        first = service.decide_and_enforce(body)
        replay = service.decide_and_enforce(body)
        assert first["pd_result"]["decision"] in ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")
        assert first["en_result"]["decision"] == first["pd_result"]["decision"]
        assert first["pd_result"]["decision_id"] == replay["pd_result"]["decision_id"]
    finally:
        service.close()


@pytest.mark.skipif(not URL, reason="Set CTRLAI_TEST_OPA_URL for real Core loader + OPA")
def test_real_core_loader_uses_http_pd_and_en_in_fresh_process():
    code = r'''
import json, os, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root.parent / "execution-evaluation/core"))
from runtime_api.pd_inprocess import PDInProcessDecisionSource
from runtime_api.pd_enforce import PDEnforcementBoundary
source = PDInProcessDecisionSource(pd_root=root)
try:
    assert source.ready, source.readiness
    boundary = PDEnforcementBoundary(source)
    body = json.loads((root / "docs/contract/examples/d1_send_external.json").read_text(encoding="utf-8"))
    result = boundary.enforce(body)
    assert result.en_result["decision"] == result.pd_result["decision"]
    print(json.dumps({"ready": source.ready, "decision": result.decision}))
finally:
    source.close()
'''
    env = {**os.environ, "DECISION_OPA_URL": URL, "PYTHONUTF8": "1"}
    result = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT)],
                            cwd=ROOT.parent / "execution-evaluation/core", env=env,
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["ready"] is True
