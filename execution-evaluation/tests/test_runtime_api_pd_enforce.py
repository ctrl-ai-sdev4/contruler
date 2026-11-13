"""PD -> EN in one call (`DecisionService.decide_and_enforce`) behind its own EV boundary.

Transition stages 1-2 (2026-11-01): runtime_api/pd_enforce.py on its own. Since stage 3
the boundary is what /control uses under ARSF_DECISION_SOURCE=pd-inprocess-enforce
(tests/test_runtime_api_control_enforced.py); the pd-inprocess path
(DecisionSource.decide + control.py's Enforcement) is unchanged. Stage 4 follows PD
1bc012c: {pd_result, en_result} return, enforce.DecisionUnavailable (PD code /
retryable), EN loaded by PD from its file, public DecisionService.close().

Two kinds of tests, reported separately:
  DOUBLES   a fake DecisionService (no OPA, no PD/EN import): call counts,
            result preservation, failure mapping, input immutability.
  REAL      the real PD DecisionService + real `enforce.py` + real EN + real OPA,
            each run in a SEPARATE PROCESS that finds PD / `enforce` / EN ONLY
            through the product loader (stage 2: no test import path, no
            PYTHONPATH or cwd for PD/EN). D1s are real EV D1s produced here by
            the Runtime API. SKIPPED without a runnable OPA.
  (Loader cases without OPA: tests/test_runtime_api_pd_loader.py.)
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import runtime_api.control as control_module
import runtime_api.pd_enforce as pde
import runtime_api.pd_inprocess as pdi
from runtime_api.control import SyntheticDecisionSource, control_from_environment

from test_runtime_api_catalogue_v11 import Mock11, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control import H

ROOT = Path(__file__).resolve().parents[1]
PD_ROOT = Path(os.environ.get("ARSF_PD_ROOT") or (ROOT.parent / "policy-decision")).resolve()
EN_FILE = Path(os.environ.get("ARSF_ENFORCEMENT_PATH") or (ROOT.parent / "enforcement" / "ctrlai_enforcement.py"))
ME = "agent@example-corp.test"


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
HAS_ENFORCE = (PD_ROOT / "enforce.py").is_file()
needs_real = pytest.mark.skipif(
    OPA is None or not HAS_ENFORCE or not EN_FILE.is_file(),
    reason="real PD decide_and_enforce NOT verified in this run: needs runnable OPA, "
           "policy-decision/enforce.py and the Enforcement module")


# ============================================================== DOUBLES

class _EnExc:
    """Stand-ins for the verified EN module's exception classes (the boundary
    classifies by the classes it was given -- type identity, not names)."""
    PDDecisionError = type("PDDecisionError", (RuntimeError,), {"__module__": "ctrlai_enforcement"})
    DecisionLinkError = type("DecisionLinkError", (ValueError,), {"__module__": "ctrlai_enforcement"})
    UnsupportedEnforcementDecision = type(
        "UnsupportedEnforcementDecision", (RuntimeError,),
        {"__module__": "ctrlai_enforcement",
         "__init__": lambda self, d: (setattr(self, "decision", d), RuntimeError.__init__(self, d))[1]})


def _unavailable_init(self, pd_result):
    """Same constructor as PD 1bc012c enforce.DecisionUnavailable."""
    error = pd_result.get("error") or {}
    self.pd_result, self.code, self.retryable = pd_result, error.get("code"), error.get("retryable")
    self.request_id, self.evaluation_id = pd_result.get("request_id"), pd_result.get("evaluation_id")
    self.decision_id = pd_result.get("decision_id")
    RuntimeError.__init__(self, f"PD could not produce a policy decision ({self.code})")


DecisionUnavailable = type("DecisionUnavailable", (_EnExc.PDDecisionError,),
                           {"__module__": "enforce", "__init__": _unavailable_init})
# same names, other modules / other class objects: must NOT be taken for PD's
ForeignUnavailable = type("DecisionUnavailable", (RuntimeError,),
                          {"__module__": "enforce", "__init__": _unavailable_init})
ForeignPDDecisionError = type("PDDecisionError", (RuntimeError,), {"__module__": "ctrlai_enforcement"})


class FakeService:
    def __init__(self, answer):
        self.answer = answer
        self.enforce_calls, self.decide_calls, self.bodies = 0, 0, []

    def decide_and_enforce(self, body):
        self.enforce_calls += 1
        self.bodies.append(body)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer(body) if callable(self.answer) else copy.deepcopy(self.answer)

    def decide_for_enforcement(self, body):        # must never be called by the boundary
        self.decide_calls += 1
        raise AssertionError("decide_for_enforcement called by EV")

    def result_for(self, *a):                      # must never be used by the boundary
        raise AssertionError("result_for (latest by session/call) used by EV")


D1 = {"request_id": "req-1",
      "policy_evaluation_input": {"evaluation_id": "eval-1", "session_id": "s-1", "call_id": "c-1",
                                  "tool": {"tool_name": "t"}, "nested": [{"a": 1}]}}
CALL = {"request_id": "req-1", "session_id": "s-1", "call_id": "c-1"}
MESSAGE = {"title": "확인이 필요해요", "risks": ["위험"], "unchecked": [], "extra": {"k": "v"}}
TRANSFORM = {"operation": "TARGETS_REDUCE", "target": "ids", "max": 100, "current": 150, "instruction": "줄이세요"}
TRACE = {"decision_id": "dec-1", "evaluation_id": "eval-1"}
SECRET = "internal: /srv/pd/policy.rego line 7 token=abc"      # stands for an internal error message


def pd_result(decision="ALLOW", **over):
    """A PD DecisionResult-like dict for the doubles (same ids as D1)."""
    base = {**CALL, "evaluation_id": "eval-1", "decision_id": "dec-1", "decision": decision,
            "reason_code": "R", "matched_rule_ids": ["RULE-1"], "policy_version": "pv-1",
            "decided_at": "2026-11-01T00:00:00Z", "evaluation_digest": "sha256:x",
            "constraints": None, "error": None}
    base.update(over)
    return base


def failed_pd(code="DECISION_SERVICE_UNAVAILABLE", retryable=True, **over):
    err = {"message": SECRET}
    if code is not None:
        err["code"] = code
    if retryable != "absent":
        err["retryable"] = retryable
    return pd_result(None, decision_id=None, error=err, **over)


def pair(en, pd=None):
    return {"pd_result": pd if pd is not None else pd_result(en["decision"]), "en_result": en}


class FakeModules:
    """Stands in for the loader's verified `enforce` + EN (doubles never load PD)."""

    def __init__(self, root):
        self.intact = True
        self.enforce_file = root / "enforce.py"
        self.en_file = root.parent / "enforcement" / "ctrlai_enforcement.py"
        self.en = _EnExc
        self.decision_unavailable = DecisionUnavailable

    def bindings_intact(self):
        return self.intact


@pytest.fixture()
def boundary(tmp_path, monkeypatch):
    """A boundary over a fake service and fake verified modules (constructor bypassed)."""
    root = (tmp_path / "policy-decision").resolve()
    # The EV-side EN builder must never be used by this boundary.
    monkeypatch.setattr(control_module, "load_enforcement",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("EV EN builder used")))

    def make(answer):
        source = object.__new__(pdi.PDInProcessDecisionSource)
        source.root, source.service, source.ready, source._closed, source.calls = \
            root, FakeService(answer), True, False, 0
        b = object.__new__(pde.PDEnforcementBoundary)
        b.source, b.modules, b.calls = source, FakeModules(root), 0
        return b
    return make


@pytest.mark.parametrize("en", [
    {"tool_call": CALL, "decision": "ALLOW", "directive": "CONTINUE"},
    {"tool_call": CALL, "decision": "DENY", "directive": "BLOCK"},
    {"tool_call": CALL, **TRACE, "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION", "message": MESSAGE},
    {"tool_call": CALL, **TRACE, "decision": "TRANSFORM", "directive": "REQUEST_REVISION", "transform": TRANSFORM},
])
def test_doubles_one_call_and_the_return_is_split_as_returned(boundary, en):
    pd = pd_result(en["decision"])
    b = boundary(pair(en, pd))
    d1 = copy.deepcopy(D1)
    out = b.enforce(d1)
    svc = b.service
    assert svc.enforce_calls == 1 and svc.decide_calls == 0 and b.calls == 1
    assert out.kind == "en_result" and out.en_result == en           # nothing added, renamed or dropped
    assert out.pd_result == pd                                         # PD's result kept apart, as returned
    assert out.keys == sorted(en) and out.decision == en["decision"] and out.directive == en["directive"]
    assert out.requested == {**CALL, "evaluation_id": "eval-1"}          # EV's own D1 ids, kept apart
    assert out.pd_ids == {**CALL, "evaluation_id": "eval-1", "decision_id": "dec-1"}
    if en["decision"] in ("ALLOW", "DENY"):
        # not in the EN result -> reported absent, never generated or borrowed from the PD result
        assert out.returned_decision_id is None and out.returned_evaluation_id is None
        assert "decision_id" not in out.en_result and "evaluation_id" not in out.en_result
    else:
        assert (out.returned_decision_id, out.returned_evaluation_id) == ("dec-1", "eval-1")
    if en["decision"] == "ESCALATE":
        assert out.en_result["message"] == MESSAGE                         # incl. extra fields
    if en["decision"] == "TRANSFORM":
        assert out.en_result["transform"] == TRANSFORM
    # input: unchanged, and PD got a copy, not the caller's object
    assert d1 == D1 and svc.bodies[0] == D1 and svc.bodies[0] is not d1
    # the result is read-only from outside: accessors hand out copies
    out.en_result["decision"] = "ALLOW"
    out.pd_result["matched_rule_ids"].append("X")
    out.pd_result["decision"] = "ALLOW"
    assert out.decision == en["decision"] and out.pd_result == pd


def test_doubles_the_returned_objects_are_copied_on_the_way_in(boundary):
    """PD / EN keep (or later change) the dicts they returned: EV's copy must not move."""
    en = {"tool_call": dict(CALL), **TRACE, "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION",
          "message": copy.deepcopy(MESSAGE)}
    returned = pair(en)
    b = boundary(lambda body: returned)
    out = b.enforce(D1)
    returned["en_result"]["message"]["risks"].append("changed later")
    returned["en_result"]["tool_call"]["call_id"] = "other"
    returned["pd_result"]["matched_rule_ids"].append("changed later")
    assert out.en_result["message"] == MESSAGE and out.tool_call == CALL
    assert out.pd_result["matched_rule_ids"] == ["RULE-1"]


ALLOW_EN = {"tool_call": CALL, "decision": "ALLOW", "directive": "CONTINUE"}


def test_doubles_the_service_object_is_reused(boundary):
    b = boundary(pair(ALLOW_EN))
    svc = b.service
    b.enforce(D1); b.enforce(D1)
    assert b.service is svc is b.source.service and svc.enforce_calls == 2 and svc.decide_calls == 0


@pytest.mark.parametrize("pd_code,retryable", [
    ("DECISION_SERVICE_UNAVAILABLE", True),
    ("INVALID_EVALUATION_INPUT", False),
    ("DECISION_SERVICE_UNAVAILABLE", None),        # PD said nothing about retrying
    ("DECISION_SERVICE_UNAVAILABLE", "absent"),    # key missing altogether
    (None, True),                                  # no PD code at all
])
def test_doubles_decision_unavailable_keeps_pd_code_retryable_and_ids(boundary, caplog, pd_code, retryable):
    pd = failed_pd(pd_code, retryable)
    raised = DecisionUnavailable(pd)
    b = boundary(raised)
    caplog.set_level("DEBUG", logger="arsf.runtime_api")
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    e = err.value
    assert e.code == "EV_PD_DECISION_UNAVAILABLE" and e.origin == "enforce.DecisionUnavailable"
    assert e.pd_error_code == pd_code                         # PD's own code, or None (not invented)
    assert e.retryable is (None if retryable == "absent" else retryable)   # True / False / None kept distinct
    assert e.pd_ids == {"request_id": "req-1", "evaluation_id": "eval-1", "decision_id": None}
    assert e.pd_result == pd and e.pd_result is not pd       # internal copy, for the audit record only
    assert e.__cause__ is raised                              # original exception stays linked
    assert e.decision is None and not hasattr(e, "directive")
    # PD's error message is never put into EV's exception text or its log
    assert SECRET not in str(e) and SECRET not in caplog.text
    assert b.service.enforce_calls == 1 and b.service.decide_calls == 0


@pytest.mark.parametrize("raised,code,origin", [
    (_EnExc.PDDecisionError("PD could not produce a policy decision"), "EV_PD_DECISION_UNAVAILABLE",
     "ctrlai_enforcement.PDDecisionError"),
    (_EnExc.DecisionLinkError("request_id mismatch"), "EV_EN_LINK_ERROR", "ctrlai_enforcement.DecisionLinkError"),
    (_EnExc.UnsupportedEnforcementDecision("ESCALATE"), "EV_EN_UNSUPPORTED_DECISION",
     "ctrlai_enforcement.UnsupportedEnforcementDecision"),
    (ModuleNotFoundError("No module named 'enforce'", name="enforce"), "EV_PD_ENFORCE_IMPORT_ERROR",
     "builtins.ModuleNotFoundError"),
    (KeyError("policy_evaluation_input"), "EV_PD_ENFORCE_ERROR", "builtins.KeyError"),
    # same class NAMES from other class objects are not taken for PD's / EN's exceptions
    (ForeignPDDecisionError(), "EV_PD_ENFORCE_ERROR", "ctrlai_enforcement.PDDecisionError"),
    (ForeignUnavailable(failed_pd()), "EV_PD_ENFORCE_ERROR", "enforce.DecisionUnavailable"),
])
def test_doubles_failures_are_never_a_decision(boundary, raised, code, origin):
    b = boundary(raised)
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    e = err.value
    assert (e.code, e.origin) == (code, origin)
    assert e.__cause__ is raised                       # the original exception stays traceable
    # nothing PD-specific is read from exceptions that are not PD's DecisionUnavailable
    assert e.pd_error_code is None and e.retryable is None and e.pd_result is None
    assert not hasattr(e, "directive") and b.service.decide_calls == 0
    if code == "EV_EN_UNSUPPORTED_DECISION":
        assert e.decision == "ESCALATE"


def test_doubles_mutation_and_wrong_return_shapes_fail(boundary):
    def mutate(body):
        body["policy_evaluation_input"]["tool"]["tool_name"] = "other"
        return pair(ALLOW_EN)
    d1 = copy.deepcopy(D1)
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        boundary(mutate).enforce(d1)
    assert err.value.code == "EV_DECISION_INPUT_MUTATED" and d1 == D1
    bad_shapes = [
        ALLOW_EN,                                             # the pre-1bc012c shape (EN result only)
        {"en_result": ALLOW_EN},                              # PD result missing
        {"pd_result": pd_result()},                           # EN result missing
        {**pair(ALLOW_EN), "extra": 1},                       # unknown outer key
        {"pd_result": None, "en_result": ALLOW_EN},
        {"pd_result": pd_result(), "en_result": [ALLOW_EN]},
        [pair(ALLOW_EN)], "ALLOW", None,
    ]
    for bad in bad_shapes:
        with pytest.raises(pde.EnforcementBoundaryError) as err:
            boundary(bad).enforce(D1)
        assert err.value.code == "EV_PD_ENFORCE_RETURN_INVALID", bad
    assert pde.EV_EN_RESULT_NOT_A_MAPPING == pde.EV_PD_ENFORCE_RETURN_INVALID


def test_doubles_not_ready_closed_and_foreign_enforce_never_call_pd(boundary, monkeypatch, tmp_path):
    b = boundary(pair(ALLOW_EN))
    b.source.ready = False
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    assert err.value.code == "EV_DECISION_SOURCE_NOT_READY"
    b.source.ready, b.source._closed = True, True
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    assert err.value.code == "EV_DECISION_SOURCE_CLOSED"
    b.source._closed = False
    b.modules.intact = False          # 'enforce' / EN in sys.modules no longer the verified objects
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    assert err.value.code == "EV_PD_ENFORCE_CONFLICT"
    assert b.service.enforce_calls == 0


def test_doubles_a_result_produced_after_the_bindings_changed_is_discarded(boundary):
    holder = {}

    def swap(body):           # something replaced 'enforce' / EN during the call
        holder["b"].modules.intact = False
        return pair(ALLOW_EN)
    holder["b"] = b = boundary(swap)
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        b.enforce(D1)
    assert err.value.code == "EV_PD_ENFORCE_CONFLICT" and b.service.enforce_calls == 1


def test_the_boundary_is_not_a_decision_source_and_is_selected_only_explicitly():
    """Stage 3 (2026-11-01): the boundary is used by /control only when the server is
    started with ARSF_DECISION_SOURCE=pd-inprocess-enforce (control_from_environment);
    it never stands in for a DecisionSource (tests/test_runtime_api_control_enforced.py)."""
    assert not isinstance(object.__new__(pde.PDEnforcementBoundary), control_module.DecisionSource)
    assert not hasattr(pde.PDEnforcementBoundary, "decide")
    # app.py / __main__.py / pd_inprocess.py do not build it themselves; only control.py's
    # mode selection does
    for name in ("app.py", "__main__.py", "pd_inprocess.py"):
        text = (ROOT / "core" / "runtime_api" / name).read_text("utf-8")
        assert not re.search(r"(from \.pd_enforce|import pd_enforce|runtime_api\.pd_enforce|PDEnforcementBoundary\()", text)
    assert control_from_environment({}).source.name == "unconfigured"
    with pytest.raises(ValueError):          # mode is valid, but a missing PD root is a configuration error
        control_from_environment({"ARSF_DECISION_SOURCE": "pd-inprocess-enforce",
                                  "ARSF_PD_ROOT": str(ROOT / "no-such-pd")})
    with pytest.raises(TypeError):
        pde.PDEnforcementBoundary(SyntheticDecisionSource(lambda d1: "ALLOW"))


# ============================================================== REAL (separate processes)

_RUNNER = r"""
import copy, json, os, sys
ee_core, pd_root, cases_file, mode = sys.argv[1:5]
sys.path.insert(0, ee_core)           # EV's own package only -- PD, enforce and EN: product loader
if mode == "en_copy":                 # another EN copy already loaded under the EN name
    from runtime_api.control import load_enforcement
    load_enforcement(os.environ["EN_COPY"])
from runtime_api.pd_inprocess import PDInProcessDecisionSource, PDLoadError
from runtime_api.pd_enforce import PDEnforcementBoundary, EnforcementBoundaryError
path0, meta0, dwb0 = list(sys.path), list(sys.meta_path), sys.dont_write_bytecode
src = PDInProcessDecisionSource(pd_root=pd_root)
try:
    b = PDEnforcementBoundary(src)
except PDLoadError as e:
    src.close()
    print("RESULT " + json.dumps({"load_error": e.code, "enforce_loaded": "enforce" in sys.modules,
                                  "sys_path_same": sys.path == path0}))
    raise SystemExit(0)
svc = src.service
seen = {"decide_for_enforcement": 0}
real_decide = svc.decide_for_enforcement
def counting(body):
    seen["decide_for_enforcement"] += 1
    return real_decide(body)
svc.decide_for_enforcement = counting           # counts PD's own inner call (made by enforce.py)
out = {"ready": src.ready, "policy_version": src.readiness.get("policy_version"), "cases": {}}
for name, d1 in json.load(open(cases_file)).items():
    before = copy.deepcopy(d1); n0 = seen["decide_for_enforcement"]
    row = {}
    try:
        r = b.enforce(d1)
        pd = r.pd_result
        row = {"ok": True, "keys": r.keys, "en_result": r.en_result, "requested": r.requested,
               "returned_decision_id": r.returned_decision_id,
               "returned_evaluation_id": r.returned_evaluation_id, "provenance": r.provenance,
               "pd_ids": r.pd_ids, "pd_keys": sorted(pd),
               "pd": {k: pd.get(k) for k in ("decision", "decision_id", "reason_code", "matched_rule_ids",
                                             "policy_version", "error")}}
    except EnforcementBoundaryError as e:
        pd = e.pd_result or {}
        row = {"ok": False, "code": e.code, "origin": e.origin, "pd_error_code": e.pd_error_code,
               "retryable": e.retryable, "pd_ids": e.pd_ids,
               "pd": {"decision": pd.get("decision"), "error_code": (pd.get("error") or {}).get("code"),
                      "has_message": bool((pd.get("error") or {}).get("message"))} if pd else None,
               "message_in_ev_error": bool((pd.get("error") or {}).get("message"))
                                      and pd["error"]["message"] in str(e),
               "cause": type(e.__cause__).__name__ if e.__cause__ else None,
               "cause_module": type(e.__cause__).__module__ if e.__cause__ else None,
               "cause_name": getattr(e.__cause__, "name", None)}
    sid, cid = d1.get("policy_evaluation_input", {}).get("session_id"), d1.get("policy_evaluation_input", {}).get("call_id")
    stored = svc.result_for(sid, cid) if sid and cid else None
    row.update(d1_unchanged=d1 == before, pd_inner_calls=seen["decide_for_enforcement"] - n0,
               pd_stored={k: stored.get(k) for k in ("decision", "decision_id", "reason_code",
                          "matched_rule_ids", "policy_version", "error")} if stored else None)
    out["cases"][name] = row
out.update(boundary_calls=b.calls, existing_decide_calls=src.calls,
           sys_path_added=[p for p in sys.path if p not in path0],
           sys_path_same=sys.path == path0, meta_path_same=sys.meta_path == meta0,
           dwb_same=sys.dont_write_bytecode == dwb0, loader=b.modules.describe(),
           enforce_file=getattr(sys.modules.get("enforce"), "__file__", None),
           en_module_file=getattr(sys.modules.get("ctrlai_enforcement"), "__file__", None))
src.close()
print("RESULT " + json.dumps(out, ensure_ascii=False))
"""


def _run(tmp_path, cases, mode, env_extra=None, enterprise=None, marker=None):
    """Run _RUNNER in a fresh interpreter. `marker`: a file created AFTER the PD
    service started and BEFORE the first call (to break OPA only after start)."""
    (tmp_path / "cases.json").write_text(json.dumps(cases))
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DECISION_OPA_BIN": OPA,
           "ARSF_ENFORCEMENT_PATH": str(EN_FILE), **(env_extra or {})}
    env.pop("ARSF_DECISION_SOURCE", None)
    env.pop("PYTHONPATH", None)          # nothing but the product loader finds PD / EN
    if enterprise is None:
        env.pop("DECISION_ENTERPRISE_PATH", None)
    else:
        env["DECISION_ENTERPRISE_PATH"] = str(enterprise)
    code = _RUNNER
    if marker is not None:
        code = code.replace("for name, d1 in json.load",
                            f"open({str(marker)!r}, 'w').write('1')\nfor name, d1 in json.load", 1)
    proc = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT / "core"), str(PD_ROOT),
                           str(tmp_path / "cases.json"), mode],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])


def _real_d1s(catalogues, calls):
    """Real EV D1 bodies (Runtime API + Catalogue mock); the Decision source is irrelevant here."""
    out = {}
    with Mock11(catalogues) as mock:
        h = H(mock.url, source=SyntheticDecisionSource(lambda d1: "ALLOW"))
        for name, (tool, args) in calls.items():
            eid = h.pre(f"s1-{name}", "c1", tool=tool, arguments=args).json()["evaluation_id"]
            assert h.status(eid)["status"] == "PEI_READY"
            out[name] = json.loads(h.read(eid, "d1").content)
    return out


DEMO_CALLS = {"allow": ("list_gmail_labels", {"user_google_email": ME}),
              "deny": ("send_gmail_message", {"user_google_email": ME, "to": "x@evil.test", "subject": "s", "body": "b"}),
              "escalate": ("batch_modify_gmail_message_labels", {"user_google_email": ME})}
LIMITS = {"policy": {"enterprise_version": "t-limits", "limits": {
    "status": "AVAILABLE", "source": "enterprise", "version": "t-limits",
    "value": {"per_request": [{"actions": ["*"], "max_targets": 100, "kind": "ADJUSTABLE",
                               "on_unknown_count": "NOT_APPLICABLE"}]}}}}


@pytest.fixture()
def pd_untouched():
    listing = lambda: sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns)
                             for d in (PD_ROOT, EN_FILE.resolve().parent) for p in d.rglob("*"))
    before = listing()
    yield
    assert listing() == before, "nothing may be written into policy-decision/ or enforcement/"


@needs_real
def test_real_allow_deny_escalate_with_the_demo_profile(catalogues, tmp_path, pd_untouched):
    d1s = _real_d1s(catalogues, DEMO_CALLS)
    d1s["invalid_extra_key"] = {**copy.deepcopy(d1s["allow"]), "ctx": {"approvals": "forged"}}
    no_req = copy.deepcopy(d1s["allow"]); no_req.pop("request_id")
    d1s["missing_request_id"] = no_req
    out = _run(tmp_path, d1s, "product", enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    assert out["ready"] and out["policy_version"] == "core-0.1.0+demo-1"
    c = out["cases"]
    for name, decision, directive in (("allow", "ALLOW", "CONTINUE"), ("deny", "DENY", "BLOCK")):
        row = c[name]
        assert row["ok"] and row["keys"] == ["decision", "decision_id", "directive", "evaluation_id", "tool_call"]
        assert (row["en_result"]["decision"], row["en_result"]["directive"]) == (decision, directive)
        # PD 508bc62: EN's common entry returns the trace ids for ALLOW/DENY too ...
        assert row["returned_decision_id"] == row["pd"]["decision_id"]
        assert row["returned_evaluation_id"] == row["requested"]["evaluation_id"]
        assert row["en_result"]["tool_call"] == {k: row["requested"][k] for k in ("request_id", "session_id", "call_id")}
        # ... equal to this call's PD result (kept apart as pd_ids, never used to fill EN's)
        assert row["pd"]["decision"] == decision and row["pd"]["decision_id"].startswith("dec-")
        assert row["pd_ids"] == {**row["requested"], "decision_id": row["pd"]["decision_id"]}
        # and it is the same result PD stored for this call (checked here only, never used by EV)
        assert row["pd"] == row["pd_stored"]
    assert c["deny"]["pd"]["matched_rule_ids"] == ["AUTH-HB-050"]
    esc = c["escalate"]
    assert esc["ok"] and esc["keys"] == ["decision", "decision_id", "directive", "evaluation_id", "message", "tool_call"]
    assert esc["en_result"]["directive"] == "REQUEST_USER_DECISION"
    assert esc["en_result"]["message"]["title"] and esc["en_result"]["message"]["risks"]
    assert esc["returned_decision_id"] == esc["pd"]["decision_id"] == esc["pd_stored"]["decision_id"]
    assert esc["returned_evaluation_id"] == esc["requested"]["evaluation_id"] == esc["pd_ids"]["evaluation_id"]
    for name in DEMO_CALLS:
        assert c[name]["pd_inner_calls"] == 1 and c[name]["d1_unchanged"]
        assert Path(c[name]["provenance"]["enforce_file"]).resolve() == PD_ROOT / "enforce.py"
        assert Path(c[name]["provenance"]["en_file"]).resolve() == EN_FILE.resolve()
    # failures (PD 1bc012c): enforce.DecisionUnavailable with PD's own code and retryable,
    # raised before EN -- also for the input without request_id (stage 3 saw an EN link error)
    for name in ("invalid_extra_key", "missing_request_id"):
        row = c[name]
        assert not row["ok"] and row["code"] == "EV_PD_DECISION_UNAVAILABLE", row
        assert row["origin"] == "enforce.DecisionUnavailable" and row["cause_module"] == "enforce"
        assert row["pd_error_code"] == "INVALID_EVALUATION_INPUT" and row["retryable"] is False
        assert row["pd"] == {"decision": None, "error_code": "INVALID_EVALUATION_INPUT", "has_message": True}
        assert row["message_in_ev_error"] is False
        assert row["d1_unchanged"] and row["pd_inner_calls"] == 1
    assert c["invalid_extra_key"]["pd_ids"]["evaluation_id"] == c["allow"]["requested"]["evaluation_id"]
    assert c["missing_request_id"]["pd_ids"]["request_id"] is None      # PD had none -> none, not invented
    assert out["boundary_calls"] == 5 and out["existing_decide_calls"] == 0
    # PD 1bc012c loads EN by file path and no longer touches sys.path; EV restores nothing
    assert out["loader"]["sys_path_changed_by_enforce_import"] is False
    assert out["sys_path_added"] == [] and out["sys_path_same"] and out["meta_path_same"] and out["dwb_same"]


@needs_real
def test_real_transform_with_an_isolated_limits_setting(catalogues, tmp_path, pd_untouched):
    """TRANSFORM needs an ADJUSTABLE limit, which neither Core nor demo-1 has. The
    Enterprise setting is the one PD's own test_enforce.py uses, written to tmp_path
    (PD's files unchanged); the D1 is a real EV D1 with 150 message ids."""
    d1s = _real_d1s(catalogues, {"transform": ("batch_modify_gmail_message_labels", {
        "user_google_email": ME, "message_ids": [f"m{i}" for i in range(150)], "add_label_ids": ["L1"]})})
    ent = tmp_path / "limits.json"
    ent.write_text(json.dumps(LIMITS))
    out = _run(tmp_path, d1s, "product", enterprise=ent)
    row = out["cases"]["transform"]
    assert out["policy_version"] == "core-0.1.0+t-limits"
    assert row["ok"] and row["keys"] == ["decision", "decision_id", "directive", "evaluation_id", "tool_call", "transform"]
    t = row["en_result"]["transform"]
    assert row["en_result"]["directive"] == "REQUEST_REVISION"
    assert (t["operation"], t["target"], t["max"], t["current"]) == ("TARGETS_REDUCE", "message_ids", 100, 150)
    assert row["returned_decision_id"] == row["pd"]["decision_id"] == row["pd_stored"]["decision_id"]
    assert row["pd"]["decision"] == "TRANSFORM" and row["d1_unchanged"]


OPA_SECRET = "opa-stderr-secret-7f3a /srv/policy/internal.rego"     # must never leave PD's own record


@needs_real
@pytest.mark.parametrize("kind,pd_code", [("fail", "DECISION_SERVICE_UNAVAILABLE"), ("timeout", "DECISION_TIMEOUT")])
def test_real_opa_failure_after_start_is_a_failure_not_a_decision(catalogues, tmp_path, pd_untouched, kind, pd_code):
    """OPA breaks AFTER the service started (marker): `opa eval` fails with a
    'sensitive' stderr, or takes longer than DECISION_OPA_TIMEOUT."""
    d1s = _real_d1s(catalogues, {"allow": DEMO_CALLS["allow"]})
    marker = tmp_path / "break"
    fake = tmp_path / "opa"
    action = (f'echo "{OPA_SECRET}" >&2; exit 3' if kind == "fail" else "exec sleep 4")
    fake.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if [ -f "{marker}" ] && [ "$1" = "eval" ]; then {action}; fi
        exec "{OPA}" "$@"
        """))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = {"DECISION_OPA_BIN": str(fake), "DECISION_OPA_TIMEOUT": "1"}
    out = _run(tmp_path, d1s, "product", env_extra=env, marker=marker)
    row = out["cases"]["allow"]
    assert out["ready"] and not row["ok"] and row["code"] == "EV_PD_DECISION_UNAVAILABLE"
    # PD 1bc012c: the original code and retryable now arrive with the exception
    assert row["origin"] == "enforce.DecisionUnavailable"
    assert row["pd_error_code"] == pd_code and row["retryable"] is True
    assert row["pd"]["error_code"] == row["pd_stored"]["error"]["code"] == pd_code
    assert row["pd"]["has_message"] and row["message_in_ev_error"] is False
    assert row["pd_ids"]["evaluation_id"] == d1s["allow"]["policy_evaluation_input"]["evaluation_id"]
    assert row["pd_inner_calls"] == 1 and row["d1_unchanged"]


@needs_real
def test_real_same_evaluation_with_another_body_is_pd_digest_mismatch(catalogues, tmp_path, pd_untouched):
    """The same evaluation_id (and session / call) with a different PEI: PD refuses it
    with its own code; no ALLOW from the earlier call is reused."""
    d1s = _real_d1s(catalogues, {"allow": DEMO_CALLS["allow"], "deny": DEMO_CALLS["deny"]})
    allow = d1s["allow"]
    other = copy.deepcopy(d1s["deny"])
    other["request_id"] = allow["request_id"]
    for k in ("evaluation_id", "session_id", "call_id"):
        other["policy_evaluation_input"][k] = allow["policy_evaluation_input"][k]
    cases = {"allow": allow, "same_eval_other_body": other, "allow_again": copy.deepcopy(allow)}
    out = _run(tmp_path, cases, "product", enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    c = out["cases"]
    assert c["allow"]["ok"] and c["allow"]["en_result"]["decision"] == "ALLOW"
    row = c["same_eval_other_body"]
    assert not row["ok"] and row["code"] == "EV_PD_DECISION_UNAVAILABLE"
    assert (row["pd_error_code"], row["retryable"]) == ("EVALUATION_DIGEST_MISMATCH", False)
    assert row["pd"]["decision"] is None and row["message_in_ev_error"] is False
    # PD's own retry cache: the identical body gets THE SAME stored result (same decision_id)
    again = c["allow_again"]
    assert again["ok"] and again["pd"]["decision_id"] == c["allow"]["pd"]["decision_id"]
    assert again["en_result"] == c["allow"]["en_result"]


@needs_real
@pytest.mark.parametrize("mode", ["en_copy", "en_setting"])
def test_another_en_copy_is_refused_at_construction(catalogues, tmp_path, pd_untouched, mode):
    """Stage 1 showed enforce.py would silently re-use an EN copy loaded first; the
    product loader refuses it (loaded copy -> PD_EN_CONFLICT, configured copy ->
    PD_EN_PATH_MISMATCH) before any Decision."""
    copy_dir = tmp_path / "en-copy"
    copy_dir.mkdir()
    shutil.copy2(EN_FILE, copy_dir / "ctrlai_enforcement.py")
    d1s = _real_d1s(catalogues, {"allow": DEMO_CALLS["allow"]})
    extra = ({"EN_COPY": str(copy_dir / "ctrlai_enforcement.py")} if mode == "en_copy"
             else {"ARSF_ENFORCEMENT_PATH": str(copy_dir / "ctrlai_enforcement.py")})
    out = _run(tmp_path, d1s, "en_copy" if mode == "en_copy" else "product", env_extra=extra,
               enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    assert out["load_error"] == ("PD_EN_CONFLICT" if mode == "en_copy" else "PD_EN_PATH_MISMATCH")
    assert out["enforce_loaded"] is False and out["sys_path_same"]
