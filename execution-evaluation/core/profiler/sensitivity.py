"""Resolving one data reading to a sensitivity level, and saying where it came from.

`taxonomy/data.json` structure declares the precedence in one line:

    categories -> types. type_overrides take precedence over the category baseline.

Until this module existed, nothing applied it. `relation.py` read the category
baseline and never consulted the override, although the override was declared
for the only type the measured corpus ever produced: PERSONAL.Email is rated
CONFIDENTIAL (0.5) by the override and SENSITIVE (0.7) by its category. The
whole of `data_transition`'s SENSITIVE floor test rested on the reading the
taxonomy says loses.

Two things are kept apart here on purpose:

    the LEVEL  -- one of the six declared points on the ladder
    the SOURCE -- which of the two declarations produced it
    the STATE  -- whether that level was seen or assumed

    The third is what keeps `the type is unknown` from being read as `the data
    is more sensitive`. Those are different claims: one is about uncertainty,
    the other about the ladder, and a consumer given only a number cannot tell
    them apart. Whether a security bar may be cleared by an ASSUMED level is a
    question for the layer that owns the bar -- taxonomy/relation.json
    layer_role -- and this module does not answer it, it only makes it askable.

A reading that reaches a level by a category prior is a weaker claim than one
that reaches it by a type declared for that exact value, and a consumer that
cannot tell them apart will treat them as one. `_meta.json` source_trust_order
makes the same distinction for the classification channels; this is that
distinction for the sensitivity ladder.

NOTHING HERE READS A VALUE. The inputs are a category name and a type name, both
of which a shape match already produced. taxonomy/runtime.json payload_retention.
"""

from __future__ import annotations

#: Which declaration answered. Ordered strongest first, and the order is the
#: taxonomy's, not a preference expressed here.
TYPE_OVERRIDE = "TYPE_OVERRIDE"
CATEGORY_BASELINE = "CATEGORY_BASELINE"
UNRESOLVED = "UNRESOLVED"

#: The evidence state each source carries. The names are the project's existing
#: ones (evidence/field.py EVIDENCE_STATES); they are restated as plain
#: strings rather than imported, because profiler/ does not depend on evidence/.
#:
#: This mapping is the whole answer to a measured problem. Across A1 and A3,
#: 48 (endpoint, category) readings resolve as: 24 COMMUNICATION -> INTERNAL,
#: 23 PERSONAL -> CONFIDENTIAL by type, and ONE PERSONAL -> SENSITIVE by
#: baseline. The single reading that reaches the SENSITIVE floor is the one
#: whose type nobody knows, and before this mapping existed it arrived at the
#: floor test indistinguishable from an observation.
#:
#: The prior is not wrong. PERSONAL covers Name, Phone, Date_of_Birth and
#: Account_Information as well as Email, and SENSITIVE is a defensible prior
#: over that set. What was wrong was the STATE it travelled in: a prior over an
#: unknown member was being carried as if it had been seen.
_STATE = {
    TYPE_OVERRIDE: "OBSERVED",
    CATEGORY_BASELINE: "ASSUMED",
    UNRESOLVED: "NO_EVIDENCE",
}


def resolve(category: str, type_name: str | None, taxonomy: dict) -> dict:
    """The level for one reading, and which declaration produced it.

    `type_name` is None for a reading that arrived without a type -- every
    reading the parameter rules produce, which on the measured corpus is 17 of
    the 49 argument-side readings in A1 and A3 together. No override can reach
    those, and saying so is the point of returning the source rather than only
    the number.
    """
    data = taxonomy["data"]
    levels = data["sensitivity"]

    if type_name:
        override = data.get("type_overrides", {}).get(type_name)
        if override and override.get("sensitivity") in levels:
            level = override["sensitivity"]
            return {"level": level, "score": levels[level], "source": TYPE_OVERRIDE,
                    "state": _STATE[TYPE_OVERRIDE],
                    "category": category, "type": type_name}

    baseline = data.get("categories", {}).get(category, {}).get("baseline_sensitivity")
    if baseline in levels:
        return {"level": baseline, "score": levels[baseline], "source": CATEGORY_BASELINE,
                "state": _STATE[CATEGORY_BASELINE],
                "category": category, "type": type_name}

    return {"level": None, "score": None, "source": UNRESOLVED,
            "state": _STATE[UNRESOLVED],
            "category": category, "type": type_name}


def types_for(evidence, category: str) -> list[str]:
    """The types a reading recorded for this category, in the order seen."""
    out: list[str] = []
    for entry in evidence or []:
        if entry.get("category") == category and entry.get("type"):
            if entry["type"] not in out:
                out.append(entry["type"])
    return out


def fully_typed(evidence, category: str) -> bool:
    """Whether EVERY recorded contribution to this category carried a type.

    An override may speak for a category only when nothing untyped also put that
    category there. A call whose PERSONAL came both from a shape match on an
    address and from a parameter rule has one contribution the override can
    answer for and one it cannot, and letting the override set the level for
    both would be the override deciding a question it was never shown.

    A category with no recorded evidence at all is not fully typed: it arrived
    from a channel this record does not cover, and the baseline keeps it.
    """
    seen = [e for e in evidence or [] if e.get("category") == category]
    return bool(seen) and all(e.get("type") for e in seen)


def level_of(category: str, evidence, taxonomy: dict) -> dict:
    """The level to use for one category of one endpoint, with its source.

    Where several types put the same category there, the HIGHEST resolved level
    wins. The category is present because of all of them, and taking the lowest
    would let one cheap type hide an expensive one sitting beside it -- an error
    in the direction of silence, which this project treats as the worse one.
    """
    if not fully_typed(evidence, category):
        return resolve(category, None, taxonomy)

    resolved = [resolve(category, t, taxonomy) for t in types_for(evidence, category)]
    scored = [r for r in resolved if r["score"] is not None]
    if not scored:
        return resolve(category, None, taxonomy)
    return max(scored, key=lambda r: r["score"])
