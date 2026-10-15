"""Turn claims into a classification, using the belief layer (rev.2 §67).

This replaces the noisy-OR fusion stage. The analyzers upstream are unchanged:
they still emit Claims carrying Evidence. What changes is how a set of competing
claims becomes an answer.

    claim  ->  candidate support  ->  Dempster-Shafer  ->  asserted labels

A "candidate" is one thing that could be true of the tool. Set-valued axes give
each candidate its own binary frame so several can hold at once (see belief.py
for why a shared frame collapses there). Only cardinality is genuinely
exclusive.

ACTION and RESOURCE have two candidate layers, a category and its types, so the
result can say both what the tool does and which specific form of it -- and so a
category-level claim from an OAuth scope reinforces, rather than competes with,
a type-level claim from a description.

No value is ever chosen for being more severe. Source reliability (Shafer
discounting) and rule weight are the only inputs to the decision.
"""

from __future__ import annotations

import copy

from collections import defaultdict
from typing import Any, Sequence

from .belief import Verdict, decide_exclusive, decide_multilabel
from .loader import Config
from .models import Claim

# Axes whose candidates are decided independently, several may hold at once.
#: Fallback only. The real list is taxonomy/_meta.json set_valued_axes; these
#: names existed here first and were a second copy of it, which is the duplication
#: the project's first design principle exists to prevent.
MULTI_LABEL_AXES = ("action", "resource", "data", "side_effect", "potential_egress")
# Axes with a two-layer candidate set: category, then type under it.
TWO_LAYER_AXES = ("action", "resource")

SIDE_EFFECT_DIMENSIONS = (
    "state_change", "access_change", "config_change",
    "execution_effect", "automation_effect", "reversibility",
)

DEFAULT_THRESHOLD = 0.25
DEFAULT_CONFIDENT = 0.40

# Every resolution the classifier can emit, and the only vocabulary the output
# schema accepts. SINGLE / MULTI / CONJUNCTION / AMBIGUOUS / UNKNOWN are decided
# below; DEFAULT is stamped by classifier._apply_default when the ACTION-derived
# table fills an axis nothing was observed for, and DERIVED marks the impact
# axis, which is composed from the other axes rather than classified from claims;
# DEFERRED marks an axis the static stage is not permitted to fill at all, which
# is declared in taxonomy/_meta.json stage_fill_policy rather than decided here.
RESOLUTION_VALUES: tuple[str, ...] = (
    "SINGLE", "MULTI", "CONJUNCTION", "AMBIGUOUS", "UNKNOWN", "DEFAULT", "DERIVED",
    "DEFERRED",
)


def set_valued_axes(config: Config) -> tuple[str, ...]:
    """Which axes hold a set of values rather than one.

    Read from taxonomy/_meta.json. It was declared there from the beginning and
    the code carried its own copy anyway; an audit found the two lists sitting
    side by side, agreeing by luck.
    """
    declared = config.meta.get("set_valued_axes")
    return tuple(declared) if declared else MULTI_LABEL_AXES


def threshold(config: Config) -> float:
    """Belief a candidate needs before it is asserted at all."""
    return float(config.meta.get("classification", {})
                 .get("assert_threshold", DEFAULT_THRESHOLD))


def confident_threshold(config: Config) -> float:
    """Belief a candidate needs to stand in the readable profile rather than in `possible`.

    The readable form carries no numbers, so it cannot show that one label is
    three times better supported than another. This second line separates them
    structurally instead: below it a candidate is real but rests on about a
    single description keyword, and it is reported as possible rather than as a
    finding.
    """
    return float(config.meta.get("classification", {})
                 .get("confident_threshold", DEFAULT_CONFIDENT))


def alpha_of(config: Config, evidence) -> float:
    """Shafer discount factor for one piece of evidence.

    The observation channel is used when the evidence records one, because
    reliability belongs to the channel: a verb in the name's first position and
    the same word buried in the name are both NAME_HEURISTIC but are not equally
    trustworthy. Evidence without a channel (the OAuth scope map, the schema
    analyzer, the derivation table) falls back to the source's cap.
    """
    if getattr(evidence, "reliability", None) is not None:
        return float(evidence.reliability)
    return float(config.max_weight.get(evidence.source, 0.4))


# --- claim -> candidates -------------------------------------------------

def candidates_of(axis: str, value: Any) -> list[str]:
    """Which candidates a claim's value supports.

    A category-level claim supports only the category. A type-level claim
    supports the category as well, which is how refinement accumulates.
    """
    if value is None:
        return []
    if axis == "action":
        cat, typ = value.get("category"), value.get("type")
        return [cat, f"{cat}.{typ}"] if typ else [cat]
    if axis == "resource":
        cat = value.get("category")
        return [cat] + [f"{cat}.{t}" for t in value.get("types") or []]
    if axis == "data":
        return list(value.get("possible_type") or value.get("categories") or [])
    if axis == "side_effect":
        return ["|".join(str(value.get(d)) for d in SIDE_EFFECT_DIMENSIONS)]
    if axis == "potential_egress":
        return [value if isinstance(value, str) else value.get("trust_boundary")]
    if axis == "scope":
        return [value.get("cardinality")]
    if axis == "required_capability":
        return [value if isinstance(value, str) else value.get("level")]
    return [str(value)]


def collect_support(axis: str, claims: Sequence[Claim], config: Config):
    """Group the evidence behind each candidate of one axis."""
    support: dict[str, list[tuple[float, float]]] = defaultdict(list)
    sources: dict[str, list[str]] = defaultdict(list)
    values: dict[str, Any] = {}

    for claim in claims:
        ev = claim.evidence
        for cand in candidates_of(axis, claim.value):
            if not cand:
                continue
            support[cand].append((ev.weight, alpha_of(config, ev)))
            sources[cand].append(ev.source)
            values.setdefault(cand, claim.value)
    return dict(support), dict(sources), values


# --- axis results --------------------------------------------------------

def _two_layer(axis: str, verdicts: list[Verdict], confident: float) -> tuple[list[dict], list[dict]]:
    """Assemble category/type entries, split into confident and merely possible.

    Both ACTION and RESOURCE carry a `types` list. ACTION used to name one type
    per category, which forced a tie to be broken or left null --
    get_gmail_message_content supports DOWNLOAD, GET and READ_CONTENT at exactly
    0.300 each, and taking the first alphabetically presented an arbitrary pick
    as a finding. But the axis is set-valued and those three are not competing
    alternatives: the tool does download, does get, and does read content. They
    tie because each rests on one keyword, not because one of them must be right.

    A confident category with no confident type is reported as `types: []`,
    which reads as "it does this, and the evidence does not say which kind" --
    the contenders are then in `possible`.
    """
    bel = {v.candidate: v.bel for v in verdicts if v.asserted}
    cats = [c for c in bel if "." not in c]
    strong, possible = [], []

    for cat in sorted(cats, key=lambda c: -bel[c]):
        types = {c.split(".", 1)[1]: b for c, b in bel.items() if c.startswith(f"{cat}.")}
        if bel[cat] < confident:
            # The category itself is weakly supported, so nothing under it can
            # be reported as a finding.
            possible.append({"category": cat, "types": sorted(types)})
            continue
        sure = sorted(t for t, b in types.items() if b >= confident)
        weak = sorted(t for t, b in types.items() if b < confident)
        strong.append({"category": cat, "types": sure})
        if weak:
            possible.append({"category": cat, "types": weak})
    return strong, possible


def classify_axis(axis: str, claims: Sequence[Claim], config: Config) -> dict:
    """Classify one axis. Returns labels plus the belief behind each of them."""
    support, sources, values = collect_support(axis, claims, config)
    if not support:
        return {"value": None, "possible": [], "asserted": [],
                "resolution": "UNKNOWN", "belief": {}, "ignorance": 1.0}

    confident = confident_threshold(config)
    possible: list = []

    if axis in set_valued_axes(config):
        verdicts = decide_multilabel(support, threshold(config), sources)
        asserted = [v for v in verdicts if v.asserted]
        if axis in TWO_LAYER_AXES:
            value, possible = _two_layer(axis, verdicts, confident)
        elif axis == "side_effect":
            # Copies. `values[...]` is the rule's own `emit` block inside the
            # lru_cached Config; 60 profiles shared one object with
            # `rules/annotation.rules.json`, so mutating one profile's
            # side_effect rewrote the rule table and every later classification.
            value = [copy.deepcopy(values[v.candidate])
                     for v in asserted if v.bel >= confident]
            possible = [copy.deepcopy(values[v.candidate])
                        for v in asserted if v.bel < confident]
        else:
            value = [v.candidate for v in asserted if v.bel >= confident]
            possible = [v.candidate for v in asserted if v.bel < confident]
        resolution = ("UNKNOWN" if not value
                      else "MULTI" if len(value) > 1
                      else "SINGLE")
    elif axis == "required_capability":
        # Not exclusive but conjunctive: when several levels are required, the
        # one actually needed is the highest. That follows from the meaning of
        # the scale, not from any comparison of risk.
        verdicts = decide_multilabel(support, threshold(config), sources)
        asserted = [v for v in verdicts if v.asserted]
        levels = config.taxonomy["capability"]["levels"]
        # Exclusive and conjunctive axes keep their winner whatever its belief:
        # there is one answer, and reporting none would be less informative than
        # reporting the best-supported one with its belief recorded alongside.
        value = max((v.candidate for v in asserted),
                    key=lambda c: levels.get(c, {}).get("rank", -1), default=None)
        resolution = "CONJUNCTION" if len(asserted) > 1 else ("SINGLE" if asserted else "UNKNOWN")
    else:
        winner, verdicts = decide_exclusive(support, sources)
        asserted = [winner] if winner else []
        value = winner.candidate if winner else None
        resolution = "SINGLE" if winner else "AMBIGUOUS"

    return {
        "value": value,
        "possible": possible,
        "resolution": resolution,
        "belief": {v.candidate: v.to_json() for v in verdicts},
        "ignorance": round(min((v.ignorance for v in verdicts), default=1.0), 4),
        "asserted": [v.candidate for v in asserted],
    }
