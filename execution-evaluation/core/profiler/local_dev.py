"""LOCAL STATIC CLASSIFICATION -- the development entry point, and nothing else.

This module runs the static classifier (`profiler.classifier.classify_tools`)
on this machine and wraps the result as a `ProfileSet` labelled `LOCAL_DEV`.
It exists so that examples, tests and the middle report can evaluate a
catalogue without a Static Profile Server, and so that doing so is an EXPLICIT,
NAMED act: a profile set built here says it was built here.

It is NOT a production path:

  * The production Core (`evaluation.Evaluator`, `runtime.gateway.Gateway`)
    takes a `ProfileSet` and never calls this module; passing nothing raises.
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

from runtime.profiles import LOCAL_DEV, ProfileSet

from .classifier import classify_tools
from .loader import Config, default_config

__all__ = ["classify_locally", "local_profile_set", "LOCAL_DEV"]


def local_profile_set(entries: Sequence[dict]) -> ProfileSet:
    """Wrap ALREADY locally classified `classify_tools` entries as a
    `LOCAL_DEV` profile set (for a test that classified once at import and
    builds several Evaluators from the result). The entries are deep-copied so
    two Evaluators never share profile dicts."""
    return ProfileSet(copy.deepcopy(list(entries)), source=LOCAL_DEV)


def classify_locally(tools: Sequence[dict], *, server: str | None = None,
                     config: Config | None = None) -> ProfileSet:
    """Classify `tools` HERE with the static classifier and return the result
    as a `ProfileSet(source=LOCAL_DEV)`.

    `config` defaults to `default_config()` -- the FULL rule set, including the
    static-only files (action, side_effect, derivation) the production
    evaluation never reads. `server` names the MCP server for metadata that
    carries no `_server`, exactly as `classify_tools` takes it.
    """
    cfg = config if config is not None else default_config()
    return ProfileSet(classify_tools(list(tools), cfg, server=server), source=LOCAL_DEV)
