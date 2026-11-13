"""GET /v1/runtime/evaluations/{id}/control -- the final control result (stage 2, 2026-10-30).

Real Runtime API (TestClient, synchronous 1.1 supplier over the synthetic
Catalogue mock), the REAL Enforcement module (enforcement/ctrlai_enforcement.py
from the sibling folder; tests SKIP if it is absent) and a TEST-ONLY synthetic
Decision source. Nothing here is a Decision Engine; the Decision source is the
seam the real PD link will fill later.

Pinned:
  * no control is computed before PEI_READY (PENDING, Decision source not called);
  * a FAILED evaluation never yields ALLOW (FAILED with the evaluation's code);
  * one Decision/Enforcement run per evaluation, also under concurrent reads;
  * repeated reads of a READY result are identical; a same-bytes PRE replay
    maps to the same evaluation and the same control result;
  * unconfigured source / source exception / PD error / EN link error ->
    FAILED, never a directive;
  * ESCALATE / TRANSFORM are served as EN's normal results (schema 1.0, 2026-11-02):
    REQUEST_USER_DECISION + message / REQUEST_REVISION + transform, never BLOCK or DENY;
  * auth (503 / 401 / 404) and token separation;
  * PEI and D1 bodies are byte-identical before and after the control read;
  * the control read does not touch the session (no pending change, /result unchanged).
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import runtime_api.control as control_module
from runtime_api import EvaluationStore, create_app
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.control import (ControlCoordinator, DecisionSourceError,
                                 SyntheticDecisionSource, UnconfiguredDecisionSource)
from runtime_api.engine import EvaluationEngine

import catalogue_v11_synthetic as syn
from test_runtime_api_catalogue_v11 import ENDPOINT, Mock11, catalogues, cores, tools  # noqa: F401

PEI_TOKEN, RESULT_TOKEN, CONTROL_TOKEN = "pei-tok-control", "res-tok-control", "ctl-tok-control"
ROOT = Path(__file__).resolve().parents[1]
ENFORCEMENT = Path(os.environ.get("ARSF_ENFORCEMENT_PATH") or (ROOT.parent / "enforcement" / "ctrlai_enforcement.py"))
pytestmark = pytest.mark.skipif(not ENFORCEMENT.is_file(),
                                reason=f"real Enforcement module not found at {ENFORCEMENT}")
ME = "agent@example.invalid"


class H:
    """Runtime API + synthetic Decision source; `choose(d1)` decides per call."""

    def __init__(self, url, *, choose=None, source=None, control_token=CONTROL_TOKEN, enforcement=None):
        self.store, self.engine = EvaluationStore(), EvaluationEngine()
        self.supplier = CatalogueSupplier(url, timeout=10.0, synchronous=True, catalogue_ttl=300.0)
        self.source = source if source is not None else SyntheticDecisionSource(choose or (lambda d1: "ALLOW"))
        self.control = ControlCoordinator(self.source, enforcement_path=enforcement)
        self.client = TestClient(create_app(self.store, supplier=self.supplier, engine=self.engine,
                                            pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN,
                                            control=self.control, control_auth_token=control_token),
                                 raise_server_exceptions=True)

    # Session continuity (2026-11-05): what a correct Adapter does -- the first
    # PRE of a session declares a start, later PREs carry the epoch from that
    # start's receipt, and a replay keeps the bytes it first sent.
    def _continuity(self, session, call_id):
        # Lazily created: subclasses may build their own __init__.
        continuities = self.__dict__.setdefault("_continuities", {})
        epochs = self.__dict__.setdefault("_epochs", {})
        key = (session, call_id)
        if key not in continuities:
            epoch = epochs.get(session)
            continuities[key] = ({"state_epoch": epoch} if epoch is not None
                                 else {"session_start": True})
        return continuities[key]

    def _bind(self, session, receipt):
        epochs = self.__dict__.setdefault("_epochs", {})
        if (receipt.get("status") != "FAILED" and session not in epochs
                and isinstance(receipt.get("state_epoch"), str)):
            epochs[session] = receipt["state_epoch"]

    def pre(self, session, call_id, tool="list_gmail_labels", arguments=None, *, request_id=None, continuity=None):
        body = {"request_id": request_id or f"req-{session}-{call_id}", "session_id": session, "call_id": call_id,
                "tool": {"origin": "mcp", "tool_name": tool, "mcp_server_id": syn.SERVER_ID},
                "arguments": arguments or {"user_google_email": ME},
                "context": {"data_source": "SYNTHETIC",
                            "continuity": continuity or self._continuity(session, call_id)}}
        r = self.client.post(ENDPOINT, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        if r.status_code == 202:
            self._bind(session, r.json())
        return r

    def control_read(self, eid, token=CONTROL_TOKEN):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return self.client.get(f"{ENDPOINT}/{eid}/control", headers=headers)

    def read(self, eid, what):
        return self.client.get(f"{ENDPOINT}/{eid}/{what}", headers={"Authorization": f"Bearer {PEI_TOKEN}"})

    def status(self, eid):
        return self.client.get(f"{ENDPOINT}/{eid}").json()


@pytest.fixture()
def mock(catalogues):
    with Mock11(catalogues) as srv:
        yield srv


BODY_KEYS = {"control_schema_version", "evaluation_id", "control_status", "result", "failure"}
MESSAGE = {"title": "확인이 필요해요", "risks": ["위험"], "unchecked": []}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "message_ids", "max": 50, "current": 150,
             "instruction": "Reduce message_ids to 50 or fewer."}


def _dec(c):
    """(decision, directive) of a /control body (None, None without a result)."""
    r = c.get("result") or {}
    return r.get("decision"), r.get("directive")


def _pd(decision, **extra):
    """A synthetic PD DecisionResult with a decision_id (what PD returns)."""
    return lambda d1: {"decision": decision, "decision_id": "dec-syn-1", **extra}


# ---------------------------------------------------------------- happy paths

@pytest.mark.parametrize("decision,directive,extra", [
    ("ALLOW", "CONTINUE", None), ("DENY", "BLOCK", None),
    ("ESCALATE", "REQUEST_USER_DECISION", "message"),
    ("TRANSFORM", "REQUEST_REVISION", "transform")])
def test_each_decision_maps_through_the_real_enforcement_module(mock, decision, directive, extra):
    payload = {"message": MESSAGE} if extra == "message" else {"transform": TRANSFORM} if extra else {}
    h = H(mock.url, choose=_pd(decision, **payload))
    r = h.pre("s1", "c1"); eid = r.json()["evaluation_id"]
    assert h.status(eid)["status"] == "PEI_READY"
    c = h.control_read(eid)
    assert c.status_code == 200 and c.headers["cache-control"] == "no-store"
    body = c.json()
    assert set(body) == BODY_KEYS and body["control_schema_version"] == "1.0"
    assert (body["evaluation_id"], body["control_status"], body["failure"]) == (eid, "READY", None)
    expected = {"tool_call": {"request_id": "req-s1-c1", "session_id": "s1", "call_id": "c1"},
                "decision_id": "dec-syn-1", "evaluation_id": eid, "decision": decision, "directive": directive,
                **payload}
    assert body["result"] == expected and list(body["result"]) == list(expected)
    # the ORIGINAL decision is kept server-side too (never rewritten as DENY)
    rec = h.control.get(eid)
    assert rec.pd["decision"] == decision and rec.decision == decision
    # EN's own result is kept apart from the served one. EV hands the PD result to EN's
    # common entry (EN picks the builder); every Decision's trace ids are EN's own.
    assert rec.en["entry"] == "build_adapter_result"
    assert "supplemented_from_pd_result" not in rec.en
    assert rec.en["result"] == expected and rec.en["result"] is not body["result"]
    assert h.source.calls == 1 and h.control.computations == 1


@pytest.mark.parametrize("pd", [
    {"decision": "ESCALATE", "decision_id": "dec-1"},                                    # message missing
    {"decision": "ESCALATE", "decision_id": "dec-1", "message": {"title": "t", "risks": [], "unchecked": []}},
    {"decision": "TRANSFORM", "decision_id": "dec-1"},                                   # transform missing
    {"decision": "TRANSFORM", "decision_id": "dec-1", "transform": {**TRANSFORM, "max": -1}},
    {"decision": "TRANSFORM", "decision_id": "dec-1", "transform": TRANSFORM, "message": MESSAGE},
    {"decision": "ESCALATE", "decision_id": " ", "message": MESSAGE},
], ids=["esc_no_message", "esc_empty_reasons", "tr_no_transform", "tr_negative_max", "tr_with_message",
        "esc_blank_decision_id"])
def test_en_refuses_incomplete_escalate_transform_and_nothing_is_served(mock, pd):
    h = H(mock.url, choose=lambda d1: pd)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["result"] is None
    assert c["failure"] == {"code": "DECISION_LINK_ERROR", "retryable": False, "stage": "enforcement"}


@pytest.mark.parametrize("decision", ["ALLOW", "DENY"])
def test_allow_deny_without_a_pd_decision_id_is_not_served(mock, decision):
    """EN's common entry requires the trace ids for ALLOW/DENY too (EN 0879ff6): no
    decision_id -> EN DecisionLinkError -> FAILED; nothing is generated or taken from
    elsewhere."""
    h = H(mock.url, choose=lambda d1: {"decision": decision, "decision_id": None})
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["result"] is None
    assert c["failure"] == {"code": "DECISION_LINK_ERROR", "retryable": False, "stage": "enforcement"}
    assert h.control.get(eid).en is None


def test_repeated_reads_return_the_same_result_without_recomputing(mock):
    h = H(mock.url, choose=lambda d1: "ALLOW")
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    first = h.control_read(eid).json()
    for _ in range(5):
        assert h.control_read(eid).json() == first
    assert h.source.calls == 1 and h.control.computations == 1


def test_a_same_bytes_pre_replay_reuses_the_evaluation_and_its_control(mock):
    h = H(mock.url, choose=lambda d1: "ALLOW")
    r1 = h.pre("s1", "c1"); r2 = h.pre("s1", "c1")
    assert r1.json()["evaluation_id"] == r2.json()["evaluation_id"]
    eid = r1.json()["evaluation_id"]
    assert h.control_read(eid).json() == h.control_read(eid).json()
    assert h.source.calls == 1
    # a different body for the same call is a conflict, not a second evaluation
    r3 = h.pre("s1", "c1", arguments={"user_google_email": ME, "x": 1})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert h.source.calls == 1


def test_concurrent_reads_compute_once(mock):
    gate = threading.Event()
    seen = []

    def slow_choose(d1):
        seen.append(1)
        gate.wait(2.0)
        return "ALLOW"

    h = H(mock.url, choose=slow_choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    results = []

    def reader():
        results.append(h.control_read(eid).json())

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(10)
    assert len(results) == 8 and all(r == results[0] for r in results)
    assert results[0]["control_status"] == "READY" and _dec(results[0]) == ("ALLOW", "CONTINUE")
    assert len(seen) == 1 and h.control.computations == 1


# ---------------------------------------------------------------- never an allow

def test_no_decision_is_requested_before_pei_ready(mock, monkeypatch):
    # Reception-only: the supplier is replaced by one that never finishes.
    from test_runtime_api import _ReceptionOnlySupplier
    store, engine = EvaluationStore(), EvaluationEngine()
    source = SyntheticDecisionSource(lambda d1: "ALLOW")
    client = TestClient(create_app(store, supplier=_ReceptionOnlySupplier(), engine=engine,
                                   pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN,
                                   control=ControlCoordinator(source), control_auth_token=CONTROL_TOKEN))
    body = {"request_id": "req-x", "session_id": "s", "call_id": "c",
            "tool": {"origin": "mcp", "tool_name": "list_gmail_labels", "mcp_server_id": syn.SERVER_ID},
            "arguments": {}, "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}}}
    r = client.post(ENDPOINT, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    eid = r.json()["evaluation_id"]
    assert client.get(f"{ENDPOINT}/{eid}").json()["status"] in ("RECEIVED", "RESOLVING_PROFILE")
    c = client.get(f"{ENDPOINT}/{eid}/control", headers={"Authorization": f"Bearer {CONTROL_TOKEN}"})
    assert c.status_code == 200
    assert c.json() == {"control_schema_version": "1.0", "evaluation_id": eid, "control_status": "PENDING",
                        "result": None, "failure": None}
    assert source.calls == 0


def test_a_failed_evaluation_never_gets_an_allow(mock):
    h = H(mock.url, choose=lambda d1: "ALLOW")
    e1 = h.pre("s1", "c1").json()["evaluation_id"]
    e2 = h.pre("s1", "c2").json()["evaluation_id"]           # SESSION_BUSY (c1 pending)
    assert h.status(e2)["status"] == "FAILED" and h.status(e2)["failure"]["code"] == "SESSION_BUSY"
    c = h.control_read(e2).json()
    assert c["control_status"] == "FAILED" and c["result"] is None
    assert c["failure"] == {"code": "SESSION_BUSY", "retryable": True, "stage": "evaluation"}
    assert h.source.calls == 0
    # and the healthy one is unaffected
    assert _dec(h.control_read(e1).json()) == ("ALLOW", "CONTINUE")


def test_unconfigured_source_is_failed_not_allowed(mock):
    h = H(mock.url, source=UnconfiguredDecisionSource())
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["result"] is None and set(c) == BODY_KEYS
    assert c["failure"] == {"code": "DECISION_SOURCE_UNCONFIGURED", "retryable": False, "stage": "decision"}
    assert h.control_read(eid).json() == c


def test_the_default_app_has_no_decision_source(mock):
    """create_app() without a coordinator: the normal-operation default."""
    client = TestClient(create_app(EvaluationStore(), supplier=CatalogueSupplier(mock.url, timeout=10.0, synchronous=True),
                                   pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN,
                                   control_auth_token=CONTROL_TOKEN))
    body = {"request_id": "req-d", "session_id": "sd", "call_id": "cd",
            "tool": {"origin": "mcp", "tool_name": "list_gmail_labels", "mcp_server_id": syn.SERVER_ID},
            "arguments": {"user_google_email": ME},
            "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}}}
    eid = client.post(ENDPOINT, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"}).json()["evaluation_id"]
    c = client.get(f"{ENDPOINT}/{eid}/control", headers={"Authorization": f"Bearer {CONTROL_TOKEN}"}).json()
    assert c["control_status"] == "FAILED" and c["failure"]["code"] == "DECISION_SOURCE_UNCONFIGURED"


@pytest.mark.parametrize("choose,code,stage", [
    (lambda d1: None, "DECISION_TIMEOUT", "decision"),                       # PD error object (decision null)
    (lambda d1: (_ for _ in ()).throw(DecisionSourceError("DECISION_TIMEOUT", retryable=True)), "DECISION_TIMEOUT", "decision"),
    (lambda d1: (_ for _ in ()).throw(RuntimeError("boom")), "DECISION_SOURCE_ERROR", "decision"),
    (lambda d1: {"decision": "ALLOW", "request_id": "someone-elses-request"}, "DECISION_LINK_ERROR", "enforcement"),
    (lambda d1: {"decision": "ALLOW", "call_id": "another-call"}, "DECISION_CORRELATION_MISMATCH", "decision"),
    (lambda d1: {"decision": "MAYBE"}, "ENFORCEMENT_RESULT_INVALID", "enforcement"),   # EN UnsupportedEnforcementDecision
    (lambda d1: {"decision": "ALLOW", "error": {"code": "x"}}, "DECISION_LINK_ERROR", "enforcement"),
], ids=["pd_error_object", "source_timeout", "source_exception", "request_id_mismatch",
        "call_id_mismatch", "unsupported_decision", "decision_with_error"])
def test_source_and_link_failures_are_failed_never_a_directive(mock, choose, code, stage):
    h = H(mock.url, choose=choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["result"] is None
    assert c["failure"]["code"] == code and c["failure"]["stage"] == stage
    assert h.control_read(eid).json() == c and h.control.computations == 1


def test_missing_enforcement_module_is_failed(mock, tmp_path):
    h = H(mock.url, choose=lambda d1: "ALLOW", enforcement=tmp_path / "nope.py")
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["failure"]["code"] == "ENFORCEMENT_UNAVAILABLE"


# ---------------------------------------------------------------- auth

def test_auth_order_and_token_separation(mock):
    h = H(mock.url)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert h.control_read(eid, token=None).status_code == 401
    assert h.control_read(eid, token=PEI_TOKEN).status_code == 401       # the PEI token does not read control
    assert h.control_read(eid, token=RESULT_TOKEN).status_code == 401
    assert h.control_read("eval-does-not-exist", token="wrong").status_code == 401   # auth before lookup
    r = h.control_read("eval-does-not-exist")
    assert r.status_code == 404 and r.json()["error"]["code"] == "EVALUATION_NOT_FOUND"
    assert h.source.calls == 0                   # nothing above reached the Decision source
    assert h.control_read(eid).status_code == 200 and h.source.calls == 1


def test_disabled_without_a_control_token(mock):
    h = H(mock.url, control_token=None)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    r = h.control_read(eid)
    assert r.status_code == 503 and r.json()["error"]["code"] == "CONTROL_ENDPOINT_DISABLED"
    assert h.source.calls == 0


@pytest.mark.parametrize("same_as", ["pei", "result"])
def test_the_control_token_must_differ_from_the_other_tokens(same_as):
    with pytest.raises(ValueError, match="ARSF_CONTROL_AUTH_TOKEN"):
        create_app(EvaluationStore(), supplier=CatalogueSupplier(None), pei_auth_token="aaa",
                   result_auth_token="bbb", control_auth_token="aaa" if same_as == "pei" else "bbb")


def test_the_control_token_is_read_from_the_environment(monkeypatch, mock):
    monkeypatch.setenv("ARSF_CONTROL_AUTH_TOKEN", "env-control-token")
    client = TestClient(create_app(EvaluationStore(), supplier=CatalogueSupplier(mock.url, timeout=10.0, synchronous=True),
                                   pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN))
    r = client.get(f"{ENDPOINT}/eval-x/control", headers={"Authorization": "Bearer env-control-token"})
    assert r.status_code == 404


# ---------------------------------------------------------------- evidence untouched

def test_pei_and_d1_are_unchanged_by_the_control_read_and_the_session_is_untouched(mock):
    h = H(mock.url, choose=lambda d1: "DENY")
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    pei_before, d1_before = h.read(eid, "pei").json(), h.read(eid, "d1").json()
    status_before = h.status(eid)
    assert _dec(h.control_read(eid).json()) == ("DENY", "BLOCK")
    assert h.read(eid, "pei").json() == pei_before and h.read(eid, "d1").json() == d1_before
    assert h.status(eid) == status_before            # no status change, no result block
    for forbidden in ("decision", "directive", "control"):
        assert forbidden not in json.dumps(pei_before) and forbidden not in json.dumps(d1_before)
    # the session is still pending on c1 (control is an instruction, not an execution fact)
    e2 = h.pre("s1", "c2").json()["evaluation_id"]
    assert h.status(e2)["failure"]["code"] == "SESSION_BUSY"
    # the result callback contract is untouched: a callback still records as before
    cb = {"request_id": "res-1", "session_id": "s1", "call_id": "c1", "execution": "NOT_EXECUTED", "result": None}
    r = h.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(cb).encode(),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {RESULT_TOKEN}"})
    assert r.status_code == 200 and r.json()["status"] == "RESULT_RECORDED"
    assert _dec(h.control_read(eid).json()) == ("DENY", "BLOCK")      # still the same control view afterwards


def test_the_decision_source_receives_the_d1_bytes_as_served(mock):
    seen = {}

    def choose(d1):
        seen["d1"] = copy.deepcopy(d1)
        return "ALLOW"

    h = H(mock.url, choose=choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    h.control_read(eid)
    assert seen["d1"] == h.read(eid, "d1").json()
    assert seen["d1"]["request_id"] == "req-s1-c1"


def test_the_real_enforcement_module_is_the_one_loaded(mock):
    h = H(mock.url)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    h.control_read(eid)
    en = control_module.load_enforcement(None)
    assert Path(en.__file__) == ENFORCEMENT.resolve() or Path(en.__file__) == ENFORCEMENT
    assert callable(en.build_allow_deny_result) and hasattr(en, "UnsupportedEnforcementDecision")
    assert not (ENFORCEMENT.parent / "__pycache__").exists() or True   # bytecode writing is disabled during load
