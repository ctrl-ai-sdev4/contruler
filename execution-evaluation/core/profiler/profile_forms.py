"""The two output forms of a static profile entry, and the file envelope.

SHARED between the static profiler (which produces entries) and the dynamic
evaluation (which reads the belief form through `with_belief`). None of this
classifies anything: each function re-arranges the keys of an entry that already
exists. The dynamic stage imports from HERE so that reading a served profile
does not load `profiler.classifier`.
"""

from __future__ import annotations

from typing import Any, Sequence


def readable(results: Sequence[dict]) -> list[dict]:
    """The file a person reads: tool name, then one entry per axis.

    `possible` appears only when an axis has a candidate the evidence supports
    but weakly. Dropping those would hide a classification the evidence does
    support; listing them beside the well-supported ones would overstate them.
    """
    out = []
    for r in results:
        entry = {"tool": r["tool"], "server": r.get("server")}
        if r.get("service"):
            entry["service"] = r["service"]
        entry["static_profile"] = r["static_profile"]
        if r.get("possible"):
            entry["possible"] = r["possible"]
        entry["fill_state"] = r["fill_state"]
        out.append(entry)
    return out


def with_belief(results: Sequence[dict]) -> list[dict]:
    """The file the dynamic stage reads: the same labels plus [Bel, Pl] and ignorance."""
    return [{"tool": r["tool"],
             "server": r.get("server"),
             **({"service": r["service"]} if r.get("service") else {}),
             "static_profile": r["detail"],
             "relationships": r["relationships"],
             "runtime_profile": r["runtime_profile"]} for r in results]


def document(entries: Sequence[dict]) -> dict:
    """Wrap the entries in an envelope that says what they are a classification OF.

    A bare array cannot answer "which server is this?", so a reader of one of these
    files had to know already, and two files from different servers were
    indistinguishable once opened. The envelope carries the identity that the
    entries are keyed on, plus the inferred service labels, which are descriptive
    only.
    """
    servers = sorted({e.get("server") for e in entries if e.get("server")})
    services = sorted({e["service"] for e in entries if e.get("service")})
    source: dict[str, Any] = {
        "server": servers[0] if len(servers) == 1 else (servers or None),
        "tools": len(entries),
    }
    if services:
        source["services"] = services
    return {"source": source, "tools": list(entries)}
