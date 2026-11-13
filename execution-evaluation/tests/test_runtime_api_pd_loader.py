"""Product loader for PD `enforce` + EN (transition stage 2, 2026-11-01).

`pd_inprocess.load_pd_enforce()` and the shared EN loader `control.load_enforcement()`,
every case in a FRESH PROCESS (module state never leaks between cases or into
this pytest process). No test import path: PD and EN are found only by the
product loader. No OPA needed (no DecisionService is created here, except the
`python -m runtime_api.pd_enforce` check, which reports PD readiness).

Real PD / EN folders are only read; failure cases use COPIES under tmp_path
(a guard-like tree) and decoy modules under tmp_path.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
PD_ROOT = Path(os.environ.get("ARSF_PD_ROOT") or (ROOT.parent / "policy-decision")).resolve()
EN_FILE = Path(os.environ.get("ARSF_ENFORCEMENT_PATH") or (ROOT.parent / "enforcement" / "ctrlai_enforcement.py")).resolve()
pytestmark = pytest.mark.skipif(not (PD_ROOT / "enforce.py").is_file() or not EN_FILE.is_file(),
                                reason="policy-decision/enforce.py or the Enforcement module not found")

# The probe: run `steps` (python source) after a common prologue; print RESULT json.
_PROLOGUE = r"""
import importlib, json, os, sys, types
from pathlib import Path
sys.path.insert(0, CORE)
if ADD_CWD:
    sys.path.insert(1, "")                       # worst case: cwd importable
OUT = {}
from runtime_api import pd_inprocess as pdi        # EV's own modules: imported with -B
from runtime_api import control
sys.dont_write_bytecode = DWB_START               # the flag the loader must restore
path0, meta0, dwb0 = list(sys.path), list(sys.meta_path), sys.dont_write_bytecode
DEFAULT_ENV = {"ARSF_ENFORCEMENT_PATH": EN_FILE}
def load(root=PD_ROOT, en=None, environ=None):
    try:
        m = pdi.load_pd_enforce(pdi.resolve_pd_root(root), en, DEFAULT_ENV if environ is None else environ)
        return m, None
    except pdi.PDLoadError as e:
        return None, e.code
def state():
    return {"sys_path_same": sys.path == path0, "meta_path_same": sys.meta_path == meta0,
            "dwb_same": sys.dont_write_bytecode == dwb0,
            "enforce_loaded": "enforce" in sys.modules,
            "enforce_file": getattr(sys.modules.get("enforce"), "__file__", None),
            "en_file": getattr(sys.modules.get("ctrlai_enforcement"), "__file__", None)}
"""


def _probe(tmp_path, steps, *, pd_root=PD_ROOT, cwd=None, add_cwd=False, dwb_start=True, env=None):
    """Fresh interpreter, started with -B; `dwb_start` is the bytecode flag set just
    before the loader runs (False = the loader alone must keep PD/EN bytecode-free)."""
    code = (f"CORE={str(CORE)!r}\nPD_ROOT={str(pd_root)!r}\nADD_CWD={add_cwd!r}\n"
            f"EN_FILE={str(EN_FILE)!r}\nDWB_START={dwb_start!r}\n" + _PROLOGUE
            + textwrap.dedent(steps) + "\nprint('RESULT ' + json.dumps(OUT, default=str))\n")
    full_env = {k: v for k, v in os.environ.items()
                if k not in ("ARSF_ENFORCEMENT_PATH", "ARSF_PD_ROOT", "PYTHONPATH")}
    full_env.update(env or {})
    full_env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=cwd or tmp_path, capture_output=True,
                          text=True, timeout=120, env=full_env)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])


def _tree(tmp_path, *, enforce=True, en=True, en_patch=None):
    """A guard-like COPY: <tmp>/g/policy-decision (+ enforcement)."""
    g = tmp_path / "g"
    shutil.copytree(PD_ROOT, g / "policy-decision",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "tests", "docs"))
    if not enforce:
        (g / "policy-decision" / "enforce.py").unlink()
    if en:
        (g / "enforcement").mkdir()
        text = EN_FILE.read_text("utf-8")
        if en_patch:
            text = en_patch(text)
        (g / "enforcement" / "ctrlai_enforcement.py").write_text(text, "utf-8")
    return g


@pytest.fixture(scope="module", autouse=True)
def pd_en_untouched():
    def listing():
        return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns)
                      for d in (PD_ROOT, EN_FILE.parent) for p in d.rglob("*"))
    before = listing()
    yield
    assert listing() == before, "nothing may be written into policy-decision/ or enforcement/"


# ----------------------------------------------------------------- happy path

@pytest.mark.parametrize("dwb_start", [False, True])
def test_loads_the_right_enforce_and_en_and_leaves_no_global_change(tmp_path, dwb_start):
    out = _probe(tmp_path, """
        m, err = load()
        OUT["err"] = err
        OUT.update(state())
        OUT["entry_file"] = m.common_entry_file()
        OUT["changed"] = m.sys_path_changed_by_import
        OUT["intact"] = m.bindings_intact()
        en = sys.modules["ctrlai_enforcement"]; enf = sys.modules["enforce"]
        # PD 508bc62 wiring: _en is EN; decide_and_enforce calls EN's common entry
        # build_adapter_result (EN picks the per-Decision builder); DecisionUnavailable is PD's
        OUT["identity"] = (enf._en is en and m.common_entry() is en.build_adapter_result
                           and pdi.EN_COMMON_ENTRY == "build_adapter_result"
                           and "build_adapter_result" in enf.decide_and_enforce.__code__.co_names
                           and issubclass(enf.DecisionUnavailable, en.PDDecisionError)
                           and m.decision_unavailable is enf.DecisionUnavailable)
        OUT["no_builder_alias_required"] = not hasattr(pdi, "EN_BUILDER_FOR")
        OUT["svc"] = enf.DecisionService is sys.modules["service"].DecisionService
        m2, err2 = load()                                     # repeat: verified reuse
        OUT["repeat"] = [err2, m2.enforce is m.enforce, m2.en is m.en, m2.sys_path_changed_by_import]
        OUT["control_shares_en"] = control.load_enforcement(EN_FILE) is en   # /control's loader: same object
        OUT.update({"after_" + k: v for k, v in state().items()})
    """, dwb_start=dwb_start)
    assert out["err"] is None and out["intact"] and out["identity"] and out["svc"]
    assert Path(out["enforce_file"]).resolve() == PD_ROOT / "enforce.py"
    assert Path(out["en_file"]).resolve() == EN_FILE
    assert Path(out["entry_file"]).resolve() == EN_FILE and out["no_builder_alias_required"]
    assert out["changed"] is False                    # PD no longer touches sys.path; EV neither
    assert out["sys_path_same"] and out["meta_path_same"] and out["dwb_same"]
    assert out["repeat"] == [None, True, True, False] and out["control_shares_en"]
    assert out["after_sys_path_same"] and out["after_meta_path_same"]


def test_an_en_loaded_first_from_the_right_file_is_reused(tmp_path):
    out = _probe(tmp_path, """
        first = control.load_enforcement(EN_FILE)
        m, err = load()
        OUT["err"] = err; OUT["same"] = m is not None and m.en is first
        OUT.update(state())
    """)
    assert out["err"] is None and out["same"] and out["sys_path_same"]


@pytest.mark.parametrize("use_symlink", [False, True])
def test_a_symlinked_or_relative_en_setting_naming_the_same_file_is_accepted(tmp_path, use_symlink):
    link = EN_FILE
    if use_symlink:
        link = tmp_path / "en-link.py"
        try:
            link.symlink_to(EN_FILE)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("Windows symlink creation privilege is unavailable")
            raise
    rel = os.path.relpath(EN_FILE, tmp_path)
    out = _probe(tmp_path, f"""
        m1, e1 = load(en={str(link)!r})
        m2, e2 = load(environ={{"ARSF_ENFORCEMENT_PATH": {rel!r}}})
        OUT["errs"] = [e1, e2]; OUT["en_real"] = str(Path(sys.modules["ctrlai_enforcement"].__file__).resolve())
    """)
    assert out["errs"] == [None, None] and Path(out["en_real"]) == EN_FILE


def test_decoys_in_the_working_directory_are_not_imported(tmp_path):
    for name in ("enforce", "ctrlai_enforcement", "service", "engine"):
        (tmp_path / f"{name}.py").write_text("raise ImportError('decoy imported')\n")
    out = _probe(tmp_path, """
        m, err = load()
        OUT["err"] = err; OUT.update(state())
    """, add_cwd=True)
    assert out["err"] is None
    assert Path(out["enforce_file"]).resolve() == PD_ROOT / "enforce.py"
    assert Path(out["en_file"]).resolve() == EN_FILE and out["sys_path_same"]


def test_an_existing_sys_path_entry_is_left_alone(tmp_path):
    out = _probe(tmp_path, f"""
        sys.path.append({str(EN_FILE.parent)!r}); mine = list(sys.path)
        m, err = load()
        OUT["err"] = err; OUT["unchanged"] = sys.path == mine
        OUT["changed"] = m.sys_path_changed_by_import
        OUT["en_file"] = sys.modules["ctrlai_enforcement"].__file__
    """)
    # neither PD (since 1bc012c) nor EV adds or removes sys.path entries
    assert out["err"] is None and out["unchanged"] and out["changed"] is False


# ----------------------------------------------------------------- conflicts

def test_a_foreign_enforce_module_is_refused_and_left_alone(tmp_path):
    (tmp_path / "decoy").mkdir()
    (tmp_path / "decoy" / "enforce.py").write_text("DECOY = True\n")
    out = _probe(tmp_path, f"""
        sys.path.insert(0, {str(tmp_path / 'decoy')!r}); import enforce; decoy = enforce
        sys.path.pop(0); path0[:] = sys.path
        m, err = load()
        OUT["err"] = err; OUT["decoy_kept"] = sys.modules["enforce"] is decoy
        OUT.update(state())
    """)
    assert out["err"] == "PD_ENFORCE_CONFLICT" and out["decoy_kept"]
    assert out["en_file"] is None                      # nothing else was loaded
    assert out["sys_path_same"] and out["meta_path_same"] and out["dwb_same"]


def test_another_en_copy_loaded_first_is_a_conflict_never_reused_or_replaced(tmp_path):
    copy_dir = tmp_path / "en-copy"
    copy_dir.mkdir()
    shutil.copy2(EN_FILE, copy_dir / "ctrlai_enforcement.py")
    out = _probe(tmp_path, f"""
        other = control.load_enforcement({str(copy_dir / 'ctrlai_enforcement.py')!r})
        m, err = load()
        OUT["err"] = err; OUT["kept"] = sys.modules["ctrlai_enforcement"] is other
        try:
            control.load_enforcement(EN_FILE); OUT["control"] = "loaded"
        except control.DecisionSourceError as e:
            OUT["control"] = e.code
        OUT.update(state())
    """)
    assert out["err"] == "PD_EN_CONFLICT" and out["kept"] and not out["enforce_loaded"]
    assert out["control"] == "ENFORCEMENT_CONFLICT"     # the /control path refuses it too (no silent replace)
    assert out["sys_path_same"] and out["meta_path_same"]


def test_an_en_setting_that_is_not_pds_en_is_a_configuration_error(tmp_path):
    copy_dir = tmp_path / "en-copy"
    copy_dir.mkdir()
    shutil.copy2(EN_FILE, copy_dir / "ctrlai_enforcement.py")
    out = _probe(tmp_path, f"""
        m, err = load(environ={{"ARSF_ENFORCEMENT_PATH": {str(copy_dir / 'ctrlai_enforcement.py')!r}}})
        OUT["err"] = err; OUT.update(state())
    """)
    assert out["err"] == "PD_EN_PATH_MISMATCH"
    assert not out["enforce_loaded"] and out["en_file"] is None and out["sys_path_same"]


def test_a_rebound_or_missing_common_entry_is_detected(tmp_path):
    """EN's build_adapter_result replaced by another copy's function, `enforce` binding the
    name to another copy, or the function missing -> PD_ENFORCE_BINDING_MISMATCH and the
    verified bindings are no longer intact (checked before / after every call)."""
    copy_dir = tmp_path / "en-copy"
    copy_dir.mkdir()
    shutil.copy2(EN_FILE, copy_dir / "ctrlai_enforcement.py")
    out = _probe(tmp_path, f"""
        m, err = load()
        import importlib.util as u
        spec = u.spec_from_file_location("en_copy_x", {str(copy_dir / 'ctrlai_enforcement.py')!r})
        other = u.module_from_spec(spec); spec.loader.exec_module(other)
        en = sys.modules["ctrlai_enforcement"]; enf = sys.modules["enforce"]
        real = en.build_adapter_result
        en.build_adapter_result = other.build_adapter_result            # EN entry rebound
        OUT["intact"] = m.bindings_intact()
        m2, err2 = load()
        en.build_adapter_result = real
        OUT["restored"] = m.bindings_intact()
        enf.build_adapter_result = other.build_adapter_result           # PD alias to another copy
        m3, err3 = load(); OUT["intact3"] = m.bindings_intact()
        del enf.build_adapter_result
        del en.build_adapter_result                                     # entry missing
        m4, err4 = load(); OUT["intact4"] = m.bindings_intact()
        en.build_adapter_result = real
        OUT["restored2"] = m.bindings_intact()
        OUT["errs"] = [err, err2, err3, err4]
    """)
    assert out["errs"] == [None] + ["PD_ENFORCE_BINDING_MISMATCH"] * 3
    assert out["intact"] is False and out["restored"] is True
    assert out["intact3"] is False and out["intact4"] is False and out["restored2"] is True


def test_an_enforce_of_the_per_decision_builder_contract_is_refused(tmp_path):
    """PD 1bc012c..266fc45 shape: `_en` loaded correctly, but decide_and_enforce picks
    EN builders itself (BUILDERS / build_allow_deny_result, three-key ALLOW/DENY). The
    common-entry EV refuses it at start instead of serving results it would reject."""
    g = _tree(tmp_path)
    pd = g / "policy-decision"
    text = (PD_ROOT / "enforce.py").read_text("utf-8")
    call = "_en.build_adapter_result(original_call=original_call, pd_response=result)"
    assert call in text
    text = text.replace(call, "BUILDERS.get(result['decision'], build_allow_deny_result)("
                              "original_call=original_call, pd_response=result)")
    text += ("\nbuild_allow_deny_result = _en.build_allow_deny_result\n"
             "BUILDERS = {'ESCALATE': _en.build_escalate_adapter_result,"
             " 'TRANSFORM': _en.build_transform_adapter_result}\n")
    (pd / "enforce.py").write_text(text, "utf-8")
    out = _probe(tmp_path, f"""
        m, err = load({str(pd)!r}, {str(g / 'enforcement' / 'ctrlai_enforcement.py')!r})
        OUT["err"] = err; OUT.update(state())
    """, pd_root=pd)
    assert out["err"] == "PD_ENFORCE_BINDING_MISMATCH"
    assert out["sys_path_same"] and out["meta_path_same"]


def test_an_en_without_the_common_entry_is_refused(tmp_path):
    """EN loads (PD imports fine) but has no build_adapter_result: refused at start."""
    g = _tree(tmp_path, en_patch=lambda t: t.replace("def build_adapter_result(",
                                                         "def _renamed_adapter_result("))
    pd, en = g / "policy-decision", g / "enforcement" / "ctrlai_enforcement.py"
    out = _probe(tmp_path, f"""
        m, err = load({str(pd)!r}, {str(en)!r})
        OUT["err"] = err; OUT.update(state())
    """, pd_root=pd)
    assert out["err"] == "PD_ENFORCE_BINDING_MISMATCH"
    assert out["sys_path_same"] and out["meta_path_same"]


def test_an_enforce_module_of_the_previous_pd_contract_is_refused(tmp_path):
    """PD before 1bc012c: builders as module names, sys.path.append, no `_en` /
    `DecisionUnavailable`. Not accepted silently."""
    g = _tree(tmp_path)
    pd = g / "policy-decision"
    (pd / "enforce.py").write_text(textwrap.dedent('''
        import sys
        from pathlib import Path
        sys.path.append(str(Path(__file__).resolve().parents[1] / "enforcement"))
        from ctrlai_enforcement import (build_allow_deny_result, build_escalate_adapter_result,
                                        build_transform_adapter_result)
        from service import DecisionService, _ids
        BUILDERS = {"ESCALATE": build_escalate_adapter_result, "TRANSFORM": build_transform_adapter_result}
        def decide_and_enforce(service, body):
            raise AssertionError("not used")
        '''))
    out = _probe(tmp_path, f"""
        m, err = load({str(pd)!r}, {str(g / 'enforcement' / 'ctrlai_enforcement.py')!r})
        OUT["err"] = err; OUT.update(state())
    """, pd_root=pd)
    assert out["err"] == "PD_ENFORCE_CONTRACT_UNSUPPORTED"
    assert not out["sys_path_same"]          # the old module's own sys.path change is visible, not undone


# ----------------------------------------------------------------- missing / partial failures

def test_missing_enforce_py_fails_and_a_retry_after_the_fix_succeeds(tmp_path):
    g = _tree(tmp_path, enforce=False)
    pd = g / "policy-decision"
    out = _probe(tmp_path, f"""
        m, err = load({str(pd)!r}, {str(g / 'enforcement' / 'ctrlai_enforcement.py')!r})
        OUT["first"] = err; OUT["after_first"] = state()
        import shutil; shutil.copy2({str(PD_ROOT / 'enforce.py')!r}, {str(pd / 'enforce.py')!r})
        m, err = load({str(pd)!r}, {str(g / 'enforcement' / 'ctrlai_enforcement.py')!r})
        OUT["retry"] = err; OUT.update(state())
    """, pd_root=pd)
    assert out["first"] == "PD_ENFORCE_MISSING" and not out["after_first"]["enforce_loaded"]
    assert out["after_first"]["en_file"] is None                     # checked before anything is loaded
    assert out["retry"] is None and Path(out["enforce_file"]).resolve() == (pd / "enforce.py").resolve()
    assert out["sys_path_same"] and out["meta_path_same"]


def test_missing_en_file_is_a_configuration_error(tmp_path):
    g = _tree(tmp_path, en=False)
    out = _probe(tmp_path, f"""
        m, err = load({str(g / 'policy-decision')!r}, {str(EN_FILE)!r})
        OUT["err"] = err; OUT.update(state())
    """)
    assert out["err"] == "PD_EN_MISSING" and not out["enforce_loaded"] and out["en_file"] is None


def test_a_partial_import_failure_cleans_up_and_needs_a_restart(tmp_path):
    """PD's enforce loads EN, then fails half way (that EN lacks PDDecisionError, which
    enforce binds at import): finder and
    bytecode flag are restored, sys.path untouched; `enforce` is not left in sys.modules;
    the EN module PD loaded stays (EV deletes nothing) so a retry in the same process
    fails the same way -> restart required."""
    g = _tree(tmp_path, en_patch=lambda t: t.replace("class PDDecisionError(",
                                                         "class _RenamedPDDecisionError("))
    pd, en = g / "policy-decision", g / "enforcement" / "ctrlai_enforcement.py"
    out = _probe(tmp_path, f"""
        m, err = load({str(pd)!r}, {str(en)!r})
        OUT["first"] = err; OUT["after_first"] = state()
        m, err = load({str(pd)!r}, {str(en)!r})
        OUT["retry"] = err; OUT.update(state())
    """, pd_root=pd)
    assert out["first"] == "PD_ENFORCE_IMPORT_FAILED"
    first = out["after_first"]
    assert first["sys_path_same"] and first["meta_path_same"] and first["dwb_same"]
    assert not first["enforce_loaded"] and Path(first["en_file"]).resolve() == en.resolve()
    assert out["retry"] == "PD_ENFORCE_IMPORT_FAILED" and out["sys_path_same"]


# ----------------------------------------------------------------- the local check command, by cwd

def _check(cwd, env_extra=None, pythonpath=None):
    env = {k: v for k, v in os.environ.items() if k not in ("ARSF_ENFORCEMENT_PATH", "ARSF_PD_ROOT", "PYTHONPATH")}
    env.update(env_extra or {})
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if pythonpath:
        env["PYTHONPATH"] = pythonpath                  # only to find EV's own package from outside
    proc = subprocess.run([sys.executable, "-B", "-m", "runtime_api.pd_enforce"], cwd=cwd,
                          capture_output=True, text=True, timeout=120, env=env)
    return proc.returncode, proc.stdout, proc.stderr


@pytest.mark.parametrize("where", ["guard_root", "core", "outside"])
def test_the_check_command_finds_the_same_files_from_any_supported_cwd(tmp_path, where):
    if where == "outside":
        for name in ("enforce", "ctrlai_enforcement", "service"):
            (tmp_path / f"{name}.py").write_text("raise ImportError('decoy')\n")
    cwd = {"guard_root": ROOT.parent, "core": CORE, "outside": tmp_path}[where]
    # from core/: the repository defaults (sibling folders); elsewhere: explicit settings,
    # and PYTHONPATH only to find EV's own package
    settings = {} if where == "core" else {"ARSF_PD_ROOT": str(PD_ROOT), "ARSF_ENFORCEMENT_PATH": str(EN_FILE)}
    rc, out, err = _check(cwd, settings, pythonpath=str(CORE) if where != "core" else None)
    assert rc == 0, err
    report = json.loads(out)
    assert Path(report["enforce_file"]).resolve() == PD_ROOT / "enforce.py"
    assert Path(report["en_file"]).resolve() == EN_FILE and report["loaded"] is True
    assert report["en_common_entry"]["name"] == "build_adapter_result"
    assert Path(report["en_common_entry"]["file"]).resolve() == EN_FILE
    assert report["sys_path_has_enforcement_dir"] is False
    assert report["status"] in ("READY", "NOT_READY")


def test_the_check_command_reports_a_path_mismatch_as_a_configuration_error(tmp_path):
    copy_dir = tmp_path / "en-copy"
    copy_dir.mkdir()
    shutil.copy2(EN_FILE, copy_dir / "ctrlai_enforcement.py")
    rc, out, err = _check(CORE, {"ARSF_ENFORCEMENT_PATH": str(copy_dir / "ctrlai_enforcement.py")})
    assert rc == 2 and "PD_EN_PATH_MISMATCH" in err and str(copy_dir) not in err and out == ""
