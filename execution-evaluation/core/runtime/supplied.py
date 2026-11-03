"""The SUPPLIED CATALOGUE: the only form in which static input enters the
dynamic evaluation.

RESPONSIBILITY SPLIT (2026-10-30). The Static Profile Server (SPS) collects and
normalises tool metadata, classifies it into Static Profiles, checks its own
static consistency and serves the result. ARSF TRUSTS that result: it does not
classify metadata, does not re-derive a profile from it, and does not recompute
or compare the server's hashes, versions or digests. What ARSF does with the
catalogue is DYNAMIC: observe the current call's arguments against it, hold the
session state S(t), fold confirmed results into S(t+1), compute reach,
relations and invariants, and emit PEI / D1.

WHAT A `SuppliedCatalogue` HOLDS -- all of it as the server served it:

  entries   the Static Profiles (the `classify_tools` shape: static_profile,
            possible, fill_state, detail, relationships, runtime_profile, ...),
            one per tool, keyed by identity (server, tool). The dynamic stage
            reads them; it never rewrites them.
  tools     the server's normalised tool snapshot (name, title, description,
            inputSchema, outputSchema, annotations, scopes). The dynamic
            observation reads THIS to interpret the call's arguments -- which
            parameter is a destination, what a value's declared type/enum is,
            whether the tool says it transmits -- and to compute the corpus
            suppression (parameters every tool shares). It is dynamic input,
            not something ARSF classifies.
  refs      the server-issued identifiers per tool (profile_id, profile_version,
            profile_digest, catalogue_id, snapshot_id, profile_schema_version,
            expires_at): PROVENANCE carried into PEI/D1, never recomputed here.
  source    where the set came from: SPS_CATALOGUE_1_1 (production),
            SPS_RESOLVE_1_0 (legacy, local metadata snapshot) or LOCAL_DEV
            (development: classified on this machine, never in the Runtime API).

WHAT IS CHECKED HERE -- the minimum a computation needs, nothing static:

  * entries and tools are non-empty sequences of objects;
  * every entry carries the keys the dynamic stage indexes, a tool name and a
    finite number wherever it carries a belief;
  * every tool carries a name and, when present, an `inputSchema` object;
  * identities are unique on both sides and cover each other exactly (a tool
    without a profile cannot be evaluated; a profile without a tool cannot be
    observed) -- an AMBIGUOUS duplicate is refused, never resolved by position.

WHAT IS NOT CHECKED HERE: whether the profile is a correct classification of
the tool, whether any hash recomputes, whether the classifier version is the
expected one. Those are the SPS's responsibility (and its own tests). A
`SuppliedCatalogue` is a code boundary that says "this came through the supply
layer", not a proof about the server's content.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Iterator, Mapping, Sequence

from profiler.identity import by_identity, identity

#: Where a supplied catalogue came from. Recorded on the Gateway as
#: `classification_source`; nothing reads it to decide anything.
SPS_CATALOGUE_1_1 = "SPS_CATALOGUE_1_1"
SPS_RESOLVE_1_0 = "SPS_RESOLVE_1_0"
LOCAL_DEV = "LOCAL_DEV"
SOURCES: frozenset[str] = frozenset({SPS_CATALOGUE_1_1, SPS_RESOLVE_1_0, LOCAL_DEV})

#: The profile keys the dynamic stage reads. `service` and `unmapped_scopes`
#: are optional server extras.
ENTRY_REQUIRED: frozenset[str] = frozenset({
    "tool", "server", "static_profile", "possible", "fill_state", "detail",
    "relationships", "runtime_profile"})


class CatalogueRequired(TypeError):
    """The dynamic evaluation was asked to run without a usable catalogue.

    Raised for: no catalogue at all, a bare list where a `SuppliedCatalogue`
    is required, an empty set, an entry or tool that is not a usable object,
    a non-finite number inside a profile, a duplicate identity, or tools and
    profiles that do not cover each other. It is never caught by classifying
    anything locally.
    """


def _finite_numbers(value: Any, where: str) -> None:
    """Every float inside a profile must be finite: a NaN belief compares
    False everywhere and an infinite one never discounts."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CatalogueRequired(f"{where} carries a non-finite number")
    elif isinstance(value, dict):
        for k, v in value.items():
            _finite_numbers(v, f"{where}.{k}")
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _finite_numbers(v, f"{where}[{i}]")


def _qualified(tools: Sequence[Mapping], server: str | None) -> list[dict]:
    """Raw metadata carries `_server` when a collector wrote it; a single-server
    snapshot carries none and takes the catalogue's server. Same rule the
    profiles follow (`server` on the entry)."""
    return [{**t, "_server": t.get("_server", server)} for t in tools]


class SuppliedCatalogue:
    """Immutable, identity-indexed: profiles + the tool snapshot they were made
    for, exactly as supplied."""

    __slots__ = ("entries", "tools", "source", "server", "refs", "index", "tool_index")

    def __init__(self, entries: Sequence[Mapping], tools: Sequence[Mapping], *,
                 source: str, server: str | None = None,
                 refs: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        if source not in SOURCES:
            raise ValueError(f"unknown catalogue source {source!r}; one of {sorted(SOURCES)}")
        try:
            items = tuple(entries)
            specs = tuple(tools)
        except TypeError:
            raise CatalogueRequired("entries and tools must be sequences") from None
        if not items:
            raise CatalogueRequired("an empty profile set cannot evaluate anything")
        if not specs:
            raise CatalogueRequired("a catalogue with no tool snapshot cannot observe anything")
        for i, e in enumerate(items):
            if not isinstance(e, dict):
                raise CatalogueRequired(f"profile entry {i} is not an object")
            missing = ENTRY_REQUIRED - set(e)
            if missing:
                raise CatalogueRequired(f"profile entry {i} ({e.get('tool')!r}) lacks {sorted(missing)}")
            if not isinstance(e.get("tool"), str) or not e["tool"]:
                raise CatalogueRequired(f"profile entry {i} has no tool name")
            for part in ("static_profile", "fill_state", "detail"):
                if not isinstance(e[part], dict):
                    raise CatalogueRequired(f"profile entry {i} ({e['tool']!r}): {part} is not an object")
            _finite_numbers(e["detail"], f"profile {e['tool']!r}.detail")
        for i, t in enumerate(specs):
            if not isinstance(t, dict):
                raise CatalogueRequired(f"tool {i} is not an object")
            if not isinstance(t.get("name"), str) or not t["name"]:
                raise CatalogueRequired(f"tool {i} has no name")
            schema = t.get("inputSchema", t.get("input_schema"))
            if schema is not None and not isinstance(schema, dict):
                raise CatalogueRequired(f"tool {t['name']!r}: inputSchema is not an object")
        try:
            index = by_identity(items)          # refuses a duplicate identity
            tool_index = by_identity(_qualified(specs, server))
        except ValueError as exc:
            raise CatalogueRequired(str(exc)) from None
        if set(index) != set(tool_index):
            missing = sorted(f"{s}:{n}" for (s, n) in set(tool_index) - set(index))
            extra = sorted(f"{s}:{n}" for (s, n) in set(index) - set(tool_index))
            raise CatalogueRequired(
                "profiles and the tool snapshot do not cover each other exactly: "
                f"tools without a profile {missing[:5]}{'...' if len(missing) > 5 else ''}, "
                f"profiles without a tool {extra[:5]}{'...' if len(extra) > 5 else ''}")
        self.entries = items
        self.tools = specs
        self.source = source
        self.server = server
        self.refs = {k: dict(v) for k, v in (refs or {}).items()}
        self.index = index
        self.tool_index = tool_index

    # -- sequence protocol over the profiles (what older code iterated) -------
    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[dict]:
        return iter(self.entries)

    def __getitem__(self, i):
        return self.entries[i]

    def __deepcopy__(self, memo) -> "SuppliedCatalogue":
        return SuppliedCatalogue(copy.deepcopy(list(self.entries), memo),
                                 copy.deepcopy(list(self.tools), memo),
                                 source=self.source, server=self.server,
                                 refs=copy.deepcopy(self.refs, memo))

    def __repr__(self) -> str:
        return (f"SuppliedCatalogue(source={self.source}, server={self.server!r}, "
                f"profiles={len(self.entries)}, tools={len(self.tools)})")

    def profile_ref(self, tool_name: str) -> dict | None:
        """The server-issued identifiers for one tool, as supplied (provenance)."""
        ref = self.refs.get(tool_name)
        return dict(ref) if ref is not None else None


def supplied_catalogue(entries: Sequence[Mapping], tools: Sequence[Mapping], *,
                       source: str, server: str | None = None,
                       refs: Mapping[str, Mapping[str, Any]] | None = None
                       ) -> SuppliedCatalogue:
    """The supply layer's constructor: for a catalogue that came from the
    Static Profile Server (`source` names the supply path). It refuses
    LOCAL_DEV so that a locally classified set cannot be labelled as served."""
    if source == LOCAL_DEV:
        raise ValueError("supplied_catalogue is for server-supplied catalogues; "
                         "use profiler.local_dev.classify_locally for development")
    return SuppliedCatalogue(entries, tools, source=source, server=server, refs=refs)


__all__ = ["SuppliedCatalogue", "CatalogueRequired", "supplied_catalogue",
           "SPS_CATALOGUE_1_1", "SPS_RESOLVE_1_0", "LOCAL_DEV", "SOURCES",
           "ENTRY_REQUIRED", "identity"]
