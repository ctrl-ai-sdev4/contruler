"""Stage P1, LEGACY resolve-1.0 mode: connect a RECEIVED MCP evaluation to the
Static Profile Server one tool at a time.

LEGACY (2026-10-30). The production supply path is Catalogue 1.1
(`catalogue_supply.CatalogueSupplier`, the default). This module is kept for
explicit compatibility use only (ARSF_PROFILE_SUPPLY_MODE=resolve-1.0): it
depends on a LOCALLY HELD metadata snapshot (`examples/metadata`, see
`DEFAULT_METADATA_SNAPSHOTS`) as the tool list it resolves and observes
against, and its 1.0 validator still binds each profile to that snapshot by
the 1.0 contract's own hashes. Neither is the trust model of the 1.1 path,
where the server supplies the snapshot and nothing is recomputed. A
deployment that needs no local metadata must not select this mode. It is
never selected implicitly.


One supply job per stored record, started when the record is CREATED (an
idempotent replay returns the original record and starts nothing). The job
runs `capability_supply.fetch_catalogue()` -- the real HTTP resolve of the
WHOLE metadata snapshot, verified tool by tool (schema binding, corpus
metadata hash, recomputed digests, currency) and all-or-nothing. Only a
complete verified catalogue reaches the store; every other outcome is a
FAILED record with a fixed, value-free failure code. There is NO local
classification fallback anywhere on this path.

PROFILE_READY means exactly: the complete verified catalogue for this
record's MCP server is held in the record's internal state. It is NOT an
execution permission and NOT a PEI -- no evaluation has run yet (stage P2).

METADATA. The PoC supports `google_workspace` through the repository's own
complete `tools/list` snapshot. A request for an MCP server without a held
snapshot FAILS honestly (METADATA_UNAVAILABLE): the design doc's metadata
supply endpoint does not exist yet, and this module does not pretend it
does. `built_in` tools have no MCP catalogue to resolve and FAIL with
UNSUPPORTED_TOOL_ORIGIN instead of resting at RECEIVED forever.

CONFIGURATION. The Profile Server address and timeout come from the
execution environment (ARSF_PROFILE_SERVER_URL / ARSF_PROFILE_TIMEOUT_SECONDS
or CLI flags); nothing is hard-coded. Without a configured URL the supplier
is honest about it: MCP evaluations FAIL with PROFILE_SUPPLY_UNCONFIGURED
and /readyz reports the dependency as UNCONFIGURED.

RESOURCE BOUNDS. The request's (mcp_server_id, tool_name) must exist in the
held snapshot BEFORE any job starts (TOOL_NOT_IN_METADATA otherwise -- zero
Profile Server calls for an unknown tool). At most `max_concurrent_jobs`
supply jobs run at once (ARSF_SUPPLY_MAX_JOBS, default 4); a request beyond
that FAILS immediately with SUPPLY_OVERLOADED (retryable: a NEW request may
succeed) instead of queueing without bound or resting at RESOLVING_PROFILE.
A verified catalogue is cached and SHARED between evaluations under the key
(base_url, mcp_server_id, metadata_hash); the cached tuple is reused, not
copied, so N records hold one catalogue, not N. A cache entry is valid for
`catalogue_ttl` seconds (ARSF_CATALOGUE_TTL_SECONDS, default 300 -- the
bound on how long a server-side profile REISSUE can go unnoticed) and never
past the earliest `expires_at` the verified profiles carried; an expired or
differently-hashed entry is never served, the catalogue is re-fetched and
re-verified instead. `catalogue_ttl=0` disables reuse entirely. None of
these limits ever falls back to local classification.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from capability_supply.errors import (BindingMismatch, ExpiredProfile,
                                      IncompleteCatalogue, IntegrityMismatch,
                                      InvalidResponse, ProfileSupplyError,
                                      ServerUnavailable)

from runtime.supplied import SPS_RESOLVE_1_0, SuppliedCatalogue, supplied_catalogue
from .store import EvaluationStore, EvaluationRecord, IllegalTransition

logger = logging.getLogger("arsf.runtime_api")


def _hashing():
    """The 1.0 contract's hash recipes, loaded only when the legacy path runs."""
    from capability_supply import hashing
    return hashing

ROOT = Path(__file__).resolve().parents[2]

#: The complete tools/list snapshots THIS repository actually holds.
#: No other MCP server's metadata is guessed, partially assembled, or
#: fabricated -- absence means METADATA_UNAVAILABLE, loudly.
DEFAULT_METADATA_SNAPSHOTS: Mapping[str, Path] = {
    "google_workspace": ROOT / "examples" / "metadata" / "google_workspace_tools.json",
}

ENV_URL = "ARSF_PROFILE_SERVER_URL"
ENV_TIMEOUT = "ARSF_PROFILE_TIMEOUT_SECONDS"
ENV_MAX_JOBS = "ARSF_SUPPLY_MAX_JOBS"
ENV_CATALOGUE_TTL = "ARSF_CATALOGUE_TTL_SECONDS"
DEFAULT_TIMEOUT_SECONDS = 10.0
#: Concurrent supply jobs (each is one full-snapshot resolve run). The
#: development bound is small on purpose: beyond it a request fails loudly
#: and retryably instead of queueing without bound.
DEFAULT_MAX_CONCURRENT_JOBS = 4
#: How long a verified catalogue may be reused. This is the explicit
#: revalidation deadline for server-side profile reissues; profile
#: `expires_at` can only shorten it, never extend it.
DEFAULT_CATALOGUE_TTL_SECONDS = 300.0
#: Distinct (base_url, server_id, metadata_hash) catalogues kept at once.
MAX_CACHED_CATALOGUES = 8

#: capability_supply refusal -> (failure code, retryable). Order matters:
#: subclasses are matched before ProfileSupplyError's catch-all below.
_FAILURE_CODES: tuple[tuple[type, tuple[str, bool]], ...] = (
    (ServerUnavailable, ("PROFILE_SERVER_UNAVAILABLE", True)),
    (BindingMismatch, ("PROFILE_BINDING_MISMATCH", False)),
    (IntegrityMismatch, ("PROFILE_INTEGRITY_MISMATCH", False)),
    (ExpiredProfile, ("PROFILE_EXPIRED", False)),
    (IncompleteCatalogue, ("PROFILE_CATALOGUE_INCOMPLETE", False)),
    (InvalidResponse, ("PROFILE_RESPONSE_INVALID", False)),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class ProfileSupplier:
    """Starts and runs at most one profile supply job per stored record."""

    def __init__(self, base_url: str | None = None, *,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS,
                 metadata_snapshots: Mapping[str, Path] | None = None,
                 synchronous: bool = False,
                 max_concurrent_jobs: int = DEFAULT_MAX_CONCURRENT_JOBS,
                 catalogue_ttl: float = DEFAULT_CATALOGUE_TTL_SECONDS) -> None:
        self.base_url = base_url or None
        # FINITE checks on purpose: NaN compares False everywhere (so a NaN
        # TTL would make every expiry check pass) and +inf never expires.
        if not (math.isfinite(timeout) and timeout > 0):
            raise ValueError("timeout must be a finite, positive number of seconds")
        self.timeout = float(timeout)
        if max_concurrent_jobs < 1:
            raise ValueError("max_concurrent_jobs must be at least 1")
        self.max_concurrent_jobs = int(max_concurrent_jobs)
        if not (math.isfinite(catalogue_ttl) and catalogue_ttl >= 0):
            raise ValueError(
                "catalogue_ttl must be a finite number of seconds >= 0 "
                "(0 disables reuse; NaN/inf would disable expiry itself)")
        self.catalogue_ttl = float(catalogue_ttl)
        self.metadata_snapshots = dict(DEFAULT_METADATA_SNAPSHOTS
                                       if metadata_snapshots is None
                                       else metadata_snapshots)
        #: True runs the job inline in dispatch() -- deterministic tests and
        #: single-shot scripts. False (default) runs it in a daemon thread so
        #: reception never blocks on the Profile Server.
        self.synchronous = synchronous
        self._metadata_cache: dict[str, tuple[list, str]] = {}  # tools, corpus hash
        self._cache_lock = threading.Lock()
        self._jobs_lock = threading.Lock()
        self._active_jobs = 0
        #: (base_url, server_id, metadata_hash) -> {"profiles": SuppliedCatalogue,
        #: "summary": dict, "refs": dict, "valid_until": float}. The set is
        #: shared BY REFERENCE with every record it serves.
        self._catalogue_cache: dict[tuple, dict] = {}
        #: Stage P2 seam: called as (store, evaluation_id, tools) right after
        #: a record reaches PROFILE_READY (fresh fetch or cache reuse). None
        #: leaves PROFILE_READY terminal (supply-only mode).
        self.on_profile_ready = None

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "ProfileSupplier":
        env = os.environ if environ is None else environ
        url = (env.get(ENV_URL) or "").strip() or None
        raw = (env.get(ENV_TIMEOUT) or "").strip()
        if raw:
            try:
                timeout = float(raw)
            except ValueError:
                raise ValueError(
                    f"{ENV_TIMEOUT} must be a number of seconds") from None
        else:
            timeout = DEFAULT_TIMEOUT_SECONDS

        def _number(name, default, kind):
            raw_value = (env.get(name) or "").strip()
            if not raw_value:
                return default
            try:
                return kind(raw_value)
            except ValueError:
                raise ValueError(f"{name} must be a number") from None

        return cls(url, timeout=timeout,
                   max_concurrent_jobs=_number(ENV_MAX_JOBS,
                                               DEFAULT_MAX_CONCURRENT_JOBS, int),
                   catalogue_ttl=_number(ENV_CATALOGUE_TTL,
                                         DEFAULT_CATALOGUE_TTL_SECONDS, float))

    @property
    def configured(self) -> bool:
        return self.base_url is not None

    # ------------------------------------------------------------ dispatch

    def dispatch(self, store: EvaluationStore, record: EvaluationRecord) -> None:
        """Decide this NEW record's supply path; start at most one job.

        Called only for records `store.receive()` just CREATED. Replays never
        reach here, and `begin_profile_supply()` refuses a second job even if
        something re-dispatched the same record.
        """
        evaluation_id = record.evaluation_id
        if record.tool_origin != "mcp":
            # P1 resolves MCP catalogues; `built_in` has none. An honest
            # terminal state instead of an eternal RECEIVED.
            self._fail(store, evaluation_id, "UNSUPPORTED_TOOL_ORIGIN")
            return
        if record.mcp_server_id not in self.metadata_snapshots:
            # No held tools/list snapshot for this MCP server, and the
            # metadata supply endpoint (design doc §4) does not exist yet.
            self._fail(store, evaluation_id, "METADATA_UNAVAILABLE")
            return
        try:
            tools, corpus_hash = self._metadata(record.mcp_server_id)
        except (OSError, ValueError):
            self._fail(store, evaluation_id, "METADATA_UNAVAILABLE")
            return
        if not any(t.get("name") == record.tool_name for t in tools):
            # The requested tool is not in the snapshot this evaluation
            # would be judged against. Resolving 123 OTHER profiles would
            # say nothing about this call -- refuse before any server I/O.
            self._fail(store, evaluation_id, "TOOL_NOT_IN_METADATA")
            return
        if not self.configured:
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_UNCONFIGURED")
            return
        cached = self._cached_catalogue(record.mcp_server_id, corpus_hash)
        if cached is not None:
            # Shared, still-valid, same-snapshot catalogue: reuse the SAME
            # tuple (no copy, no re-fetch). Transitions stay explicit.
            if store.begin_profile_supply(evaluation_id):
                try:
                    store.complete_profile_supply(
                        evaluation_id, cached["profiles"],
                        {**cached["summary"], "reused": True},
                        profile_refs=cached.get("refs"),
                        valid_until=cached["valid_until"])
                except IllegalTransition:
                    return
                logger.info("P1 supply: evaluation %s (PROFILE_READY, cache)",
                            evaluation_id)
                self._profile_ready(store, evaluation_id, tools)
            return
        if not self._acquire_job_slot():
            # Over the concurrency bound: an explicit, retryable refusal --
            # never an unbounded queue, never a record parked at
            # RESOLVING_PROFILE.
            self._fail(store, evaluation_id, "SUPPLY_OVERLOADED",
                       retryable=True)
            return
        if not store.begin_profile_supply(evaluation_id):
            self._release_job_slot()
            return  # already started or finished; never a duplicate job
        if self.synchronous:
            self._run(store, evaluation_id, record.mcp_server_id)
        else:
            threading.Thread(target=self._run,
                             args=(store, evaluation_id, record.mcp_server_id),
                             name=f"profile-supply-{evaluation_id}",
                             daemon=True).start()

    # ------------------------------------------------------- job slots

    def _acquire_job_slot(self) -> bool:
        with self._jobs_lock:
            if self._active_jobs >= self.max_concurrent_jobs:
                return False
            self._active_jobs += 1
            return True

    def _release_job_slot(self) -> None:
        with self._jobs_lock:
            self._active_jobs -= 1

    # ------------------------------------------------------- shared cache

    def _cache_key(self, server_id: str, corpus_hash: str) -> tuple:
        return (self.base_url, server_id, corpus_hash)

    def _cached_catalogue(self, server_id: str, corpus_hash: str) -> dict | None:
        """The still-valid shared entry for THIS (url, server, snapshot),
        or None. Expired entries are dropped, never served."""
        key = self._cache_key(server_id, corpus_hash)
        now = time.time()
        with self._cache_lock:
            entry = self._catalogue_cache.get(key)
            if entry is None:
                return None
            if entry["valid_until"] <= now:
                del self._catalogue_cache[key]
                return None
            return entry

    def _store_catalogue(self, server_id: str, corpus_hash: str,
                         profiles: SuppliedCatalogue, summary: Mapping,
                         refs: Mapping, earliest_expiry: float | None) -> float:
        """Cache the verified catalogue; return how long it may be used
        (epoch seconds), whether or not it was cached."""
        now0 = time.time()
        valid_until = now0 + self.catalogue_ttl
        if earliest_expiry is not None:
            valid_until = min(valid_until, earliest_expiry)
        if self.catalogue_ttl <= 0:
            # Reuse disabled: conservative mode, nothing is cached. The RECORD
            # may still use what was just verified until the profiles expire.
            return earliest_expiry if earliest_expiry is not None \
                else now0 + DEFAULT_CATALOGUE_TTL_SECONDS
        if valid_until <= now0:
            return valid_until
        key = self._cache_key(server_id, corpus_hash)
        with self._cache_lock:
            if len(self._catalogue_cache) >= MAX_CACHED_CATALOGUES and                     key not in self._catalogue_cache:
                # Bounded cache: drop the entry that dies soonest.
                oldest = min(self._catalogue_cache,
                             key=lambda k: self._catalogue_cache[k]["valid_until"])
                del self._catalogue_cache[oldest]
            self._catalogue_cache[key] = {"profiles": profiles,
                                          "summary": dict(summary),
                                          "refs": dict(refs),
                                          "valid_until": valid_until}
        return valid_until

    # ------------------------------------------------------------ the job

    def _metadata(self, server_id: str) -> tuple[list, str]:
        """(tools, corpus metadata hash) for the held snapshot. Loaded once
        per process: the snapshot is this repository's static tools/list, and
        the corpus hash in the cache key is computed from what was LOADED, so
        a file edited mid-process cannot alias a cached catalogue."""
        with self._cache_lock:
            if server_id not in self._metadata_cache:
                raw = json.loads(self.metadata_snapshots[server_id]
                                 .read_text(encoding="utf-8"))
                tools = raw.get("tools") if isinstance(raw, dict) else raw
                if not isinstance(tools, list) or not tools:
                    raise ValueError("metadata snapshot is not a tools list")
                self._metadata_cache[server_id] = (tools,
                                                   _hashing().metadata_hash(tools))
            return self._metadata_cache[server_id]

    def _run(self, store: EvaluationStore, evaluation_id: str,
             server_id: str) -> None:
        try:
            self._run_guarded(store, evaluation_id, server_id)
        finally:
            self._release_job_slot()

    def _run_guarded(self, store: EvaluationStore, evaluation_id: str,
                     server_id: str) -> None:
        try:
            tools, corpus_hash = self._metadata(server_id)
        except (OSError, ValueError):
            self._fail(store, evaluation_id, "METADATA_UNAVAILABLE")
            return
        expiries: list[float] = []
        refs: dict[str, dict] = {}

        def observe(profile, integrity) -> None:
            value = profile.get("expires_at")
            if isinstance(value, str):
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                expiries.append(parsed.timestamp())
            # The ORIGINAL identifiers the server sent and this repository
            # verified. core_result entries do not carry them (design doc
            # section 6), so they are kept here, never re-derived later.
            refs[profile["tool"]["tool_name"]] = {
                "profile_id": profile["profile_id"],
                "profile_version": profile["profile_version"],
                "profile_schema_version": profile["profile_schema_version"],
                "expires_at": profile["expires_at"],
                "profile_digest": integrity["profile_digest"],
            }

        try:
            from capability_supply.catalogue import fetch_catalogue   # legacy, loaded on use
            entries = fetch_catalogue(tools, base_url=self.base_url,
                                      server_id=server_id,
                                      timeout=self.timeout,
                                      on_profile=observe)
        except ProfileSupplyError as exc:
            for cls, (code, retryable) in _FAILURE_CODES:
                if isinstance(exc, cls):
                    self._fail(store, evaluation_id, code, retryable=retryable)
                    return
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
        except Exception:
            # Unexpected failure: still a loud FAILED record, still no
            # exception text in the log (it could carry snapshot strings).
            self._fail(store, evaluation_id, "PROFILE_SUPPLY_ERROR")
        else:
            # Verified by `fetch_catalogue` (single-call contract), typed as
            # what the Core accepts and labelled with this path.
            # The 1.0 entries over the LOCAL snapshot they were resolved for.
            shared = supplied_catalogue(entries, tools, source=SPS_RESOLVE_1_0,
                                        server=server_id, refs=refs)
            summary = {"catalogue_size": len(shared),
                       "metadata_hash": corpus_hash,
                       "verified_at": _utc_now()}
            valid_until = self._store_catalogue(
                server_id, corpus_hash, shared, summary, refs,
                min(expiries) if expiries else None)
            try:
                store.complete_profile_supply(evaluation_id, shared, summary,
                                              profile_refs=refs,
                                              valid_until=valid_until)
            except IllegalTransition:
                logger.error("P1 supply result discarded: evaluation %s left "
                             "RESOLVING_PROFILE concurrently", evaluation_id)
                return
            logger.info("P1 supply: evaluation %s (PROFILE_READY, %d profiles)",
                        evaluation_id, len(shared))
            self._profile_ready(store, evaluation_id, tools)

    def _profile_ready(self, store: EvaluationStore, evaluation_id: str,
                       tools: list) -> None:
        """Hand a PROFILE_READY record to stage P2, when one is wired."""
        if self.on_profile_ready is None:
            return
        try:
            self.on_profile_ready(store, evaluation_id, tools)
        except Exception:
            # The engine fails records itself; this guard only keeps an
            # unexpected engine crash from killing the supply thread. No
            # exception text in the log.
            logger.error("P2 hand-off failed unexpectedly: evaluation %s",
                         evaluation_id)
            self._fail(store, evaluation_id, "EVALUATION_ERROR")

    @staticmethod
    def _fail(store: EvaluationStore, evaluation_id: str, code: str, *,
              retryable: bool = False) -> None:
        try:
            store.fail_evaluation(evaluation_id, code, retryable=retryable)
        except IllegalTransition:
            logger.error("P1 supply failure discarded: evaluation %s already "
                         "terminal", evaluation_id)
            return
        logger.warning("P1 supply: evaluation %s (FAILED, %s)",
                       evaluation_id, code)
