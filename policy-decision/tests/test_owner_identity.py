"""Owner separation without an OPA process; policy decisions here are fixtures."""
import copy
import json
from pathlib import Path

import pytest

import engine
from adapter.pei import parse_request, InvalidEvaluationInput
from adapter.owner_identity import session_key
from audit.history import DecisionHistory
from service import DecisionService, Settings

EXAMPLE = json.loads((Path(__file__).resolve().parents[1] / "docs/contract/examples/d1_send_external.json").read_text(encoding="utf-8"))
OWNERS = [dict(company_id="company-01", user_id=f"emp-00{i}", device_id=f"pc-00{i}") for i in (1, 2)]


def body(owner):
    value = copy.deepcopy(EXAMPLE)
    value["policy_evaluation_input"]["identity"] = owner
    return value


def test_history_and_parser_use_owner_plus_session():
    history = DecisionHistory()
    for owner in OWNERS:
        value = body(owner)
        parsed = parse_request(value, allow_legacy=False)
        assert parsed.pei["identity"] == owner
        key = engine.session_of(parsed, value)
        assert key == session_key(parsed.pei["session_id"], owner)
        assert history.lookup(key)["records"] == []
        history.record(key, parsed.pei, {"decision": "DENY"})
        assert len(history.lookup(key)["records"]) == 1


def test_bad_owner_is_rejected_before_policy():
    with pytest.raises(InvalidEvaluationInput):
        parse_request(body({}), allow_legacy=False)


def test_service_cache_and_result_lookup_do_not_cross_owners(monkeypatch):
    # Isolate the service's store keys from OPA readiness and policy execution.
    monkeypatch.setattr(DecisionService, "_load", lambda self: None)
    service = DecisionService(Settings())
    monkeypatch.setattr(service, "_ready", lambda checks: True)
    service._policy_path = Path("synthetic-policy-not-read")
    seen = []
    def decide(value, **kwargs):
        seen.append(value["policy_evaluation_input"]["identity"])
        return {"decision": "DENY"}
    monkeypatch.setattr(engine, "decide", decide)
    for owner in OWNERS:
        result = service.evaluate(body(owner))
        assert result.status == 202
        pei = body(owner)["policy_evaluation_input"]
        assert service.result_for(pei["session_id"], pei["call_id"], identity=owner) is not None
    assert len(seen) == 2
    service.evaluate(body(OWNERS[0]))
    assert len(seen) == 2
