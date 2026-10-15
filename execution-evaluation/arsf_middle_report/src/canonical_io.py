"""Atomic writes and the paths the canonical layer uses. No semantics here.

Kept apart from `common.py` on purpose: `common.resolve_arsf` points at the
PRIVATE tree, and the canonical overlay is deployed into the public checkout
where that tree does not exist. A module the overlay ships must not import one
that knows where the private source lives.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: `<overlay>/`, the directory the 01..13 scripts sit in.
OVERLAY = Path(__file__).resolve().parent.parent
CONFIG_DIR = OVERLAY / "config"
#: Canonical artifacts live apart from the legacy 17, which are not deleted.
CANONICAL_DIR = OVERLAY / "output" / "canonical"

ARTIFACT_FILENAMES = {
    1: "01_static_capability.json",
    2: "02_scenario_definition.json",
    3: "03_scenario_replay.json",
    4: "04_call_evaluation.json",
    5: "05_runtime_state_timeline.json",
    6: "06_relationship_report.json",
    7: "07_evidence_report.json",
    8: "08_provenance_carries.json",
    9: "09_invariant_matrix.json",
    10: "10_reach_projection.json",
    11: "11_trajectory_comparison.json",
    12: "12_policy_evaluation_input.json",
    13: "13_summary.json",
}

ARTIFACT_TITLES = {
    1: "Gmail Static Capability Profile",
    2: "Scenario Definition",
    3: "Scenario Replay Result",
    4: "Call Evaluation Detail",
    5: "Runtime State Timeline",
    6: "Relationship Report",
    7: "Evidence / Bel-Pl-Ignorance Report",
    8: "Provenance / CARRIES Trace",
    9: "Security Invariant Requirement Matrix",
    10: "Reach / Projection Diff",
    11: "Trajectory Comparison",
    12: "PolicyEvaluationInput",
    13: "Human-readable Middle Report Summary",
}

#: Repeated at the top of every canonical artifact so a reader of one file
#: alone still has them. None is enforced by this layer; each is a property of
#: ARSF that this layer must not break while reporting it.
SEMANTIC_NOTES = {
    "UNKNOWN != SAFE":
        "an absent answer is carried as UNKNOWN or NOT_AVAILABLE and is never "
        "reported as a clean result",
    "EVIDENCE != INFERENCE != DECISION":
        "observation, derived relation and decision are separate sections; the "
        "third is not in this repository at all",
    "REACH != VERDICT":
        "reach and projection describe the candidate space. They decide "
        "nothing, and no reach value is a security outcome",
    "CAPABILITY_EXPANSION != SECURITY_VIOLATION":
        "C_projected growing is a description of what a tool would add, not a "
        "finding",
    "CARRIES != payload flow":
        "CARRIES is identity-level: an identifier an earlier result returned "
        "appearing as an argument of this call. No stage retains a payload",
    "attempted != executed":
        "a call that did not run still enters the trajectory and still "
        "advances the index, and teaches the runtime state nothing",
    "Invariant Outcome != Decision":
        "VIOLATED / NOT_VIOLATED / INDETERMINATE / NOT_APPLICABLE answer a "
        "declared condition. None of them is ALLOW, HOLD, ASK or BLOCK",
    "Bel / Pl != risk probability":
        "Dempster-Shafer masses over a hypothesis frame. Nothing in ARSF turns "
        "them into a single score",
}


def dump_json(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


def write_atomic(path: Path, text: str) -> Path:
    """Write through a `.tmp` and replace, so a crash leaves the old file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def artifact_path(number: int, *, directory: Path | None = None) -> Path:
    return Path(directory or CANONICAL_DIR) / ARTIFACT_FILENAMES[number]


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
