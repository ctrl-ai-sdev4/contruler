"""In-memory evaluation store: correlation, idempotency, and nothing leaky.

One record per accepted PRE request. The record keeps the full validated
request so stage P1/P2 can evaluate it later, but the ACCESSORS used by the
HTTP layer never hand tool arguments back out: `public_view()` is status and
correlation IDs only.

Idempotency (design doc §3): the key is `(session_id, call_id)`. The same
key with the SAME canonical body is the same evaluation -- the original
`evaluation_id` is returned again. The same key with a DIFFERENT body is a
conflict and is refused; a retry must not be able to swap the request that
was received.

LIMITS: in-process memory, single worker, lost on restart (see package
docstring). `SESSION_BUSY` (one unresolved PRE per session) is NOT enforced
in P0 -- there is no resolution lifecycle yet to clear it, so enforcing it
here would wedge every session after its first call. It belongs to the
stage that introduces evaluation completion (P2/P3).
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

RECEIVED = "RECEIVED"


class IdempotencyConflict(ValueError):
    """Same (session_id, call_id), different body."""


class StoreFull(RuntimeError):
    """The development store reached its capacity bound. Nothing is evicted:
    silently dropping an unresolved receipt would break idempotency, so the
    store refuses NEW evaluations instead. Replays of already-stored requests
    keep working (they add nothing)."""


class UnknownEvaluation(KeyError):
    """No evaluation with that id."""


def canonical_body_hash(request: Mapping[str, Any]) -> str:
    canonical = json.dumps(request, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvaluationRecord:
    evaluation_id: str
    request_id: str
    session_id: str
    call_id: str
    tool_origin: str
    tool_name: str
    mcp_server_id: str | None
    status: str
    body_hash: str
    received_at: str
    #: The validated request, kept for stage P1/P2. Never serialized by
    #: `public_view()`; nothing in this package writes it to a log.
    request: Mapping[str, Any] = field(repr=False)

    def public_view(self) -> dict:
        """What a status lookup may say: correlation and state, no payload."""
        return {"request_id": self.request_id,
                "evaluation_id": self.evaluation_id,
                "session_id": self.session_id,
                "call_id": self.call_id,
                "status": self.status,
                "received_at": self.received_at}


#: Development default. A bound exists so an unauthenticated dev endpoint
#: cannot grow memory without limit; the value is not production policy.
DEFAULT_MAX_EVALUATIONS = 10_000


class EvaluationStore:
    def __init__(self, max_evaluations: int = DEFAULT_MAX_EVALUATIONS) -> None:
        if max_evaluations < 1:
            raise ValueError("max_evaluations must be at least 1")
        self.max_evaluations = max_evaluations
        self._lock = threading.Lock()
        self._by_evaluation: dict[str, EvaluationRecord] = {}
        self._by_call: dict[tuple[str, str], str] = {}

    def receive(self, request: Mapping[str, Any]) -> tuple[EvaluationRecord, bool]:
        """Store one validated request; (record, created).

        `created` is False for an idempotent replay: the body matched what
        the same (session_id, call_id) already stored, and the ORIGINAL
        record is returned unchanged.
        """
        key = (request["session_id"], request["call_id"])
        body_hash = canonical_body_hash(request)
        with self._lock:
            existing_id = self._by_call.get(key)
            if existing_id is not None:
                existing = self._by_evaluation[existing_id]
                if existing.body_hash != body_hash:
                    raise IdempotencyConflict(
                        "the same (session_id, call_id) was already received "
                        "with a different body; a retry may not replace the "
                        "request it retries")
                return existing, False
            if len(self._by_evaluation) >= self.max_evaluations:
                raise StoreFull(
                    "the development evaluation store is full; no stored "
                    "receipt is evicted and no new evaluation is accepted")
            tool = request["tool"]
            record = EvaluationRecord(
                evaluation_id=f"eval-{uuid.uuid4()}",
                request_id=request["request_id"],
                session_id=request["session_id"],
                call_id=request["call_id"],
                tool_origin=tool["origin"],
                tool_name=tool["tool_name"],
                mcp_server_id=tool.get("mcp_server_id"),
                status=RECEIVED,
                body_hash=body_hash,
                received_at=datetime.now(timezone.utc).isoformat()
                                    .replace("+00:00", "Z"),
                request=request)
            self._by_evaluation[record.evaluation_id] = record
            self._by_call[key] = record.evaluation_id
            return record, True

    def get(self, evaluation_id: str) -> EvaluationRecord:
        with self._lock:
            try:
                return self._by_evaluation[evaluation_id]
            except KeyError:
                raise UnknownEvaluation(evaluation_id) from None

    def accepting_new(self) -> bool:
        """True while a NEW evaluation can still be stored.

        False is saturation: `receive` refuses new requests with StoreFull,
        while replays of already-stored requests still answer with the
        original record.
        """
        with self._lock:
            return len(self._by_evaluation) < self.max_evaluations

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_evaluation)
