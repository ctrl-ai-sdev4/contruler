"""Stages P2+P3: PEI from a PROFILE_READY record; confirmed results folded back.

When a record reaches PROFILE_READY (P1), the engine builds -- or reuses, per
session -- an `Evaluator(<SuppliedCatalogue>, server=...)` over the server's
profiles and tool snapshot, and runs `evaluate_call(tool_name, arguments)`. The returned
`policy_evaluation_input` is stored VERBATIM and the record transitions to
PEI_READY. Nothing here decides anything: a PEI is pre-execution evidence, not
a verdict and not permission to run the tool. There is no Decision Engine and
no Enforcement here; the P3 result callback is `apply_result()` below.

NO LOCAL CLASSIFICATION, NO LOCAL METADATA, NO STATIC RE-CHECK. The
Evaluator is built from a `runtime.supplied.SuppliedCatalogue` the supply layer
obtained from the Static Profile Server -- its profiles and its tool snapshot,
trusted as served -- and the Core has no other constructor: without one the
Evaluator raises `CatalogueRequired`, and neither `runtime.gateway` nor this
package imports `profiler.classifier` or reads a metadata file. A record whose
profile supply failed is FAILED with the supply's error code; it is never
evaluated against anything built here.

SESSION STATE (P2+P3). Each session keeps ONE `Evaluator` holding its `S(t)`
for its whole life. A PRE evaluation leaves the call pending; the P3 result
callback (`apply_result`) resolves it with `absorb_result(result, execution)`
exactly once, under the session lock, producing S(t+1). The session's next
call is then evaluated by the SAME Evaluator against S(t+1) -- never a fresh
S(0). While a call is pending, the session's next distinct call is refused
with SESSION_BUSY; a call for another source (MCP server or Hermes built-in
agent) is refused with SESSION_CONTEXT_MISMATCH unless ARSF_MULTI_SOURCE_SESSIONS
is on, in which case the source is added to the session, pinned to its OWN
catalogue, over the SAME S(t) (see `pins`); a call for a pinned source with
another metadata snapshot, profile set, or any call with another source claim
is refused with SESSION_CONTEXT_MISMATCH; in Catalogue 1.1 mode a call that
arrives after a pinned source's ACTIVE moved to another catalogue_id is refused
with SESSION_CATALOGUE_CHANGED. An idempotent replay of the SAME (session_id, call_id)
returns the original record and never re-evaluates. Sessions live in a bounded
in-memory registry (ARSF_MAX_SESSIONS) and each trajectory is bounded
(ARSF_MAX_SESSION_CALLS); nothing expires, nothing is evicted and no session
state persists -- those are documented limits, not production session
management. What a restart does to an EXISTING session is governed by the
SESSION CONTINUITY section below: it is refused, not re-created at S(0).

RESULT CALLBACKS. The callback's `execution` is passed to `absorb_result()`
explicitly; it is never inferred from `result`. The Core decides what a status
teaches: only EXECUTED adds held identities, observed capability and the
argument exclusion set (Session.absorb / RuntimeState.advance). NOT_EXECUTED
and EXECUTION_UNKNOWN stay attempt evidence in the trajectory, and the Core
does not even READ a result attached to them (Session.absorb), so nothing in
the next PEI can be derived from it. `abandon_call()` is never used for a real
attempt.

C_BASE. Supplied only from trusted configuration (ARSF_CBASE_JSON or
ARSF_CBASE_PATH). Never inferred from tools/list, profiles or request
arguments. Unset means the Core's explicit UNCONSTRAINED boundary (a real
configuration that says it constrains nothing), never a pretended limit.

SESSION CONTINUITY (2026-11-05, restart protection). Session state lives in
this process only, so after a restart the engine cannot tell a NEW session
from an EXISTING session it has forgotten -- and would evaluate the latter
at a fresh S(0). Two things close that gap:

  * `state_epoch`: a random generation id drawn when THIS registry object is
    created (never from the PID or the clock, never configurable). Every PRE
    receipt carries it. A PRE must declare either `{"session_start": true}`
    (the caller knows no state for the session) or `{"state_epoch": E}` (the
    session is bound to generation E). The declaration is compared with the
    registry under the session lock, atomically with session creation:
      session_start   + session held here   -> SESSION_CONTINUITY_REQUIRED
      session_start   + session not held    -> create, unless the persistent
                                               registry knows the session
                                               (-> SESSION_CONTINUITY_LOST)
      state_epoch==E  + session held here   -> continue at S(t)
      state_epoch!=E, or session not held   -> SESSION_CONTINUITY_LOST
    A refused evaluation FAILS before any PEI, D1 or Decision; nothing is
    recovered, nothing is rebuilt, and the session is not re-created.
  * the persistent session registry (ARSF_SESSION_REGISTRY_PATH): one
    append-only line per created session (sha256 of the session_id and the
    epoch). It is what tells a session that EXISTED before a restart from one
    that never existed when the caller has lost its memory too (EV and
    Adapter both restarted). Unset = DISABLED: that one case is NOT protected,
    and /readyz says so. It holds no session state: this is refusal, not
    recovery.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import secrets
import threading
from pathlib import Path
from typing import Any, Mapping

from evaluation import Evaluator
from reach.authorization import Boundary
from runtime.supplied import LOCAL_DEV, CatalogueRequired, SuppliedCatalogue

from .d1 import capture_d1_context
from .store import EvaluationStore, IllegalTransition, canonical_body

logger = logging.getLogger("arsf.runtime_api")

ENV_CBASE_JSON = "ARSF_CBASE_JSON"
ENV_CBASE_PATH = "ARSF_CBASE_PATH"
ENV_MAX_SESSIONS = "ARSF_MAX_SESSIONS"
#: Sessions retained at once. Each holds one Evaluator (its S(t) plus a
#: per-session deep copy of the supplied catalogue). Bounded so an
#: unauthenticated dev endpoint cannot grow session memory without limit.
DEFAULT_MAX_SESSIONS = 1_000
ENV_MAX_SESSION_CALLS = "ARSF_MAX_SESSION_CALLS"
#: Calls one session's trajectory may hold. The Core keeps every attempt
#: (`state.calls`, `attempted`, folded results) for the life of the session,
#: so a session's memory grows with its length; this bounds it.
DEFAULT_MAX_SESSION_CALLS = 1_000
ENV_CONTENT_EVIDENCE = "ARSF_CONTENT_EVIDENCE"
#: 2026-11-11 (overlay E1): one session may hold several sources (MCP servers /
#: a Hermes built-in source), each pinned to its own catalogue, over ONE S(t).
#: Off unless set to 1/true/yes/on: off keeps the one-server-per-session rule.
ENV_MULTI_SOURCE = "ARSF_MULTI_SOURCE_SESSIONS"
#: EV request 5. Turns on EXACT_TOKEN_RECURRENCE for every session this engine
#: creates; `provenance.recurrences` is then OBSERVED. Off when unset or empty.
#: Accepted: 1/true/yes/on and 0/false/no/off (case-insensitive) -- the same
#: words as ARSF_API_DOCS. Anything else stops start-up; it is never guessed.
_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
_FALSE_WORDS = frozenset({"0", "false", "no", "off"})
ENV_SESSION_REGISTRY_PATH = "ARSF_SESSION_REGISTRY_PATH"
#: Continuity refusal codes (value-free, not retryable): see the module doc.
SESSION_CONTINUITY_LOST = "SESSION_CONTINUITY_LOST"
SESSION_CONTINUITY_REQUIRED = "SESSION_CONTINUITY_REQUIRED"
#: The registry file could not be appended: the session is NOT created
#: (an unregistered session would be unprotected after a restart). Retryable.
SESSION_REGISTRY_UNAVAILABLE = "SESSION_REGISTRY_UNAVAILABLE"
_REGISTRY_LINE = 64 + 1 + 32  # sha256 hex, space, epoch hex


def content_evidence_from_environment(environ: Mapping[str, str] | None = None) -> bool:
    """ARSF_CONTENT_EVIDENCE as a bool. The message never echoes the value."""
    env = os.environ if environ is None else environ
    word = (env.get(ENV_CONTENT_EVIDENCE) or "").strip().lower()
    if not word or word in _FALSE_WORDS:
        return False
    if word in _TRUE_WORDS:
        return True
    raise ValueError(f"{ENV_CONTENT_EVIDENCE} must be one of 1/true/yes/on or "
                     "0/false/no/off")


def _monotonic():
    import time
    return time.monotonic()


def cbase_is_configured(environ: Mapping[str, str] | None = None) -> bool:
    """Whether trusted configuration supplies C_base (either variable set).
    False means the engine runs on the explicit constrain-nothing boundary,
    which a D1 request must not present as a configured C_base."""
    env = os.environ if environ is None else environ
    return bool((env.get(ENV_CBASE_JSON) or "").strip()
                or (env.get(ENV_CBASE_PATH) or "").strip())


def load_cbase(environ: Mapping[str, str] | None = None) -> Boundary:
    """C_base from trusted config, or the explicit unconstrained boundary.

    Accepts {"capability": {axis: [...]}, "tools": [...]?, "note": ...?} or a
    bare {axis: [...]} capability map. Raises ValueError on malformed config
    rather than falling back to a pretended boundary.
    """
    env = os.environ if environ is None else environ
    raw = (env.get(ENV_CBASE_JSON) or "").strip()
    path = (env.get(ENV_CBASE_PATH) or "").strip()
    if not raw and not path:
        return Boundary(note="no C_base supplied by configuration; this "
                             "boundary constrains nothing (explicit, not an "
                             "inferred or pretended limit)")
    if raw and path:
        raise ValueError(f"set only one of {ENV_CBASE_JSON} / {ENV_CBASE_PATH}")
    text = raw if raw else Path(path).read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("C_base config must be a JSON object")
    if "capability" in data or "tools" in data or "note" in data:
        capability = data.get("capability", {})
        tools = data.get("tools")
        note = data.get("note", "C_base supplied by configuration")
    else:
        capability, tools, note = data, None, "C_base supplied by configuration"
    if not isinstance(capability, dict):
        raise ValueError("C_base capability must be an object of axis -> values")
    return Boundary(tools=tools, capability=capability, note=note)


class SessionRegistry:
    """The persistent record that a session_id EXISTED in some earlier
    generation of this server. Append-only text file, one line per created
    session: `<sha256(session_id) hex> <epoch hex>`. Loaded once at start;
    every session created by THIS generation is appended (and fsynced)
    before it is used. It never holds session state and is never read back
    to rebuild anything: its only question is "was this id seen before?".

    `path=None` is DISABLED: `known()` is always False, nothing is written,
    and the owning engine reports it (/readyz, start-up log). Malformed
    content stops start-up instead of being guessed around."""

    def __init__(self, path: str | os.PathLike | None) -> None:
        self.path = Path(path) if path else None
        self._previous: set[str] = set()
        self._lock = threading.Lock()
        self.loaded_lines = 0
        if self.path is None:
            return
        if self.path.exists():
            for number, line in enumerate(
                    self.path.read_text(encoding="utf-8").splitlines(), 1):
                if not line:
                    continue
                parts = line.split(" ")
                if (len(parts) != 2 or len(parts[0]) != 64 or len(parts[1]) != 32
                        or not all(_hex(p) for p in parts)):
                    raise ValueError(f"{ENV_SESSION_REGISTRY_PATH}: line {number} "
                                     "is not a registry line")
                self._previous.add(parts[0])
                self.loaded_lines += 1
        else:
            # Create it now so a missing directory or permission fails at
            # start-up, not at the first session.
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8"):
                pass

    @property
    def enabled(self) -> bool:
        return self.path is not None

    @property
    def state(self) -> str:
        return "ENABLED" if self.enabled else "DISABLED"

    @staticmethod
    def key(session_id: str) -> str:
        return hashlib.sha256(session_id.encode("utf-8")).hexdigest()

    def known(self, session_id: str) -> bool:
        """Seen in an EARLIER generation (never for ids this generation
        registered: within one generation nothing is forgotten)."""
        if self.path is None:
            return False
        return self.key(session_id) in self._previous

    def register(self, session_id: str, epoch: str) -> None:
        """Append one line, durably. Raises OSError when it cannot."""
        if self.path is None:
            return
        line = f"{self.key(session_id)} {epoch}\n".encode("utf-8")
        with self._lock:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line)
                os.fsync(fd)
            finally:
                os.close(fd)


def _hex(text: str) -> bool:
    return bool(text) and all(c in "0123456789abcdef" for c in text)


class _ContinuityRefused(Exception):
    """The PRE's continuity declaration contradicts the state held here;
    carries the FAILED code. Raised under the registry lock, before any
    session is created or touched."""

    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class _SessionState:
    """One session's Evaluator and the bookkeeping that keeps it honest.

    Every read or change of `evaluator`, `pending_*` happens under `lock`,
    so a PRE evaluation and a result callback for the same session are
    serialized: two callbacks cannot both resolve the pending call, and a PRE
    cannot slip in between `absorb_result()` and the store recording it.
    """

    __slots__ = ("evaluator", "lock", "server", "catalogue_key",
                 "claimed_source", "pending_call", "pending_evaluation",
                 "created_at", "pins", "content")

    def __init__(self, evaluator: Evaluator, *, server, catalogue_key,
                 claimed_source) -> None:
        self.evaluator = evaluator
        self.lock = threading.Lock()
        #: 2026-11-30. The content-evidence descriptor a DURABLE Runtime stores
        #: with this session (scheme, key id, rule version), or None. The
        #: memory engine never sets it: its key lives and dies with the process.
        self.content = None
        #: What this session's Evaluator was BUILT for. A later call that
        #: names another MCP server, another metadata snapshot or another set
        #: of profile versions is refused (SESSION_CONTEXT_MISMATCH) rather
        #: than quietly evaluated against this catalogue.
        self.server = server
        self.catalogue_key = catalogue_key
        #: 2026-11-11 (overlay E1): every source this session holds -> the
        #: catalogue key it is pinned to. Starts with the first source; with
        #: multi-source sessions off it never grows, which is the old rule.
        self.pins = {server: catalogue_key}
        #: The PRE request's own `context.data_source` CLAIM, kept only to
        #: refuse a session that switches claims midway. It is never promoted
        #: to a provenance label: the Core session is labelled SYNTHETIC
        #: regardless (stage P2 behaviour, unchanged).
        self.claimed_source = claimed_source
        #: The evaluated call awaiting its result callback, if any.
        self.pending_call: str | None = None
        self.pending_evaluation: str | None = None
        self.created_at = _monotonic()


class ResultRejected(Exception):
    """A result callback that must not touch the state; carries the HTTP
    status and a fixed, value-free code."""

    def __init__(self, http_status: int, code: str, message: str, *,
                 retryable: bool = False) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.retryable = retryable


class EvaluationEngine:
    """Builds PEIs from PROFILE_READY records (P2), folds confirmed results
    back into the session state (P3); owns the session registry."""

    def __init__(self, *, boundary: Boundary | None = None,
                 max_sessions: int = DEFAULT_MAX_SESSIONS,
                 max_session_calls: int = DEFAULT_MAX_SESSION_CALLS,
                 cbase_configured: bool | None = None,
                 content_evidence: bool = False,
                 session_registry: SessionRegistry | None = None,
                 multi_source: bool = False,
                 trusted_sensitivity: dict | None = None) -> None:
        self.boundary = boundary if boundary is not None else load_cbase()
        #: 2026-11-30. A validated administrator mapping
        #: (profiler/trusted_sensitivity.validate), or None. Each NEW session
        #: is handed the part that is its company's, and keeps it.
        self.trusted_sensitivity = trusted_sensitivity
        #: The state generation this session registry IS (module doc). Drawn
        #: here, with the registry dict, so a new registry is a new epoch and
        #: no code path replaces `_sessions` while keeping the epoch. Random
        #: (128 bits): not the PID, not the clock, not configurable.
        self.state_epoch = secrets.token_hex(16)
        self.session_registry = (session_registry if session_registry is not None
                                 else SessionRegistry(None))
        #: Did TRUSTED configuration supply this C_base? A boundary handed to
        #: the constructor counts as configured (the constructing code is the
        #: trusted layer); otherwise the environment decides. Only a
        #: configured C_base appears in a D1 request's `authorization.c_base`.
        if cbase_configured is None:
            cbase_configured = boundary is not None or cbase_is_configured()
        self.cbase_configured = bool(cbase_configured)
        if max_sessions < 1:
            raise ValueError("max_sessions must be at least 1")
        if max_session_calls < 1:
            raise ValueError("max_session_calls must be at least 1")
        self.max_sessions = int(max_sessions)
        self.max_session_calls = int(max_session_calls)
        #: EV request 5. Handed to every NEW session's Evaluator; each session's
        #: RuntimeState draws its own key, so nothing is shared between sessions.
        self.content_evidence = bool(content_evidence)
        self.multi_source = bool(multi_source)
        self._lock = threading.Lock()          # guards the registry dict only
        self._sessions: dict[str, _SessionState] = {}
        logger.log(logging.INFO if self.session_registry.enabled else logging.WARNING,
                   "session registry: epoch %s, persistent registry %s%s",
                   self.state_epoch, self.session_registry.state,
                   "" if self.session_registry.enabled else
                   " (a session that existed before a restart of BOTH this server "
                   "and its caller cannot be told from a new one)")

    # ---- session continuity (restart protection) ---------------------------

    def _continuity_check(self, session_id: str, continuity: Mapping[str, Any]
                          ) -> _SessionState | None:
        """Under `_lock`. Returns the held session to continue, or None when
        a new session may be created; raises _ContinuityRefused otherwise."""
        existing = self._sessions.get(session_id)
        if continuity.get("session_start") is True:
            if existing is not None:
                # The caller believes the session is new, but this generation
                # holds its state: the caller lost its memory (Adapter
                # restart) or is starting the same session twice. Resuming on
                # the caller's behalf is not supported -- refuse.
                raise _ContinuityRefused(SESSION_CONTINUITY_REQUIRED)
            if self.session_registry.known(session_id):
                # Existed in an earlier generation: its S(t) is gone and a
                # fresh S(0) would be a lie.
                raise _ContinuityRefused(SESSION_CONTINUITY_LOST)
            return None
        epoch = continuity.get("state_epoch")
        if existing is None or epoch != self.state_epoch:
            # Bound to a generation this process is not (or never issued), or
            # bound to this one while nothing is held: sessions are created
            # only by an explicit session start.
            raise _ContinuityRefused(SESSION_CONTINUITY_LOST)
        return existing

    def continuity_problem(self, session_id: str,
                           continuity: Mapping[str, Any]) -> str | None:
        """The receipt-time check (app.receive): the FAILED code the
        evaluation would get, or None. Read-only; the binding decision is
        taken again, atomically with session creation, in on_profile_ready."""
        with self._lock:
            try:
                self._continuity_check(session_id, continuity)
            except _ContinuityRefused as refused:
                return refused.code
        return None

    # ---- the P1 -> P2 hand-off (ProfileSupplier.on_profile_ready) --------

    def on_profile_ready(self, store: EvaluationStore, evaluation_id: str,
                         tools: list | None = None) -> None:
        """P1 -> P2 hand-off. `tools` is accepted for seam compatibility and
        IGNORED: the record's SuppliedCatalogue carries the server's snapshot,
        and nothing else may name the tools a session observes against."""
        try:
            record = store.get(evaluation_id)
        except Exception:
            return
        if record.status != "PROFILE_READY":
            return  # already moved on (e.g. a race) -- nothing to do

        # Re-check currency BEFORE evaluating: a profile that was valid at
        # supply time may have expired while this record waited. Do not build
        # a PEI from a stale catalogue.
        valid_until = record.supply_valid_until
        if valid_until is not None and _wall_now() >= valid_until:
            self._fail(store, evaluation_id, "PROFILE_EXPIRED", retryable=True)
            return

        request = record.request
        from .owner_identity import session_key
        session_id = session_key(record.session_id, request.get("context", {}).get("identity"))
        call_id = record.call_id
        tool_name = request["tool"]["tool_name"]
        # The Core key of the call's SOURCE: the MCP server id, or -- for a
        # built-in tool that the supplier accepted (overlay E3) -- the agent id
        # its HERMES_BUILTIN catalogue was supplied for.
        server = request["tool"].get("mcp_server_id") or request["tool"].get("agent_id")
        claimed_source = request["context"]["data_source"]
        continuity = request["context"].get("continuity") or {}
        catalogue_key = _catalogue_key(record)

        if not store.begin_evaluation(evaluation_id):
            return  # not PROFILE_READY any more; never evaluate twice

        try:
            state, created = self._get_or_create_session(
                session_id, server, record.catalogue,
                catalogue_key=catalogue_key, claimed_source=claimed_source,
                continuity=continuity)
        except _ContinuityRefused as refused:
            # The authoritative continuity decision: taken under the registry
            # lock together with session creation, so a receipt-time check
            # that passed cannot be overtaken (store replaced, session
            # created meanwhile, registry written meanwhile).
            self._fail(store, evaluation_id, refused.code, retryable=refused.retryable)
            return
        except _SessionCapacity:
            self._fail(store, evaluation_id, "SESSION_CAPACITY", retryable=True)
            return
        if created and self.trusted_sensitivity is not None:
            from profiler.trusted_sensitivity import for_company
            identity = request.get("context", {}).get("identity") or {}
            state.evaluator.gateway.trusted_sensitivity = for_company(
                self.trusted_sensitivity, identity.get("company_id"))

        with state.lock:
            # 2026-11-11 (overlay E1): the session's binding is per SOURCE.
            # The source a call names must be one the session already pinned
            # (to the SAME catalogue key) or -- with multi-source sessions on --
            # a new one, added below only after the BUSY check. With the
            # option off this is exactly the old rule: one server, one key.
            add_new_source = False
            if not created:
                pinned = state.pins.get(server, _UNPINNED)
                if state.claimed_source != claimed_source:
                    self._fail(store, evaluation_id, "SESSION_CONTEXT_MISMATCH")
                    return
                if pinned is _UNPINNED:
                    if not self.multi_source:
                        self._fail(store, evaluation_id, "SESSION_CONTEXT_MISMATCH")
                        return
                    add_new_source = True
                elif pinned != catalogue_key:
                    # Catalogue 1.1: S(t) was built on ONE pinned catalogue_id
                    # per source. When that source's ACTIVE has since moved,
                    # the session is neither rebuilt nor mixed with it.
                    changed = (pinned[3] is not None and catalogue_key[3] is not None
                               and pinned[3] != catalogue_key[3])
                    self._fail(store, evaluation_id,
                               "SESSION_CATALOGUE_CHANGED" if changed
                               else "SESSION_CONTEXT_MISMATCH")
                    return
            if state.pending_call is not None:
                # The session's previous call has not had its result
                # callback. Evaluating now would read an S(t) that is about
                # to change underneath this PEI -- refuse instead.
                self._fail(store, evaluation_id, "SESSION_BUSY", retryable=True)
                return
            if state.evaluator.session.index >= self.max_session_calls:
                self._fail(store, evaluation_id, "SESSION_TRAJECTORY_LIMIT")
                return
            if add_new_source:
                # A private copy, as for the first source (see
                # _get_or_create_session). Refusal changes nothing: the
                # Gateway checks everything before it adds anything.
                try:
                    state.evaluator.add_source(copy.deepcopy(record.catalogue), server)
                except (CatalogueRequired, ValueError, RuntimeError):
                    self._fail(store, evaluation_id, "SESSION_CONTEXT_MISMATCH")
                    return
                state.pins[server] = catalogue_key
                logger.info("session %s: source %s added (sources now %d)",
                            session_id, server, len(state.pins))
            try:
                # The SAME Evaluator across the session: after a P3 callback
                # this reads S(t+1), never a fresh S(0).
                evaluation = state.evaluator.evaluate_call(
                    tool_name, request["arguments"], server=server)
            except Exception:
                # No exception text in the log. evaluate_call sets its
                # pending call only on success, so S(t) is untouched.
                if created:
                    self._discard_session(session_id, state)
                self._fail(store, evaluation_id, "EVALUATION_ERROR")
                return

            pei = evaluation["policy_evaluation_input"]
            stage = evaluation.get("stage")
            summary = {"stage": stage,
                       "pei_fields": len(pei.get("fields", [])),
                       "pei_undetermined": len(pei.get("undetermined", []))}
            profile_ref = self._profile_ref(record, tool_name)
            try:
                # The D1 context is taken HERE, from the same evaluate_call()
                # output as the PEI: a D1 fetched after the result callback
                # must still describe S(t), not S(t+1).
                d1_context = capture_d1_context(
                    evaluation, cbase_configured=self.cbase_configured)
            except Exception:
                state.evaluator.abandon_call()
                self._fail(store, evaluation_id, "EVALUATION_ERROR")
                return
            try:
                store.complete_evaluation(evaluation_id, pei, summary,
                                          profile_ref, d1_context=d1_context)
            except IllegalTransition:
                # Unreachable in practice (only this engine moves a record
                # out of EVALUATING, once). The PEI was never released, so
                # nothing downstream can have attempted the call on its
                # basis: "no attempt" is the true description here.
                state.evaluator.abandon_call()
                logger.error("P2 result discarded: evaluation %s left "
                             "EVALUATING concurrently", evaluation_id)
                return
            state.pending_call = call_id
            state.pending_evaluation = evaluation_id
        logger.info("P2 evaluate: evaluation %s (PEI_READY, stage=%s, "
                    "%d fields)", evaluation_id, stage, summary["pei_fields"])

    # ---- P3: the result callback ----------------------------------------

    def apply_result(self, store: EvaluationStore, evaluation_id: str,
                     callback: Mapping[str, Any]) -> dict:
        """Fold one confirmed execution status (and result) into the
        session, EXACTLY ONCE. Returns the 200 body; raises ResultRejected
        (state untouched) or UnknownEvaluation (404).

        `execution` is passed to `absorb_result()` explicitly -- never
        inferred from `result`. Only an EXECUTED call's result is read as
        execution-result evidence (Core's Session.absorb); NOT_EXECUTED /
        EXECUTION_UNKNOWN stay attempt evidence and their attached result is
        never read. The raw callback still enters the duplicate-detection
        fingerprint, which holds nothing of its content.
        """
        fingerprint = hashlib.sha256(canonical_body(callback)).hexdigest()
        record = store.get(evaluation_id)          # UnknownEvaluation -> 404
        if (callback["session_id"], callback["call_id"]) != (
                record.session_id, record.call_id):
            raise ResultRejected(409, "IDENTITY_MISMATCH",
                                 "session_id/call_id do not match this "
                                 "evaluation's PRE request")
        # Arrival-time gate: a callback that arrives before the PEI exists is
        # refused even if the PRE finishes while it waits for the lock.
        if record.status == "FAILED":
            raise ResultRejected(409, "EVALUATION_FAILED",
                                 "this evaluation failed; there is no "
                                 "evaluated call to resolve")
        if record.status not in ("PEI_READY", "RESULT_RECORDED"):
            raise ResultRejected(409, "PEI_NOT_READY",
                                 "the PRE evaluation is not complete",
                                 retryable=True)
        from .owner_identity import session_key
        state = self._get_session(session_key(record.session_id, record.request.get("context", {}).get("identity")))
        if state is None:
            raise ResultRejected(409, "STATE_CONFLICT",
                                 "no session state holds this evaluation")
        with state.lock:
            record = store.get(evaluation_id)      # re-read under the lock
            if record.status == "RESULT_RECORDED":
                if record.result_fingerprint == fingerprint:
                    logger.info("P3 result: evaluation %s (replayed, state "
                                "unchanged)", evaluation_id)
                    return dict(record.result_response)
                raise ResultRejected(409, "STATE_CONFLICT",
                                     "a different result was already "
                                     "recorded for this evaluation")
            if (record.status != "PEI_READY"
                    or state.pending_evaluation != evaluation_id
                    or state.pending_call != record.call_id
                    or state.evaluator.pending_call != record.tool_name):
                raise ResultRejected(409, "STATE_CONFLICT",
                                     "this evaluation is not the session's "
                                     "pending call")
            execution = callback["execution"]
            post = state.evaluator.absorb_result(result=callback["result"],
                                                 execution=execution)
            executed = post["state_advanced_as_executed_fact"]
            response = {
                "request_id": callback["request_id"],
                "evaluation_id": evaluation_id,
                "session_id": record.session_id,
                "call_id": record.call_id,
                "status": "RESULT_RECORDED",
                "execution": execution,
                "call_index": post["call_index"],
                "next_state_index":
                    post["runtime_state"]["after"]["state_index"],
                "result_summary": {
                    "state_advanced_as_executed_fact": executed,
                    # The callback's `result` field was non-null -- a fact
                    # about the CALLBACK, not about what ARSF used.
                    "result_present": callback["result"] is not None,
                    # Whether the result was read as execution-result
                    # evidence: only EXECUTED with a non-null result.
                    "result_used_as_evidence":
                        executed and callback["result"] is not None,
                    "newly_held_count": len(post["newly_held"])},
            }
            if "user_decision" in callback:
                response["result_summary"]["user_decision"] = callback["user_decision"]
            store.record_result(evaluation_id, fingerprint, response)
            state.pending_call = None
            state.pending_evaluation = None
        logger.info("P3 result: evaluation %s (RESULT_RECORDED, %s, state "
                    "%d -> %d)", evaluation_id, execution,
                    response["call_index"], response["next_state_index"])
        return response

    # ---- sessions --------------------------------------------------------

    def _get_or_create_session(self, session_id: str,
                               server: str | None, catalogue: SuppliedCatalogue, *,
                               catalogue_key, claimed_source, continuity
                               ) -> tuple[_SessionState, bool]:
        with self._lock:
            # Continuity first, under the same lock that creates sessions:
            # a session is created ONLY by a session start that neither this
            # generation nor the persistent registry contradicts.
            existing = self._continuity_check(session_id, continuity)
            if existing is not None:
                return existing, False
            if len(self._sessions) >= self.max_sessions:
                raise _SessionCapacity()
            try:
                self.session_registry.register(session_id, self.state_epoch)
            except OSError:
                # Not created: an unregistered session could not be told
                # from a new one after a restart. Value-free log.
                logger.error("session registry: append failed; session not created")
                raise _ContinuityRefused(SESSION_REGISTRY_UNAVAILABLE, retryable=True)
            # Per-session deep copy of the supplied catalogue: the cached one
            # is SHARED by reference across evaluations, and the Gateway
            # indexes the entry dicts directly, so a private copy keeps one
            # session from mutating another's profiles (the session's S(t)
            # lives in the Evaluator, never inside the catalogue). Cost: one
            # ~catalogue-sized copy per live session, bounded by max_sessions.
            if not isinstance(catalogue, SuppliedCatalogue) or catalogue.source == LOCAL_DEV:
                # Unreachable through the store (it refuses both), kept as the
                # engine's own statement of what it evaluates against.
                raise CatalogueRequired("a session needs a server-supplied SuppliedCatalogue")
            evaluator = Evaluator(copy.deepcopy(catalogue), server=server,
                                  boundary=self.boundary,
                                  content_evidence=self.content_evidence)
            evaluator.begin(data_source="SYNTHETIC")
            state = _SessionState(evaluator, server=server,
                                  catalogue_key=catalogue_key,
                                  claimed_source=claimed_source)
            self._sessions[session_id] = state
            return state, True

    def _get_session(self, session_id: str) -> _SessionState | None:
        with self._lock:
            return self._sessions.get(session_id)

    def _discard_session(self, session_id: str, state: _SessionState) -> None:
        with self._lock:
            if self._sessions.get(session_id) is state:
                del self._sessions[session_id]

    def session_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    # ---- helpers ---------------------------------------------------------

    @staticmethod
    def _profile_ref(record, tool_name: str) -> dict | None:
        refs = record.profile_refs or {}
        ref = refs.get(tool_name)
        if ref is None:
            return None
        # Only the safe, server-made identifiers (design doc's profile_ref).
        out = {"profile_id": ref.get("profile_id"),
               "profile_version": ref.get("profile_version"),
               "profile_digest": ref.get("profile_digest")}
        # Catalogue 1.1 only: which catalogue/snapshot the served profile
        # belongs to. Server-made identifiers; a 1.0 ref carries none of them,
        # so the 1.0 /pei body is unchanged. D1's static_profile_ref keeps
        # its three keys either way (d1.py).
        if ref.get("catalogue_id") is not None:
            for key in ("profile_schema_version", "catalogue_id", "snapshot_id"):
                out[key] = ref.get(key)
        return out

    @staticmethod
    def _fail(store: EvaluationStore, evaluation_id: str, code: str, *,
              retryable: bool = False) -> None:
        try:
            store.fail_evaluation(evaluation_id, code, retryable=retryable)
        except IllegalTransition:
            return
        logger.warning("P2 evaluate: evaluation %s (FAILED, %s)",
                       evaluation_id, code)


def _catalogue_key(record) -> tuple:
    """What a session's catalogue IS: the server, the server-stated corpus
    metadata hash and every served profile's version (server-issued,
    content-addressed by the SPS; read as provenance, never recomputed here).
    Equal keys mean the same served content; a server-side reissue or a new
    snapshot changes the key."""
    supply = record.profile_supply or {}
    refs = record.profile_refs or {}
    versions = hashlib.sha256(json.dumps(
        sorted((tool, ref.get("profile_version")) for tool, ref in refs.items()),
        separators=(",", ":")).encode("utf-8")).hexdigest()
    # catalogue_id is None for 1.0 records (resolve has no catalogue) and pins
    # a 1.1 session to the catalogue its S(t) was built on.
    return (record.mcp_server_id, supply.get("metadata_hash"), versions,
            supply.get("catalogue_id"))


def engine_from_environment(environ: Mapping[str, str] | None = None
                            ) -> EvaluationEngine:
    """An engine configured from the environment: C_base (load_cbase),
    ARSF_MAX_SESSIONS, ARSF_MAX_SESSION_CALLS and ARSF_CONTENT_EVIDENCE.
    Malformed values raise."""
    env = os.environ if environ is None else environ

    def _int(name: str, default: int) -> int:
        raw = (env.get(name) or "").strip()
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"{name} must be an integer") from None

    return EvaluationEngine(
        boundary=load_cbase(env),
        cbase_configured=cbase_is_configured(env),
        max_sessions=_int(ENV_MAX_SESSIONS, DEFAULT_MAX_SESSIONS),
        max_session_calls=_int(ENV_MAX_SESSION_CALLS,
                               DEFAULT_MAX_SESSION_CALLS),
        content_evidence=content_evidence_from_environment(env),
        session_registry=SessionRegistry(
            None if (env.get("ARSF_STATE_BACKEND") or "").strip().lower() == "postgres"
            else ((env.get(ENV_SESSION_REGISTRY_PATH) or "").strip() or None)),
        multi_source=multi_source_from_environment(env),
        trusted_sensitivity=_trusted_sensitivity_from_environment(env))


def _trusted_sensitivity_from_environment(env):
    """ARSF_TRUSTED_SENSITIVITY_FILE, validated against the shipped taxonomy; None when unset.
    A file that cannot be used stops the start (ValueError)."""
    from profiler.loader import default_config
    from profiler.trusted_sensitivity import ENV_FILE, mapping_from_environment
    if not (env.get(ENV_FILE) or "").strip():
        return None
    return mapping_from_environment(default_config().taxonomy, env)


_UNPINNED = object()


def multi_source_from_environment(env: Mapping[str, str]) -> bool:
    raw = (env.get(ENV_MULTI_SOURCE) or "").strip().lower()
    if raw in ("", "0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    raise ValueError(f"{ENV_MULTI_SOURCE} must be on/off")


class _SessionBusy(Exception):
    pass


class _SessionCapacity(Exception):
    pass


def _wall_now() -> float:
    import time
    return time.time()
