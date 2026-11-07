"""The boundary this layer exists to hold, asserted rather than asserted-about.

Every test here has a POSITIVE CONTROL where one is possible: a check that
cannot fail is not a check, and the first version of the contamination scan
passed because it was looking for the wrong thing.
"""

from __future__ import annotations

import ast
import inspect
import json
import re
import sys
from pathlib import Path

import pytest

from .conftest import OVERLAY, load, walk

from src import core_source
from src.decision_boundary import (DECISION_VALUES, DecisionContamination,
                                   assert_clean, scrub)

#: Everything the overlay would ship. The legacy modules one level up are NOT
#: in this list: they drive the private tree on purpose and are not deployed.
CANONICAL_SOURCES = sorted(
    [OVERLAY / f"{n:02d}_{s}.py" for n, s in (
        (1, "static_capability"), (2, "scenario_definition"),
        (3, "scenario_replay"), (4, "call_evaluation"),
        (5, "runtime_state_timeline"), (6, "relationship_report"),
        (7, "evidence_report"), (8, "provenance_carries"),
        (9, "invariant_matrix"), (10, "reach_projection"),
        (11, "trajectory_comparison"), (12, "policy_evaluation_input"),
        (13, "summary"))]
    + [OVERLAY / "generate_canonical_report.py"]
    + [OVERLAY / "src" / f"{m}.py" for m in (
        "core_source", "canonical_io", "decision_boundary",
        "evaluation_core_collector", "artifact_views", "canonical_formatter",
        "canonical_exporter", "canonical_cli")])


# ------------------------------------------------- no decision contamination
@pytest.mark.parametrize("number", range(1, 14))
def test_no_decision_contamination_in_any_artifact(artifacts, number):
    assert_clean(artifacts[number], what=f"artifact {number:02d}")


@pytest.mark.parametrize("number", range(1, 14))
def test_no_decision_contamination_in_the_written_json(written, number):
    data = load(written, number)
    for path, key, value in walk(data):
        if isinstance(value, str):
            assert value not in DECISION_VALUES, (
                f"{path} carries the Decision value {value!r}")
        if key in ("matched_policies", "all_matches", "suppressed",
                   "enforcement_state", "enforcement_effect",
                   "verdict_sequence", "policy_and_decision"):
            pytest.fail(f"{path}: the Decision/Enforcement key {key!r} survived")


def test_legacy_attempted_verdict_is_dropped_not_carried_as_null(artifacts):
    """ARSF records `verdict: None` on every attempt. None of it reaches here."""
    seen_attempted = False
    for number in (3, 4, 5, 12):
        for path, key, value in walk(artifacts[number]):
            if key == "attempted" and isinstance(value, list):
                seen_attempted = value and seen_attempted or bool(value)
                for entry in value:
                    assert "verdict" not in entry, f"{path}: legacy null kept"
                    assert "enforcement_state" not in entry, f"{path}: legacy null kept"
    assert seen_attempted, "no attempted[] anywhere; the test proved nothing"


def test_containment_verdict_survives_because_it_is_not_a_decision(artifacts):
    kept = [v for _, k, v in walk(artifacts[4])
            if k == "verdict" and isinstance(v, str)]
    assert kept, "containment verdicts were scrubbed along with the decisions"
    assert set(kept) <= {"WITHIN", "NARROWER", "UNPREDICTED", "FIRST_OBSERVATION"}


def test_the_scan_fails_on_a_planted_decision():
    """Positive control. A check that never fires is not a check."""
    with pytest.raises(DecisionContamination):
        scrub({"policy_and_decision": {"verdict": "ALLOW"}})
    with pytest.raises(DecisionContamination):
        scrub({"runtime_state": {"attempted": [{"tool": "x", "verdict": "HOLD"}]}})
    with pytest.raises(DecisionContamination):
        scrub({"anything": ["ASK"]})
    with pytest.raises(DecisionContamination):
        scrub({"enforcement_state": "ENFORCED"})
    with pytest.raises(DecisionContamination):
        scrub({"deep": {"deeper": {"verdict_sequence": ["ALLOW", "HOLD"]}}})


def test_the_scan_does_not_fire_on_prose_that_names_the_boundary():
    """The phase-1 lesson: a substring match flags its own explanation."""
    prose = {"read": "VIOLATED is not BLOCK and NOT_VIOLATED is not ALLOW",
             "note": "no matched_policies key exists in this repository"}
    assert scrub(prose) == prose


# ---------------------------------------------- no private ARSF, no gate
#: Names that belong to the private path. A canonical source may NAME them in
#: prose -- several docstrings say `Session.decide()` precisely in order to
#: say it is not called -- so the check below reads the parsed CODE and never
#: the text. A regex over the text flagged this file's own explanation on the
#: first run, which is the same false positive the phase-1 audit hit.
FORBIDDEN_CALLS = {"decide", "load_boundary"}
FORBIDDEN_IMPORTS = {"gate", "common"}


def private_reaches(source: Path) -> list[str]:
    """Every private-path reference in `source`, read from its AST."""
    found = []
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in FORBIDDEN_CALLS:
                found.append("line %s: call to .%s()" % (node.lineno, func.attr))
            elif isinstance(func, ast.Name) and func.id in FORBIDDEN_CALLS:
                found.append("line %s: call to %s()" % (node.lineno, func.id))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_IMPORTS:
                    found.append("line %s: import %s" % (node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in FORBIDDEN_IMPORTS:
                found.append("line %s: from %s import" % (node.lineno, node.module))
    return found


@pytest.mark.parametrize("source", CANONICAL_SOURCES, ids=lambda p: p.name)
def test_canonical_source_does_not_reach_for_the_private_tree(source):
    found = private_reaches(source)
    assert not found, (
        "%s reaches for the private path: %s. Session.decide() asks the Policy "
        "layer for a verdict, gate.authorization_source does not exist in the "
        "public Core, and common.py resolves the PRIVATE tree and is not "
        "deployed with this overlay." % (source.name, "; ".join(found)))


def test_the_private_reach_detector_fires_on_code_that_does_it(tmp_path):
    """Positive control. The first version of this check passed on prose."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        "import gate\n"
        "from gate.authorization_source import load_boundary\n"
        "def go(session, event):\n"
        "    return session.decide(event)\n", encoding="utf-8")
    found = private_reaches(planted)
    assert any("import gate" in f for f in found)
    assert any(".decide()" in f for f in found)
    assert any("from gate.authorization_source import" in f for f in found)

    prose = tmp_path / "prose.py"
    prose.write_text(
        '"""Session.decide() is never called and gate is never imported."""\n'
        "VALUE = 1\n", encoding="utf-8")
    assert private_reaches(prose) == [], (
        "a docstring that NAMES the private path was read as using it")


#: A Windows drive root. The letter must stand alone -- an earlier version of
#: this pattern read the `t:` of "Looked at:\\n" as drive T.
_DRIVE = r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?=[\w.$])"
_POSIX_HOME = r"/(?:home|Users)/[A-Za-z0-9_.-]+"

#: Identifiers that belong to the PRIVATE harness. `ARSF_SOURCE` is the legacy
#: environment variable that points at the private tree and `resolve_arsf` is
#: the function that reads it; the canonical layer uses
#: `ARSF_EVALUATION_CORE` and must never reach for either.
#:
#: NO DEVELOPMENT FOLDER NAME IS LISTED HERE. An earlier version named the
#: author's own working directory so the check could forbid it -- which put
#: that directory's name into a file destined for a public repository, where
#: it told a reader about the author's disk and nothing about the code. The
#: two patterns above already reject ANY absolute path, that one included, so
#: the literal added no coverage and leaked a detail.
_PRIVATE_LITERALS = ("ARSF_SOURCE", "arsf_source", "resolve_arsf")


def code_only(source: Path | str) -> str:
    """`source` with its docstrings and comments blanked out.

    THE SAME FALSE POSITIVE, TWICE. A text search over a canonical module
    flagged the module's own explanation of what it does NOT do -- first on
    `Session.decide()`, then on `common.resolve_arsf`. Prose that NAMES the
    private path is how this layer documents the boundary; code that USES it is
    the violation. So every check below reads what is left after the prose is
    removed, and `test_the_code_only_filter_keeps_code` pins the difference.
    """
    text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
    tree = ast.parse(text)
    blank = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            blank.update(range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1))
    kept = []
    for n, line in enumerate(text.splitlines(), start=1):
        if n in blank:
            kept.append("")
            continue
        kept.append(line.split("#", 1)[0] if line.lstrip().startswith("#") else line)
    return "\n".join(kept)


def test_the_code_only_filter_keeps_code_and_drops_prose():
    """Positive control for the filter the two checks below depend on."""
    src = ('"""This module never calls common.resolve_arsf or reads '
           'ARSF_SOURCE."""\n'
           "# ARSF_SOURCE in a comment is prose too\n"
           'KEPT = "ARSF_EVALUATION_CORE"\n')
    code = code_only(src)
    assert "resolve_arsf" not in code and "ARSF_SOURCE" not in code
    assert "ARSF_EVALUATION_CORE" in code
    assert "ARSF_SOURCE" in code_only('BAD = "ARSF_SOURCE"\n'), (
        "the filter removed a literal that is really in the code")


@pytest.mark.parametrize("source", CANONICAL_SOURCES, ids=lambda p: p.name)
def test_no_absolute_private_path_is_hard_coded(source):
    code = code_only(source)
    for pattern in (_DRIVE, _POSIX_HOME):
        found = re.findall(pattern + r"\S*", code)
        assert not found, f"{source.name} hard-codes an absolute path: {found}"
    for literal in _PRIVATE_LITERALS:
        assert literal not in code, (
            f"{source.name} USES {literal!r}, which belongs to the private "
            f"tree's resolver. This overlay resolves ARSF_EVALUATION_CORE. "
            f"(Naming it in a docstring to explain the boundary is fine; this "
            f"check reads code only.)")


def test_the_absolute_path_check_fires_on_a_real_one(tmp_path):
    """Positive control, and the false positive it was corrected for.

    The paths below are INVENTED. A control fixture for a leak detector is a
    place a real path reaches a public repository by the back door, so this one
    uses a drive letter and a user name that exist nowhere: the patterns are
    about the SHAPE of an absolute path, and a made-up path has the same shape.
    """
    real = ('ROOT = "Q:/some-workspace/checkout"\n'
            'HOME = "/home/example-user/checkout"\n')
    assert re.findall(_DRIVE + r"\S*", real)
    assert re.findall(_POSIX_HOME + r"\S*", real)
    prose = 'MSG = "no Core found. Looked at:\\n  nothing"\n'
    assert not re.findall(_DRIVE + r"\S*", prose), (
        "the drive-letter pattern read a colon in prose as a Windows root")


def test_no_private_module_is_loaded_after_a_run(run):
    for name, module in list(sys.modules.items()):
        origin = getattr(module, "__file__", None) or ""
        assert "/gate/" not in origin.replace("\\", "/"), (
            f"{name} was imported from a private gate package at {origin}")
    assert "gate" not in sys.modules
    assert "gate.authorization_source" not in sys.modules


def test_the_bound_core_is_a_public_one(run):
    root = Path(run.core_root)
    assert (root / "core" / "evaluation.py").is_file()
    assert not (root / "core" / "gate").exists(), (
        "the bound checkout carries the private gate package")
    core_source.verify(root)


def test_resolver_refuses_a_tree_that_carries_the_gate(tmp_path):
    """Positive control for the refusal, built rather than assumed."""
    fake = tmp_path / "looks-public"
    (fake / "core" / "gate").mkdir(parents=True)
    (fake / "core" / "evaluation.py").write_text("", encoding="utf-8")
    with pytest.raises(core_source.NotAPublicEvaluationCore):
        core_source.verify(fake)
    bare = tmp_path / "no-core"
    bare.mkdir()
    with pytest.raises(core_source.NotAPublicEvaluationCore):
        core_source.verify(bare)


# ----------------------------------------------- the pre / post boundary
def test_evaluate_call_takes_no_result(run):
    import evaluation as E
    params = inspect.signature(E.Evaluator.evaluate_call).parameters
    assert "result" not in params, (
        "evaluate_call() accepts a result, which would mean the evaluation "
        "could see the outcome of the call it is evaluating")
    assert "execution" not in params
    assert set(params) == {"self", "tool", "arguments", "server"}


def test_absorb_result_is_what_performs_the_transition(run):
    for bundle in run.bundles:
        for call in bundle.calls:
            before = call.pre["runtime_state"]["current"]["state_index"]
            after = call.post["runtime_state"]["after"]["state_index"]
            assert call.post["runtime_state"]["before"]["state_index"] == before
            assert after == before + 1, (
                f"{bundle.scenario_id} CALL {call.order}: absorb_result did "
                f"not advance S({before}) to S({before + 1})")


def test_the_evaluation_cannot_see_its_own_call(run):
    """S(t) read by evaluate_call holds nothing this call produced."""
    for bundle in run.bundles:
        for call in bundle.calls:
            s_t = call.pre["runtime_state"]["current"]
            assert call.tool not in s_t["executed_tools"][len(s_t["executed_tools"]):]
            for identity in call.post["returned_identities"]:
                if identity in call.post["newly_held"]:
                    assert identity not in s_t["held_identities"], (
                        f"{identity} was in S(t) before the call that returned it")


def test_not_executed_does_not_advance_the_executed_facts(run):
    """The one shape the fixtures do not contain, driven directly."""
    import evaluation as E
    from evaluation_dev import local_evaluator
    ev = local_evaluator(E.load_metadata(), server=run.server, boundary=E.Boundary())
    ev.begin()
    ev.evaluate_call("search_gmail_messages",
                     {"query": "x", "page_size": 1,
                      "user_google_email": "agent@example-corp.test"})
    post = ev.absorb_result(result=None, execution="NOT_EXECUTED")

    before, after = post["runtime_state"]["before"], post["runtime_state"]["after"]
    assert post["execution"]["executed"] is False
    assert post["state_advanced_as_executed_fact"] is False
    assert after["executed_tools"] == before["executed_tools"] == []
    assert after["held_identities"] == before["held_identities"] == []
    assert post["newly_held"] == []
    assert post["returned_identities"] == []
    # attempted != executed: the trajectory still records it and still advances.
    assert len(after["attempted"]) == len(before["attempted"]) + 1
    assert after["state_index"] == before["state_index"] + 1
    assert after["attempted"][-1]["executed"] is False
    # And the attempt carries no verdict, because nothing here decides.
    assert after["attempted"][-1]["verdict"] is None


def test_an_executed_call_does_advance_them(run):
    """Positive control for the test above."""
    bundle = run.bundle(run.scenario_ids[0])
    first = bundle.calls[0]
    assert first.post["state_advanced_as_executed_fact"] is True
    assert first.post["newly_held"], "an executed search returned no identity"
    assert first.tool in first.state_after["executed_tools"]


# --------------------------------------------- the artifacts' own claims
def test_reach_output_states_that_reach_is_not_a_verdict(artifacts):
    a = artifacts[10]
    text = json.dumps(a, ensure_ascii=False)
    assert "REACH != VERDICT" in text
    assert "REACH IS NOT A VERDICT" in a["read"]
    assert "CAPABILITY_EXPANSION != SECURITY_VIOLATION" in a["semantics"]
    for s in a["scenarios"]:
        for c in s["calls"]:
            assert c["authorization"]["relation"] in (
                "WITHIN_AUTHORIZED_BOUNDARY", "OUTSIDE_AUTHORIZED_BOUNDARY",
                "UNKNOWN_AUTHORIZATION")


def test_invariant_output_does_not_turn_an_outcome_into_a_decision(artifacts):
    a = artifacts[9]
    assert "Invariant Outcome != Decision" in a["semantics"]
    for s in a["scenarios"]:
        for f in s["findings"]:
            assert f["outcome"] not in DECISION_VALUES
            assert f["outcome"] in a["outcomes"]
            for r, body in f["requirements"].items():
                assert body["state"] not in DECISION_VALUES
    # NOT_VIOLATED is never rewritten as SAFE, in any artifact.
    for number in range(1, 14):
        for path, key, value in walk(artifacts[number]):
            if isinstance(value, str) and value == "SAFE":
                pytest.fail(f"artifact {number:02d} {path}: a value reads SAFE")


def test_unknown_is_never_promoted(artifacts):
    """traced_data_flow is UNKNOWN in these fixtures and must stay so."""
    traced = {t for _, k, v in walk(artifacts[8]) if k == "traced_data_flow"
              for t in (v if isinstance(v, list) else [v])}
    assert traced == {"UNKNOWN"}, (
        f"traced_data_flow reads {traced}; the Core answers UNKNOWN and no "
        f"layer here may promote it from an identity-level correlation")
    for _, key, value in walk(artifacts[9]):
        if key == "traced_data_flow":
            assert value == "UNKNOWN"


def test_same_final_call_different_trajectory_differs_where_expected(artifacts):
    a = artifacts[11]
    pair = next(p for p in a["pairs"] if p.get("final_call_is_identical"))
    assert pair["left"]["final_tool"] == pair["right"]["final_tool"]
    assert pair["left"]["arguments"] == pair["right"]["arguments"]
    # The call is identical, so anything that differs is the trajectory's.
    assert "previous_call" in pair["differs_in"]
    assert "state" in pair["differs_in"]
    assert "invariant" in pair["differs_in"], (
        "the two histories reach the same call with different evidence; if the "
        "invariant no longer differs, the comparison has stopped showing what "
        "it exists to show")
    left = {f["outcome"] for f in pair["left"]["invariant"]}
    right = {f["outcome"] for f in pair["right"]["invariant"]}
    assert left != right
    assert not (left | right) & DECISION_VALUES


def test_binding_a_second_tree_is_refused(run, tmp_path):
    """Positive control for the guard that two trees cannot share a process.

    `arsf_paths` is already imported from the bound Core, so pointing the
    resolver at a DIFFERENT checkout must raise rather than quietly leave the
    first tree's module in place under the second tree's name.
    """
    other = tmp_path / "another-core"
    (other / "core").mkdir(parents=True)
    (other / "core" / "evaluation.py").write_text("", encoding="utf-8")
    assert "arsf_paths" in sys.modules, "nothing was bound; the test proves nothing"
    with pytest.raises(core_source.TwoTreesBound) as caught:
        core_source.put_core_on_path(other)
    assert "arsf_paths" in str(caught.value)
    # Re-binding the SAME tree is a no-op and must stay allowed.
    core_source.put_core_on_path(Path(run.core_root))
