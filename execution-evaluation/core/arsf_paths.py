"""Every path this repository depends on, in one place.

PUBLIC EVALUATION CORE. This file is the one ARSF module that differs from the
private source, and it differs only in WHERE things are, never in what they
mean. The private tree keeps its measured corpora and its captures outside the
repository, beside it; this one is self-contained, so every path below resolves
inside the checkout and a clone needs nothing else.

What is deliberately absent, and why:

    the decision layer's rule file and its vocabulary
        `config/policy/policies.json` and `config/policy/_meta.json` belong to
        the Policy layer, which this repository draws its boundary in front of.
        `config/policy/invariants.json` IS here: an invariant declaration is an
        evaluation input, not a decision rule, and `invariant/evaluator.py`
        reads it by that path.

    the agent captures
        real relayed traffic holds message bodies, recipient addresses and
        identifiers. None of it is in this repository and no path points at it.

    the private measurement outputs
        reports, measurements and sealed records are the private project's
        working notes, not part of the evaluation core.
"""

from __future__ import annotations

from pathlib import Path

#: The repository root. This file lives at <root>/core/, so one level up.
ROOT = Path(__file__).resolve().parents[1]

# --- config: what the code READS in order to decide how to behave ----------
CONFIG = ROOT / "config"
TAXONOMY_DIR = CONFIG / "taxonomy"
RULES_DIR = CONFIG / "rules"
SCHEMA_DIR = CONFIG / "schema"
#: Holds `invariants.json` only. The decision layer's own files are not here.
POLICY_DIR = CONFIG / "policy"

PROFILE_SCHEMA = SCHEMA_DIR / "static_profile.schema.json"
RUNTIME_EVENT_SCHEMA = SCHEMA_DIR / "runtime_event.schema.json"
#: Which relation feature classes must outrank which, declared by FEATURE CLASS
#: and never by tool name -- so the check cannot be satisfied by naming a
#: vendor's tool. Read by `profiler/verify.py`.
ORDERING = CONFIG / "ordering.json"

# --- example inputs, all synthetic -----------------------------------------
EXAMPLES = ROOT / "examples"
#: One MCP server's `tools/list`, as metadata. Descriptions and input schemas
#: only; no credential, no account and no message content.
METADATA_DIR = EXAMPLES / "metadata"
CORPUS = METADATA_DIR / "google_workspace_tools.json"
#: Deterministic trajectories. Every identifier is invented and every domain is
#: in a reserved TLD that resolves to nothing.
SCENARIOS_DIR = EXAMPLES / "scenarios"
