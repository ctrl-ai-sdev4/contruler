"""Stage P1, Catalogue / Profile Schema 1.1 mode (OPT-IN; 1.0 stays the default).

Selected with ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1 (see `supply_mode_from_
environment`). Unset or `resolve-1.0` keeps `supply.ProfileSupplier` -- the
1.0 single-call resolve path that was verified against the real Static
Profile Server -- byte for byte.

ONE SUPPLY JOB PER STORED RECORD, as in 1.0:

    RECEIVED -> RESOLVING_PROFILE
      GET .../catalogues/active?tool_origin=MCP&mcp_server_id=<record's>   every new evaluation
      catalogue_id := ACTIVE.catalogue_id                                  pinned for this record
      verified catalogue for that id: shared cache (same id AND same
        catalogue-level binding) or GET .../catalogues/{catalogue_id} + verify
      requested tool must be in the VERIFIED snapshot (TOOL_NOT_IN_METADATA)
    -> PROFILE_READY  (record holds the verified entries; Evaluator gets the
                       verified snapshot.tools -- never a locally held file)
    -> P2 engine (unchanged) -> PEI_READY / D1

Failures are FAILED records with fixed, value-free codes (FAILURE_CODES).
There is NO local classification, NO partial catalogue, and NO fallback to
the 1.0 resolve path on any 1.1 failure: a 1.0 answer would be a different
contract presented as this one.

ACTIVE is looked up for EVERY new evaluation (no ACTIVE cache). A 60 s ACTIVE
TTL was only proposed, never agreed, so it is not built in; the verified
CATALOGUE (immutable per catalogue_id) is cached for ARSF_CATALOGUE_TTL_SECONDS
(same knob as 1.0; 0 disables), never past the earliest profile expires_at.

`built_in` keeps failing with UNSUPPORTED_TOOL_ORIGIN: the HERMES_BUILTIN
catalogue (agent_id, mcp_server_id=null) has no server side yet.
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

from capability_supply.catalogue_v11 import (VerifiedCatalogue,
                                             fetch_verified_catalogue,
                                             get_active, verify_active)
from capability_supply.errors import (BindingMismatch, CatalogueMismatch,
                                      CatalogueUnavailable, ExpiredProfile,
                                      IncompleteCatalogue, IntegrityMismatch,
                                      InvalidResponse, ProfileSupplyError,
                                      ServerUnavailable)

from runtime.profiles import SPS_CATALOGUE_1_1, verified_profile_set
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


def supply_mode_from_environment(environ: Mapping[str, str] | None = None) -> str:
    """ARSF_PROFILE_SUPPLY_MODE; unset/empty = resolve-1.0. The error names
    the variable and the allowed words, never the value."""
    env = os.environ if environ is None else environ
    word = (env.get(ENV_SUPPLY_MODE) or "").strip().lower()
    if not word:
        return SUPPLY_MODE_RESOLVE_10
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
        return ProfileSupplier(base_url, timeout=timeout,
                               max_concurrent_jobs=max_concurrent_jobs,
                               catalogue_ttl=catalogue_ttl)
    raise ValueError(f"{ENV_SUPPLY_MODE} must be one of {list(SUPPLY_MODES)}")


def supplier_from_environment(environ: Mapping[str, str] | None = None):
    """The supplier the environment selects. Default: the 1.0 ProfileSupplier,
    built exactly as before (`ProfileSupplier.from_environment`)."""
    env = os.environ if environ is None else environ
    mode = supply_mode_from_environment(env)
    base = ProfileSupplier.from_environment(env)
    if mode == SUPPLY_MODE_RESOLVE_10:
        return base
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
                 clock=None) -> None:
        self.base_url = base_url or None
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
        #:   {"catalogue": VerifiedCatalogue, "valid_until": float}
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
        if record.tool_origin != "mcp":
            # HERMES_BUILTIN has no server catalogue yet; never invented here.
            self._fail(store, evaluation_id, "UNSUPPORTED_TOOL_ORIGIN")
            return
        if not self.configured:
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_UNCONFIGURED")
            return
        if not self._acquire_job_slot():
            self._fail(store, evaluation_id, "SUPPLY_OVERLOADED", retryable=True)
            return
        if not store.begin_profile_supply(evaluation_id):
            self._release_job_slot()
            return
        args = (store, evaluation_id, record.mcp_server_id, record.tool_name)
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

    def _key(self, server_id: str, catalogue_id: str) -> tuple:
        return (self.base_url, "MCP", server_id, catalogue_id)

    def _cached(self, server_id: str, active: Mapping) -> VerifiedCatalogue | None:
        """The verified catalogue for ACTIVE's catalogue_id, when still valid.
        Same id with a different catalogue-level binding (metadata_hash,
        snapshot, classifier, source, schema version, tool_count) is a server
        contract violation, raised -- not a cache miss quietly refetched."""
        key = self._key(server_id, active["catalogue_id"])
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

    def _valid_until(self, catalogue: VerifiedCatalogue) -> float:
        now = self._clock()
        ttl = self.catalogue_ttl if self.catalogue_ttl > 0 else DEFAULT_CATALOGUE_TTL_SECONDS
        until = now + ttl
        if catalogue.earliest_expiry is not None:
            until = min(until, catalogue.earliest_expiry)
        return until

    def _store(self, server_id: str, catalogue: VerifiedCatalogue, until: float) -> None:
        if self.catalogue_ttl <= 0 or until <= self._clock():
            return
        key = self._key(server_id, catalogue.catalogue_id)
        with self._cache_lock:
            if len(self._catalogue_cache) >= MAX_CACHED_CATALOGUES and key not in self._catalogue_cache:
                oldest = min(self._catalogue_cache,
                             key=lambda k: self._catalogue_cache[k]["valid_until"])
                del self._catalogue_cache[oldest]
            self._catalogue_cache[key] = {"catalogue": catalogue, "valid_until": until}

    # --------------------------------------------------------------- job

    def _run(self, store, evaluation_id, server_id, tool_name) -> None:
        try:
            self._run_guarded(store, evaluation_id, server_id, tool_name)
        finally:
            self._release_job_slot()

    def _run_guarded(self, store, evaluation_id, server_id, tool_name) -> None:
        reused = False
        try:
            active = verify_active(
                get_active(self.base_url, mcp_server_id=server_id, timeout=self.timeout),
                mcp_server_id=server_id)
            catalogue = self._cached(server_id, active)
            if catalogue is not None:
                reused = True
                until = self._catalogue_cache_until(server_id, catalogue)
            else:
                # P8 for the catalogue_id ACTIVE named -- the pin. Whatever
                # ACTIVE becomes meanwhile, this record uses this id only.
                catalogue = fetch_verified_catalogue(self.base_url, active,
                                                     mcp_server_id=server_id,
                                                     timeout=self.timeout)
                until = self._valid_until(catalogue)
                self._store(server_id, catalogue, until)
        except ProfileSupplyError as exc:
            for cls, (code, retryable) in FAILURE_CODES:
                if isinstance(exc, cls):
                    self._fail(store, evaluation_id, code, retryable=retryable)
                    return
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
            return
        except Exception:
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
            return
        if tool_name not in catalogue.refs:
            # Judged against the VERIFIED server snapshot, not a local file.
            self._fail(store, evaluation_id, "TOOL_NOT_IN_METADATA")
            return
        summary = {"supply_mode": self.mode,
                   "profile_schema_version": catalogue.profile_schema_version,
                   "catalogue_id": catalogue.catalogue_id,
                   "snapshot_id": catalogue.snapshot_id,
                   "metadata_hash": catalogue.metadata_hash,
                   "catalogue_size": len(catalogue.entries),
                   "verified_at": _utc_now()}
        if reused:
            summary["reused"] = True
        try:
            # The verified entries, typed as what the Core accepts. The cached
            # VerifiedCatalogue keeps its own tuple; the set shares the entry
            # dicts with it and the engine deep-copies per session.
            store.complete_profile_supply(
                evaluation_id,
                verified_profile_set(catalogue.entries, source=SPS_CATALOGUE_1_1),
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
            # A private copy of the verified snapshot: sessions never share
            # (or mutate) the cached one.
            self.on_profile_ready(store, evaluation_id, copy.deepcopy(list(catalogue.tools)))
        except Exception:
            logger.error("P2 hand-off failed unexpectedly: evaluation %s", evaluation_id)
            self._fail(store, evaluation_id, "EVALUATION_ERROR")

    def _catalogue_cache_until(self, server_id: str, catalogue: VerifiedCatalogue) -> float:
        with self._cache_lock:
            entry = self._catalogue_cache.get(self._key(server_id, catalogue.catalogue_id))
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
