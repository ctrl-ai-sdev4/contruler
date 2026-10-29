"""The verified profile set: the ONLY form in which static profiles enter the
production evaluation.

WHAT IT IS. `ProfileSet` wraps the `classify_tools`-shaped entries that the
supply layer has ALREADY verified against the Static Profile Server (Catalogue
1.1 whole-catalogue verification, or the 1.0 single-call verification) and
names where they came from. `Gateway` and `Evaluator` accept nothing else: not
a bare list, not `None`, not an empty set, and not a set that does not cover
the raw `tools/list` the evaluation is built on. When a profile is missing the
production path fails; it does not classify anything locally.

WHAT IT IS NOT. A code boundary, not a cryptographic proof. Anyone holding the
constructor can build one, and the development entry point
(`profiler.local_dev.classify_locally`) does exactly that with `source=LOCAL_DEV`.
What the type guarantees is structural: the production Runtime API has no code
path that constructs a `ProfileSet` from anything but a verified server answer,
and nothing in an HTTP request can name a profile body, a fixture path or a
classification mode. The server answers themselves are authenticated only as
far as `capability_supply` verifies them (digests, bindings, counts) -- see
`docs/CATALOGUE_V11_CONSUMER.md` for what that does and does not prove.
"""

from __future__ import annotations

import copy
from typing import Iterator, Mapping, Sequence

from profiler.identity import by_identity, identity

#: Where a set's entries came from. Recorded on the Gateway so a measurement
#: can say which path produced it; nothing reads it to decide anything.
SPS_CATALOGUE_1_1 = "SPS_CATALOGUE_1_1"
SPS_RESOLVE_1_0 = "SPS_RESOLVE_1_0"
LOCAL_DEV = "LOCAL_DEV"
SOURCES: frozenset[str] = frozenset({SPS_CATALOGUE_1_1, SPS_RESOLVE_1_0, LOCAL_DEV})

#: The entry keys the dynamic stage reads (same set `capability_supply.validate`
#: requires of a served core_result). `service` is optional.
ENTRY_REQUIRED: frozenset[str] = frozenset({
    "tool", "server", "static_profile", "possible", "fill_state", "detail",
    "relationships", "runtime_profile"})


class ProfilesRequired(TypeError):
    """The production evaluation was asked to run without a usable ProfileSet.

    Raised for: no set at all, a bare list where a set is required, an empty set,
    an entry that is not a complete profile, a set that does not cover the raw
    metadata it is paired with, or a set holding tools the metadata does not.
    It is never caught by falling back to local classification.
    """


class ProfileSet:
    """Verified, identity-indexed, immutable sequence of profile entries."""

    __slots__ = ("entries", "source", "index")

    def __init__(self, entries: Sequence[Mapping], *, source: str) -> None:
        if source not in SOURCES:
            raise ValueError(f"unknown profile source {source!r}; one of {sorted(SOURCES)}")
        try:
            items = tuple(entries)
        except TypeError:
            raise ProfilesRequired("profiles must be a sequence of entries") from None
        if not items:
            raise ProfilesRequired("an empty profile set cannot evaluate anything")
        for i, e in enumerate(items):
            if not isinstance(e, dict):
                raise ProfilesRequired(f"profile entry {i} is not an object")
            missing = ENTRY_REQUIRED - set(e)
            if missing:
                raise ProfilesRequired(f"profile entry {i} ({e.get('tool')!r}) lacks {sorted(missing)}")
            if not isinstance(e.get("tool"), str) or not e["tool"]:
                raise ProfilesRequired(f"profile entry {i} has no tool name")
        try:
            index = by_identity(items)          # refuses a duplicate identity
        except ValueError as exc:
            raise ProfilesRequired(str(exc)) from None
        self.entries = items
        self.source = source
        self.index = index

    # -- sequence protocol (the Gateway iterates and indexes) ----------------
    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[dict]:
        return iter(self.entries)

    def __getitem__(self, i):
        return self.entries[i]

    def __deepcopy__(self, memo) -> "ProfileSet":
        return ProfileSet(copy.deepcopy(list(self.entries), memo), source=self.source)

    def __repr__(self) -> str:
        return f"ProfileSet(source={self.source}, entries={len(self.entries)})"

    # -- the coverage check the Gateway runs ---------------------------------
    def require_coverage(self, tools: Sequence[Mapping], server: str | None) -> None:
        """Every raw metadata tool must have exactly its profile, and no profile
        may name a tool the metadata does not carry. Identity is (server, name)
        with the metadata qualified the way `classify_tools` qualifies it."""
        wanted = {identity({**t, "_server": t.get("_server", server)}) for t in tools}
        have = set(self.index)
        if wanted != have:
            missing = sorted(f"{s}:{n}" for (s, n) in wanted - have)
            extra = sorted(f"{s}:{n}" for (s, n) in have - wanted)
            raise ProfilesRequired(
                f"the profile set does not cover the metadata exactly: "
                f"missing profiles for {missing[:5]}{'...' if len(missing) > 5 else ''}, "
                f"profiles without metadata {extra[:5]}{'...' if len(extra) > 5 else ''}")


def verified_profile_set(entries: Sequence[Mapping], *, source: str) -> ProfileSet:
    """The supply layer's constructor: call it ONLY with entries that
    `capability_supply` has verified, naming the verification path."""
    if source == LOCAL_DEV:
        raise ValueError("verified_profile_set is for server-verified entries; "
                         "use profiler.local_dev.classify_locally for development")
    return ProfileSet(entries, source=source)
