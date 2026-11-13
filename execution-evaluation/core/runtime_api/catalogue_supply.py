"""Stage P1, Catalogue / Profile Schema 1.1 mode -- THE DEFAULT supply path.

Selected with ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1, or by leaving the variable
unset (see `supply_mode_from_environment`). `resolve-1.0` is the LEGACY
single-call path (`supply.ProfileSupplier`): it depends on a locally held
metadata snapshot and is kept only for explicit, documented compatibility use.

ONE SUPPLY JOB PER STORED RECORD:

    RECEIVED -> RESOLVING_PROFILE
      GET .../catalogues/active?tool_origin=MCP&mcp_server_id=<record's>   every new evaluation
      catalogue_id := ACTIVE.catalogue_id                                  pinned for this record
      accepted catalogue for that id: shared cache (same id AND same
        catalogue-level correspondence) or GET .../catalogues/{catalogue_id} + accept
      requested tool must be in the served snapshot (TOOL_NOT_IN_METADATA)
    -> PROFILE_READY  (record holds the SuppliedCatalogue: the server's profiles
                       AND the server's snapshot.tools -- never a locally held file)
    -> P2 engine (unchanged) -> PEI_READY / D1

TRUST MODEL. The Static Profile Server owns static processing; this supplier
checks transport, format, correspondence (the answer is for the catalogue,
origin and server that were asked), completeness and currency
(`capability_supply.catalogue_v11`), and carries the server's identifiers as
provenance. It does not recompute hashes, versions or digests and does not
judge the classification.

Failures are FAILED records with fixed, value-free codes (FAILURE_CODES).
There is NO local classification, NO partial catalogue, and NO fallback to
the 1.0 resolve path on any 1.1 failure: a 1.0 answer would be a different
contract presented as this one.

ACTIVE is looked up for EVERY new evaluation (no ACTIVE cache). A 60 s ACTIVE
TTL was only proposed, never agreed, so it is not built in; the accepted
CATALOGUE (immutable per catalogue_id) is cached for ARSF_CATALOGUE_TTL_SECONDS
(same knob as 1.0; 0 disables), never past the earliest profile expires_at.
These are usage-lifetime policies, unchanged by the trust model.

`built_in` is opt-in through ARSF_BUILTIN_AGENT_ID. Both origins keep the
request owner, source connection and accepted catalogue isolated.
"""

from __future__ import annotations

import copy
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from typing import Mapping

from capability_supply.catalogue_v11 import (TOOL_ORIGIN_BUILTIN, TOOL_ORIGIN_MCP,
                                             AcceptedCatalogue,
                                             fetch_accepted_catalogue,
                                             get_active, accept_active, check_owner)
from capability_supply.errors import (BindingMismatch, CatalogueMismatch,
                                      CatalogueUnavailable, CataloguePending, ExpiredProfile,
                                      IncompleteCatalogue, IntegrityMismatch,
                                      InvalidResponse, ProfileSupplyError,
                                      ServerUnavailable)

from runtime.supplied import SPS_CATALOGUE_1_1, supplied_catalogue
from .store import EvaluationStore, EvaluationRecord, IllegalTransition
from .supply import (DEFAULT_CATALOGUE_TTL_SECONDS, DEFAULT_MAX_CONCURRENT_JOBS,
                     DEFAULT_TIMEOUT_SECONDS, ENV_CATALOGUE_TTL, ENV_MAX_JOBS,
                     ENV_TIMEOUT, ENV_URL, MAX_CACHED_CATALOGUES, ProfileSupplier)

logger = logging.getLogger("arsf.runtime_api")

ENV_SUPPLY_MODE = "ARSF_PROFILE_SUPPLY_MODE"
SUPPLY_MODE_RESOLVE_10 = "resolve-1.0"
SUPPLY_MODE_CATALOGUE_11 = "catalogue-1.1"
SUPPLY_MODES = (SUPPLY_MODE_RESOLVE_10, SUPPLY_MODE_CATALOGUE_11)

#: Most specific first: CatalogueMismatch is a BindingMismatch.
FAILURE_CODES: tuple[tuple[type, tuple[str, bool]], ...] = (
    (ServerUnavailable, ("PROFILE_SERVER_UNAVAILABLE", True)),
    (CatalogueUnavailable, ("CATALOGUE_UNAVAILABLE", False)),
    (CatalogueMismatch, ("CATALOGUE_BINDING_MISMATCH", False)),
    (BindingMismatch, ("PROFILE_BINDING_MISMATCH", False)),
    (IntegrityMismatch, ("PROFILE_INTEGRITY_MISMATCH", False)),
    (ExpiredProfile, ("PROFILE_EXPIRED", False)),
    (IncompleteCatalogue, ("PROFILE_CATALOGUE_INCOMPLETE", False)),
    (InvalidResponse, ("PROFILE_RESPONSE_INVALID", False)),
)


#: The production default (2026-10-30; was resolve-1.0 before). A
#: COMPATIBILITY CHANGE: a deployment that relied on the unset variable
#: selecting the 1.0 path now gets Catalogue 1.1 and must set
#: ARSF_PROFILE_SUPPLY_MODE=resolve-1.0 explicitly to keep the legacy path.
DEFAULT_SUPPLY_MODE = SUPPLY_MODE_CATALOGUE_11


#: 2026-11-11 (overlay E3): the Hermes built-in source (SPS HERMES_BUILTIN agent_id) this EV serves.
ENV_BUILTIN_AGENT_ID = "ARSF_BUILTIN_AGENT_ID"


def supply_mode_from_environment(environ: Mapping[str, str] | None = None) -> str:
    """ARSF_PROFILE_SUPPLY_MODE; unset/empty = catalogue-1.1 (DEFAULT_SUPPLY_MODE).
    `resolve-1.0` must be named explicitly and is logged as legacy. The error
    names the variable and the allowed words, never the value."""
    env = os.environ if environ is None else environ
    word = (env.get(ENV_SUPPLY_MODE) or "").strip().lower()
    if not word:
        return DEFAULT_SUPPLY_MODE
    if word not in SUPPLY_MODES:
        raise ValueError(f"{ENV_SUPPLY_MODE} must be one of {list(SUPPLY_MODES)}")
    return word


def build_supplier(mode: str, base_url: str | None, *, timeout: float,
                   max_concurrent_jobs: int, catalogue_ttl: float):
    if mode == SUPPLY_MODE_CATALOGUE_11:
        return CatalogueSupplier(base_url, timeout=timeout,
                                 max_concurrent_jobs=max_concurrent_jobs,
                                 catalogue_ttl=catalogue_ttl)
    if mode == SUPPLY_MODE_RESOLVE_10:
        # Logged here, not only in supplier_from_environment, so that the
        # CLI (`runtime_api.__main__`, which builds the supplier itself) and
        # the environment path both announce the legacy selection.
        logger.warning("ARSF_PROFILE_SUPPLY_MODE=resolve-1.0: LEGACY single-call supply "
                       "selected; it depends on a locally held metadata snapshot and is "
                       "not the production path (default: catalogue-1.1)")
        return ProfileSupplier(base_url, timeout=timeout,
                               max_concurrent_jobs=max_concurrent_jobs,
                               catalogue_ttl=catalogue_ttl)
    raise ValueError(f"{ENV_SUPPLY_MODE} must be one of {list(SUPPLY_MODES)}")


def supplier_from_environment(environ: Mapping[str, str] | None = None):
    """The supplier the environment selects. Default: the 1.1 CatalogueSupplier.
    URL, timeout, job bound and TTL come from the same variables as before
    (`ProfileSupplier.from_environment`); only the mode's default moved."""
    env = os.environ if environ is None else environ
    mode = supply_mode_from_environment(env)
    base = ProfileSupplier.from_environment(env)
    return build_supplier(mode, base.base_url, timeout=base.timeout,
                          max_concurrent_jobs=base.max_concurrent_jobs,
                          catalogue_ttl=base.catalogue_ttl)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class CatalogueSupplier:
    """1.1 supplier with the same seams as ProfileSupplier (dispatch,
    configured, on_profile_ready), so the store and engine are shared."""

    mode = SUPPLY_MODE_CATALOGUE_11

    def __init__(self, base_url: str | None = None, *,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS,
                 synchronous: bool = False,
                 max_concurrent_jobs: int = DEFAULT_MAX_CONCURRENT_JOBS,
                 catalogue_ttl: float = DEFAULT_CATALOGUE_TTL_SECONDS,
                 clock=None, builtin_agent_id: str | None = None) -> None:
        self.base_url = base_url or None
        #: 2026-11-11 (overlay E3): the ONE Hermes built-in source this EV
        #: serves (SPS HERMES_BUILTIN agent_id), a deployment fact. Unset ->
        #: built_in keeps failing UNSUPPORTED_TOOL_ORIGIN (the old behaviour).
        #: A built_in PRE must name the same agent_id; another one is refused.
        if builtin_agent_id is None:
            builtin_agent_id = (os.environ.get(ENV_BUILTIN_AGENT_ID) or "").strip() or None
        self.builtin_agent_id = builtin_agent_id
        if not (math.isfinite(timeout) and timeout > 0):
            raise ValueError("timeout must be a finite, positive number of seconds")
        if max_concurrent_jobs < 1:
            raise ValueError("max_concurrent_jobs must be at least 1")
        if not (math.isfinite(catalogue_ttl) and catalogue_ttl >= 0):
            raise ValueError("catalogue_ttl must be a finite number of seconds >= 0")
        self.timeout = float(timeout)
        self.max_concurrent_jobs = int(max_concurrent_jobs)
        self.catalogue_ttl = float(catalogue_ttl)
        self.synchronous = synchronous
        self._clock = clock or time.time
        self._jobs_lock = threading.Lock()
        self._active_jobs = 0
        self._cache_lock = threading.Lock()
        #: (base_url, "MCP", server_id, catalogue_id) ->
        #:   {"catalogue": AcceptedCatalogue, "valid_until": float}
        self._catalogue_cache: dict[tuple, dict] = {}
        self.on_profile_ready = None

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "CatalogueSupplier":
        base = ProfileSupplier.from_environment(environ)
        return cls(base.base_url, timeout=base.timeout,
                   max_concurrent_jobs=base.max_concurrent_jobs,
                   catalogue_ttl=base.catalogue_ttl)

    @property
    def configured(self) -> bool:
        return self.base_url is not None

    # ------------------------------------------------------------ dispatch

    def dispatch(self, store: EvaluationStore, record: EvaluationRecord) -> None:
        evaluation_id = record.evaluation_id
        origin, source_id = TOOL_ORIGIN_MCP, record.mcp_server_id
        if record.tool_origin != "mcp":
            # Built-in (overlay E3): only for the configured agent, and only when
            # the PRE names it. No profile is ever invented or borrowed.
            agent = (record.request.get("tool") or {}).get("agent_id")
            if not self.builtin_agent_id or agent != self.builtin_agent_id:
                self._fail(store, evaluation_id, "UNSUPPORTED_TOOL_ORIGIN")
                return
            origin, source_id = TOOL_ORIGIN_BUILTIN, agent
        if not self.configured:
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_UNCONFIGURED")
            return
        if not self._acquire_job_slot():
            self._fail(store, evaluation_id, "SUPPLY_OVERLOADED", retryable=True)
            return
        if not store.begin_profile_supply(evaluation_id):
            self._release_job_slot()
            return
        args = (store, evaluation_id, source_id, record.tool_name, origin)
        if self.synchronous:
            self._run(*args)
        else:
            threading.Thread(target=self._run, args=args,
                             name=f"catalogue-supply-{evaluation_id}",
                             daemon=True).start()

    def _acquire_job_slot(self) -> bool:
        with self._jobs_lock:
            if self._active_jobs >= self.max_concurrent_jobs:
                return False
            self._active_jobs += 1
            return True

    def _release_job_slot(self) -> None:
        with self._jobs_lock:
            self._active_jobs -= 1

    # ------------------------------------------------------------- cache

    def _key(self, server_id: str, catalogue_id: str, origin: str = TOOL_ORIGIN_MCP) -> tuple:
        return (self.base_url, origin, server_id, catalogue_id)

    def _cached(self, server_id: str, active: Mapping, origin: str = TOOL_ORIGIN_MCP) -> AcceptedCatalogue | None:
        """The accepted catalogue for ACTIVE's catalogue_id, when still valid.
        Same id now answered with a different snapshot, source, schema version
        or counts (CATALOGUE_BINDING_KEYS) is a server contract violation,
        raised -- not a cache miss quietly refetched. (Catalogue-pin policy,
        kept; it compares identifiers, it recomputes nothing.)"""
        key = self._key(server_id, active["catalogue_id"], origin)
        with self._cache_lock:
            entry = self._catalogue_cache.get(key)
            if entry is None:
                return None
            if entry["valid_until"] <= self._clock():
                del self._catalogue_cache[key]
                return None
            catalogue = entry["catalogue"]
        binding = catalogue.binding()
        if any(binding[k] != active[k] for k in binding):
            with self._cache_lock:
                self._catalogue_cache.pop(key, None)
            raise CatalogueMismatch("one catalogue_id is now served with a "
                                    "different catalogue-level binding")
        return catalogue

    def _valid_until(self, catalogue: AcceptedCatalogue) -> float:
        now = self._clock()
        ttl = self.catalogue_ttl if self.catalogue_ttl > 0 else DEFAULT_CATALOGUE_TTL_SECONDS
        until = now + ttl
        if catalogue.earliest_expiry is not None:
            until = min(until, catalogue.earliest_expiry)
        return until

    def _store(self, server_id: str, catalogue: AcceptedCatalogue, until: float,
               origin: str = TOOL_ORIGIN_MCP) -> None:
        if self.catalogue_ttl <= 0 or until <= self._clock():
            return
        key = self._key(server_id, catalogue.catalogue_id, origin)
        with self._cache_lock:
            if len(self._catalogue_cache) >= MAX_CACHED_CATALOGUES and key not in self._catalogue_cache:
                oldest = min(self._catalogue_cache,
                             key=lambda k: self._catalogue_cache[k]["valid_until"])
                del self._catalogue_cache[oldest]
            self._catalogue_cache[key] = {"catalogue": catalogue, "valid_until": until}

    # --------------------------------------------------------------- job

    def _run(self, store, evaluation_id, server_id, tool_name, origin=TOOL_ORIGIN_MCP) -> None:
        try:
            self._run_guarded(store, evaluation_id, server_id, tool_name, origin)
        finally:
            self._release_job_slot()

    def _run_guarded(self, store, evaluation_id, server_id, tool_name, origin=TOOL_ORIGIN_MCP) -> None:
        reused = False
        identity = store.get(evaluation_id).request.get("context", {}).get("identity")
        options = {"identity": identity} if identity is not None else {}
        cache_server = (tuple(identity[k] for k in ("company_id", "user_id", "device_id")), server_id) if identity is not None else server_id
        try:
            load_pin = getattr(store, 'load_active_pin', None)
            active = load_pin(evaluation_id) if callable(load_pin) else None
            if active is None:
                active_response = get_active(self.base_url, mcp_server_id=server_id, timeout=self.timeout, tool_origin=origin, **options)
                check_owner(active_response, identity)
                active = accept_active(active_response, mcp_server_id=server_id, tool_origin=origin)
                if identity is not None:
                    active["source_connection_id"] = active_response.get("source_connection_id")
                save_pin = getattr(store, 'save_active_pin', None)
                if callable(save_pin):
                    active = save_pin(evaluation_id, active)
            catalogue = self._cached(cache_server, active, origin)
            if catalogue is not None:
                reused = True
                until = self._catalogue_cache_until(cache_server, catalogue, origin)
            else:
                # P8 for the catalogue_id ACTIVE named -- the pin. Whatever
                # ACTIVE becomes meanwhile, this record uses this id only.
                catalogue = fetch_accepted_catalogue(self.base_url, active,
                                                     mcp_server_id=server_id,
                                                     timeout=self.timeout, tool_origin=origin, **options)
                until = self._valid_until(catalogue)
                self._store(cache_server, catalogue, until, origin)
        except ProfileSupplyError as exc:
            defer = getattr(store, 'defer_metadata', None)
            if isinstance(exc, CataloguePending) and callable(defer):
                defer(evaluation_id)
                return
            for cls, (code, retryable) in FAILURE_CODES:
                if isinstance(exc, cls):
                    self._fail(store, evaluation_id, code, retryable=retryable)
                    return
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
            return
        except Exception as exc:
            from .postgres_db import StateUnavailable
            from .state_codec import SnapshotError
            if isinstance(exc, (StateUnavailable, SnapshotError)):
                raise
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
            return
        if tool_name not in catalogue.refs:
            # Judged against the ACCEPTED server snapshot, not a local file.
            self._fail(store, evaluation_id, "TOOL_NOT_IN_METADATA")
            return
        accepted_at = _utc_now()
        summary = {"supply_mode": self.mode,
                   "profile_schema_version": catalogue.profile_schema_version,
                   "catalogue_id": catalogue.catalogue_id,
                   "snapshot_id": catalogue.snapshot_id,
                   # Server-stated provenance, carried as served.
                   "metadata_hash": catalogue.metadata_hash,
                   "catalogue_size": len(catalogue.entries),
                   # When this supplier accepted the catalogue from the SPS.
                   # `verified_at` is the same instant under its pre-2026-10-30
                   # name, kept so existing HTTP readers do not break; it does
                   # NOT mean ARSF verified the static content.
                   "accepted_at": accepted_at,
                   "verified_at": accepted_at}
        if reused:
            summary["reused"] = True
        try:
            # The server's profiles AND the server's snapshot, typed as what
            # the Core accepts. The cached AcceptedCatalogue keeps its own
            # tuples; the SuppliedCatalogue shares the dicts with it and the
            # engine deep-copies per session.
            store.complete_profile_supply(
                evaluation_id,
                supplied_catalogue(catalogue.entries, catalogue.tools,
                                   source=SPS_CATALOGUE_1_1, server=server_id,
                                   refs=catalogue.refs),
                summary, profile_refs=dict(catalogue.refs), valid_until=until)
        except IllegalTransition:
            logger.error("P1 (1.1) supply result discarded: evaluation %s left "
                         "RESOLVING_PROFILE concurrently", evaluation_id)
            return
        logger.info("P1 (1.1) supply: evaluation %s (PROFILE_READY, %d profiles%s)",
                    evaluation_id, len(catalogue.entries), ", cache" if reused else "")
        if self.on_profile_ready is None:
            return
        try:
            # The record now holds everything P2 needs (the SuppliedCatalogue);
            # the hand-off carries only the evaluation id.
            self.on_profile_ready(store, evaluation_id)
        except Exception as exc:
            from .postgres_db import StateUnavailable
            from .state_codec import SnapshotError
            if isinstance(exc, (StateUnavailable, SnapshotError)):
                raise
            logger.error("P2 hand-off failed unexpectedly: evaluation %s", evaluation_id)
            self._fail(store, evaluation_id, "EVALUATION_ERROR")

    def _catalogue_cache_until(self, server_id: str, catalogue: AcceptedCatalogue,
                               origin: str = TOOL_ORIGIN_MCP) -> float:
        with self._cache_lock:
            entry = self._catalogue_cache.get(self._key(server_id, catalogue.catalogue_id, origin))
        return entry["valid_until"] if entry else self._valid_until(catalogue)

    @staticmethod
    def _fail(store, evaluation_id, code, *, retryable=False) -> None:
        try:
            store.fail_evaluation(evaluation_id, code, retryable=retryable)
        except IllegalTransition:
            logger.error("P1 (1.1) supply failure discarded: evaluation %s already terminal",
                         evaluation_id)
            return
        logger.warning("P1 (1.1) supply: evaluation %s (FAILED, %s)", evaluation_id, code)
