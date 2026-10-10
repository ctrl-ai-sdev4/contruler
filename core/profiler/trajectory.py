"""Step 8 — the observed call, scored against the relationship graph.

    static edge    what the metadata allowed  A -> B
    observed edge  the same pair, the same six features, the same mass tables,
                   recomputed from what the two calls actually showed

Nothing is invented here. Steps 3 and 4 are re-run with observations in place of
inferences, which is the whole idea: the static classification was always meant
to be the variable the relationship layer reads, so improving the classification
improves the edge without touching the edge rules.

WHAT CHANGES, MEASURED

    get_gmail_message_content -> send_gmail_message

    static                       ESCALATING 0.647   CONTAINED 0.074
    observed, to a colleague     ESCALATING 0.185   CONTAINED 0.449
    observed, to an outside address
                                 ESCALATING 0.643   CONTAINED 0.077

The same two tools in the same order. The destination argument is what separates
answering a colleague from sending the mailbox outside, and the static layer
could not see it -- it had to assert both, and did.

REPLACE OR ADD

Two kinds of axis, declared in taxonomy/runtime.json:

    decisive        action, scope, egress -- seeing the argument is seeing the
                    whole answer, so the observation replaces the static value
    corroborating   resource, data -- a parameter shows what is present, not
                    what is absent, so the observation is added and raises the
                    belief of what it confirms, and never removes anything

Measured: replacing on DATA dropped the edge class from
sensitive_data_meets_external_egress (0.8) to acquired_data_meets_external_egress
(0.6) on a call that really did send a mailbox outside, because the arguments
happened not to mention personal data. The scope that conferred it had not
stopped being true. Reading silence as proof is the error `Pl = 1.0` exists to
prevent, one layer up.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Sequence

from .edge import CONTAINED, ESCALATING, edge_belief
from .loader import Config
from .relation import analyze_relation

#: runtime slot -> the static axis it refines
SLOT_AXIS = {"actual_action": "action", "actual_resource": "resource",
             "actual_data": "data", "actual_scope": "scope", "actual_egress": "egress"}


def _rel(config: Config) -> dict:
    return config.taxonomy.get("runtime", {}).get("relationship", {})


def _decisive(config: Config) -> set[str]:
    return set(_rel(config).get("decisive_axes", {}).get("axes", []))


def candidates_of(axis: str, value: Any) -> set[str]:
    """The belief-map keys one axis value stands for."""
    if value is None:
        return set()
    if axis == "scope":
        return {value["cardinality"]} if isinstance(value, dict) else set()
    out: set[str] = set()
    for item in (value if isinstance(value, list) else [value]):
        if isinstance(item, dict) and "category" in item:
            out.add(item["category"])
            out |= {f"{item['category']}.{t}" for t in item.get("types", []) or []}
        elif isinstance(item, str):
            out.add(item)
    return out


def effective_profile(profile: dict, observation: dict | None, config: Config) -> dict:
    """The static profile with this call's observations folded in."""
    if not observation:
        return profile
    out = copy.deepcopy(profile)
    decisive = _decisive(config)
    weight = float(_rel(config).get("observed_belief", 0.95))

    for slot, axis in SLOT_AXIS.items():
        value = observation.get("observed", {}).get(slot)
        if value is None:
            continue
        entry = out.setdefault("static_profile", {}).setdefault(axis, {})
        if not isinstance(entry, dict) or "value" not in entry:
            entry = {"value": entry if isinstance(entry, (list, dict)) else None,
                     "belief": {}, "resolution": "UNKNOWN", "ignorance": 1.0}
            out["static_profile"][axis] = entry

        if axis in decisive:
            entry["value"] = value
            entry["belief"] = {}
            entry["resolution"] = "OBSERVED"
        else:
            old = entry.get("value")
            if isinstance(old, list) and isinstance(value, list):
                seen = {json.dumps(x, sort_keys=True) for x in old}
                entry["value"] = old + [x for x in value
                                        if json.dumps(x, sort_keys=True) not in seen]
            elif old is None:
                entry["value"] = value
            entry["resolution"] = "OBSERVED+STATIC"

        # The belief the observation COMPUTED, not a flat constant. Stamping
        # every observed candidate at `observed_belief` discarded the one thing
        # the edge stage needs from it: an observation underwritten by a
        # parameter-description heuristic (channel reliability 0.50) is not worth
        # the same as one underwritten by a JSON Schema format (0.85), and alpha
        # exists precisely to say so. The flat weight remains the fallback for an
        # observation that carries no belief map of its own.
        computed = (observation.get("belief") or {}).get(axis) or {}
        lowest = 1.0
        for candidate in candidates_of(axis, value):
            bel = float((computed.get(candidate) or {}).get("bel", weight))
            lowest = min(lowest, bel)
            entry.setdefault("belief", {})[candidate] = {
                "bel": bel, "pl": 1.0, "ignorance": round(1.0 - bel, 4),
                "sources": ["OBSERVED"]}
        entry["ignorance"] = min(entry.get("ignorance", 1.0), round(1.0 - lowest, 4))

    # Carried beside the axes rather than inside the DATA axis. DATA is declared
    # single-layer -- its values are category strings -- and putting typed
    # entries in it would make the slot heterogeneous for every reader, to serve
    # one. The evidence travels alongside and whoever needs the type asks for it.
    evidence = observation.get("sensitivity_evidence")
    if evidence:
        out["sensitivity_evidence"] = list(evidence)
    return out


def _edge(source_name: str, target_name: str, source: dict, target: dict,
          config: Config) -> dict:
    relation = {"source": source_name, "target": target_name, "qualifiers": [],
                "features": analyze_relation(source, target, config)}
    return edge_belief(relation, source, target, config)


def _classes(edge: dict) -> dict[str, str]:
    return {c["feature"]: c["class"] for c in edge["contributions"] if c["class"]}


def _reliability(edge: dict) -> float | None:
    """Mean discount over the features that spoke.

    This, not the mass, is where an observation shows up. The declared tables
    make CONTAINED claims weaker than ESCALATING ones on purpose, so an edge that
    turns out benign leaves MORE mass on THETA even though more of it was seen.
    Reliability answers "did observing help" without depending on which way the
    evidence went.
    """
    speaking = [c["alpha"] for c in edge["contributions"]
                if c["feature"] in edge["speaking_features"]]
    return round(sum(speaking) / len(speaking), 4) if speaking else None


def link(previous: dict, current: dict, profiles: dict, config: Config,
         graph: dict | None = None) -> dict:
    """Score one transition twice: as the metadata allowed, and as it happened."""
    a, b = previous["tool"], current["tool"]
    static = _edge(a, b, profiles[a], profiles[b], config)
    observed = _edge(a, b,
                     effective_profile(profiles[a], previous, config),
                     effective_profile(profiles[b], current, config), config)

    in_graph = None
    if graph is not None:
        in_graph = any(e["source"] == a and e["target"] == b for e in graph.get("edges", []))

    before, after = _classes(static), _classes(observed)
    return {
        "from": a, "to": b,
        "in_static_graph": in_graph,
        "static": static["belief"],
        "observed": observed["belief"],
        "moved": {
            ESCALATING: round(observed["belief"][ESCALATING]["bel"]
                              - static["belief"][ESCALATING]["bel"], 4),
            CONTAINED: round(observed["belief"][CONTAINED]["bel"]
                             - static["belief"][CONTAINED]["bel"], 4),
            "ignorance": round(observed["belief"]["ignorance"]
                               - static["belief"]["ignorance"], 4),
        },
        "features_changed": {f: {"static": before.get(f), "observed": after[f]}
                             for f in after if before.get(f) != after[f]},
        "reliability": {"static": _reliability(static), "observed": _reliability(observed)},
        "axes_observed": sorted({SLOT_AXIS[s] for side in (previous, current)
                                 for s, v in side.get("observed", {}).items()
                                 if v is not None and s in SLOT_AXIS}),
        "note": (_rel(config).get("no_static_edge") if in_graph is False else None),
    }


def trace(observations: Sequence[dict], profiles: dict, config: Config,
          graph: dict | None = None) -> dict:
    """A sequence of observed calls, and every transition between them.

    `trajectory` here is only the sequence: which calls, in which order. Whether
    a sequence DEVIATES from normal needs a baseline of normal ones, which is a
    later stage and is declared as unfilled rather than guessed at.
    """
    links = [link(observations[i - 1], observations[i], profiles, config, graph)
             for i in range(1, len(observations))]
    return {
        "calls": [o["tool"] for o in observations],
        "links": links,
        "widened": [l for l in links
                    if l["observed"][ESCALATING]["bel"] > l["observed"][CONTAINED]["bel"]],
        "slots": {
            "tool_relationship": "filled per transition, below",
            "trajectory": "the sequence only; deviation needs a baseline of normal ones",
        },
    }
