"""ARSF Runtime API, stage P0: the pre-execution RECEPTION boundary, only.

WHAT THIS PACKAGE IS. The HTTP seam an Adapter hook can call BEFORE a tool
runs: it validates the M-0.3 request shape the current Adapter builds
(six top-level fields, exactly), stores the request with a server-issued
`evaluation_id`, and answers HTTP 202 `RECEIVED`. That is the whole of
stage P0 (ARSF_Runtime_API_Design_v0.1.md §2).

WHAT IT DELIBERATELY DOES NOT DO YET -- so nothing here may be reported as
control: no Static Profile Server call, no `Evaluator.evaluate_call()`, no
PEI, no Decision Engine, no Enforcement, no result (POST) path. A 202 from
this API is a RECEIPT, never permission to execute; the current Adapter's
`policy_transport.py` in fact refuses 202 as a policy outcome, which is
correct. There is no `PEI_READY` state here because no PEI exists here.

STORAGE LIMITS, STATED. The store is in-process memory: single process,
single worker, lost on restart. It exists so stage P1/P2 can attach profile
resolution and PRE evaluation to a stored request; it is not a durable or
shared state store, and running multiple uvicorn workers would split the
idempotency space. Production needs the shared-store design in the design
doc (§10) first.

SEPARATION. `store.py` knows nothing about HTTP; `validation.py` knows
nothing about storage; `app.py` wires both and owns status codes. Stage P1+
replaces or extends the store's lifecycle, not the reception code.
"""

from .store import EvaluationStore, IdempotencyConflict, UnknownEvaluation
from .validation import RequestRejected, parse_and_validate
from .app import create_app

__all__ = ["EvaluationStore", "IdempotencyConflict", "UnknownEvaluation",
           "RequestRejected", "parse_and_validate", "create_app"]
