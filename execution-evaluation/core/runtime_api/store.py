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

from runtime.supplied import LOCAL_DEV, CatalogueRequired, SuppliedCatalogue

RECEIVED = "RECEIVED"
RESOLVING_PROFILE = "RESOLVING_PROFILE"
PROFILE_READY = "PROFILE_READY"
EVALUATING = "EVALUATING"
PEI_READY = "PEI_READY"
RESULT_RECORDED = "RESULT_RECORDED"
FAILED = "FAILED"

#: Every transition this store will perform. Anything else is a bug, loudly.
LEGAL_TRANSITIONS = {
    RECEIVED: {RESOLVING_PROFILE, FAILED},
    RESOLVING_PROFILE: {PROFILE_READY, FAILED},
    PROFILE_READY: {EVALUATING, FAILED},
    EVALUATING: {PEI_READY, FAILED},
    # P3: the ONLY way out of PEI_READY is a recorded result. A PEI_READY
    # record never becomes FAILED: its PRE evaluation stands as computed.
    PEI_READY: {RESULT_RECORDED},
    RESULT_RECORDED: set(),
    FAILED: set(),
}


class IllegalTransition(RuntimeError):
    """A state change the lifecycle does not allow (e.g. two supply jobs
    racing for one record, or failing an evaluation that is already READY)."""


class IdempotencyConflict(ValueError):
    """Same (session_id, call_id), different body."""


class StoreFull(RuntimeError):
    """The development store reached its capacity bound. Nothing is evicted:
    silently dropping an unresolved receipt would break idempotency, so the
    store refuses NEW evaluations instead. Replays of already-stored requests
    keep working (they add nothing)."""


class UnknownEvaluation(KeyError):
    """No evaluation with that id."""


def canonical_body(request: Mapping[str, Any]) -> bytes:
    return json.dumps(request, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_body_hash(request: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_body(request)).hexdigest()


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
    #: FAILED only: {"code", "retryable"} -- a fixed, value-free diagnosis.
    failure: Mapping[str, Any] | None = None
    #: PROFILE_READY only: safe summary (sizes and server-made hashes).
    profile_supply: Mapping[str, Any] | None = None
    #: PROFILE_READY only: the complete supplied catalogue as a
    #: `runtime.supplied.SuppliedCatalogue` (the server's profiles AND tool
    #: snapshot; source SPS_CATALOGUE_1_1 or SPS_RESOLVE_1_0), held for the
    #: stage that will evaluate this request (P2). INTERNAL state: never
    #: serialized by `public_view()`, never logged. RELEASED (set back to
    #: None, with `profile_refs` and `supply_valid_until`) when the record
    #: reaches PEI_READY or FAILED, so terminal records pin no catalogue.
    catalogue: SuppliedCatalogue | None = field(repr=False, default=None)
    #: PROFILE_READY only: {tool_name: {profile_id, profile_version,
    #: profile_digest, ...}} -- the ORIGINAL server-sent identifiers each
    #: profile was served with (provenance). INTERNAL; released with `catalogue`.
    profile_refs: Mapping[str, Any] | None = field(repr=False, default=None)
    #: PROFILE_READY only: epoch seconds until which the supplied catalogue
    #: may still be used (cache TTL capped by the earliest profile
    #: expires_at). INTERNAL; released with `catalogue`.
    supply_valid_until: float | None = field(repr=False, default=None)
    #: PEI_READY only: the COMPLETE policy_evaluation_input, verbatim as
    #: `evaluate_call()` returned it. INTERNAL: served only by the
    #: authenticated /pei endpoint, never by `public_view()`, never logged.
    pei: Mapping[str, Any] | None = field(repr=False, default=None)
    #: PEI_READY only: safe summary {stage, pei_fields, pei_undetermined}.
    evaluation_summary: Mapping[str, Any] | None = None
    #: PEI_READY only: the evaluated tool's ORIGINAL profile identifiers
    #: (profile_id, profile_version, profile_digest), as the Profile Server
    #: sent; carried as provenance, not recomputed here. Safe: server-made values.
    profile_ref: Mapping[str, Any] | None = None
    #: PEI_READY only: the PRE-time values a D1 v1.1 request needs beyond
    #: the PEI and the identifiers above -- {trajectory_index, reach, c_base,
    #: boundary_id, boundary_version} -- captured from the SAME
    #: `evaluate_call()` that produced `pei`, so a D1 served after the result
    #: callback still describes S(t), never S(t+1). INTERNAL: served only
    #: inside the authenticated /d1 body; never logged.
    d1_context: Mapping[str, Any] | None = field(repr=False, default=None)
    #: RESULT_RECORDED only: sha256 of the canonical callback body. The ONLY
    #: copy of the callback this store keeps -- enough to tell an identical
    #: retransmission from a conflicting one, and nothing of the result.
    result_fingerprint: str | None = field(repr=False, default=None)
    #: RESULT_RECORDED only: the 200 response body of the first (and only)
    #: application, returned verbatim to identical retransmissions. Holds
    #: ids, execution, indices and counts -- never the result content.
    result_response: Mapping[str, Any] | None = field(repr=False, default=None)

    def public_view(self) -> dict:
        """What a status lookup may say: correlation and state, no payload."""
        view = {"request_id": self.request_id,
                "evaluation_id": self.evaluation_id,
                "session_id": self.session_id,
                "call_id": self.call_id,
                "status": self.status,
                "received_at": self.received_at}
        if self.failure is not None:
            view["failure"] = dict(self.failure)
        if self.profile_supply is not None:
            view["profile_supply"] = dict(self.profile_supply)
        if self.evaluation_summary is not None:
            view["evaluation"] = dict(self.evaluation_summary)
        if self.result_response is not None:
            view["result"] = {k: self.result_response[k]
                              for k in ("execution", "call_index",
                                        "next_state_index")}
        return view


#: Development defaults. Bounds exist so an unauthenticated dev endpoint
#: cannot grow memory without limit; the values are not production policy.
#: The RECORD COUNT bound alone does not make memory safe: 10,000 bodies of
#: 256 KiB each would be ~2.4 GiB, so stored request bodies also have a
#: BYTE budget (canonical-JSON size, ~the wire size). Catalogues do not need
#: their own per-record budget because PROFILE_READY records share one cached
#: tuple per (server, snapshot) instead of holding copies. When either bound
#: is reached, NEW evaluations are refused loudly (503); nothing stored is
#: ever evicted, so idempotent replays keep answering.
DEFAULT_MAX_EVALUATIONS = 10_000
DEFAULT_MAX_REQUEST_BYTES = 256 * 1024 * 1024  # 256 MiB of stored bodies


class EvaluationStore:
    def __init__(self, max_evaluations: int = DEFAULT_MAX_EVALUATIONS,
                 max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES) -> None:
        if max_evaluations < 1:
            raise ValueError("max_evaluations must be at least 1")
        if max_request_bytes < 1:
            raise ValueError("max_request_bytes must be at least 1")
        self.max_evaluations = max_evaluations
        self.max_request_bytes = max_request_bytes
        self._request_bytes = 0
        self._lock = threading.Lock()
        self._by_evaluation: dict[str, EvaluationRecord] = {}
        self._by_call: dict[tuple[str, str], str] = {}

    def receive(self, request: Mapping[str, Any]) -> tuple[EvaluationRecord, bool]:
        """Store one validated request; (record, created).

        `created` is False for an idempotent replay: the body matched what
        the same (session_id, call_id) already stored, and the ORIGINAL
        record is returned unchanged.
        """
        from .owner_identity import session_key
        key = (session_key(request["session_id"], request.get("context", {}).get("identity")), request["call_id"])
        canonical = canonical_body(request)
        body_hash = hashlib.sha256(canonical).hexdigest()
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
            if self._request_bytes + len(canonical) > self.max_request_bytes:
                raise StoreFull(
                    "the development evaluation store's request-body byte "
                    "budget is spent; no stored receipt is evicted and no "
                    "new evaluation is accepted")
            self._request_bytes += len(canonical)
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

    def _transition(self, evaluation_id: str, new_status: str,
                    **changes) -> EvaluationRecord:
        """Replace the record under the lock; refuse illegal state changes."""
        import dataclasses
        with self._lock:
            try:
                record = self._by_evaluation[evaluation_id]
            except KeyError:
                raise UnknownEvaluation(evaluation_id) from None
            if new_status not in LEGAL_TRANSITIONS[record.status]:
                raise IllegalTransition(
                    f"{record.status} -> {new_status} is not a lifecycle "
                    f"transition this store performs")
            updated = dataclasses.replace(record, status=new_status, **changes)
            self._by_evaluation[evaluation_id] = updated
            return updated

    def begin_profile_supply(self, evaluation_id: str) -> bool:
        """RECEIVED -> RESOLVING_PROFILE, exactly once.

        True when THIS caller started the (single) supply job; False when the
        record already left RECEIVED -- a second job must not start.
        """
        try:
            self._transition(evaluation_id, RESOLVING_PROFILE)
            return True
        except IllegalTransition:
            return False

    def complete_profile_supply(self, evaluation_id: str,
                                catalogue: SuppliedCatalogue, summary: Mapping[str, Any],
                                profile_refs: Mapping[str, Any] | None = None,
                                valid_until: float | None = None) -> EvaluationRecord:
        """RESOLVING_PROFILE -> PROFILE_READY with the COMPLETE supplied
        catalogue, as a `SuppliedCatalogue` whose source names the server
        supply path. A partial catalogue never reaches this method: the
        supplier accepts all-or-nothing before calling it. A bare list, or a
        set labelled LOCAL_DEV, is refused: this store holds nothing that
        did not come from the Static Profile Server."""
        if not isinstance(catalogue, SuppliedCatalogue):
            raise CatalogueRequired(
                "complete_profile_supply takes a runtime.supplied.SuppliedCatalogue, "
                f"got {type(catalogue).__name__}")
        if catalogue.source == LOCAL_DEV:
            raise CatalogueRequired(
                "a LOCAL_DEV catalogue cannot enter the Runtime API store")
        return self._transition(evaluation_id, PROFILE_READY,
                                catalogue=catalogue,
                                profile_refs=profile_refs,
                                supply_valid_until=valid_until,
                                profile_supply=dict(summary))

    def begin_evaluation(self, evaluation_id: str) -> bool:
        """PROFILE_READY -> EVALUATING, exactly once (same shape as
        `begin_profile_supply`)."""
        try:
            self._transition(evaluation_id, EVALUATING)
            return True
        except IllegalTransition:
            return False

    def complete_evaluation(self, evaluation_id: str, pei: Mapping[str, Any],
                            summary: Mapping[str, Any],
                            profile_ref: Mapping[str, Any] | None,
                            d1_context: Mapping[str, Any] | None = None
                            ) -> EvaluationRecord:
        """EVALUATING -> PEI_READY with the verbatim PEI (and the PRE-time D1
        context); the catalogue references are RELEASED -- the session's
        Evaluator holds what the next stage needs, the terminal record does
        not."""
        return self._transition(evaluation_id, PEI_READY,
                                pei=pei, evaluation_summary=dict(summary),
                                profile_ref=profile_ref, d1_context=d1_context,
                                catalogue=None, profile_refs=None,
                                supply_valid_until=None)

    def record_result(self, evaluation_id: str, fingerprint: str,
                      response: Mapping[str, Any]) -> EvaluationRecord:
        """PEI_READY -> RESULT_RECORDED. Called by the engine UNDER the
        session lock, after `absorb_result()` applied the callback once."""
        return self._transition(evaluation_id, RESULT_RECORDED,
                                result_fingerprint=fingerprint,
                                result_response=dict(response))

    def fail_evaluation(self, evaluation_id: str, code: str, *,
                        retryable: bool = False) -> EvaluationRecord:
        """Any non-terminal state -> FAILED with a fixed, value-free code.
        Catalogue references are released: a FAILED record pins nothing."""
        return self._transition(evaluation_id, FAILED,
                                failure={"code": code, "retryable": retryable},
                                catalogue=None, profile_refs=None,
                                supply_valid_until=None)

    def accepting_new(self) -> bool:
        """True while a NEW evaluation can still be stored.

        False is saturation (record count reached, or the request-body byte
        budget spent): `receive` refuses new requests with StoreFull, while
        replays of already-stored requests still answer with the original
        record. The byte side is a budget, not a per-request predictor: a
        READY here means the budget is not yet spent, and one oversized
        request can still be refused individually.
        """
        with self._lock:
            return (len(self._by_evaluation) < self.max_evaluations
                    and self._request_bytes < self.max_request_bytes)

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_evaluation)
