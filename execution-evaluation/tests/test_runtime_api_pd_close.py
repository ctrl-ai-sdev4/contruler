"""Closing the PD source through PD's PUBLIC `DecisionService.close()` (transition stage 4, 2026-11-01).

PD 1bc012c added `DecisionService.close()`: it deletes the OPA data file THAT service
wrote, may be called more than once, and later evaluations get PD's own
DECISION_SERVICE_UNAVAILABLE. EV's `PDInProcessDecisionSource.close()` now only marks
itself closed and calls it -- EV no longer reads PD's private `_policy_path` or deletes
PD files itself.

REAL      real PD DecisionService (+ real `enforce` / EN for the boundary case) and a
          real OPA; each test points `tempfile` at a private directory so the PD data
          files can be counted exactly. SKIPPED without a runnable OPA.
DOUBLES   a fake service whose close() raises / counts calls.
"""

from __future__ import annotations

import copy
import os
import stat
import tempfile
import textwrap
import threading
import time
import weakref
from pathlib import Path

import pytest

import runtime_api.pd_enforce as pde
import runtime_api.pd_inprocess as pdi

from test_runtime_api_catalogue_v11 import catalogues, cores, tools  # noqa: F401
from test_runtime_api_pd_enforce import DEMO_CALLS, EN_FILE, OPA, PD_ROOT, _real_d1s

ROOT = Path(__file__).resolve().parents[1]
DEMO = PD_ROOT / "data" / "enterprise.demo-1.json"
needs_real = pytest.mark.skipif(
    OPA is None or not (PD_ROOT / "enforce.py").is_file() or not EN_FILE.is_file(),
    reason="real PD close NOT verified in this run: needs runnable OPA, policy-decision/enforce.py and EN")


@pytest.fixture()
def private_tmp(tmp_path, monkeypatch):
    """PD writes its OPA data file with tempfile: give it a private directory."""
    d = tmp_path / "pdtmp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    for name in list(os.environ):
        if name.startswith("DECISION_") or name == "ARSF_DECISION_SOURCE":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DECISION_OPA_BIN", OPA or "opa")
    monkeypatch.setenv("DECISION_ENTERPRISE_PATH", str(DEMO))
    monkeypatch.setenv("ARSF_ENFORCEMENT_PATH", str(EN_FILE))
    return d


def _files(d):
    return sorted(p.name for p in d.iterdir())


class CountingClose:
    """Wraps a real service's close() to count calls (the service is otherwise untouched)."""

    def __init__(self, service):
        self.calls, self._real = 0, service.close
        service.close = self

    def __call__(self):
        self.calls += 1
        return self._real()


def test_ev_does_not_touch_pd_private_state_or_files():
    text = (ROOT / "core" / "runtime_api" / "pd_inprocess.py").read_text("utf-8")
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    assert "_policy_path" not in code and ".unlink(" not in code and "os.remove" not in code
    assert "self.service.close()" in code


@needs_real
def test_close_uses_pd_close_once_and_removes_only_its_own_file(private_tmp):
    a = pdi.PDInProcessDecisionSource(pd_root=PD_ROOT)
    b = pdi.PDInProcessDecisionSource(pd_root=PD_ROOT)
    try:
        assert a.ready and b.ready and len(_files(private_tmp)) == 2      # one data file per service
        both = set(_files(private_tmp))
        counter = CountingClose(a.service)
        a.close()
        left = set(_files(private_tmp))
        assert len(left) == 1 and left < both                              # b's file is still there
        a.close(); a.close()                                               # idempotent ...
        assert counter.calls == 1                                          # ... PD close called once
        pdi._close_ref(weakref.ref(a))                                     # the atexit hook: no-op now
        assert counter.calls == 1 and set(_files(private_tmp)) == left
        # after close: EV refuses before PD ...
        with pytest.raises(pdi.DecisionSourceError) as err:
            a.decide({})
        assert err.value.code == "DECISION_SOURCE_CLOSED"
    finally:
        a.close()
        b.close()
    assert _files(private_tmp) == []


@needs_real
def test_a_closed_boundary_never_calls_pd(private_tmp):
    source = pdi.PDInProcessDecisionSource(pd_root=PD_ROOT)
    boundary = pde.PDEnforcementBoundary(source)
    source.close()
    assert _files(private_tmp) == []
    with pytest.raises(pde.EnforcementBoundaryError) as err:
        boundary.enforce({"request_id": "r", "policy_evaluation_input": {}})
    assert err.value.code == "EV_DECISION_SOURCE_CLOSED" and boundary.calls == 0


@needs_real
def test_start_failure_closes_the_pd_source(private_tmp, tmp_path):
    """The boundary cannot be built (EN path is not PD's): the PD source made just
    before is closed again -- no data file is left behind."""
    other = tmp_path / "en" / "ctrlai_enforcement.py"
    other.parent.mkdir()
    other.write_bytes(EN_FILE.read_bytes())
    env = {**os.environ, "ARSF_PD_ROOT": str(PD_ROOT), "ARSF_ENFORCEMENT_PATH": str(other)}
    with pytest.raises(pdi.PDLoadError) as err:
        pde.enforced_supply_from_environment(env)
    assert err.value.code == "PD_EN_PATH_MISMATCH" and _files(private_tmp) == []


@needs_real
def test_close_during_an_evaluation_ends_it_as_a_failure(catalogues, private_tmp, tmp_path, monkeypatch):
    """close() does not wait for or interrupt a running PD call. If PD's data file is
    removed before OPA reads it, that evaluation fails with PD's own retryable
    DECISION_SERVICE_UNAVAILABLE -- it never becomes a Decision without the Policy."""
    d1 = _real_d1s(catalogues, {"allow": DEMO_CALLS["allow"]})["allow"]
    marker = tmp_path / "slow"
    fake = tmp_path / "opa"
    fake.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if [ -f "{marker}" ] && [ "$1" = "eval" ]; then sleep 1.5; fi
        exec "{OPA}" "$@"
        """))
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("DECISION_OPA_BIN", str(fake))
    source = pdi.PDInProcessDecisionSource(pd_root=PD_ROOT)
    boundary = pde.PDEnforcementBoundary(source)
    assert source.ready and len(_files(private_tmp)) == 1
    marker.write_text("1")
    out = {}

    def run():
        try:
            out["result"] = boundary.enforce(copy.deepcopy(d1))
        except pde.EnforcementBoundaryError as exc:
            out["error"] = exc
    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.5)                   # PD is inside `opa eval` (sleeping) now
    started = time.monotonic()
    source.close()
    assert time.monotonic() - started < 0.5          # close does not wait for the running call
    assert _files(private_tmp) == []
    t.join(30)
    assert "result" not in out
    err = out["error"]
    assert (err.code, err.pd_error_code, err.retryable) == ("EV_PD_DECISION_UNAVAILABLE",
                                                           "DECISION_SERVICE_UNAVAILABLE", True)
    with pytest.raises(pde.EnforcementBoundaryError) as again:
        boundary.enforce(copy.deepcopy(d1))
    assert again.value.code == "EV_DECISION_SOURCE_CLOSED" and boundary.calls == 1
    # PD's own contract after close (called directly here, EV never does): no Decision
    other = copy.deepcopy(d1)
    other["policy_evaluation_input"]["evaluation_id"] = "eval-after-close"
    r = source.service.decide_for_enforcement(other)
    assert r["decision"] is None and r["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"


def test_a_failing_pd_close_is_logged_not_raised(caplog):
    class Svc:
        calls = 0

        def close(self):
            Svc.calls += 1
            raise OSError("/very/private/path busy")
    source = object.__new__(pdi.PDInProcessDecisionSource)
    source.service, source._closed = Svc(), False
    caplog.set_level("WARNING", logger="arsf.runtime_api")
    source.close()
    source.close()
    assert source._closed and Svc.calls == 1
    assert "OSError" in caplog.text and "/very/private/path" not in caplog.text
