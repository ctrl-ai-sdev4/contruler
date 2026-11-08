"""/control with the EN-result supply (ARSF_DECISION_SOURCE=pd-inprocess-enforce, transition stages 3-5, 2026-11-01/02).

Path under test:  /control -> ControlCoordinator -> PDEnforcementBoundary.enforce(d1)
                  -> PD DecisionService.decide_and_enforce(d1) (PD decides, EN builds INSIDE PD)
                  -> {pd_result, en_result} (PD 1bc012c, stage 4; since PD 508bc62 PD
                     builds en_result with EN's common entry build_adapter_result)
                  -> EV checks + keeps the EN result (control) and the PD result (audit,
                     server memory only) -> the schema-1.0 /control body whose `result` is
                     EN's normal result, ALL trace ids EN's own (nothing supplemented from
                     the PD result; a three-key ALLOW/DENY is an invalid EN result).
EV must not call PD again and must not call EN on this path.

DOUBLES   a fake EN-result supply returning real `EnforcedResult` objects (no PD/OPA):
          path selection, mapping, minimal acceptance checks, PD/EN id correspondence,
          failures (incl. PD code / retryable), non-exposure, concurrency.
REAL      the real PD + OPA + EN through the product loader, real EV D1s (Runtime API +
          Catalogue mock). Calls are COUNTED with a profile hook on the real code objects
          (PD decide_and_enforce / decide_for_enforcement, EN's common entry and the
          per-Decision builders, and who called them -- PD->EN calls come from enforce.py,
          builders inside EN from ctrlai_enforcement.py and are not extra EN calls).
          SKIPPED without a runnable OPA.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import runtime_api.control as control_module
import runtime_api.pd_enforce as pde
import runtime_api.pd_inprocess as pdi
from runtime_api import EvaluationStore, create_app
from runtime_api import __main__ as entry
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.control import (ControlCoordinator,
                                 SyntheticDecisionSource, control_from_environment)
from runtime_api.engine import EvaluationEngine

from test_runtime_api_catalogue_v11 import ENDPOINT, Mock11, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control import CONTROL_TOKEN, PEI_TOKEN, RESULT_TOKEN, H

ROOT = Path(__file__).resolve().parents[1]
PD_ROOT = Path(os.environ.get("ARSF_PD_ROOT") or (ROOT.parent / "policy-decision")).resolve()
EN_FILE = Path(os.environ.get("ARSF_ENFORCEMENT_PATH") or (ROOT.parent / "enforcement" / "ctrlai_enforcement.py")).resolve()
ME = "agent@example-corp.test"
BODY_KEYS = {"control_schema_version", "evaluation_id", "control_status", "result", "failure"}


def _dec(body):
    r = body.get("result") or {}
    return r.get("decision"), r.get("directive")


def _opa_bin():
    candidate = os.environ.get("DECISION_OPA_BIN") or shutil.which("opa")
    if not candidate:
        return None
    try:
        ok = subprocess.run([candidate, "version"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return candidate if ok else None


OPA = _opa_bin()
needs_real = pytest.mark.skipif(
    OPA is None or not (PD_ROOT / "enforce.py").is_file() or not EN_FILE.is_file(),
    reason="real PD decide_and_enforce via /control NOT verified in this run: needs runnable OPA, "
           "policy-decision/enforce.py and the Enforcement module")


class HE(H):
    """Runtime API with a given ControlCoordinator."""

    def __init__(self, url, control):
        self.store, self.engine = EvaluationStore(), EvaluationEngine()
        self.supplier = CatalogueSupplier(url, timeout=10.0, synchronous=True, catalogue_ttl=300.0)
        self.control, self.source = control, control.source
        self.client = TestClient(create_app(self.store, supplier=self.supplier, engine=self.engine,
                                            pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN,
                                            control=control, control_auth_token=CONTROL_TOKEN),
                                 raise_server_exceptions=True)


@pytest.fixture()
def mock(catalogues):
    with Mock11(catalogues) as srv:
        yield srv


@pytest.fixture()
def no_ev_en(monkeypatch):
    """EV's own Enforcement step must not run on the EN-result path."""
    calls = []
    monkeypatch.setattr(control_module, "load_enforcement",
                        lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("EV EN used")))
    return calls


# ============================================================== DOUBLES

class FakeModules:
    def __init__(self):
        self.intact = True

    def bindings_intact(self):
        return self.intact


class FakeSupply:
    """Stands in for PDEnforcementBoundary; returns REAL EnforcedResult objects."""
    name = "pd-inprocess-enforce"

    def __init__(self, choose):
        src = object.__new__(pdi.PDInProcessDecisionSource)
        src.ready, src._closed, src.calls, src.readiness = True, False, 0, {"checks": {}}
        src.decide = lambda d1: (_ for _ in ()).throw(AssertionError("DecisionSource.decide used"))
        src.close = lambda: None
        self.source, self.modules, self.choose, self.calls = src, FakeModules(), choose, 0
        self.lock = threading.Lock()

    def describe(self):
        return {"mode": self.name}

    def enforce(self, d1):
        with self.lock:
            self.calls += 1
        out = self.choose(d1)
        if isinstance(out, BaseException):
            raise out
        if isinstance(out, (pde.EnforcedResult, list, str)) or out is None:
            return out
        en, pd = out if isinstance(out, tuple) else (out, None)
        if pd is None:                       # this call's PD result, consistent with the EN result
            pd = pd_for(d1, en)
        return pde.EnforcedResult(en, _requested(d1), {}, pd_result=pd)


def _requested(d1):
    pei = d1["policy_evaluation_input"]
    return {"request_id": d1["request_id"], "evaluation_id": pei["evaluation_id"],
            "session_id": pei["session_id"], "call_id": pei["call_id"]}


def pd_for(d1, en, **over):
    """A PD DecisionResult-like dict for this D1 (what PD returns as `pd_result`)."""
    decision = en.get("decision") if isinstance(en, dict) else None
    base = {**_requested(d1), "decision": decision,
            "decision_id": (en.get("decision_id") if isinstance(en, dict) else None) or "dec-pd-1",
            "reason_code": "R-1", "matched_rule_ids": ["RULE-1"], "policy_version": "pv-1",
            "decided_at": "2026-11-01T00:00:00Z", "evaluation_digest": "sha256:d", "reason": "r",
            "error": None}
    base.update(over)
    return base


def _call(d1):
    pei = d1["policy_evaluation_input"]
    return {"request_id": d1["request_id"], "session_id": pei["session_id"], "call_id": pei["call_id"]}


def _eid(d1):
    return d1["policy_evaluation_input"]["evaluation_id"]


MESSAGE = {"title": "확인이 필요해요", "risks": ["위험"], "unchecked": []}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "ids", "max": 100, "current": 150, "instruction": "줄이세요"}
EN = {
    "ALLOW": lambda d1: {"tool_call": _call(d1), "decision_id": "dec-a1", "evaluation_id": _eid(d1),
                         "decision": "ALLOW", "directive": "CONTINUE"},
    "DENY": lambda d1: {"tool_call": _call(d1), "decision_id": "dec-d1", "evaluation_id": _eid(d1),
                        "decision": "DENY", "directive": "BLOCK"},
    "ESCALATE": lambda d1: {"tool_call": _call(d1), "decision_id": "dec-e1", "evaluation_id": _eid(d1),
                            "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION", "message": MESSAGE},
    "TRANSFORM": lambda d1: {"tool_call": _call(d1), "decision_id": "dec-t1", "evaluation_id": _eid(d1),
                             "decision": "TRANSFORM", "directive": "REQUEST_REVISION", "transform": TRANSFORM},
}


def _he(mock, choose):
    supply = FakeSupply(choose)
    return HE(mock.url, ControlCoordinator(enforced=supply)), supply


@pytest.mark.parametrize("decision,en_directive", [
    ("ALLOW", "CONTINUE"), ("DENY", "BLOCK"), ("ESCALATE", "REQUEST_USER_DECISION"),
    ("TRANSFORM", "REQUEST_REVISION")])
def test_doubles_each_decision_is_served_as_the_normal_result(mock, no_ev_en, decision, en_directive):
    h, supply = _he(mock, EN[decision])
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    d1_before, pei_before = h.read(eid, "d1").content, h.read(eid, "pei").content
    body = h.control_read(eid).json()
    rec = h.control.get(eid)
    d1 = json.loads(d1_before)
    en = EN[decision](d1)
    assert set(body) == BODY_KEYS and body["control_schema_version"] == "1.0"
    assert (body["evaluation_id"], body["control_status"], body["failure"]) == (eid, "READY", None)
    # EN's normal result, unchanged in meaning: same directive (never BLOCK for E/T)
    result = body["result"]
    assert list(result)[:5] == ["tool_call", "decision_id", "evaluation_id", "decision", "directive"]
    assert (result["decision"], result["directive"]) == (decision, en_directive)
    assert result["tool_call"] == en["tool_call"] == _call(d1)
    assert result["evaluation_id"] == eid
    # EN's own 5 / 6-key result as is: the trace ids are EN's (PD 508bc62), nothing supplemented
    assert result == en and list(result) == list(en)
    assert "supplemented_from_pd_result" not in rec.en
    assert rec.result == result and rec.result is not rec.en["result"]
    # the PD result is kept apart, for audit only (the record subset), never mixed into `en`
    assert rec.pd == {k: v for k, v in pd_for(d1, EN[decision](d1)).items()
                      if k in control_module.PD_RECORD_KEYS}
    assert rec.en["result"] == EN[decision](d1)                  # the EN result, kept as returned
    assert rec.en["result"]["directive"] == en_directive
    if decision == "ESCALATE":
        assert rec.en["result"]["message"] == MESSAGE
    if decision == "TRANSFORM":
        assert rec.en["result"]["transform"] == TRANSFORM
    assert rec.en["returned_decision_id"] == en["decision_id"] == rec.pd["decision_id"]
    assert rec.en["returned_evaluation_id"] == eid
    assert supply.calls == 1 and no_ev_en == [] and supply.source.calls == 0
    assert h.read(eid, "d1").content == d1_before and h.read(eid, "pei").content == pei_before


def test_doubles_repeated_concurrent_and_replayed_reads_call_the_supply_once(mock, no_ev_en):
    gate = threading.Event()

    def slow(d1):
        gate.wait(5)
        return EN["ALLOW"](d1)
    h, supply = _he(mock, slow)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    out = []
    threads = [threading.Thread(target=lambda: out.append(h.control_read(eid).json())) for _ in range(8)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(10)
    assert len(out) == 8 and all(o == out[0] for o in out) and _dec(out[0]) == ("ALLOW", "CONTINUE")
    for _ in range(3):
        assert h.control_read(eid).json() == out[0]
    assert h.pre("s1", "c1").json()["evaluation_id"] == eid           # same bytes -> same evaluation
    assert h.control_read(eid).json() == out[0]
    assert supply.calls == 1 and h.control.computations == 1
    # the session stays pending (no callback is produced): the next call is SESSION_BUSY, supply not called
    e2 = h.pre("s1", "c2").json()["evaluation_id"]
    c2 = h.control_read(e2).json()
    assert c2["failure"]["code"] == "SESSION_BUSY" and c2["result"] is None and supply.calls == 1


def _bad(base, **change):
    def f(d1):
        out = EN[base](d1)
        for k, v in change.items():
            if v is _DROP:
                out.pop(k)
            elif callable(v):
                out[k] = v(d1, out.get(k))
            else:
                out[k] = v
        return out
    return f


_DROP = object()
_OTHER_CALL = lambda d1, v: {**v, "call_id": "someone-else"}       # noqa: E731
_OTHER_REQ = lambda d1, v: {**v, "request_id": "req-other"}         # noqa: E731


@pytest.mark.parametrize("name,choose", [
    ("allow_extra_key", _bad("ALLOW", reason="x")),
    # the earlier three-key ALLOW/DENY (no trace ids) is not accepted on this path any more
    ("allow_three_keys", _bad("ALLOW", decision_id=_DROP, evaluation_id=_DROP)),
    ("deny_three_keys", _bad("DENY", decision_id=_DROP, evaluation_id=_DROP)),
    ("allow_without_decision_id", _bad("ALLOW", decision_id=_DROP)),
    ("deny_without_evaluation_id", _bad("DENY", evaluation_id=_DROP)),
    ("allow_decision_id_null", _bad("ALLOW", decision_id=None)),
    ("allow_decision_id_blank", _bad("ALLOW", decision_id="  ")),
    ("deny_decision_id_number", _bad("DENY", decision_id=7)),
    ("allow_evaluation_id_number", _bad("ALLOW", evaluation_id=1)),
    ("allow_other_evaluation", _bad("ALLOW", evaluation_id="eval-other")),
    ("deny_evaluation_id_padded", _bad("DENY", evaluation_id=lambda d1, v: f" {v} ")),
    ("allow_with_block", _bad("ALLOW", directive="BLOCK")),
    ("deny_with_continue", _bad("DENY", directive="CONTINUE")),
    ("allow_missing_tool_call", _bad("ALLOW", tool_call=_DROP)),
    ("allow_other_call", _bad("ALLOW", tool_call=_OTHER_CALL)),
    ("allow_other_request", _bad("ALLOW", tool_call=_OTHER_REQ)),
    ("allow_tool_call_extra_key", _bad("ALLOW", tool_call=lambda d1, v: {**v, "x": "y"})),
    ("unknown_decision", _bad("ALLOW", decision="MAYBE")),
    ("lowercase_allow", _bad("ALLOW", decision="allow")),
    ("escalate_other_evaluation", _bad("ESCALATE", evaluation_id="eval-other")),
    ("escalate_without_message", _bad("ESCALATE", message=_DROP)),
    ("escalate_empty_message", _bad("ESCALATE", message={"title": "t", "risks": [], "unchecked": []})),
    ("escalate_blank_decision_id", _bad("ESCALATE", decision_id=" ")),
    ("transform_bad_transform", _bad("TRANSFORM", transform={"operation": "OTHER"})),
    ("transform_with_continue", _bad("TRANSFORM", directive="CONTINUE")),
    ("too_large", _bad("ESCALATE", message={"title": "t", "risks": ["x" * 70000], "unchecked": []})),
    ("not_json", _bad("ESCALATE", message={"title": "t", "risks": ["r"], "unchecked": [], "n": float("nan")})),
])
def test_doubles_unacceptable_en_results_fail_and_are_never_corrected(mock, no_ev_en, name, choose):
    h, supply = _he(mock, choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert (body["control_status"], body["result"]) == ("FAILED", None), name
    assert body["failure"] == {"code": "EV_EN_RESULT_INVALID", "retryable": False, "stage": "enforcement"}
    assert h.control.get(eid).en["rejected"]
    assert h.control_read(eid).json() == body and supply.calls == 1


@pytest.mark.parametrize("returned", [None, "ALLOW", ["ALLOW"]])
def test_doubles_a_value_that_is_not_an_enforced_result_is_rejected(mock, no_ev_en, returned):
    h, _ = _he(mock, lambda d1: returned)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert h.control_read(eid).json()["failure"]["code"] == "EV_EN_RESULT_INVALID"


def test_doubles_a_pd_decision_result_shaped_dict_is_not_accepted(mock, no_ev_en):
    """Type confusion: a PD DecisionResult handed over as if it were an EN result."""
    def pd_like(d1):
        pei = d1["policy_evaluation_input"]
        return {"request_id": d1["request_id"], "evaluation_id": pei["evaluation_id"],
                "session_id": pei["session_id"], "call_id": pei["call_id"], "decision": "ALLOW",
                "decision_id": "dec-1", "reason_code": "NO_MATCHING_RULE"}
    h, _ = _he(mock, pd_like)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert body["control_status"] == "FAILED" and body["failure"]["code"] == "EV_EN_RESULT_INVALID"


@pytest.mark.parametrize("code,stage", [
    ("EV_PD_DECISION_UNAVAILABLE", "decision"), ("EV_DECISION_SOURCE_NOT_READY", "decision"),
    ("EV_DECISION_INPUT_MUTATED", "decision"), ("EV_EN_LINK_ERROR", "enforcement"),
    ("EV_PD_ENFORCE_CONFLICT", "enforcement"), ("EV_PD_ENFORCE_ERROR", "enforcement")])
def test_doubles_boundary_failures_are_failed_with_their_ev_code(mock, no_ev_en, code, stage):
    err = pde.EnforcementBoundaryError(code, "x", origin="ctrlai_enforcement.PDDecisionError")
    h, supply = _he(mock, lambda d1: err)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    # no PD code -> the EV code (never presented as PD's); retryable unknown -> false
    assert body["failure"] == {"code": code, "retryable": False, "stage": stage}
    assert body["result"] is None
    rec = h.control.get(eid)
    assert rec.en["failure"] == {"code": code, "origin": "ctrlai_enforcement.PDDecisionError",
                                 "pd_error_code": None, "pd_retryable": None, "pd_ids": {}}
    assert rec.pd is None
    assert h.control_read(eid).json() == body and supply.calls == 1


SECRET = "internal: /srv/pd/policy.rego line 7 token=abc"


def _unavailable(d1, code, retryable):
    """What the boundary raises for PD's enforce.DecisionUnavailable."""
    error = {"message": SECRET}
    if code is not None:
        error["code"] = code
    if retryable != "absent":
        error["retryable"] = retryable
    pd = pd_for(d1, {}, decision=None, decision_id="dec-err-1", error=error)
    return pde.EnforcementBoundaryError(
        "EV_PD_DECISION_UNAVAILABLE", "Policy Decision produced no Decision", origin="enforce.DecisionUnavailable",
        pd_error_code=code, retryable=None if retryable == "absent" else retryable,
        pd_ids={"request_id": pd["request_id"], "evaluation_id": pd["evaluation_id"], "decision_id": "dec-err-1"},
        pd_result=pd)


@pytest.mark.parametrize("code,retryable,external", [
    ("DECISION_SERVICE_UNAVAILABLE", True, {"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": True}),
    ("DECISION_TIMEOUT", True, {"code": "DECISION_TIMEOUT", "retryable": True}),
    ("INVALID_EVALUATION_INPUT", False, {"code": "INVALID_EVALUATION_INPUT", "retryable": False}),
    ("EVALUATION_DIGEST_MISMATCH", False, {"code": "EVALUATION_DIGEST_MISMATCH", "retryable": False}),
    # PD gave no retryable: answered false (conservative), NOT "PD said false"
    ("DECISION_SERVICE_UNAVAILABLE", None, {"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": False}),
    ("DECISION_SERVICE_UNAVAILABLE", "absent", {"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": False}),
    # PD gave no code: EV's own code, not claimed to be PD's
    (None, True, {"code": "EV_PD_DECISION_UNAVAILABLE", "retryable": True}),
])
def test_doubles_pd_decision_unavailable_passes_pd_code_and_retryable(mock, no_ev_en, caplog, code, retryable,
                                                                      external):
    caplog.set_level("DEBUG", logger="arsf.runtime_api")
    h, supply = _he(mock, lambda d1: _unavailable(d1, code, retryable))
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert set(body) == BODY_KEYS
    assert body["failure"] == {**external, "stage": "decision"}
    assert (body["control_status"], body["result"]) == ("FAILED", None)      # never a DENY / ALLOW
    rec = h.control.get(eid)
    kept_retryable = None if retryable == "absent" else retryable
    assert rec.en["failure"]["pd_error_code"] == code and rec.en["failure"]["pd_retryable"] is kept_retryable
    assert rec.en["failure"]["origin"] == "enforce.DecisionUnavailable"
    assert rec.en["failure"]["pd_ids"]["decision_id"] == "dec-err-1"
    assert rec.pd["decision"] is None and rec.pd["decision_id"] == "dec-err-1"   # PD's failed result, for audit
    # the error message stays in server memory only: not in /control, status, PEI, D1 or the log
    for text in (h.control_read(eid).text, json.dumps(h.status(eid)),
                 h.read(eid, "pei").text, h.read(eid, "d1").text, caplog.text):
        assert SECRET not in text and "dec-err-1" not in text
    assert h.control_read(eid).json() == body and supply.calls == 1      # cached; not recomputed


def test_doubles_a_retryable_failure_is_not_retried_by_ev(mock, no_ev_en):
    """Limitation (documented): FAILED is the confirmed control result of this
    evaluation. retryable=true tells the caller a NEW evaluation may succeed; EV does
    not re-run PD for the same evaluation, and a replayed identical PRE gets the same
    evaluation and the same FAILED."""
    answers = iter([lambda d1: _unavailable(d1, "DECISION_SERVICE_UNAVAILABLE", True), EN["ALLOW"]])
    h, supply = _he(mock, lambda d1: next(answers)(d1))
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    first = h.control_read(eid).json()
    assert first["failure"]["retryable"] is True
    assert h.pre("s1", "c1").json()["evaluation_id"] == eid
    assert h.control_read(eid).json() == first and supply.calls == 1    # no second PD call, no late ALLOW


def _with_pd(base, **pd_change):
    def f(d1):
        en = EN[base](d1)
        return en, pd_for(d1, en, **pd_change)
    return f


@pytest.mark.parametrize("name,choose", [
    ("pd_other_evaluation", _with_pd("ALLOW", evaluation_id="eval-other")),
    ("pd_other_request", _with_pd("ALLOW", request_id="req-other")),
    ("pd_other_session", _with_pd("DENY", session_id="s-other")),
    ("pd_other_call", _with_pd("ALLOW", call_id="c-other")),
    ("pd_without_decision_id", _with_pd("ALLOW", decision_id=None)),
    ("pd_blank_decision_id", _with_pd("DENY", decision_id="")),
    ("pd_with_error", _with_pd("ALLOW", error={"code": "X", "retryable": False})),
    ("pd_other_decision", _with_pd("ALLOW", decision="DENY")),
    ("pd_decision_missing", _with_pd("ALLOW", decision=None)),
    ("escalate_en_id_not_pd_id", _with_pd("ESCALATE", decision_id="dec-something-else")),
    ("allow_en_id_not_pd_id", _with_pd("ALLOW", decision_id="dec-something-else")),
    ("deny_en_id_not_pd_id", _with_pd("DENY", decision_id="dec-something-else")),
    ("allow_en_id_padded_vs_pd", lambda d1: (
        {**EN["ALLOW"](d1), "decision_id": " dec-a1 "}, pd_for(d1, EN["ALLOW"](d1)))),   # never trimmed
    ("deny_en_evaluation_not_pd", lambda d1: (
        EN["DENY"](d1), pd_for(d1, EN["DENY"](d1), evaluation_id="eval-other"))),
    ("transform_en_evaluation_not_pd", lambda d1: (
        {**EN["TRANSFORM"](d1)}, pd_for(d1, EN["TRANSFORM"](d1), evaluation_id="eval-other"))),
    ("pd_result_missing", lambda d1: pde.EnforcedResult(EN["ALLOW"](d1), _requested(d1), {}, pd_result=None)),
])
def test_doubles_pd_and_en_results_that_do_not_correspond_fail(mock, no_ev_en, name, choose):
    """The PD result must be THIS evaluation's Decision and the EN result must be
    built from it. Mismatches are rejected -- never overwritten from one side to the other."""
    h, supply = _he(mock, choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert (body["control_status"], body["result"]) == ("FAILED", None), name
    assert body["failure"] == {"code": "EV_PD_RESULT_MISMATCH", "retryable": False, "stage": "enforcement"}
    rec = h.control.get(eid)
    assert rec.en["rejected"] and rec.en["result"]["tool_call"]["call_id"] == "c1"   # kept as returned
    assert h.control_read(eid).json() == body and supply.calls == 1


def test_doubles_the_pd_result_is_never_re_judged_or_exposed(mock, no_ev_en, caplog):
    """A consistent PD result is audit data only: its reason / rules / policy never
    change the outcome and never appear in /control, status, PEI, D1 or the log
    (decision_id is logged as an id on purpose)."""
    caplog.set_level("DEBUG", logger="arsf.runtime_api")
    marker = "RULE-ONLY-IN-PD-RESULT"

    def choose(d1):
        en = EN["ALLOW"](d1)
        return en, pd_for(d1, en, reason_code=marker, matched_rule_ids=[marker], reason=marker,
                          policy={"bundle": marker}, constraints={"x": marker})
    h, _ = _he(mock, choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert body["control_status"] == "READY" and _dec(body) == ("ALLOW", "CONTINUE")
    rec = h.control.get(eid)
    assert rec.pd["matched_rule_ids"] == [marker] and "constraints" not in rec.pd    # record subset only
    for text in (h.control_read(eid).text, json.dumps(h.status(eid)), h.read(eid, "pei").text,
                 h.read(eid, "d1").text, caplog.text, json.dumps(h.control.describe(), default=str)):
        assert marker not in text


def test_doubles_a_large_pd_result_is_kept_as_a_bounded_record(mock, no_ev_en):
    def choose(d1):
        en = EN["DENY"](d1)
        return en, pd_for(d1, en, reason="x" * (control_module.MAX_PD_RECORD_BYTES + 10),
                          matched_rule_ids=["R"] * 10)
    h, _ = _he(mock, choose)
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert _dec(h.control_read(eid).json()) == ("DENY", "BLOCK")      # audit size never decides control
    rec = h.control.get(eid)
    assert rec.pd["truncated"] is True and "reason" not in rec.pd and "matched_rule_ids" not in rec.pd
    assert rec.pd["decision_id"] == "dec-d1" and rec.pd["decision"] == "DENY"
    assert len(json.dumps(rec.pd)) < control_module.MAX_PD_RECORD_BYTES


def test_doubles_no_earlier_result_is_used_for_a_new_evaluation(mock, no_ev_en):
    """Two evaluations of the same (session, call) are never linked: the second gets
    its own call, and a failure is not filled with the earlier ALLOW."""
    answers = iter([EN["ALLOW"], lambda d1: _unavailable(d1, "DECISION_SERVICE_UNAVAILABLE", True)])
    h, supply = _he(mock, lambda d1: next(answers)(d1))
    e1 = h.pre("s1", "c1").json()["evaluation_id"]
    assert _dec(h.control_read(e1).json()) == ("ALLOW", "CONTINUE")
    e2 = h.pre("s2", "c1", tool="list_gmail_labels").json()["evaluation_id"]
    second = h.control_read(e2).json()
    assert e2 != e1 and second["control_status"] == "FAILED" and second["result"] is None
    assert h.control.get(e2).pd["decision"] is None and supply.calls == 2


def test_doubles_any_other_exception_is_failed(mock, no_ev_en):
    h, _ = _he(mock, lambda d1: RuntimeError("boom"))
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    assert h.control_read(eid).json()["failure"] == {"code": "EV_PD_ENFORCE_ERROR", "retryable": False,
                                                     "stage": "enforcement"}


def test_doubles_a_late_allow_is_not_applied(mock, no_ev_en):
    def late(d1):
        time.sleep(0.4)
        return EN["ALLOW"](d1)
    h, supply = _he(mock, late)
    h.control.decision_timeout = 0.1
    eid = h.pre("s1", "c1").json()["evaluation_id"]
    body = h.control_read(eid).json()
    assert body["failure"] == {"code": "DECISION_TIMEOUT", "retryable": True, "stage": "decision"}
    assert body["result"] is None and h.control_read(eid).json() == body and supply.calls == 1


def test_doubles_readiness_reflects_pd_and_loaded_modules(mock):
    h, supply = _he(mock, EN["ALLOW"])
    assert h.client.get("/readyz").json()["dependencies"]["decision_source"] == "READY"
    supply.modules.intact = False
    assert h.client.get("/readyz").json()["dependencies"]["decision_source"] == "NOT_READY"
    supply.modules.intact, supply.source.ready = True, False
    assert h.client.get("/readyz").json()["dependencies"]["decision_source"] == "NOT_READY"
    assert h.control.mode == "pd-inprocess-enforce"


def test_paths_are_selected_explicitly_and_never_mixed(tmp_path):
    supply = FakeSupply(EN["ALLOW"])
    with pytest.raises(TypeError):
        ControlCoordinator(supply)                                   # an EN-result supply is not a DecisionSource
    with pytest.raises(TypeError):
        ControlCoordinator(enforced=SyntheticDecisionSource(lambda d1: "ALLOW"))
    with pytest.raises(ValueError):
        ControlCoordinator(SyntheticDecisionSource(lambda d1: "ALLOW"), enforced=supply)
    assert ControlCoordinator(supply.source, enforced=supply).enforced is supply
    # the existing modes are unchanged
    assert control_from_environment({}).enforced is None
    assert control_from_environment({}).source.name == "unconfigured"
    with pytest.raises(ValueError):
        pdi.decision_source_from_environment({"ARSF_DECISION_SOURCE": "pd-inprocess-enforce"})
    # the new mode is a server setting; a broken PD root is a configuration error, not a fallback
    with pytest.raises(ValueError) as err:
        control_from_environment({"ARSF_DECISION_SOURCE": "pd-inprocess-enforce",
                                  "ARSF_PD_ROOT": str(tmp_path / "nowhere")})
    assert "PD_ROOT_INVALID" in str(err.value)
    with pytest.raises(ValueError):
        control_from_environment({"ARSF_DECISION_SOURCE": "synthetic"})


# ============================================================== REAL

class Counter:
    """Counts calls of the REAL code objects (profile hook, this thread + new threads)."""

    def __init__(self, source):
        en = sys.modules["ctrlai_enforcement"]
        enforce = sys.modules["enforce"]
        svc = type(source.service)
        self.names = {en.build_adapter_result.__code__: "en.build_adapter_result",
                      en.build_allow_deny_adapter_result.__code__: "en.build_allow_deny_adapter_result",
                      en.build_allow_deny_result.__code__: "en.build_allow_deny_result",
                      en.build_escalate_adapter_result.__code__: "en.build_escalate_adapter_result",
                      en.build_escalate_result.__code__: "en.build_escalate_result",
                      en.build_transform_adapter_result.__code__: "en.build_transform_adapter_result",
                      en.build_transform_result.__code__: "en.build_transform_result",
                      svc.decide_and_enforce.__code__: "pd.DecisionService.decide_and_enforce",
                      svc.decide_for_enforcement.__code__: "pd.DecisionService.decide_for_enforcement",
                      enforce.decide_and_enforce.__code__: "pd.enforce.decide_and_enforce"}
        self.events = []
        self.lock = threading.Lock()

    def hook(self, frame, event, arg):
        if event == "call":
            name = self.names.get(frame.f_code)
            if name:
                caller = Path(frame.f_back.f_code.co_filename).name if frame.f_back else None
                with self.lock:
                    self.events.append((name, caller))

    def __enter__(self):
        sys.setprofile(self.hook)
        threading.setprofile(self.hook)
        return self

    def __exit__(self, *exc):
        sys.setprofile(None)
        threading.setprofile(None)

    def count(self, name, caller=None):
        return sum(1 for n, c in self.events if n == name and (caller is None or c == caller))

    def en_calls(self, caller=None):
        return sum(1 for n, c in self.events if n.startswith("en.") and (caller is None or c == caller))

    def pd_to_en(self):
        """EN calls made by PD (enforce.py): one per normal evaluation."""
        return [n for n, c in self.events if n.startswith("en.") and c == "enforce.py"]

    def en_inside(self, name):
        """Builder calls INSIDE EN (caller ctrlai_enforcement.py): not extra EN executions."""
        return self.count(name, "ctrlai_enforcement.py")

    def ev_direct_en(self):
        """EN calls from anywhere but PD's enforce.py or EN itself (EV must make none)."""
        return [(n, c) for n, c in self.events if n.startswith("en.")
                and c not in ("enforce.py", "ctrlai_enforcement.py")]


@pytest.fixture()
def real_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("DECISION_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DECISION_OPA_BIN", OPA or "opa")
    monkeypatch.setenv("ARSF_PD_ROOT", str(PD_ROOT))
    monkeypatch.setenv("ARSF_ENFORCEMENT_PATH", str(EN_FILE))
    monkeypatch.setenv("ARSF_DECISION_SOURCE", "pd-inprocess-enforce")
    return monkeypatch


@pytest.fixture()
def real(real_env):
    made = []

    def build(enterprise=None, opa=None):
        if enterprise is not None:
            real_env.setenv("DECISION_ENTERPRISE_PATH", str(enterprise))
        if opa is not None:
            real_env.setenv("DECISION_OPA_BIN", str(opa))
        coordinator = control_from_environment()                # the server's own selection path
        made.append(coordinator)
        return coordinator
    yield build
    for c in made:
        c.close()


@pytest.fixture(scope="module")
def pd_en_untouched():
    def listing():
        return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns)
                      for d in (PD_ROOT, EN_FILE.parent) for p in d.rglob("*"))
    before = listing()
    yield
    assert listing() == before, "nothing may be written into policy-decision/ or enforcement/"


def _first_read_counted(h, eid, counter):
    with counter:
        body = h.control.read(h.store, eid)       # the first read computes (main thread, counted)
    return body


@needs_real
@pytest.mark.parametrize("name,tool,args,expect", [
    ("allow", "list_gmail_labels", {"user_google_email": ME},
     ("ALLOW", "CONTINUE", "en.build_allow_deny_adapter_result")),
    ("deny", "send_gmail_message", {"user_google_email": ME, "to": "x@evil.test", "subject": "s", "body": "b"},
     ("DENY", "BLOCK", "en.build_allow_deny_adapter_result")),
    ("escalate", "batch_modify_gmail_message_labels", {"user_google_email": ME},
     ("ESCALATE", "REQUEST_USER_DECISION", "en.build_escalate_adapter_result")),
])
def test_real_demo_profile_through_control(mock, real, pd_en_untouched, name, tool, args, expect):
    coordinator = real(enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    assert coordinator.mode == "pd-inprocess-enforce" and coordinator.source_state == "READY"
    h = HE(mock.url, coordinator)
    eid = h.pre(f"real-{name}", "c1", tool=tool, arguments=args).json()["evaluation_id"]
    assert h.status(eid)["status"] == "PEI_READY"
    d1_before, pei_before = h.read(eid, "d1").content, h.read(eid, "pei").content
    counter = Counter(coordinator.source)
    _first_read_counted(h, eid, counter)
    body = h.control_read(eid).json()
    decision, en_directive, builder = expect
    assert set(body) == BODY_KEYS and body["control_status"] == "READY" and body["evaluation_id"] == eid
    result = body["result"]
    assert _dec(body) == (decision, en_directive)
    assert result["tool_call"] == {"request_id": f"req-real-{name}-c1", "session_id": f"real-{name}",
                                   "call_id": "c1"} and result["evaluation_id"] == eid
    # counted: one integrated call, PD decided once, ONE PD->EN call to EN's common entry
    # (from enforce.py); EN's own per-Decision builder ran once INSIDE it; never EN from EV
    assert counter.count("pd.DecisionService.decide_and_enforce") == 1
    assert counter.count("pd.DecisionService.decide_for_enforcement") == 1
    assert counter.pd_to_en() == ["en.build_adapter_result"]
    assert counter.en_inside(builder) == 1
    assert counter.ev_direct_en() == [] and counter.en_calls("control.py") == 0
    rec = h.control.get(eid)
    assert rec.en["result"]["directive"] == en_directive
    # this call's PD result (audit, memory only): same ids as the evaluation, same decision
    assert {k: rec.pd[k] for k in ("request_id", "evaluation_id", "session_id", "call_id")} == \
        {**result["tool_call"], "evaluation_id": eid}
    assert result["decision_id"] == rec.pd["decision_id"]          # EN's own id, equal to PD's
    assert rec.pd["decision"] == decision and rec.pd["decision_id"].startswith("dec-") and rec.pd.get("error") is None
    assert rec.pd["policy_version"] == "core-0.1.0+demo-1"
    # every Decision (ALLOW / DENY too, PD 508bc62): EN carries PD's ids itself; served as is
    assert rec.en["returned_decision_id"] == rec.pd["decision_id"]
    assert rec.en["returned_evaluation_id"] == eid and result == rec.en["result"]
    assert "supplemented_from_pd_result" not in rec.en
    if decision == "ESCALATE":
        assert rec.en["result"]["message"]["title"] and result["message"] == rec.en["result"]["message"]
    if decision == "DENY":
        assert rec.pd["matched_rule_ids"] == ["AUTH-HB-050"]
    # served: only the trace ids; PD's audit (reason, rules, policy version) is not
    control_text, status_text = h.control_read(eid).text, json.dumps(h.status(eid))
    for key in ("reason_code", "matched_rule_ids", "policy_version", "decided_at", "AUTH-HB-",
                "core-0.1.0", "pd_result", "en_result", "supplemented"):
        assert key not in control_text and key not in status_text
    assert rec.pd["decision_id"] not in status_text
    assert coordinator.source.calls == 0                              # DecisionSource.decide never used
    assert h.read(eid, "d1").content == d1_before and h.read(eid, "pei").content == pei_before
    for _ in range(3):
        assert h.control_read(eid).json() == body                     # confirmed result, no new PD call
    assert coordinator.enforced.calls == 1


@needs_real
def test_real_transform_through_control_with_an_isolated_limits_setting(mock, real, tmp_path, pd_en_untouched):
    ent = tmp_path / "limits.json"
    ent.write_text(json.dumps({"policy": {"enterprise_version": "t-limits", "limits": {
        "status": "AVAILABLE", "source": "enterprise", "version": "t-limits",
        "value": {"per_request": [{"actions": ["*"], "max_targets": 100, "kind": "ADJUSTABLE",
                                   "on_unknown_count": "NOT_APPLICABLE"}]}}}}))
    coordinator = real(enterprise=ent)
    h = HE(mock.url, coordinator)
    eid = h.pre("real-transform", "c1", tool="batch_modify_gmail_message_labels", arguments={
        "user_google_email": ME, "message_ids": [f"m{i}" for i in range(150)], "add_label_ids": ["L1"]}).json()["evaluation_id"]
    counter = Counter(coordinator.source)
    _first_read_counted(h, eid, counter)
    body = h.control_read(eid).json()
    assert body["control_status"] == "READY" and _dec(body) == ("TRANSFORM", "REQUEST_REVISION")
    en = h.control.get(eid).en["result"]
    assert body["result"] == en and body["result"]["transform"]["target"] == "message_ids"
    assert en["directive"] == "REQUEST_REVISION" and (en["transform"]["max"], en["transform"]["current"]) == (100, 150)
    assert counter.pd_to_en() == ["en.build_adapter_result"]
    assert counter.en_inside("en.build_transform_adapter_result") == 1 and counter.ev_direct_en() == []


@needs_real
def test_real_opa_failure_is_failed_not_a_decision(mock, real, tmp_path, pd_en_untouched, caplog):
    marker = tmp_path / "break"
    fake = tmp_path / "opa"
    secret = "opa-stderr-secret-7f3a /srv/policy/internal.rego"
    fake.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if [ -f "{marker}" ] && [ "$1" = "eval" ]; then echo "{secret}" >&2; exit 3; fi
        exec "{OPA}" "$@"
        """))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    coordinator = real(opa=fake)
    marker.write_text("1")
    h = HE(mock.url, coordinator)
    eid = h.pre("real-opafail", "c1").json()["evaluation_id"]
    counter = Counter(coordinator.source)
    with caplog.at_level("DEBUG"):
        _first_read_counted(h, eid, counter)
        body = h.control_read(eid).json()
    # PD decided once and raised DecisionUnavailable BEFORE EN: no EN call at all
    assert counter.count("pd.DecisionService.decide_and_enforce") == 1
    assert counter.count("pd.DecisionService.decide_for_enforcement") == 1
    assert counter.en_calls() == 0
    assert (body["control_status"], body["result"]) == ("FAILED", None)
    # PD 1bc012c: PD's own code and retryable reach the unchanged failure object
    assert body["failure"] == {"code": "DECISION_SERVICE_UNAVAILABLE", "retryable": True, "stage": "decision"}
    rec = h.control.get(eid)
    assert rec.en["failure"]["code"] == "EV_PD_DECISION_UNAVAILABLE"
    assert rec.en["failure"]["origin"] == "enforce.DecisionUnavailable"
    assert (rec.en["failure"]["pd_error_code"], rec.en["failure"]["pd_retryable"]) == ("DECISION_SERVICE_UNAVAILABLE", True)
    assert rec.pd["decision"] is None and rec.pd["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"
    assert secret in rec.pd["error"]["message"]                       # server memory only ...
    for text in (h.control_read(eid).text, json.dumps(h.status(eid)), h.read(eid, "pei").text,
                 h.read(eid, "d1").text, caplog.text):
        assert secret not in text                                     # ... never sent out or logged by EV
    assert h.control_read(eid).json() == body and coordinator.enforced.calls == 1


@needs_real
def test_real_concurrent_reads_call_pd_and_en_once(mock, real, pd_en_untouched):
    coordinator = real(enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    h = HE(mock.url, coordinator)
    eid = h.pre("real-conc", "c1").json()["evaluation_id"]
    counter = Counter(coordinator.source)
    out, start = [], threading.Barrier(8)

    def read():
        start.wait()
        out.append(h.control.read(h.store, eid))
    with counter:
        threads = [threading.Thread(target=read) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    assert len(out) == 8 and all(o == out[0] for o in out) and _dec(out[0]) == ("ALLOW", "CONTINUE")
    assert counter.count("pd.DecisionService.decide_and_enforce") == 1
    assert counter.pd_to_en() == ["en.build_adapter_result"] and counter.ev_direct_en() == []
    assert counter.en_calls("control.py") == 0 and coordinator.enforced.calls == 1


@needs_real
def test_real_server_start_path_selects_the_new_mode(real_env, capsys, pd_en_untouched):
    real_env.setenv("DECISION_ENTERPRISE_PATH", str(PD_ROOT / "data" / "enterprise.demo-1.json"))
    env = dict(os.environ)
    assert entry.main(["--print-config"], environ=env, serve=lambda *a: None) == 0
    ds = json.loads(capsys.readouterr().out)["control"]["decision_source"]
    assert (ds["mode"], ds["status"], ds["loaded"]) == ("pd-inprocess-enforce", "READY", True)
    seen = {}

    def serve(app, host, port):
        seen["control"] = app.state.control
    assert entry.main([], environ=env, serve=serve) == 0
    assert seen["control"].enforced is not None and seen["control"].mode == "pd-inprocess-enforce"
    assert seen["control"].source._closed                          # closed after serving
    # a broken setting stops the start (no fallback to another mode)
    bad = {**env, "ARSF_ENFORCEMENT_PATH": str(EN_FILE.parent / "nope.py")}
    assert entry.main(["--print-config"], environ=bad, serve=lambda *a: None) == 2
