"""The thirteen entry points: they run, they print, and `--help` costs nothing.

The legacy entry point had no argument parser at all, so `--help` was ignored
and ran a full generation. That is the defect these tests pin shut.
"""

from __future__ import annotations

import json

import pytest

from .conftest import OVERLAY, SCRIPTS, run_script
from src.canonical_cli import PER_SCENARIO

CANONICAL_OUTPUT = OVERLAY / "output" / "canonical"


def _snapshot():
    if not CANONICAL_OUTPUT.is_dir():
        return None
    return {p.name: (p.stat().st_mtime_ns, p.stat().st_size)
            for p in CANONICAL_OUTPUT.iterdir() if p.is_file()}


@pytest.mark.parametrize("number", range(1, 14))
def test_help_is_free_of_side_effects(number):
    before = _snapshot()
    done = run_script(number, "--help")
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout
    assert "evaluates nothing and writes nothing" in done.stdout
    assert _snapshot() == before, (
        f"{SCRIPTS[number].name} --help changed output/canonical/. Asking for "
        f"help must not evaluate a trajectory or write a file.")


@pytest.mark.parametrize("number", range(1, 14))
def test_each_script_prints_human_readable_output_by_default(number):
    done = run_script(number)
    assert done.returncode == 0, done.stderr
    assert f"ARTIFACT {number:02d}" in done.stdout
    assert "ARSF public Evaluation Core" in done.stdout
    assert "not called" in done.stdout
    assert len(done.stdout.splitlines()) > 20, "a stub, not a report"


@pytest.mark.parametrize("number", range(1, 14))
def test_each_script_can_emit_the_canonical_json(number):
    done = run_script(number, "--format", "json")
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout)
    assert data["artifact"] == f"{number:02d}"


@pytest.mark.parametrize("number", PER_SCENARIO)
def test_scenario_filter_narrows_the_output(number):
    full = run_script(number, "--format", "json")
    one = run_script(number, "--format", "json", "--scenario", "baseline_internal")
    assert one.returncode == 0, one.stderr
    data = json.loads(one.stdout)
    ids = [s["scenario_id"] for s in data["scenarios"]]
    assert ids == ["baseline_internal"]
    assert len(one.stdout) < len(full.stdout)


@pytest.mark.parametrize("number", [n for n in range(1, 14) if n not in PER_SCENARIO])
def test_an_artifact_that_cannot_filter_refuses_rather_than_ignoring(number):
    done = run_script(number, "--scenario", "baseline_internal")
    assert done.returncode != 0, (
        f"artifact {number:02d} accepted --scenario and printed an unfiltered "
        f"report, which a reader would take for a filtered one")
    assert "does not apply" in done.stderr


@pytest.mark.parametrize("number", (3, 4, 12))
def test_call_filter_selects_one_call(number):
    done = run_script(number, "--format", "json",
                      "--scenario", "protected_egress_direct", "--call", "2")
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout)
    calls = data["scenarios"][0]["calls"]
    assert len(calls) == 1 and calls[0]["order"] == 2


@pytest.mark.parametrize("number", range(1, 14))
def test_list_scenarios_runs_nothing(number):
    before = _snapshot()
    done = run_script(number, "--list-scenarios")
    assert done.returncode == 0, done.stderr
    assert "baseline_internal" in done.stdout
    assert "ARTIFACT" not in done.stdout
    assert _snapshot() == before


def test_an_unknown_scenario_fails_loudly_rather_than_emptily():
    done = run_script(2, "--scenario", "no-such-scenario")
    assert done.returncode != 0
    assert "no-such-scenario" in done.stderr
    assert "baseline_internal" in done.stderr, "the error names what IS defined"


def test_call_without_scenario_is_refused():
    done = run_script(4, "--call", "1")
    assert done.returncode != 0
    assert "--call needs --scenario" in done.stderr


def test_output_writes_where_it_is_told(tmp_path):
    target = tmp_path / "nested" / "01.txt"
    done = run_script(1, "--output", str(target))
    assert done.returncode == 0, done.stderr
    assert target.is_file() and "ARTIFACT 01" in target.read_text(encoding="utf-8")


def test_the_orchestrator_help_is_also_free_of_side_effects():
    import subprocess
    import sys
    before = _snapshot()
    done = subprocess.run(
        [sys.executable, str(OVERLAY / "generate_canonical_report.py"), "--help"],
        cwd=str(OVERLAY), capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout
    assert _snapshot() == before


def test_the_orchestrator_writes_all_thirteen(tmp_path):
    import subprocess
    import sys
    done = subprocess.run(
        [sys.executable, str(OVERLAY / "generate_canonical_report.py"),
         "--output-dir", str(tmp_path)],
        cwd=str(OVERLAY), capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr
    written = sorted(p.name for p in tmp_path.iterdir())
    assert len([n for n in written if n.endswith(".json")]) == 13
    assert "13_summary.md" in written
    for name in written:
        if name.endswith(".json"):
            json.loads((tmp_path / name).read_text(encoding="utf-8"))


def test_running_the_same_artifact_twice_gives_the_same_bytes(tmp_path):
    """Determinism: nothing in the canonical layer stamps a timestamp."""
    first = run_script(5, "--format", "json")
    second = run_script(5, "--format", "json")
    assert first.stdout == second.stdout
