"""Synthetic catalogues: real Core store/engine, no real MCP, RDS or model calls."""
import copy

import pytest

import catalogue_v11_synthetic as syn
from capability_supply.catalogue_v11 import get_active, get_catalogue
from runtime_api import EvaluationEngine, EvaluationStore, create_app
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.d1 import build_d1
from runtime_api.owner_identity import session_key
from fastapi.testclient import TestClient
from profiler.classifier import classify_tools
from profiler.loader import default_config

OWNERS = [dict(company_id="company-01", user_id=f"emp-00{i}", device_id=f"pc-00{i}") for i in (1, 2)]


def body(owner):
    return dict(request_id="request", session_id="same-session", call_id="same-call",
                tool=dict(origin="mcp", tool_name="search_drive_files", mcp_server_id=syn.SERVER_ID),
                arguments={"query": "budget", "user_google_email": "agent@example-corp.test"},
                context=dict(data_source="SYNTHETIC", continuity={"session_start": True}, identity=owner))


def test_transport_encodes_owner_on_both_catalogue_routes(monkeypatch):
    from urllib.parse import urlsplit, parse_qs
    import capability_supply.catalogue_v11 as transport
    urls = []
    monkeypatch.setattr(transport, "_get_json", lambda url, **kwargs: urls.append(url) or {})
    get_active("http://127.0.0.1", mcp_server_id="notion", identity=OWNERS[0])
    get_catalogue("http://127.0.0.1", "catalogue", identity=OWNERS[0])
    for url in urls:
        query = parse_qs(urlsplit(url).query)
        assert all(query[k] == [v] for k, v in OWNERS[0].items())


def test_same_session_and_call_are_independent_owners_and_d1_keeps_owner(tools, monkeypatch):
    import runtime_api.catalogue_supply as supply
    normalized = syn.normalized(tools)
    cores = classify_tools(normalized, default_config(), server=syn.SERVER_ID)
    cat = syn.build(normalized, {c["tool"]: c for c in cores})
    fetched = []

    def active(url, *, identity, **kwargs):
        return {**copy.deepcopy(cat["active"]), "identity": identity, "source_connection_id": identity["device_id"]}

    def catalogue(url, catalogue_id, *, identity, **kwargs):
        fetched.append(identity)
        return {**copy.deepcopy(cat["p8"]), "identity": identity, "source_connection_id": identity["device_id"]}

    monkeypatch.setattr(supply, "get_active", active)
    monkeypatch.setattr("capability_supply.catalogue_v11.get_catalogue", catalogue)
    store, engine = EvaluationStore(), EvaluationEngine()
    supplier = CatalogueSupplier("http://127.0.0.1", synchronous=True)
    client = TestClient(create_app(store, supplier=supplier, engine=engine,
                                  result_auth_token="owner-result-token"))
    replies = [client.post("/v1/runtime/evaluations", json=body(owner)) for owner in OWNERS]
    assert all(r.status_code == 202 for r in replies)
    ids = [r.json()["evaluation_id"] for r in replies]
    assert ids[0] != ids[1]
    for eid, owner in zip(ids, OWNERS):
        record = store.get(eid)
        assert record.status == "PEI_READY"
        assert build_d1(record)["policy_evaluation_input"]["identity"] == owner
        assert session_key("same-session", owner) in engine._sessions
    assert len(fetched) == 2  # same content must not cross the owner cache boundary
    retry = client.post("/v1/runtime/evaluations", json=body(OWNERS[0]))
    assert retry.json()["evaluation_id"] == ids[0]
    settled = client.post(f"/v1/runtime/evaluations/{ids[0]}/result",
                          headers={"Authorization": "Bearer owner-result-token"},
                          json=dict(request_id="callback", session_id="same-session", call_id="same-call",
                                    execution="NOT_EXECUTED", result=None))
    assert settled.status_code == 200
    next_call = body(OWNERS[0])
    next_call["call_id"] = "second-call"
    next_call["context"]["continuity"] = {"state_epoch": replies[0].json()["state_epoch"]}
    next_reply = client.post("/v1/runtime/evaluations", json=next_call)
    assert store.get(next_reply.json()["evaluation_id"]).status == "PEI_READY"
    assert store.get(ids[1]).status == "PEI_READY"  # B's pending call was not settled


def test_owner_mismatch_is_not_accepted(monkeypatch):
    import runtime_api.catalogue_supply as supply
    monkeypatch.setattr(supply, "get_active", lambda *a, **kw: {"identity": OWNERS[1]})
    store = EvaluationStore()
    supplier = CatalogueSupplier("http://127.0.0.1", synchronous=True)
    client = TestClient(create_app(store, supplier=supplier))
    response = client.post("/v1/runtime/evaluations", json=body(OWNERS[0]))
    record = store.get(response.json()["evaluation_id"])
    assert record.status == "FAILED"


def test_strict_mode_rejects_missing_identity(monkeypatch):
    monkeypatch.setenv("ARSF_REQUIRE_IDENTITY", "true")
    request = body(OWNERS[0])
    del request["context"]["identity"]
    assert TestClient(create_app()).post("/v1/runtime/evaluations", json=request).status_code == 400


def test_builtin_supply_keeps_owner_in_both_queries_and_separates_cache(monkeypatch):
    import urllib.parse
    import capability_supply.catalogue_v11 as transport
    from test_builtin_supply_overlay import builtin_catalogue, AGENT
    raw = builtin_catalogue()
    calls = []
    def get_json(url, **kwargs):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        owner = {k:query[k][0] for k in ("company_id","user_id","device_id")}
        assert owner in OWNERS
        active = urllib.parse.urlsplit(url).path.endswith("/active")
        if active:
            assert query["tool_origin"] == ["HERMES_BUILTIN"]
            assert query["agent_id"] == [AGENT]
            assert "mcp_server_id" not in query
        calls.append((active,owner["user_id"]))
        response = copy.deepcopy(raw["active"] if active else raw["p8"])
        response.update(identity=owner, source_connection_id="connection-"+owner["user_id"])
        return response
    monkeypatch.setattr(transport, "_get_json", get_json)
    store = EvaluationStore()
    supplier = CatalogueSupplier("http://127.0.0.1", synchronous=True, builtin_agent_id=AGENT)
    client = TestClient(create_app(store, supplier=supplier))
    for owner in OWNERS:
        request = body(owner)
        request["tool"] = dict(origin="built_in",tool_name="read_file",agent_id=AGENT)
        request["arguments"] = {"path":"example.txt"}
        reply = client.post("/v1/runtime/evaluations",json=request)
        assert reply.status_code == 202, reply.text
        record = store.get(reply.json()["evaluation_id"])
        assert record.status == "PEI_READY", record.failure
        assert build_d1(record)["policy_evaluation_input"]["identity"] == owner
    assert calls == [(True,"emp-001"),(False,"emp-001"),(True,"emp-002"),(False,"emp-002")]
