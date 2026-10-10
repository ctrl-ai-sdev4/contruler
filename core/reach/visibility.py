"""What the client is allowed to SEE, as against what the server offers.

FOUR SETS, AND THE WHOLE PHASE IS ABOUT NOT COLLAPSING THEM.

    C_server      what the server implements and advertises
    C_exposed     what its `tools/list` response actually carried
    C_projected   what reach + authorization say could be offered  (projection.py)
    C_visible     what the client's `tools/list` response carries   (here)

In SHADOW, `C_visible == C_exposed` and the projection is written down beside it.
In ENFORCE, `C_visible == C_projected` and the difference is on the wire, not in
a measurement file.

A TOOL MISSING FROM `tools/list` IS NOT A BLOCKED TOOL. This module changes a
DISCOVERY SURFACE. It has no opinion about any concrete call: a client that
sends `tools/call` for a withheld tool reaches `runtime/session.py`, the policy,
the invariants and `gate/stdio.py` exactly as it would have, and is allowed or
stopped on that evidence alone. `WITHHELD_FROM_DISCOVERY` is a visibility state
and deliberately shares no vocabulary with a verdict or an enforcement state --
`tests/test_enforced_projection.py::test_t08c2_k` asserts that it never appears
in a decision record and that no verdict word appears here.

DISCOVERY FAILS OPEN, ON PURPOSE AND IN WRITING. If the projection raises while a
`tools/list` response is passing, the original list is relayed and the record
says `applied: false` with the exception class. That is not a weakened control,
because narrowing a list was never a control: every concrete call is still
decided and enforced. Failing CLOSED here would hide every tool because a
measurement broke, which is the failure mode PHASE 8A ruled out for reach and
8B-1 for projection.

METADATA IS NOT TOUCHED. The tools that survive are the SAME OBJECTS the server
sent, passed through by reference. Nothing is rebuilt, renamed, re-described or
re-schema'd; the only edit this module can express is an omission. The real
server's tools carry `annotations`, `execution`, `outputSchema` and `title`
besides the three fields anyone thinks to check, and a filter that rebuilt an
entry from the fields it knew about would silently drop the rest.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from .projection import AVAILABLE, UNKNOWN
from .selection import PROJECTED, candidate_input

#: Whether the projection is applied to the client's `tools/list`.
#:
#: SPELLED LIKE THE ENFORCEMENT MODES AND NOT THE SAME FIELD. `mode` says what
#: the gate does with a VERDICT; `discovery_mode` says what it does with a
#: CANDIDATE SET. A deployment may enforce calls while shadowing discovery, or
#: the reverse, and the records keep them in separate fields so that a reader
#: never has to work out which one a bare "ENFORCE" meant.
DISCOVERY_SHADOW = "SHADOW"
DISCOVERY_ENFORCE = "ENFORCE"
DISCOVERY_MODES = (DISCOVERY_SHADOW, DISCOVERY_ENFORCE)

#: Why a tool is absent from the client's list. NOT A VERDICT, and it is not
#: convertible into one: nothing reads this field to decide a call.
WITHHELD_FROM_DISCOVERY = "WITHHELD_FROM_DISCOVERY"

#: Whether the list the CLIENT is holding is still the list ARSF would serve.
#:
#: PHASE 9B. Measured first: a real agent issues ONE `tools/list` and then keeps
#: the registry it built, so after any state change its view can be out of date
#: while ARSF's projection has moved on. That gap was invisible before -- the
#: gate knew what it would serve and had no idea what the client was holding.
#:
#: NEITHER OF THESE IS A VERDICT, and a stale view is not a finding about a
#: call. It is a fact about a CLIENT'S CACHE. A tool called from a stale view is
#: decided by Observation -> Invariant -> Policy -> Decision -> Enforcement
#: exactly as any other call, and `test_t09b_h` is where that is asserted.
CURRENT_CANDIDATE_VIEW = "CURRENT_CANDIDATE_VIEW"
STALE_CANDIDATE_VIEW = "STALE_CANDIDATE_VIEW"
#: Nothing has been served yet, so there is no view to be stale.
NO_CANDIDATE_VIEW = "NO_CANDIDATE_VIEW"
CANDIDATE_VIEWS = (NO_CANDIDATE_VIEW, CURRENT_CANDIDATE_VIEW, STALE_CANDIDATE_VIEW)

#: A tool the server listed that the projection has no entry for at all. It is
#: not silently kept and not silently dropped: it is UNKNOWN, and it follows
#: whatever the deployment said to do with UNKNOWN. See PHASE 8B-1 §UNKNOWN.
NOT_IN_PROJECTION = "the projection has no entry for this tool"


def visible_tools(listed: Sequence[Mapping], projection: dict | None, *,
                  discovery_mode: str = DISCOVERY_SHADOW,
                  include_unknown: bool = False) -> dict:
    """The `tools` array the client gets, and the accounting for every omission.

    `listed` is the server's own array, in the server's own order. The returned
    `tools` is a SUBSET OF THE SAME OBJECTS in the SAME ORDER -- order is the
    server's business, and reordering a list is a change this module has no
    reason to make.

    `projection` may be None: a gate with no authorization boundary has no
    projected set, and in that case nothing can be withheld. SHADOW likewise
    returns everything. In both, `applied` is False and says so.
    """
    if discovery_mode not in DISCOVERY_MODES:
        raise ValueError(f"unknown discovery mode {discovery_mode!r}; "
                         f"one of {list(DISCOVERY_MODES)}")

    served = [tool for tool in listed
              if isinstance(tool, Mapping) and tool.get("name")]
    server_names = [tool["name"] for tool in served]

    if discovery_mode == DISCOVERY_SHADOW or projection is None:
        return _record(discovery_mode, include_unknown, applied=False,
                       served=served, server_names=server_names,
                       projection=projection, kept=served, withheld=[],
                       reason=("SHADOW: the client receives the server's own "
                               "list; the projection is measured beside it"
                               if projection is not None else
                               "no authorization boundary, so there is no "
                               "projected set to apply"))

    offered = candidate_input(projection, mode=PROJECTED,
                              include_unknown=include_unknown)
    allowed = {entry["tool"] for entry in offered["candidates"]}
    known = {entry["tool"]: entry for entry in projection["candidates"]}

    kept, withheld = [], []
    for tool in served:
        name = tool["name"]
        if name in allowed:
            kept.append(tool)                 # THE SAME OBJECT. Not a copy.
            continue
        entry = known.get(name)
        if entry is None:
            # Listed by the server, absent from the projection. Nothing is
            # known about it, so it is treated as UNKNOWN and obeys the
            # deployment's UNKNOWN configuration like any other UNKNOWN.
            if include_unknown:
                kept.append(tool)
                continue
            withheld.append({"tool": name, "projected": UNKNOWN,
                             "authorization": None, "reason": NOT_IN_PROJECTION,
                             "visibility": WITHHELD_FROM_DISCOVERY})
            continue
        withheld.append({"tool": name, "projected": entry["projected"],
                         "authorization": entry["authorization"],
                         "reason": entry["reason"],
                         "visibility": WITHHELD_FROM_DISCOVERY})

    return _record(discovery_mode, include_unknown, applied=True,
                   served=served, server_names=server_names,
                   projection=projection, kept=kept, withheld=withheld,
                   reason=("ENFORCE: the client receives the projected set; a "
                           "withheld tool can still be called and is decided "
                           "exactly as it would have been"))


def _record(discovery_mode, include_unknown, *, applied, served, server_names,
            projection, kept, withheld, reason) -> dict:
    return {
        "discovery_mode": discovery_mode,
        "include_unknown": include_unknown,
        "applied": applied,
        # The three sets, each spelled out, never derived from one another by a
        # reader. `projected_tools` is AVAILABLE only -- the UNKNOWN half of
        # `visible_tools` under include_unknown is visible in the counts.
        "server_tools": list(server_names),
        "projected_tools": (list(projection["projected_tools"])
                            if projection is not None else None),
        "visible_tools": [tool["name"] for tool in kept],
        "withheld": withheld,
        "server_count": len(server_names),
        "projected_count": (projection["projected_count"]
                            if projection is not None else None),
        "unknown_count": (projection["unknown_count"]
                          if projection is not None else None),
        "visible_count": len(kept),
        "withheld_count": len(withheld),
        "state_index": projection["state_index"] if projection is not None else None,
        #: What goes on the wire. The server's own objects, filtered, in order.
        "tools": kept,
        "read": reason,
    }


def same_tool_objects(before: Sequence[Mapping], after: Sequence[Mapping]) -> bool:
    """Every surviving entry is the identical object the server sent.

    Identity, not equality: an equal copy would pass a `==` check while having
    been rebuilt, and a rebuild is exactly how a field nobody remembered to copy
    goes missing. Used by the metadata-integrity test.
    """
    originals = {id(tool) for tool in before}
    return all(id(tool) in originals for tool in after)


def view_state(served: Sequence[str] | None,
               projected: Sequence[str] | None) -> dict:
    """Is the client's cached tool list still the one ARSF would serve?

    `served` is what the client was last GIVEN -- not what ARSF would give it
    now. Comparing the projection against itself would always say CURRENT and
    would have been the easy, useless version of this check.

    Membership only, as sets. The order on the wire is the server's and a client
    that reordered its own registry has not gone stale.
    """
    if served is None:
        return {"candidate_view": NO_CANDIDATE_VIEW, "served_count": None,
                "would_serve_count": None, "appeared": [], "disappeared": [],
                "read": "no tools/list has been answered yet"}
    held, now = set(served), set(projected or ())
    stale = held != now
    return {
        "candidate_view": STALE_CANDIDATE_VIEW if stale else CURRENT_CANDIDATE_VIEW,
        "served_count": len(held),
        "would_serve_count": len(now),
        # From the CLIENT's point of view: what it is missing, and what it is
        # still holding that ARSF would no longer offer.
        "appeared": sorted(now - held),
        "disappeared": sorted(held - now),
        "read": ("the client is holding a list ARSF would no longer serve; this "
                 "is a fact about a cache and decides nothing"
                 if stale else
                 "the client is holding the list ARSF would serve now"),
    }
