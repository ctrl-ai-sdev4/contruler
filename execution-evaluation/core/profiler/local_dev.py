"""LOCAL STATIC CLASSIFICATION -- the development entry point, and nothing else.

This module runs the static classifier (`profiler.classifier.classify_tools`)
on this machine and wraps the result, together with the metadata it was
classified from, as a `SuppliedCatalogue` labelled `LOCAL_DEV`.
It exists so that examples, tests and the middle report can evaluate a
catalogue without a Static Profile Server, and so that doing so is an EXPLICIT,
NAMED act: a profile set built here says it was built here.

It is NOT a production path:

  * The production Core (`evaluation.Evaluator`, `runtime.gateway.Gateway`)
    takes a `SuppliedCatalogue` and never calls this module; passing nothing raises.
  * The Runtime API (`runtime_api/`) never imports this module. Its store
    refuses a `LOCAL_DEV` set outright, and nothing in an HTTP request can
    select local classification.
  * Static profile GENERATION for production is the Static Profile Server's
    job. What this module produces is a developer's local approximation of
    what that server would serve, for a machine that has no server.
"""

from __future__ import annotations

import copy
from typing import Sequence

from runtime.supplied import LOCAL_DEV, SuppliedCatalogue

from .classifier import classify_tools
from .loader import Config, default_config

__all__ = ["classify_locally", "local_catalogue", "LOCAL_DEV"]


def local_catalogue(entries: Sequence[dict], tools: Sequence[dict], *,
                    server: str | None = None) -> SuppliedCatalogue:
    """Wrap ALREADY locally classified `classify_tools` entries, with the
    metadata they were classified from, as a `LOCAL_DEV` catalogue (for a test
    that classified once at import and builds several Evaluators from the
    result). Both are deep-copied so two Evaluators never share dicts."""
    return SuppliedCatalogue(copy.deepcopy(list(entries)), copy.deepcopy(list(tools)),
                             source=LOCAL_DEV, server=server)


def classify_locally(tools: Sequence[dict], *, server: str | None = None,
                     config: Config | None = None) -> SuppliedCatalogue:
    """Classify `tools` HERE with the static classifier and return the result
    as a `SuppliedCatalogue(source=LOCAL_DEV)` over those same tools.

    `config` defaults to `default_config()` -- the FULL rule set, including the
    static-only files (action, side_effect, derivation) the production
    evaluation never reads. `server` names the MCP server for metadata that
    carries no `_server`, exactly as `classify_tools` takes it.
    """
    cfg = config if config is not None else default_config()
    tools = list(tools)
    return SuppliedCatalogue(classify_tools(tools, cfg, server=server),
                             copy.deepcopy(tools), source=LOCAL_DEV, server=server)
