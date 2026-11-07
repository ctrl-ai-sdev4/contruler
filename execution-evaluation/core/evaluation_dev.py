"""DEVELOPMENT entry point: an `Evaluator` over a LOCALLY classified catalogue.

The production `evaluation.Evaluator` requires a `SuppliedCatalogue` the supply
layer obtained from the Static Profile Server, and refuses to run without one.
This module is the one place that builds an Evaluator WITHOUT a server, by
classifying the metadata on this machine (`profiler.local_dev`), and it says
so in its name: anything that calls `local_evaluator()` is development, test
or middle-report code, and its profiles are labelled `LOCAL_DEV`
(`evaluator.gateway.classification_source`).

    from evaluation_dev import local_evaluator
    ev = local_evaluator(load_metadata(), server="google_workspace")

What it is for: `examples/run_evaluation.py`, the `arsf_middle_report`
collectors, and tests that need an Evaluator and have no server. What it is
not for: the Runtime API, which never imports this module and whose store
refuses a LOCAL_DEV set.

Everything after construction is the SAME Evaluator: `evaluate_call`,
`absorb_result`, `relationships`, `run_scenario` are unchanged, so a scenario
replayed here and one evaluated against a served catalogue differ ONLY in
where the static profiles came from.
"""

from __future__ import annotations

from typing import Sequence

from evaluation import Boundary, Evaluator
from profiler.loader import Config, default_config
from profiler.local_dev import classify_locally

__all__ = ["local_evaluator", "classify_locally"]


def local_evaluator(tools: Sequence[dict], *, server: str | None = None,
                    config: Config | None = None,
                    boundary: Boundary | None = None,
                    mode: str = "SHADOW",
                    content_evidence: bool = False) -> Evaluator:
    """`Evaluator(classify_locally(tools, server=...), ...)` in one call.

    `config` is used for BOTH the local classification and the evaluation;
    it defaults to `default_config()` (the full rule set) because the static
    classifier needs the static-only rules. The production Evaluator defaults
    to `runtime_config()` instead; the dynamic observation reads the same
    rules either way (`apply_rules` selects by axis), so the evaluation is not
    changed by the larger configuration -- only the classification needs it.
    """
    cfg = config if config is not None else default_config()
    return Evaluator(classify_locally(list(tools), server=server, config=cfg),
                     server=server, config=cfg, boundary=boundary, mode=mode,
                     content_evidence=content_evidence)
