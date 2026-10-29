"""Tool identity: the (server, tool) key every profile lookup uses.

SHARED between the static profiler and the dynamic evaluation. It carries no
classification logic: it says how an entry is keyed and refuses to lose one to a
name collision. The dynamic stage (runtime/gateway.py, runtime/session.py) and
the SPS consumers (capability_supply/) import it from HERE, never through
`profiler.classifier`, so the production path does not load the static
classifier to find out what a tool's identity is.
"""

from __future__ import annotations

from typing import Sequence


def identity(entry: dict) -> tuple[str | None, str]:
    """A tool's key: the server it came from and its name.

    Everything that looks a profile up must use this rather than the name. The
    name alone is unique only within one server -- `create_branch` exists on both
    github and gitlab with different classifications -- so `{p["tool"]: p}` kept
    whichever came last and answered with the wrong profile, silently.
    """
    # A profile entry carries `server`; raw tools/list metadata carries `_server`,
    # which is where a collector writes it. Both are the same fact.
    return (entry.get("server") or entry.get("_server"),
            entry.get("tool") or entry.get("name") or "")


class AmbiguousTool(LookupError):
    """A tool name that more than one connected server publishes."""


def resolve(entries: Sequence[dict], name: str, server: str | None = None) -> dict:
    """Find the entry for one call.

    A call record names a tool and, when the client recorded it, the server it was
    sent to. With the server it is an exact lookup. Without it the name is resolved
    only when it is unambiguous, and an ambiguous one RAISES rather than picking a
    side: `create_branch` exists on github with no asserted ACTION and on gitlab
    with CREATE, and answering with either is answering the wrong question. A loud
    failure is the point -- keying by name alone used to answer silently.
    """
    if server is not None:
        for e in entries:
            if identity(e) == (server, name):
                return e
        raise LookupError(f"no tool {name!r} on server {server!r}")
    hits = [e for e in entries if (e.get("tool") or e.get("name")) == name]
    if not hits:
        raise LookupError(f"no tool named {name!r}")
    if len(hits) > 1:
        servers = sorted(str(e.get("server")) for e in hits)
        raise AmbiguousTool(
            f"{name!r} is published by {len(hits)} servers ({', '.join(servers)}); "
            f"the call record must say which one it was sent to")
    return hits[0]


def by_identity(entries: Sequence[dict]) -> dict[tuple[str | None, str], dict]:
    """Index entries by `identity`, refusing to lose one to a collision."""
    out: dict[tuple[str | None, str], dict] = {}
    for e in entries:
        key = identity(e)
        if key in out:
            raise ValueError(f"two entries share the identity {key!r}: a server must "
                             f"not publish one tool name twice")
        out[key] = e
    return out
