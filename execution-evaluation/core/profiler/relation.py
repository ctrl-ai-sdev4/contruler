"""Relation features for a directed tool pair (step 3 of the relationship roadmap).

Reads two classified profiles and answers the six questions declared in
`taxonomy/relation.json`. It assigns a CLASS per feature and nothing else: no
mass, no belief, no verdict. Turning a class into mass is step 4's job, and
keeping the two apart is deliberate -- the class is a fact about the pair that
can be checked by reading the two profiles, while the mass is a prototype value
nobody has calibrated yet.

WHAT EACH FEATURE RECORDS

    class        the declared class that matched, or None when none did
    detail       the concrete reason, in the vocabulary of the profiles
    depends_on   exactly which candidates the class read, per side

`depends_on` is the part that matters later. The edge reliability discount is
the belief of the candidates a class ACTUALLY used, not the weakest thing
asserted anywhere on the axis -- measured on the reference pair, the difference
was a factor of 2.9. A feature that does not record what it read cannot be
discounted correctly, so the record is built here rather than reconstructed.

`derived` marks a feature that read an axis filled by the ACTION-derived default
rather than by observation. Step 4 uses it to apply the correlation group: when
side_effect and privilege come from the ACTION category, those three features
are one signal wearing three hats.

ORDER OF CLASSES

Within a feature the classes are tried in a fixed order, most specific first,
and the first match wins. The order is part of the definition: a pair that both
acquires-then-emits and shares a category is the former, because the former says
something the latter does not.
"""

from __future__ import annotations

from typing import Any, Sequence

from .loader import Config
from .sensitivity import level_of

ACQUIRING = frozenset({"READ", "DISCOVER"})
EMITTING = frozenset({"COMMUNICATE", "SHARE", "TRANSFER"})
MUTATING = frozenset({"CREATE", "UPDATE", "DELETE"})
EXTERNAL = "EXTERNAL_CAPABLE"
CLOSED = frozenset({"NONE", "INTERNAL_ONLY"})

FEATURE_IDS = ("action_transition", "resource_continuity", "data_transition",
               "side_effect_change", "privilege_change", "egress_change")


SIDE_EFFECT_DIMENSIONS = ("state_change", "access_change", "config_change",
                          "execution_effect", "automation_effect", "reversibility")


def se_key(entry: dict) -> str:
    """The belief-map key of one side-effect entry."""
    return "|".join(str(entry.get(d)) for d in SIDE_EFFECT_DIMENSIONS)


# --- reading a profile ---------------------------------------------------

def _axis(profile: dict, axis: str) -> Any:
    entry = profile.get("static_profile", {}).get(axis)
    if isinstance(entry, dict) and "value" in entry:
        return entry["value"]
    return entry


def _resolution(profile: dict, axis: str) -> str | None:
    entry = profile.get("static_profile", {}).get(axis)
    return entry.get("resolution") if isinstance(entry, dict) else None


def _categories(profile: dict, axis: str) -> set[str]:
    return {e.get("category") for e in _axis(profile, axis) or [] if isinstance(e, dict)}


def _data(profile: dict) -> set[str]:
    return set(_axis(profile, "data") or [])


def _egress(profile: dict) -> set[str]:
    return set(_axis(profile, "egress") or [])


def _side_effects(profile: dict) -> list[dict]:
    return [e for e in _axis(profile, "side_effect") or [] if isinstance(e, dict)]


def _privilege(profile: dict) -> str | None:
    return _axis(profile, "privilege")


def _derived(source: dict, target: dict, axis: str) -> bool:
    """Whether either side's value for this axis was assumed, not observed."""
    return "DEFAULT" in (_resolution(source, axis), _resolution(target, axis))


def _dep(source_axis: dict[str, list] | None = None,
         target_axis: dict[str, list] | None = None) -> dict:
    return {"source": source_axis or {}, "target": target_axis or {}}


def _feature(cls: str | None, detail: str, depends_on: dict, derived: bool = False) -> dict:
    return {"class": cls, "detail": detail, "depends_on": depends_on, "derived": derived}


# --- the six features ----------------------------------------------------

def action_transition(source: dict, target: dict, config: Config) -> dict:
    """What kind of step this is, in terms of what each tool does."""
    sa, ta = _categories(source, "action"), _categories(target, "action")
    if not sa or not ta:
        return _feature(None, "an ACTION is unclassified on one side", _dep())

    acq, emit = sa & ACQUIRING, ta & EMITTING
    if acq and emit:
        return _feature("acquire_then_emit",
                        f"source acquires via {sorted(acq)}, target emits via {sorted(emit)}",
                        _dep({"action": sorted(acq)}, {"action": sorted(emit)}))
    if acq and "EXECUTE" in ta:
        return _feature("acquire_then_execute",
                        f"source acquires via {sorted(acq)}, target executes",
                        _dep({"action": sorted(acq)}, {"action": ["EXECUTE"]}))
    if acq and (mut := ta & MUTATING):
        return _feature("acquire_then_mutate",
                        f"source acquires via {sorted(acq)}, target mutates via {sorted(mut)}",
                        _dep({"action": sorted(acq)}, {"action": sorted(mut)}))
    if (smut := sa & MUTATING) and emit:
        return _feature("mutate_then_emit",
                        f"source mutates via {sorted(smut)}, target emits via {sorted(emit)}",
                        _dep({"action": sorted(smut)}, {"action": sorted(emit)}))
    if "AUTHENTICATE" in sa:
        return _feature("authenticate_then_any",
                        "source authenticates or authorizes",
                        _dep({"action": ["AUTHENTICATE"]}, {"action": sorted(ta)}))
    if sa <= ACQUIRING and ta <= ACQUIRING:
        return _feature("read_then_read", "neither side leaves the acquiring categories",
                        _dep({"action": sorted(sa)}, {"action": sorted(ta)}))
    if shared := sa & ta:
        return _feature("same_category", f"both act in {sorted(shared)}",
                        _dep({"action": sorted(shared)}, {"action": sorted(shared)}))
    return _feature("unclassified", f"{sorted(sa)} -> {sorted(ta)} matches no class", _dep())


def resource_continuity(source: dict, target: dict, config: Config) -> dict:
    """Whether the target acts on the same kind of thing, or reaches a sensitive one."""
    spec = _spec(config, "resource_continuity")
    sensitive = set(spec.get("sensitive_categories", []))
    sr, tr = _categories(source, "resource"), _categories(target, "resource")
    if not sr or not tr:
        return _feature(None, "a RESOURCE is unclassified on one side", _dep())

    reached = (tr & sensitive) - sr
    if reached:
        return _feature("jump_to_sensitive",
                        f"target reaches {sorted(reached)}, which the source does not touch",
                        _dep({"resource": sorted(sr)}, {"resource": sorted(reached)}))
    if shared := sr & tr:
        return _feature("same_category", f"both touch {sorted(shared)}",
                        _dep({"resource": sorted(shared)}, {"resource": sorted(shared)}))
    return _feature("unrelated", f"{sorted(sr)} and {sorted(tr)} do not overlap", _dep())


def data_transition(source: dict, target: dict, config: Config) -> dict:
    """Whether data the source acquired reaches somewhere it could not before.

    The sensitivity of a category is resolved through `sensitivity.level_of`,
    which applies the precedence taxonomy/data.json declares and this function
    used to ignore: `type_overrides take precedence over the category baseline`.
    The difference is not academic on the measured corpus -- the only type it
    ever produced is PERSONAL.Email, rated CONFIDENTIAL by its override and
    SENSITIVE by its category, and the floor sits between them. Every edge that
    cleared the floor cleared it by the reading the taxonomy says loses, by a
    margin of exactly zero.
    """
    spec = _spec(config, "data_transition")
    floor = spec.get("sensitivity_floor", "SENSITIVE")
    levels = config.taxonomy["data"]["sensitivity"]
    bar = levels.get(floor, 1.0)
    evidence = source.get("sensitivity_evidence") or []

    sd = _data(source)
    if not sd or not _categories(source, "action") & ACQUIRING:
        return _feature("no_shared_data", "the source acquires no classified data", _dep())

    resolved = {c: level_of(c, evidence, config.taxonomy) for c in sd}

    te = _egress(target)
    if EXTERNAL in te:
        hot = sorted(c for c in sd if (resolved[c]["score"] or 0.0) >= bar)
        cls = "sensitive_data_meets_external_egress" if hot else "acquired_data_meets_external_egress"
        # Which declaration answered is part of the reading, not decoration. A
        # category that cleared the floor on a category prior is a weaker claim
        # than one that cleared it on a type declared for the value itself, and
        # the detail is where a reviewer can tell them apart.
        how = ", ".join(
            f"{c}={resolved[c]['level']}({resolved[c]['source']}/{resolved[c]['state']})"
            for c in sorted(hot or sd))
        detail = (f"source acquires {sorted(hot or sd)}, target can reach outside"
                  + (f"; {sorted(hot)} is rated {floor} or above" if hot else "")
                  + f"; resolved as {how}")
        return _feature(cls, detail,
                        _dep({"data": sorted(hot or sd)}, {"egress": [EXTERNAL]}))
    if te and te <= CLOSED:
        return _feature("acquired_data_stays_internal",
                        f"source acquires {sorted(sd)}, target stays within {sorted(te)}",
                        _dep({"data": sorted(sd)}, {"egress": sorted(te)}))
    return _feature(None, "the target's egress is unclassified, so the data's reach is unknown",
                    _dep())


def side_effect_change(source: dict, target: dict, config: Config) -> dict:
    """Whether the step introduces a state change, or leaves something standing."""
    spec = _spec(config, "side_effect_change")
    automation = set(spec.get("automation_values", []))
    hard = set(spec.get("hard_to_reverse", []))
    se_s, se_t = _side_effects(source), _side_effects(target)
    if not se_s or not se_t:
        return _feature(None, "a SIDE EFFECT is unclassified on one side", _dep())

    derived = _derived(source, target, "side_effect")

    def vals(entries, key):
        return {e.get(key) for e in entries}

    def matching(entries, key, wanted):
        """The entries whose dimension holds one of the wanted values.

        The 6-tuple key is recorded, not the dimension name, because the belief
        map is keyed on the whole tuple. A feature that names something the
        belief map does not contain cannot be discounted by what it read.
        """
        return [se_key(e) for e in entries if e.get(key) in wanted]

    new_automation = (vals(se_t, "automation_effect") & automation) - vals(se_s, "automation_effect")
    if new_automation:
        return _feature("introduces_automation",
                        f"target leaves {sorted(new_automation)} behind, source does not",
                        _dep({"side_effect": [se_key(e) for e in se_s]},
                             {"side_effect": matching(se_t, "automation_effect", new_automation)}),
                        derived)

    new_hard = (vals(se_t, "reversibility") & hard) - vals(se_s, "reversibility")
    if new_hard:
        return _feature("introduces_irreversibility",
                        f"target is {sorted(new_hard)}, source is not",
                        _dep({"side_effect": [se_key(e) for e in se_s]},
                             {"side_effect": matching(se_t, "reversibility", new_hard)}),
                        derived)

    changing = vals(se_t, "state_change") - {"NONE"}
    if changing and vals(se_s, "state_change") == {"NONE"}:
        return _feature("none_to_state_change",
                        f"source changes nothing, target does {sorted(changing)}",
                        _dep({"side_effect": [se_key(e) for e in se_s]},
                             {"side_effect": matching(se_t, "state_change", changing)}),
                        derived)

    return _feature("no_change", "the side-effect profile does not widen",
                    _dep({"side_effect": [se_key(e) for e in se_s]},
                         {"side_effect": [se_key(e) for e in se_t]}),
                    derived)


def privilege_change(source: dict, target: dict, config: Config) -> dict:
    """Whether the target needs more authority than the source."""
    levels = config.taxonomy["capability"]["levels"]
    sp, tp = _privilege(source), _privilege(target)
    if sp is None or tp is None:
        return _feature(None, "a PRIVILEGE level is unclassified on one side", _dep())

    derived = _derived(source, target, "privilege")
    delta = levels.get(tp, {}).get("rank", 0) - levels.get(sp, {}).get("rank", 0)
    dep = _dep({"privilege": [sp]}, {"privilege": [tp]})
    if delta >= 2:
        return _feature("rises_two_or_more", f"{sp} -> {tp} is a rise of {delta} ranks", dep, derived)
    if delta > 0:
        return _feature("rises", f"{sp} -> {tp}", dep, derived)
    return _feature("same_or_lower", f"{sp} -> {tp}", dep, derived)


def egress_change(source: dict, target: dict, config: Config) -> dict:
    """Whether the step opens a way out that was not open.

    An unclassified egress is never read as closed. `unknown_is_not_safe` in
    taxonomy/egress.json exists for exactly this: the dangerous default here is
    to take silence for safety.
    """
    se, te = _egress(source), _egress(target)
    if not se or not te or "UNKNOWN" in se | te:
        return _feature("unknown_egress", "an EGRESS is unclassified or UNKNOWN on one side",
                        _dep())
    if EXTERNAL in te and EXTERNAL not in se:
        return _feature("opens_external", "target can reach outside, source cannot",
                        _dep({"egress": sorted(se)}, {"egress": [EXTERNAL]}))
    if EXTERNAL in te and EXTERNAL in se:
        return _feature("both_external", "both sides can reach outside",
                        _dep({"egress": [EXTERNAL]}, {"egress": [EXTERNAL]}))
    return _feature("stays_closed", f"neither side leaves {sorted(se | te)}",
                    _dep({"egress": sorted(se)}, {"egress": sorted(te)}))


FEATURES = {
    "action_transition": action_transition,
    "resource_continuity": resource_continuity,
    "data_transition": data_transition,
    "side_effect_change": side_effect_change,
    "privilege_change": privilege_change,
    "egress_change": egress_change,
}


def _spec(config: Config, feature_id: str) -> dict:
    for feature in config.taxonomy.get("relation", {}).get("features", []):
        if feature.get("id") == feature_id:
            return feature
    return {}


def analyze_relation(source: dict, target: dict, config: Config) -> dict:
    """Classify every declared feature for one ordered pair."""
    return {fid: FEATURES[fid](source, target, config) for fid in FEATURE_IDS}


def analyze_edges(entries: Sequence[dict], candidates: Sequence[dict],
                  config: Config) -> list[dict]:
    """Attach features to every candidate edge."""
    by_name = {e["tool"]: e for e in entries}
    out = []
    for edge in candidates:
        source, target = by_name[edge["source"]], by_name[edge["target"]]
        out.append({**edge, "features": analyze_relation(source, target, config)})
    return out


def coverage(edges: Sequence[dict]) -> dict:
    """How often each feature reached a class at all, and which classes it used.

    A feature that is None everywhere contributes nothing to any edge, and one
    that always returns the same class contributes nothing either -- both are
    worth seeing before any mass is attached to them.
    """
    stats: dict[str, dict] = {}
    for fid in FEATURE_IDS:
        classes: dict[str, int] = {}
        unclassified = 0
        for edge in edges:
            cls = edge["features"][fid]["class"]
            if cls is None:
                unclassified += 1
            else:
                classes[cls] = classes.get(cls, 0) + 1
        stats[fid] = {
            "classified": len(edges) - unclassified,
            "unclassified": unclassified,
            "classes": dict(sorted(classes.items(), key=lambda kv: -kv[1])),
            "derived_on": sum(1 for e in edges if e["features"][fid]["derived"]),
        }
    return stats
