"""Edge belief: relation classes become a belief function over the edge frame.

    class  ->  declared mass  ->  discounted by what it read  ->  Yager  ->  Bel/Pl

The frame is {CONTAINED, ESCALATING} with the rest of the mass on THETA. An edge
is never reduced to one number: a scalar cannot tell a contained edge from an
edge nothing is known about, and that is the distinction the runtime layer needs
in order to decide whether to gather more evidence or to act.

THREE THINGS THIS STAGE DOES THAT ARE NOT OBVIOUS

1. The discount is class-specific.
   A feature is discounted by the belief of the candidates its class actually
   read, recorded in `depends_on`, not by the weakest thing asserted anywhere on
   the axis. Measured on get_gmail_message_content -> send_gmail_message, the
   axis minimum pulled acquire_then_emit from 0.477 down to 0.165 on the
   strength of a TRANSFER.EXPORT claim the class never touched.

2. A value that was assumed is discounted again.
   An axis filled by the ACTION-derived default is not an observation. Its
   reliability is halved, so an assumption cannot carry an edge.

3. Correlated features do not reinforce each other.
   side_effect and privilege are derived FROM action when no scope backs them.
   Combining all three as independent evidence counts one signal three times and
   inflates ESCALATING. Within the declared correlation group only the strongest
   mass survives; the rest are dropped, not averaged, because an average still
   lets a duplicate move the result.

Nothing here knows any vendor. The frame, the classes, the masses, the
correlation groups and the discount rule are all read from taxonomy/relation.json.
"""

from __future__ import annotations

from typing import Any, Sequence

from .belief import FRAME, Mass, combine_yager
from .loader import Config

CONTAINED = "CONTAINED"
ESCALATING = "ESCALATING"


def _relation(config: Config) -> dict:
    return config.taxonomy.get("relation", {})


def _class_mass(config: Config, feature_id: str, class_name: str) -> dict[str, float]:
    for feature in _relation(config).get("features", []):
        if feature.get("id") == feature_id:
            return (feature.get("classes", {}).get(class_name, {}) or {}).get("mass", {})
    return {}


def _default_penalty(config: Config) -> float:
    return float(_relation(config).get("reliability", {})
                 .get("default_resolution_penalty", 0.5))


def _correlation_groups(config: Config) -> list[dict]:
    return _relation(config).get("independence", {}).get("groups", [])


# --- reliability ---------------------------------------------------------

def _belief_of(profile: dict, axis: str, candidate: str) -> float | None:
    entry = profile.get("static_profile", {}).get(axis)
    if not isinstance(entry, dict):
        return None
    record = (entry.get("belief") or {}).get(candidate)
    return None if record is None else float(record["bel"])


def reliability(feature: dict, source: dict, target: dict, config: Config) -> tuple[float, list]:
    """How far the two endpoints support what this feature read.

    Returns the discount factor and the beliefs it was built from, so a surprising
    edge can be traced to the classification that produced it rather than argued
    about.
    """
    beliefs: list[dict[str, Any]] = []
    for side, profile in (("source", source), ("target", target)):
        for axis, candidates in (feature.get("depends_on", {}).get(side) or {}).items():
            for candidate in candidates:
                bel = _belief_of(profile, axis, candidate)
                if bel is not None:
                    beliefs.append({"side": side, "axis": axis,
                                    "candidate": candidate, "bel": round(bel, 4)})
    if not beliefs:
        # A class that read nothing the belief map knows cannot be trusted at
        # all. Returning 0.0 puts its whole mass on THETA, which is the honest
        # reading: the feature spoke, but nothing underwrites it.
        return 0.0, []

    alpha = min(b["bel"] for b in beliefs)
    if feature.get("derived"):
        alpha *= _default_penalty(config)
    return alpha, beliefs


# --- one feature ---------------------------------------------------------

def feature_mass(feature_id: str, feature: dict, source: dict, target: dict,
                 config: Config) -> dict:
    """Turn one classified feature into a discounted mass over the edge frame."""
    class_name = feature.get("class")
    declared = _class_mass(config, feature_id, class_name) if class_name else {}
    alpha, beliefs = reliability(feature, source, target, config)

    mass = {h: w * alpha for h, w in declared.items() if w * alpha > 0}
    mass[FRAME] = 1.0 - sum(mass.values())
    return {
        "feature": feature_id,
        "class": class_name,
        "declared": declared,
        "alpha": round(alpha, 4),
        "derived": bool(feature.get("derived")),
        "mass": {h: round(v, 4) for h, v in mass.items()},
        "reliability_from": beliefs,
        "_mass": Mass(mass),
    }


# --- correlation ---------------------------------------------------------

def apply_correlation(contributions: list[dict], config: Config) -> tuple[list[dict], list[dict]]:
    """Drop the duplicates inside each declared correlation group.

    A group names the features that CAN be correlated. Which of them actually
    are is decided per edge: only the members whose value was DERIVED, together
    with the feature they were derived from, are one signal. A member backed by
    an observation -- a vendor scope, or an MCP annotation hint -- is independent
    evidence, and collapsing it away would throw out what was measured.

    That distinction was invisible while side_effect and privilege were always
    derived. Once annotations made side_effect an observation, collapsing the
    whole group let an observed side_effect silence action_transition on 94 of
    219 edges -- the opposite of what the group is for.
    """
    by_id = {c["feature"]: c for c in contributions}
    dropped: list[dict] = []

    for group in _correlation_groups(config):
        if group.get("policy") != "strongest_only":
            continue
        members = [by_id[m] for m in group.get("members", []) if m in by_id]
        speaking = [m for m in members if m["mass"].get(FRAME, 1.0) < 1.0]
        derived = [m for m in speaking if m["derived"]]
        if not derived:
            continue
        origin = by_id.get(group.get("derives_from"))
        correlated = derived + ([origin] if origin in speaking and origin not in derived else [])
        if len(correlated) < 2:
            continue
        strongest = max(correlated, key=lambda m: 1.0 - m["mass"].get(FRAME, 1.0))
        for member in correlated:
            if member is not strongest:
                dropped.append({"feature": member["feature"], "group": group.get("id"),
                                "kept": strongest["feature"],
                                "reason": "correlated with the kept feature through the "
                                          "ACTION-derived default"})
    keep = [c for c in contributions if c["feature"] not in {d["feature"] for d in dropped}]
    return keep, dropped


# --- the edge ------------------------------------------------------------

def edge_belief(edge: dict, source: dict, target: dict, config: Config) -> dict:
    """Fuse one candidate edge's features into a belief over {CONTAINED, ESCALATING}."""
    contributions = [feature_mass(fid, f, source, target, config)
                     for fid, f in edge.get("features", {}).items()]
    kept, dropped = apply_correlation(contributions, config)

    speaking = [c for c in kept if c["mass"].get(FRAME, 1.0) < 1.0]
    combined = combine_yager([c["_mass"] for c in speaking]) if speaking else Mass.vacuous()

    for c in contributions:
        c.pop("_mass", None)

    return {
        "source": edge["source"],
        "target": edge["target"],
        "qualifiers": edge.get("qualifiers", []),
        "belief": {
            CONTAINED: {"bel": round(combined.bel(CONTAINED), 4),
                        "pl": round(combined.pl(CONTAINED), 4)},
            ESCALATING: {"bel": round(combined.bel(ESCALATING), 4),
                         "pl": round(combined.pl(ESCALATING), 4)},
            "ignorance": round(combined.ignorance(), 4),
        },
        "speaking_features": [c["feature"] for c in speaking],
        "contributions": contributions,
        "dropped_as_correlated": dropped,
    }


def build_edges(entries: Sequence[dict], relations: Sequence[dict],
                config: Config) -> list[dict]:
    by_name = {e["tool"]: e for e in entries}
    return [edge_belief(edge, by_name[edge["source"]], by_name[edge["target"]], config)
            for edge in relations]


def summarize(edges: Sequence[dict]) -> dict:
    """What the belief looks like across the graph.

    `mostly_ignorant` is the share of edges no feature could speak to with any
    reliability. It is the number that says how much of the graph is a
    measurement of the corpus rather than of the tools.
    """
    if not edges:
        return {"edges": 0}
    esc = [e["belief"][ESCALATING]["bel"] for e in edges]
    con = [e["belief"][CONTAINED]["bel"] for e in edges]
    ign = [e["belief"]["ignorance"] for e in edges]
    return {
        "edges": len(edges),
        "mean_bel_escalating": round(sum(esc) / len(esc), 4),
        "mean_bel_contained": round(sum(con) / len(con), 4),
        "mean_ignorance": round(sum(ign) / len(ign), 4),
        "mostly_ignorant": sum(1 for i in ign if i > 0.9),
        "edges_with_a_correlation_drop": sum(1 for e in edges if e["dropped_as_correlated"]),
        "mean_speaking_features": round(
            sum(len(e["speaking_features"]) for e in edges) / len(edges), 2),
    }
