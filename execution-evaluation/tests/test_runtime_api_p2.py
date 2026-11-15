"""Stage P2: PROFILE_READY -> real evaluate_call() -> PEI_READY, read via the
protected /pei endpoint. Mock Profile Server as in P1 (contract-shaped records
from the repo's own hash recipes); the real Static Profile Server is a separate,
reported step. A PEI here is pre-execution evidence -- never a verdict, never
permission to run the tool.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from capability_supply import hashing
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from reach.authorization import Boundary
from runtime_api import EvaluationEngine, EvaluationStore, ProfileSupplier, create_app
from runtime_api.engine import load_cbase

import test_capability_supply as cs
from test_runtime_api_p1 import _CountingProfileServer
from test_runtime_api import BUILT_IN_REQUEST, MCP_REQUEST, post

ROOT = Path(__file__).resolve().parents[1]
SERVER_ID = "google_workspace"
TOKEN = "test-internal-token"


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def corpus_hash(tools):
    return hashing.metadata_hash(tools)


@pytest.fixture(scope="module")
def records(tools, corpus_hash):
    classified = classify_tools(tools, default_config(), server=SERVER_ID)
    by_name = {t["name"]: t for t in tools}
    return {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus_hash)
            for c in classified}


def _client(url, *, token=TOKEN, boundary=None, max_sessions=1000,
            catalogue_ttl=300.0, timeout=10.0):
    store = EvaluationStore()
    supplier = ProfileSupplier(url, timeout=timeout, synchronous=True,
                               catalogue_ttl=catalogue_ttl)
    engine = EvaluationEngine(boundary=boundary, max_sessions=max_sessions)
    client = TestClient(create_app(store, supplier=supplier, engine=engine,
                                   pei_auth_token=token),
                        raise_server_exceptions=True)
    return client, store, engine


def _req(i, tool_name="send_gmail_message", session=None, call=None,
         epoch=None):
    """A PRE body. `epoch` = the session's bound state_epoch for a LATER call
    of a session (continuity); default = a session start (2026-11-05)."""
    return {"request_id": f"req-{i}",
            "session_id": session or f"sess-{i}",
            "call_id": call or f"call-{i}",
            "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                     "tool_name": tool_name},
            "arguments": {"to": "someone@example-corp.test", "subject": "s",
                          "body": "b"},
            "context": {"data_source": "SYNTHETIC",
                        "continuity": ({"state_epoch": epoch} if epoch is not None
                                       else {"session_start": True})}}


def _pei(client, status_url, token=TOKEN):
    return client.get(status_url + "/pei",
                      headers={"Authorization": f"Bearer {token}"})


# ------------------------------------------------------- the whole path

def test_known_tool_reaches_pei_ready_and_pei_is_pre_execution(records, tools):
    with _CountingProfileServer(records) as server:
        client, store, _ = _client(server.url)
        body = post(client, _req("A")).json()
        assert body["status"] == "PEI_READY"
        for forbidden in ("decision", "directive", "verdict", "allow",
                          "policy_evaluation_input"):
            assert forbidden not in body, forbidden  # receipt stays thin

        got = _pei(client, body["status_url"])
        assert got.status_code == 200
        payload = got.json()
        assert payload["status"] == "PEI_READY"
        assert payload["stage"] == "PRE_EXECUTION", "PEI is before this call runs"
        pei = payload["policy_evaluation_input"]
        assert isinstance(pei["fields"], list) and len(pei["fields"]) > 0
        # No verdict and no result of THIS call is present.
        for forbidden in ("decision", "directive", "verdict", "execution",
                          "result"):
            assert forbidden not in pei, forbidden
        # Original server-made profile identifiers, not re-derived.
        ref = payload["profile_ref"]
        assert ref["profile_id"] == records["send_gmail_message"]["profile"]["profile_id"]
        assert ref["profile_version"] == records["send_gmail_message"]["profile"]["profile_version"]


def test_pei_equals_evaluator_output_verbatim(records, tools, corpus_hash):
    """The stored PEI must be exactly what Evaluator.evaluate_call returns for
    the same first call -- not a reshaped or trimmed copy."""
    with _CountingProfileServer(records) as server:
        client, store, _ = _client(server.url)
        body = post(client, _req("VB")).json()
        served = _pei(client, body["status_url"]).json()["policy_evaluation_input"]

    from evaluation import Evaluator
    classified = classify_tools(tools, default_config(), server=SERVER_ID)
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID,
                   boundary=Boundary(note="no C_base supplied by configuration; "
                                          "this boundary constrains nothing "
                                          "(explicit, not an inferred or "
                                          "pretended limit)"))
    ev.begin(data_source="SYNTHETIC")
    expected = ev.evaluate_call("send_gmail_message",
                                _req("VB")["arguments"], server=SERVER_ID)["policy_evaluation_input"]
    assert served == expected


# ------------------------------------------------- no local classification

def test_the_p2_path_never_classifies_locally(records, monkeypatch):
    calls = {"n": 0}

    def forbidden(*a, **k):
        calls["n"] += 1
        raise AssertionError("local classify_tools ran on the P2 path")

    import profiler.classifier
    import runtime.gateway
    monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
    assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
    with _CountingProfileServer(records) as server:
        client, _, _ = _client(server.url)
        assert post(client, _req("NLC")).json()["status"] == "PEI_READY"
    assert calls["n"] == 0


@pytest.mark.parametrize("flavour,code", [
    ("missing", "PROFILE_RESPONSE_INVALID"),
    ("server_error", "PROFILE_SERVER_UNAVAILABLE"),
])
def test_a_broken_supply_yields_no_pei(records, flavour, code):
    kw = {"missing": ("send_gmail_message",)} if flavour == "missing" else {"status": 500}
    with _CountingProfileServer(records, **({"missing": kw["missing"]} if flavour == "missing" else {"status": 500})) as server:
        client, store, _ = _client(server.url)
        body = post(client, _req("BRK")).json()
        assert body["status"] == "FAILED"
        got = _pei(client, body["status_url"])
        assert got.status_code == 409
        assert got.json()["error"]["code"] == "EVALUATION_FAILED"


def test_an_unknown_tool_makes_no_pei(records):
    with _CountingProfileServer(records) as server:
        client, _, _ = _client(server.url)
        body = post(client, _req("UNK", tool_name="nope_not_here")).json()
        assert body["status"] == "FAILED"
        # TOOL_NOT_IN_METADATA from P1; still no PEI, server untouched.
        assert _pei(client, body["status_url"]).status_code == 409


# ------------------------------------------------ sessions and idempotency

def test_a_replay_returns_the_same_evaluation_and_pei(records):
    with _CountingProfileServer(records) as server:
        client, store, _ = _client(server.url)
        first = post(client, _req("RP")).json()
        again = post(client, _req("RP")).json()
        assert again["evaluation_id"] == first["evaluation_id"]
        assert again["status"] == "PEI_READY"
        assert len(store) == 1
        a = _pei(client, first["status_url"]).json()["policy_evaluation_input"]
        b = _pei(client, again["status_url"]).json()["policy_evaluation_input"]
        assert a == b


def test_a_second_distinct_call_in_a_session_is_refused_busy(records):
    with _CountingProfileServer(records) as server:
        client, store, engine = _client(server.url)
        one = post(client, _req("S1", session="sess-X", call="call-1")).json()
        assert one["status"] == "PEI_READY"
        two = post(client, _req("S2", session="sess-X", call="call-2",
                                epoch=one["state_epoch"])).json()
        # No P3 to advance S(t): the session's next distinct call is refused,
        # never evaluated against a fresh S(0).
        assert two["status"] == "FAILED"
        got = _pei(client, two["status_url"])
        assert got.status_code == 409 and got.json()["error"]["code"] == "EVALUATION_FAILED"
        view = client.get(two["status_url"]).json()
        assert view["failure"] == {"code": "SESSION_BUSY", "retryable": True}
        assert engine.session_count() == 1


def test_distinct_sessions_are_isolated(records):
    with _CountingProfileServer(records) as server:
        client, _, engine = _client(server.url)
        a = post(client, _req("A", session="sess-A", call="call-a")).json()
        b = post(client, _req("B", session="sess-B", call="call-b",
                              )).json()
        assert a["status"] == "PEI_READY" and b["status"] == "PEI_READY"
        assert engine.session_count() == 2


def test_session_capacity_is_bounded_and_retryable(records):
    with _CountingProfileServer(records) as server:
        client, store, engine = _client(server.url, max_sessions=1)
        a = post(client, _req("CAP1", session="s-1", call="c-1")).json()
        assert a["status"] == "PEI_READY"
        b = post(client, _req("CAP2", session="s-2", call="c-2")).json()
        assert b["status"] == "FAILED"
        assert client.get(b["status_url"]).json()["failure"] == {
            "code": "SESSION_CAPACITY", "retryable": True}


# --------------------------------------------------------- PEI auth guard

def test_pei_requires_auth_and_hides_existence(records):
    with _CountingProfileServer(records) as server:
        client, _, _ = _client(server.url)
        body = post(client, _req("AUTH")).json()
        url = body["status_url"] + "/pei"
        # no header
        assert client.get(url).status_code == 401
        # wrong token
        assert client.get(url, headers={"Authorization": "Bearer wrong"}).status_code == 401
        # a non-existent id with a WRONG token still 401, not 404 (no leak)
        missing = "/v1/runtime/evaluations/eval-does-not-exist/pei"
        assert client.get(missing, headers={"Authorization": "Bearer wrong"}).status_code == 401
        # right token works
        assert client.get(url, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_pei_endpoint_disabled_when_no_token(records):
    with _CountingProfileServer(records) as server:
        client, _, _ = _client(server.url, token=None)
        body = post(client, _req("NOAUTH")).json()
        got = client.get(body["status_url"] + "/pei")
        assert got.status_code == 503
        assert got.json()["error"]["code"] == "PEI_ENDPOINT_DISABLED"


def test_pei_not_ready_is_distinct(records):
    # A record that has NOT reached PEI_READY returns a distinct, retryable
    # 409 PEI_NOT_READY (here held at PROFILE_READY with evaluation disabled),
    # separate from EVALUATION_FAILED and from EVALUATION_NOT_FOUND.
    with _CountingProfileServer(records) as server:
        store = EvaluationStore()
        supplier = ProfileSupplier(server.url, timeout=10.0, synchronous=True,
                                   catalogue_ttl=0)
        engine = EvaluationEngine()
        client = TestClient(create_app(store, supplier=supplier, engine=engine,
                                       pei_auth_token=TOKEN,
                                       enable_evaluation=False),
                            raise_server_exceptions=True)
        body = post(client, _req("NR")).json()
        assert body["status"] == "PROFILE_READY"
        got = _pei(client, body["status_url"])
        assert got.status_code == 409
        err = got.json()["error"]
        assert err["code"] == "PEI_NOT_READY"
        assert err["retryable"] is True


# ------------------------------------------------------- expiry on wait

def test_a_profile_that_expired_while_waiting_makes_no_pei(records, tools, corpus_hash):
    from datetime import datetime, timedelta, timezone
    soon = (datetime.now(timezone.utc) + timedelta(seconds=1)) \
        .isoformat().replace("+00:00", "Z")
    served = dict(records)
    served["send_gmail_message"] = cs.build_record(
        records["send_gmail_message"]["profile"]["core_result"],
        next(t for t in tools if t["name"] == "send_gmail_message"),
        corpus_hash, expires_at=soon)
    with _CountingProfileServer(served) as server:
        # Disable the P2 hand-off so the record rests at PROFILE_READY, wait
        # past expiry, then drive the engine directly -- the currency re-check
        # must refuse to build a PEI from the now-stale catalogue.
        store = EvaluationStore()
        supplier = ProfileSupplier(server.url, timeout=10.0, synchronous=True,
                                   catalogue_ttl=300.0)
        engine = EvaluationEngine()
        client = TestClient(create_app(store, supplier=supplier, engine=engine,
                                       pei_auth_token=TOKEN,
                                       enable_evaluation=False),
                            raise_server_exceptions=True)
        body = post(client, _req("EXP")).json()
        assert body["status"] == "PROFILE_READY"
        time.sleep(1.2)
        engine.on_profile_ready(store, body["evaluation_id"],
                                load_metadata(ROOT / "examples" / "metadata"
                                              / "google_workspace_tools.json"))
        view = client.get(body["status_url"]).json()
        assert view["status"] == "FAILED"
        assert view["failure"]["code"] == "PROFILE_EXPIRED"


# --------------------------------------- catalogue not pinned by terminal records

def test_terminal_records_release_their_catalogue(records):
    with _CountingProfileServer(records) as server:
        client, store, _ = _client(server.url)
        body = post(client, _req("REL")).json()
        rec = store.get(body["evaluation_id"])
        assert rec.status == "PEI_READY"
        assert rec.catalogue is None, "a PEI_READY record pins no catalogue"
        assert rec.pei is not None
        # a FAILED record too
        bad = post(client, _req("REL2", tool_name="nope")).json()
        assert store.get(bad["evaluation_id"]).catalogue is None


# ------------------------------------------------------------- C_base supply

def test_cbase_comes_only_from_trusted_config():
    unconfigured = load_cbase({})
    assert unconfigured.capability == {}, "unset C_base constrains nothing"
    assert "constrains nothing" in unconfigured.note
    configured = load_cbase({"ARSF_CBASE_JSON":
                             json.dumps({"capability": {"action": ["READ"]}})})
    assert dict(configured.capability) == {"action": frozenset({"READ"})}


def test_nonfinite_catalogue_ttl_is_rejected():
    for bad in ("nan", "inf", "-inf"):
        with pytest.raises(ValueError):
            ProfileSupplier("http://x", catalogue_ttl=float(bad))


# ----------------------------------------------------------- log hygiene

def test_p2_logs_carry_only_server_made_values(records, caplog):
    with _CountingProfileServer(records) as server:
        client, _, _ = _client(server.url)
        with caplog.at_level(logging.DEBUG):
            post(client, _req("LOGCHK"))
    joined = "\n".join(r.getMessage() for r in caplog.records)
    for leaked in ("example-corp.test", "send_gmail_message", "google_workspace",
                   "someone@"):
        assert leaked not in joined, leaked
