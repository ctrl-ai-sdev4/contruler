"""The REAL Decision source: policy-decision's DecisionService in this process (2026-10-30).

Real Runtime API (TestClient, synchronous Catalogue 1.1 supplier over the
synthetic Catalogue mock), real EV evaluation -> real D1 -> REAL PD
(`DecisionService.decide_for_enforcement`, real `opa eval`) -> REAL Enforcement
module -> `/control`. No synthetic Decision anywhere in the decision tests.

Where the real pieces come from (all read-only):
  PD   ARSF_PD_ROOT, default the sibling `<guard>/policy-decision`
  OPA  DECISION_OPA_BIN (PD's own setting), default `opa` on PATH
  EN   ARSF_ENFORCEMENT_PATH, default `<guard>/enforcement/ctrlai_enforcement.py`
Tests that need a Decision SKIP when OPA cannot be run -- they never pass
without a real OPA. Loader / configuration / not-ready tests need no OPA.

Policy used by the decision tests: PD's own Core bundle (data/core-0.1.0.json)
plus PD's demo Enterprise profile data/enterprise.demo-1.json, selected with
PD's own DECISION_ENTERPRISE_PATH. Nothing in PD's folder is modified; temporary
Enterprise files for error cases are written under pytest's tmp_path.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
from pathlib import Path

import pytest

import runtime_api.pd_inprocess as pdi
from runtime_api import __main__ as entry
from runtime_api.control import DecisionSource, control_from_environment

from test_runtime_api_catalogue_v11 import ENDPOINT, Mock11, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control import RESULT_TOKEN, H

ROOT = Path(__file__).resolve().parents[1]
PD_ROOT = Path(os.environ.get("ARSF_PD_ROOT") or (ROOT.parent / "policy-decision")).resolve()
ENFORCEMENT = Path(os.environ.get("ARSF_ENFORCEMENT_PATH") or (ROOT.parent / "enforcement" / "ctrlai_enforcement.py"))
DEMO = PD_ROOT / "data" / "enterprise.demo-1.json"
ME = "agent@example-corp.test"


def _opa_bin() -> str | None:
    candidate = os.environ.get("DECISION_OPA_BIN") or shutil.which("opa")
    if not candidate:
        return None
    try:
        ok = subprocess.run([candidate, "version"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    return candidate if ok else None


OPA = _opa_bin()
pytestmark = [
    pytest.mark.skipif(not (PD_ROOT / "service.py").is_file(), reason=f"policy-decision not found at {PD_ROOT}"),
    pytest.mark.skipif(not ENFORCEMENT.is_file(), reason=f"real Enforcement module not found at {ENFORCEMENT}"),
]
needs_opa = pytest.mark.skipif(OPA is None, reason="no runnable OPA (DECISION_OPA_BIN / opa on PATH): "
                                                   "real PD decisions are NOT verified in this run")


def _tmp_json() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("tmp*.json")}


def _pd_listing() -> list[str]:
    return sorted(str(p.relative_to(PD_ROOT)) for p in PD_ROOT.rglob("*"))


@pytest.fixture(scope="module", autouse=True)
def pd_folder_untouched():
    before = _pd_listing()
    yield
    assert _pd_listing() == before, "nothing may be written into policy-decision/"


@pytest.fixture()
def pd_env(monkeypatch):
    """PD's own settings for the decision tests (process environment, as PD reads it)."""
    for name in list(os.environ):
        if name.startswith("DECISION_") or name in ("ARSF_DECISION_SOURCE",):
            monkeypatch.delenv(name, raising=False)
    if OPA:
        monkeypatch.setenv("DECISION_OPA_BIN", OPA)
    monkeypatch.setenv("DECISION_ENTERPRISE_PATH", str(DEMO))
    return monkeypatch


@pytest.fixture()
def mock(catalogues):
    with Mock11(catalogues) as srv:
        yield srv


@pytest.fixture()
def opened():
    sources = []

    def open_source(**kw):
        source = pdi.PDInProcessDecisionSource(pd_root=PD_ROOT, **kw)
        sources.append(source)
        return source
    yield open_source
    for source in sources:
        source.close()


def _dec(body):
    """(decision, directive) of a schema-1.0 /control body; (None, None) without a result."""
    r = body.get("result") or {}
    return r.get("decision"), r.get("directive")


def _pre_control(h, session, tool="list_gmail_labels", arguments=None, call="c1"):
    r = h.pre(session, call, tool=tool, arguments=arguments or {"user_google_email": ME})
    assert r.status_code == 202, r.text
    eid = r.json()["evaluation_id"]
    assert h.status(eid)["status"] == "PEI_READY"
    return eid, h.control_read(eid)


def _fake_opa(tmp_path, behaviour: str) -> tuple[str, Path]:
    """An `opa` that is the real one until `marker` exists; then `eval` misbehaves."""
    marker = tmp_path / "misbehave"
    script = tmp_path / "opa"
    script.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if [ -f "{marker}" ] && [ "$1" = "eval" ]; then
        {behaviour}
        fi
        exec "{OPA}" "$@"
        """))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script), marker


# =================================================================== selection

def test_default_is_unconfigured_and_the_synthetic_source_is_not_selectable(monkeypatch):
    monkeypatch.delenv("ARSF_DECISION_SOURCE", raising=False)
    assert control_from_environment({}).source.name == "unconfigured"
    assert control_from_environment({"ARSF_DECISION_SOURCE": " "}).source_state == "UNCONFIGURED"
    messages = set()
    for bad in ("synthetic", "SyntheticDecisionSource", "pd", "http", "pd-inprocess-x"):
        with pytest.raises(ValueError) as err:
            control_from_environment({"ARSF_DECISION_SOURCE": bad})
        messages.add(str(err.value))
    # one fixed message naming the setting, never echoing the value
    assert len(messages) == 1 and next(iter(messages)).startswith("ARSF_DECISION_SOURCE must be one of")


def test_an_invalid_pd_root_stops_the_server_before_any_socket(tmp_path, capsys):
    calls = []
    code = entry.main(["--print-config"], environ={"ARSF_DECISION_SOURCE": "pd-inprocess",
                                                   "ARSF_PD_ROOT": str(tmp_path / "nowhere")},
                      serve=lambda *a: calls.append(a))
    err = capsys.readouterr().err
    assert code == 2 and calls == []
    assert "PD_ROOT_INVALID" in err and str(tmp_path) not in err


def test_invalid_pd_settings_are_a_configuration_error(pd_env):
    pd_env.setenv("DECISION_OPA_TIMEOUT", "two seconds")
    with pytest.raises(pdi.PDLoadError) as err:
        pdi.PDInProcessDecisionSource(pd_root=PD_ROOT)
    assert err.value.code == "PD_SETTINGS_INVALID" and "two seconds" not in str(err.value)


# ====================================================== loading (fresh process)

_PROBE = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(1, "")      # cwd importable: the worst case
path0, meta0, cwd0 = list(sys.path), list(sys.meta_path), os.getcwd()
from runtime_api import pd_inprocess as pdi
out = {}
if sys.argv[3] == "conflict":
    import adapter                                             # the DECOY in cwd
    decoy = sys.modules["adapter"]
    try:
        pdi.load_pd(pdi.resolve_pd_root(sys.argv[2])); out["refused"] = None
    except pdi.PDLoadError as e:
        out["refused"] = e.code
    out["decoy_untouched"] = sys.modules["adapter"] is decoy
    out["pd_modules_loaded"] = sorted(n for n in pdi.PD_MODULES if n in sys.modules and n != "adapter")
else:
    mods = pdi.load_pd(pdi.resolve_pd_root(sys.argv[2]))
    out["origins"] = mods.describe()
    out["service_file"] = sys.modules["service"].__file__
    out["shadowed"] = sorted(pdi.shadowed_elsewhere(mods.root))
out["sys_path_same"] = sys.path == path0
out["meta_path_same"] = sys.meta_path == meta0
out["cwd_same"] = os.getcwd() == cwd0
print(json.dumps(out))
"""


def _probe(tmp_path, mode):
    # A working directory full of DECOYS with PD's names (as `<guard>/adapter`
    # would be for a server started from the guard root).
    (tmp_path / "adapter").mkdir()
    (tmp_path / "adapter" / "__init__.py").write_text("DECOY = True\n")
    for name in ("engine", "service", "opa_client"):
        (tmp_path / f"{name}.py").write_text("raise ImportError('decoy imported')\n")
    proc = subprocess.run([sys.executable, "-B", "-c", _PROBE, str(ROOT / "core"), str(PD_ROOT), mode],
                          cwd=tmp_path, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_pd_modules_come_from_the_pd_folder_whatever_the_cwd_holds(tmp_path):
    out = _probe(tmp_path, "load")
    assert set(out["origins"]) == set(pdi.PD_MODULES)
    assert Path(out["service_file"]).resolve() == PD_ROOT / "service.py"
    assert out["origins"]["adapter"] == "adapter/__init__.py"       # PD's adapter, not the decoy / Hermes Adapter
    assert out["sys_path_same"] and out["meta_path_same"] and out["cwd_same"]
    # the decoys are reported as what PD now shadows in this process
    assert {"adapter", "engine", "service", "opa_client"} <= set(out["shadowed"])


def test_a_pd_name_already_imported_from_elsewhere_is_refused_untouched(tmp_path):
    out = _probe(tmp_path, "conflict")
    assert out["refused"] == "PD_IMPORT_CONFLICT"
    assert out["decoy_untouched"] and out["pd_modules_loaded"] == []
    assert out["sys_path_same"] and out["meta_path_same"] and out["cwd_same"]


# ========================================================= init vs evaluation

def test_opa_missing_starts_not_ready_and_every_control_fails_closed(mock, pd_env, opened, tmp_path):
    pd_env.setenv("DECISION_OPA_BIN", str(tmp_path / "no-opa-here"))
    source = opened()
    assert source.ready is False and source.readiness["checks"]["opa"] == "UNAVAILABLE"
    h = H(mock.url, source=source)
    ready = h.client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["dependencies"]["decision_source"] == "NOT_READY"
    eid, c = _pre_control(h, "s-noopa")
    body = c.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None)
    assert body["failure"] == {"code": "DECISION_SOURCE_NOT_READY", "retryable": False, "stage": "decision"}
    assert source.calls == 0, "PD is not called when it was not ready at start"


@pytest.mark.parametrize("enterprise,check", [
    ("missing", "enterprise_config"),
    ({"policy": "not-an-object"}, "enterprise_config"),
    ({"policy": {"enterprise_version": "t-1",
                 "tool_policy": {"status": "LOAD_FAILED", "source": "enterprise", "version": "t-1",
                                 "floor": True, "value": None}}}, "policy_settings"),
])
@needs_opa
def test_a_policy_configuration_error_is_not_ready_never_core_only(mock, pd_env, opened, tmp_path,
                                                                    enterprise, check):
    path = tmp_path / "enterprise.json"
    if enterprise != "missing":
        path.write_text(json.dumps(enterprise))
    pd_env.setenv("DECISION_ENTERPRISE_PATH", str(path))
    source = opened()
    assert source.ready is False and source.readiness["checks"][check] == "LOAD_FAILED", source.readiness
    h = H(mock.url, source=source)
    _, c = _pre_control(h, "s-badpolicy")
    assert c.json()["control_status"] == "FAILED"
    assert c.json()["failure"]["code"] == "DECISION_SOURCE_NOT_READY" and source.calls == 0


# ============================================================ real Decisions

@needs_opa
def test_real_allow_continues_with_pd_ids_and_policy_kept(mock, pd_env, opened):
    source = opened()
    assert source.ready and source.readiness["policy_version"] == "core-0.1.0+demo-1"
    h = H(mock.url, source=source)
    eid = h.pre("s-allow", "c1").json()["evaluation_id"]
    d1_before, pei_before = h.read(eid, "d1").content, h.read(eid, "pei").content
    body = h.control_read(eid).json()
    assert (body["control_status"], body["failure"], body["evaluation_id"]) == ("READY", None, eid)
    pd = h.control.get(eid).pd
    # schema 1.0: EN's ALLOW result from its common entry, trace ids EN's own (= this call's PD ids)
    assert body["result"] == {"tool_call": {"request_id": "req-s-allow-c1", "session_id": "s-allow",
                                            "call_id": "c1"},
                              "decision_id": pd["decision_id"], "evaluation_id": eid,
                              "decision": "ALLOW", "directive": "CONTINUE"}
    en = h.control.get(eid).en
    assert en["entry"] == "build_adapter_result" and en["result"] == body["result"]
    assert "supplemented_from_pd_result" not in en
    assert pd["decision"] == "ALLOW" and pd["decision_id"].startswith("dec-")
    assert pd["request_id"] == "req-s-allow-c1" and pd["evaluation_id"] == eid
    assert (pd["reason_code"], pd["matched_rule_ids"], pd["policy_version"]) == \
        ("NO_MATCHING_RULE", [], "core-0.1.0+demo-1")
    assert "detail" not in pd, "PD's full rule detail is not kept in the control record"
    # PD stored the same Decision under (session, call): decision_id is preserved end to end
    assert source.service.result_for("s-allow", "c1")["decision_id"] == pd["decision_id"]
    # PEI and D1 are byte-identical after the Decision
    assert h.read(eid, "d1").content == d1_before and h.read(eid, "pei").content == pei_before
    assert source.calls == 1


@needs_opa
def test_real_deny_blocks(mock, pd_env, opened):
    source = opened()
    h = H(mock.url, source=source)
    eid, c = _pre_control(h, "s-deny", "send_gmail_message",
                          {"user_google_email": ME, "to": "x@evil.test", "subject": "s", "body": "b"})
    body = c.json()
    assert body["control_status"] == "READY" and _dec(body) == ("DENY", "BLOCK")
    pd = h.control.get(eid).pd
    assert (pd["reason_code"], pd["matched_rule_ids"]) == ("DESTINATION_DENYLISTED", ["AUTH-HB-050"])


@needs_opa
def test_the_policy_is_pds_not_ours_core_only_allows_the_same_call(mock, pd_env, opened):
    pd_env.delenv("DECISION_ENTERPRISE_PATH")
    source = opened()
    assert source.readiness["policy_version"] == "core-0.1.0"
    h = H(mock.url, source=source)
    _, c = _pre_control(h, "s-core", "send_gmail_message",
                        {"user_google_email": ME, "to": "x@evil.test", "subject": "s", "body": "b"})
    assert _dec(c.json()) == ("ALLOW", "CONTINUE")


@needs_opa
def test_real_escalate_is_served_as_request_user_decision(mock, pd_env, opened):
    """Schema 1.0 (2026-11-02): EV hands PD's DecisionResult to EN's common entry
    build_adapter_result (EN picks its ESCALATE builder, 2026-11-03) and serves its
    result; never BLOCK/DENY."""
    source = opened()
    h = H(mock.url, source=source)
    eid, c = _pre_control(h, "s-esc", "batch_modify_gmail_message_labels")
    body = c.json()
    assert body["control_status"] == "READY" and _dec(body) == ("ESCALATE", "REQUEST_USER_DECISION")
    rec = h.control.get(eid)
    assert body["result"]["message"]["title"] and body["result"] == rec.en["result"]
    assert body["result"]["decision_id"] == rec.pd["decision_id"] and body["result"]["evaluation_id"] == eid
    assert rec.en["entry"] == "build_adapter_result" and "supplemented_from_pd_result" not in rec.en
    pd = h.control.get(eid).pd
    assert pd["decision"] == "ESCALATE" and pd["reason_code"] == "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN"


# =============================================== PD errors -> FAILED, never DENY

@needs_opa
@pytest.mark.parametrize("behaviour,code,retryable", [
    ("echo 'opa: boom' >&2; exit 3", "DECISION_SERVICE_UNAVAILABLE", True),
    ("exec sleep 5", "DECISION_TIMEOUT", True),
])
def test_opa_failing_or_timing_out_after_start_is_failed_with_pds_code(mock, pd_env, opened, tmp_path,
                                                                        behaviour, code, retryable):
    fake, marker = _fake_opa(tmp_path, behaviour)
    pd_env.setenv("DECISION_OPA_BIN", fake)
    pd_env.setenv("DECISION_OPA_TIMEOUT", "0.5")
    source = opened()
    assert source.ready
    marker.write_text("1")
    h = H(mock.url, source=source)
    eid, c = _pre_control(h, f"s-{code}")
    body = c.json()
    assert (body["control_status"], body["result"]) == ("FAILED", None)
    assert body["failure"] == {"code": code, "retryable": retryable, "stage": "decision"}
    pd = h.control.get(eid).pd
    assert pd["decision"] is None and pd["error"]["code"] == code and pd["decision_id"].startswith("dec-")
    # a FAILED control is final: re-reading does not ask PD again
    assert h.control_read(eid).json() == body and source.calls == 1


@needs_opa
def test_a_late_decision_is_failed_and_never_recomputed(mock, pd_env, opened, tmp_path):
    fake, marker = _fake_opa(tmp_path, "sleep 0.6")
    pd_env.setenv("DECISION_OPA_BIN", fake)
    source = opened()
    marker.write_text("1")
    h = H(mock.url, source=source)
    h.control.decision_timeout = 0.3            # PD answers (ALLOW) after the control deadline
    eid, c = _pre_control(h, "s-late")
    assert c.json()["failure"] == {"code": "DECISION_TIMEOUT", "retryable": True, "stage": "decision"}
    assert c.json()["result"] is None
    marker.unlink()
    for _ in range(3):
        assert h.control_read(eid).json() == c.json()
    assert source.calls == 1
    # PD did decide (and recorded it in its session history); the control layer did not apply it
    assert source.service.result_for("s-late", "c1")["decision"] == "ALLOW"


class _Through(DecisionSource):
    """Test harness around the REAL source: changes one thing, then calls PD."""
    name, configured = "through", True

    def __init__(self, real, before=None, after=None):
        self.real, self.before, self.after = real, before, after

    def decide(self, d1):
        d1 = copy.deepcopy(dict(d1))
        if self.before:
            self.before(d1)
        result = dict(self.real.decide(d1))
        if self.after:
            self.after(result)
        return result


@needs_opa
def test_an_invalid_d1_is_failed_with_pds_input_error_not_deny(mock, pd_env, opened):
    source = opened()
    h = H(mock.url, source=_Through(source, before=lambda d1: d1.update(ctx={"approvals": "forged"})))
    eid, c = _pre_control(h, "s-invalid")
    body = c.json()
    assert body["control_status"] == "FAILED" and body["result"] is None
    assert body["failure"] == {"code": "INVALID_EVALUATION_INPUT", "retryable": False, "stage": "decision"}


@needs_opa
@pytest.mark.parametrize("field,code", [("evaluation_id", "DECISION_CORRELATION_MISMATCH"),
                                        ("call_id", "DECISION_CORRELATION_MISMATCH"),
                                        ("request_id", "DECISION_LINK_ERROR")])
def test_a_pd_result_for_another_call_is_never_applied(mock, pd_env, opened, field, code):
    source = opened()
    h = H(mock.url, source=_Through(source, after=lambda r: r.update({field: "someone-else"})))
    _, c = _pre_control(h, f"s-mis-{field}")
    assert c.json()["control_status"] == "FAILED" and c.json()["failure"]["code"] == code
    assert c.json()["result"] is None


@needs_opa
def test_pd_modifying_its_input_or_raising_is_failed(mock, pd_env, opened, monkeypatch):
    source = opened()
    real = source.service.decide_for_enforcement

    def mutating(body):
        body["policy_evaluation_input"]["tool"]["tool_name"] = "something_else"
        return real(body)
    monkeypatch.setattr(source.service, "decide_for_enforcement", mutating)
    h = H(mock.url, source=source)
    eid, c = _pre_control(h, "s-mut")
    assert c.json()["failure"]["code"] == "DECISION_INPUT_MUTATED"
    # the stored D1 is still the EV's own
    assert json.loads(h.read(eid, "d1").content)["policy_evaluation_input"]["tool"]["tool_name"] == \
        "list_gmail_labels"

    def raising(body):
        raise KeyError("policy_evaluation_input")
    monkeypatch.setattr(source.service, "decide_for_enforcement", raising)
    _, c = _pre_control(h, "s-raise")
    assert c.json()["failure"]["code"] == "DECISION_ENGINE_ERROR" and c.json()["result"] is None


# ============================================ one service: retries, sessions

@needs_opa
def test_one_service_per_server_keeps_pd_retry_cache_and_session_history(mock, pd_env, opened):
    source = opened()
    h = H(mock.url, source=source)
    eid, c = _pre_control(h, "s-hist")
    assert _dec(c.json())[0] == "ALLOW"
    d1 = json.loads(h.read(eid, "d1").content)
    first = h.control.get(eid).pd["decision_id"]
    # PD's own retry cache (same evaluation_id, same PEI): the same Decision comes back
    again = source.decide(d1)
    assert again["decision_id"] == first and source.calls == 2
    # the callback (existing P3 endpoint) leaves PEI/D1 and the control result unchanged
    cb = {"request_id": "res-hist-1", "session_id": "s-hist", "call_id": "c1",
          "execution": "NOT_EXECUTED", "result": None}
    r = h.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(cb).encode(),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {RESULT_TOKEN}"})
    assert r.status_code == 200
    assert json.loads(h.read(eid, "d1").content) == d1
    assert h.control_read(eid).json() == c.json()
    # the next call in the same session sees PD's history of the first one
    eid2, c2 = _pre_control(h, "s-hist", call="c2")
    assert c2.json()["control_status"] == "READY"
    assert len(source.service.history.lookup("s-hist")["records"]) == 2
    # a second server (another source) has its own, empty history
    other = opened()
    assert other.service is not source.service and other.service.history.lookup("s-hist")["records"] == []


@needs_opa
def test_concurrent_reads_ask_pd_once_and_sessions_are_independent(mock, pd_env, opened):
    source = opened()
    h = H(mock.url, source=source)
    eid = h.pre("s-conc", "c1").json()["evaluation_id"]
    out, start = [], threading.Barrier(8)

    def read():
        start.wait()
        out.append(h.control_read(eid).json())
    threads = [threading.Thread(target=read) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(out) == 8 and all(o == out[0] for o in out) and _dec(out[0])[0] == "ALLOW"
    assert source.calls == 1 and h.control.computations == 1
    # different sessions concurrently: each gets its own Decision, no deadlock
    eids = [h.pre(f"s-par-{i}", "c1").json()["evaluation_id"] for i in range(6)]
    results = {}

    def one(e):
        results[e] = h.control_read(e).json()
    threads = [threading.Thread(target=one, args=(e,)) for e in eids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    assert {_dec(results[e])[0] for e in eids} == {"ALLOW"} and source.calls == 7
    assert len({h.control.get(e).pd["decision_id"] for e in eids}) == 6


# ================================================================ startup path

@needs_opa
def test_the_server_start_path_builds_the_real_source_and_cleans_up(pd_env, tmp_path, capsys):
    env = {**os.environ, "ARSF_DECISION_SOURCE": "pd-inprocess", "ARSF_PD_ROOT": str(PD_ROOT)}
    # a private temp directory, so other processes' temp files cannot disturb the count
    private = tmp_path / "tmp"
    private.mkdir()
    pd_env.setattr(tempfile, "tempdir", str(private))
    before = _tmp_json()
    assert before == set()
    code = entry.main(["--print-config"], environ=env, serve=lambda *a: None)
    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    ds = printed["control"]["decision_source"]
    assert (ds["mode"], ds["status"], ds["policy_version"]) == ("pd-inprocess", "READY", "core-0.1.0+demo-1")
    assert ds["opa_version"] and ds["enterprise_path"] == str(DEMO)
    assert _tmp_json() == before, "PD's temporary Policy data file is removed"

    built = {}

    def serve(app, host, port):
        built["source"] = app.state.control.source
        built["temp_while_serving"] = _tmp_json() - before
    assert entry.main([], environ=env, serve=serve) == 0
    assert built["source"].name == "pd-inprocess" and built["source"].ready
    assert len(built["temp_while_serving"]) == 1 and _tmp_json() == before
    assert built["source"]._closed
    # a closed source never answers
    with pytest.raises(Exception) as err:
        built["source"].decide({})
    assert getattr(err.value, "code", None) == "DECISION_SOURCE_CLOSED"
