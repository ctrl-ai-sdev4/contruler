"""A full classified catalogue, assembled from the single-call contract.

THE CONTRACT IS ONE TOOL PER REQUEST, AND THIS FILE DOES NOT PRETEND
OTHERWISE. ARSF's dynamic stage needs the WHOLE catalogue -- corpus
suppression, tool relationships and candidate reach are properties of the
set, not of the selected tool -- so a catalogue of N tools is N resolve
calls, each independently verified against this evaluation's own metadata
snapshot. For the first PoC the set is the fixed Google Workspace corpus
(123 tools); nothing here enumerates tools on its own, the caller's metadata
file is the catalogue's definition.

COST, STATED RATHER THAN HIDDEN. On a repository MISS the server classifies
its whole snapshot to answer one tool and INSERTs one row; N misses against
a shared PostgreSQL mean N corpus classifications and N inserts. Warming a
whole catalogue against the shared RDS is therefore an OPERATOR action, not
something this client does implicitly -- which is also why there is no
retry loop and no partial-success return: the catalogue either verifies
completely or the caller learns exactly which tool failed and why.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from profiler.identity import by_identity

from . import hashing
from .client import resolve_profile
from .errors import IncompleteCatalogue
from .validate import validated_core_result


def fetch_catalogue(tools: Sequence[Mapping[str, Any]], *, base_url: str,
                    server_id: str, timeout: float = 10.0,
                    arsf_version: str = "dev",
                    on_profile=None) -> list[dict]:
    """Resolve and verify one profile per metadata tool; all or nothing.

    Returns the verified `classify_tools`-shaped entries in metadata order --
    what the LEGACY 1.0 supplier wraps, with the local snapshot, as
    `runtime.supplied.supplied_catalogue(entries, tools, source=SPS_RESOLVE_1_0)`.
    Raises on the first failure; no partial catalogue is returned and
    nothing is ever classified locally here. `on_profile`, when given, is
    called with each profile right after it verifies (read-only observation,
    e.g. collecting `expires_at` for cache validity).
    """
    corpus_hash = hashing.metadata_hash(tools)
    names = [t.get("name", "") for t in tools]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise IncompleteCatalogue(
            f"the metadata snapshot itself repeats {sorted(duplicates)}; one "
            f"server must not publish one tool name twice")
    entries: list[dict] = []
    for metadata_tool in tools:
        name = metadata_tool.get("name", "")
        request_id, response = resolve_profile(
            base_url, server_id, name,
            tool_schema_hash=hashing.tool_schema_hash(metadata_tool),
            timeout=timeout, arsf_version=arsf_version)
        entries.append(validated_core_result(
            response, request_id=request_id, server_id=server_id,
            tool_name=name, metadata_tool=metadata_tool,
            corpus_metadata_hash=corpus_hash))
        if on_profile is not None:
            # Observation seam for the caller (e.g. cache validity from
            # `expires_at`, or keeping the ORIGINAL profile_id/version/digest
            # that `core_result` entries do not carry). Called only for a
            # profile that just VERIFIED; it adds no acceptance path and
            # changes no entry.
            on_profile(response["profile"], response["integrity"])
    # Exactly one verified entry per metadata tool, keyed the way the
    # Gateway will key them. by_identity refuses duplicates on its own.
    index = by_identity(entries)
    expected = {(server_id, n) for n in names}
    if set(index) != expected or len(entries) != len(tools):
        missing = sorted(n for (_, n) in expected - set(index))
        extra = sorted(n for (_, n) in set(index) - expected)
        raise IncompleteCatalogue(
            f"the verified catalogue does not cover the snapshot exactly: "
            f"missing {missing}, extra {extra}")
    return entries
