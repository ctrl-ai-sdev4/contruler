"""ARSF Runtime API: the HTTP seam an Adapter hook can call BEFORE a tool runs.

WHAT IT DOES (development stages P0-P3, plus the D1 read):

  P0  reception -- validates the M-0.3 request shape (six top-level fields,
      exactly), stores it with a server-issued `evaluation_id`, answers 202.
  P1  profile supply -- for a new MCP record, `capability_supply.
      fetch_catalogue()` resolves and verifies the whole held metadata
      snapshot against the Static Profile Server; only a COMPLETE verified
      catalogue reaches PROFILE_READY. No local classification fallback.
  P2  PRE evaluation -- `Evaluator.evaluate_call()` per session, PEI stored
      verbatim (PEI_READY); read back through the authenticated `/pei`, and
      as a D1 v1.1 request body through the authenticated `/d1`.
  P3  result callback -- an authenticated POST `/result` folds a CONFIRMED
      execution status into the session exactly once (RESULT_RECORDED).

WHAT IT DOES NOT DO: no Decision Engine call, no Enforcement, no verdict or
directive in any response. 202, PROFILE_READY, PEI_READY, RESULT_RECORDED and
a D1 body are evidence and progress, never permission to execute.

STORAGE LIMITS, STATED. In-process memory: single process, single worker,
lost on restart; multiple workers would split the idempotency space.
Production needs the shared-store design (design doc section 10) first.

START-UP. `python -B -m runtime_api` (see `__main__.py`); host, port,
Swagger and Profile Server address come from CLI > environment >
`config/runtime_api.local.json` > defaults (`settings.py`). Importing this
package opens no socket.
"""

from .store import EvaluationStore, IdempotencyConflict, UnknownEvaluation
from .supply import ProfileSupplier
from .catalogue_supply import CatalogueSupplier
from .engine import EvaluationEngine, load_cbase
from .validation import RequestRejected, parse_and_validate
from .app import create_app

__all__ = ["EvaluationStore", "IdempotencyConflict", "UnknownEvaluation",
           "ProfileSupplier", "CatalogueSupplier", "EvaluationEngine", "load_cbase",
           "RequestRejected", "parse_and_validate", "create_app"]
