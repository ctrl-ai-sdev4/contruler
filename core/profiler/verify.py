"""Verification experiment: is the ordering a consequence of the structure,
or of the constants nobody has calibrated?

Every mass in `taxonomy/relation.json` is a prototype value chosen by hand. That
has been said honestly at every step, and it is the one thing a reader is
entitled to distrust. This module is the answer to it, and the answer is not an
argument -- it is three measurements:

    ablation      zero one feature's whole mass table and rebuild. The relation
                  classes still match, so the same edges are still selected;
                  only that feature's voice is gone. A declared ordering that
                  survives every ablation is over-determined by the corpus; one
                  that only its own feature can carry names precisely what that
                  feature is load-bearing for.

    perturbation  multiply every declared mass by a random factor and rebuild,
                  hundreds of times. The share of trials in which an ordering
                  still holds is the honest reading of "uncalibrated": an
                  ordering that survives a 30% disturbance of every constant did
                  not come from the constants.

    asymmetry     A->B against B->A. A relationship layer whose edges are
                  symmetric is a similarity measure wearing a direction.

The constraints themselves live in `experiments/ordering.json` and select edges
by RELATION feature class, never by tool name, so the same file runs against any
MCP server. Nothing in this module knows a vendor, and nothing in it knows which
answer is the desired one: a constraint that fails is reported as failing.

WHAT IS DELIBERATELY NOT DONE HERE

A constraint whose two groups are not both present in a corpus is reported
`not_exercised`, never `holds`. Counting an untested claim as a passing one is
the failure mode this whole file exists to avoid.

ONE CLASSIFICATION, MANY GRAPHS

The relation classes do not depend on the mass tables -- step 3 assigns a class
by reading two profiles, step 4 turns it into mass. So classification and
relation analysis run once per corpus and every variant re-runs only the edge
stage. Without that, 200 perturbation trials on the 123-tool corpus would mean
200 classifications of 123 tools.
"""

from __future__ import annotations

import copy
import random
import statistics
from pathlib import Path
from typing import Any, Iterable, Sequence

from .belief import FRAME
from .edge import CONTAINED, ESCALATING, build_edges
from arsf_paths import ROOT  # noqa: E402

from .loader import Config

from arsf_paths import ORDERING as ORDERING_PATH  # noqa: E402

HOLDS = "holds"
FAILS = "fails"
NOT_EXERCISED = "not_exercised"

#: Every feature declared in the relation taxonomy, in file order.
def feature_ids(config: Config) -> list[str]:
    return [f["id"] for f in config.taxonomy.get("relation", {}).get("features", [])]


def load_ordering(path: Path | None = None) -> dict:
    import json
    return json.loads((path or ORDERING_PATH).read_text(encoding="utf-8"))


# --- the two variant configs ---------------------------------------------

def _with_relation(config: Config, relation: dict) -> Config:
    taxonomy = dict(config.taxonomy)
    taxonomy["relation"] = relation
    return Config(taxonomy=taxonomy, rules=config.rules, schema=config.schema)


def ablate(config: Config, feature_id: str) -> Config:
    """The same config with one feature's mass table emptied.

    The classes keep matching, so the groups a constraint selects are unchanged.
    What disappears is the feature's contribution to the fused belief, which is
    the thing being tested.
    """
    relation = copy.deepcopy(config.taxonomy.get("relation", {}))
    for feature in relation.get("features", []):
        if feature.get("id") == feature_id:
            for cls in feature.get("classes", {}).values():
                cls["mass"] = {}
    return _with_relation(config, relation)


def perturb(config: Config, rng: random.Random, delta: float = 0.3,
            ceiling: float = 0.95) -> Config:
    """The same config with every declared mass scaled by a random factor.

    The ceiling exists because a mass of 1.0 would be a claim of certainty, which
    no single feature reading metadata is entitled to. Without it a perturbation
    could manufacture one and the result would say more about the clamp than
    about the ordering.
    """
    relation = copy.deepcopy(config.taxonomy.get("relation", {}))
    for feature in relation.get("features", []):
        for cls in feature.get("classes", {}).values():
            cls["mass"] = {h: min(ceiling, max(0.0, w * rng.uniform(1 - delta, 1 + delta)))
                           for h, w in (cls.get("mass") or {}).items()}
    return _with_relation(config, relation)


# --- running one variant --------------------------------------------------

def score(entries: Sequence[dict], relations: Sequence[dict], config: Config) -> list[dict]:
    return build_edges(entries, relations, config)


def edge_key(edge: dict) -> str:
    return f"{edge['source']} -> {edge['target']}"


def endpoint_of(node: str) -> str:
    """The tool a node names.

    A static-graph node IS the tool name. A flow-graph node is one call, keyed
    `corpus/index.tool` so that the same tool invoked twice stays two nodes.
    Anything asking about TOOLS rather than about calls has to strip that.
    """
    tail = node.rsplit("/", 1)[-1]
    head, _, rest = tail.partition(".")
    return rest if head.isdigit() and rest else tail


def classes_of(edge: dict) -> dict[str, str]:
    """Feature id -> matched class, for every feature that matched one."""
    return {c["feature"]: c["class"] for c in edge.get("contributions", []) if c.get("class")}


def speaking_classes_of(edge: dict) -> dict[str, str]:
    """The classes that actually moved mass off THETA on this edge.

    Four declared classes -- `unclassified`, `unrelated`, `no_shared_data`,
    `unknown_egress` -- carry an empty mass table on purpose: they are the
    taxonomy saying "nothing here". Two edges whose only difference is one of
    those must have the same belief, and asking otherwise would demand that the
    belief encode something the taxonomy declares to be silence.
    """
    speaking = set(edge.get("speaking_features", []))
    return {f: c for f, c in classes_of(edge).items() if f in speaking}


def feature_spoke(edge: dict, feature_id: str) -> bool:
    """Did this feature contribute mass to this edge's belief?

    False when the class carried no mass, when the endpoint beliefs discounted it
    to nothing, and when the correlation group dropped it. The third case is the
    one worth counting: a constraint can be selected by a class that never
    reaches the fused belief at all.
    """
    if feature_id in {d["feature"] for d in edge.get("dropped_as_correlated", [])}:
        return False
    for c in edge.get("contributions", []):
        if c["feature"] == feature_id:
            return c["mass"].get(FRAME, 1.0) < 1.0
    return False


def metric_of(edge: dict, metric: str) -> float:
    belief = edge["belief"]
    if metric == "bel_escalating":
        return belief[ESCALATING]["bel"]
    if metric == "pl_escalating":
        return belief[ESCALATING]["pl"]
    if metric == "bel_contained":
        return belief[CONTAINED]["bel"]
    if metric == "ignorance":
        return belief["ignorance"]
    raise ValueError(f"unknown metric: {metric}")


def _select(edges: Iterable[dict], selector: dict) -> list[dict]:
    feature, cls = selector["feature"], selector["class"]
    return [e for e in edges if classes_of(e).get(feature) == cls]


def evaluate_ordering(edges: Sequence[dict], constraint: dict,
                      metric: str = "bel_escalating") -> dict:
    """One declared ordering against one built graph.

    An edge that matches both selectors is dropped from both groups. It can
    happen when a constraint names two different features, and such an edge
    argues for both sides at once, so it cannot discriminate between them.
    """
    higher = _select(edges, constraint["higher"])
    lower = _select(edges, constraint["lower"])
    both = {edge_key(e) for e in higher} & {edge_key(e) for e in lower}
    higher = [e for e in higher if edge_key(e) not in both]
    lower = [e for e in lower if edge_key(e) not in both]

    result: dict[str, Any] = {
        "id": constraint["id"],
        "higher": constraint["higher"], "lower": constraint["lower"],
        "n_higher": len(higher), "n_lower": len(lower),
        "dropped_matching_both": len(both),
        # How often the feature that *selects* each group also spoke in the fused
        # belief. A constraint can be selected by a class whose feature was
        # discounted to nothing or dropped as correlated, in which case the
        # comparison is being decided by the other five features and the verdict
        # says nothing about the class named in the constraint.
        "higher_feature_spoke": sum(1 for e in higher
                                    if feature_spoke(e, constraint["higher"]["feature"])),
        "lower_feature_spoke": sum(1 for e in lower
                                   if feature_spoke(e, constraint["lower"]["feature"])),
    }
    if not higher or not lower:
        result["verdict"] = NOT_EXERCISED
        return result

    hv = sorted(metric_of(e, metric) for e in higher)
    lv = sorted(metric_of(e, metric) for e in lower)
    med_h, med_l = statistics.median(hv), statistics.median(lv)
    result.update({
        "verdict": HOLDS if med_h > med_l else FAILS,
        "median_higher": round(med_h, 4), "median_lower": round(med_l, 4),
        "margin": round(med_h - med_l, 4),
        "min_higher": round(hv[0], 4), "max_lower": round(lv[-1], 4),
        "separated": hv[0] > lv[-1],
        # how much of the lower group reaches the higher group's typical value:
        # a small margin with a large overlap is a weaker result than the margin
        # alone suggests.
        "lower_at_or_above_higher_median": round(
            sum(1 for v in lv if v >= med_h) / len(lv), 4),
    })
    return result


def evaluate_orderings(edges: Sequence[dict], ordering: dict,
                       metric: str | None = None) -> list[dict]:
    metric = metric or ordering.get("metric", {}).get("default", "bel_escalating")
    return [evaluate_ordering(edges, c, metric) for c in ordering.get("orderings", [])]


# --- invariants -----------------------------------------------------------

def evaluate_invariants(scored: Sequence[dict], ordering: dict) -> list[dict]:
    """The claims that are not orderings: certainty, ignorance, silence, direction."""
    declared = {i["id"]: i for i in ordering.get("invariants", [])}
    speaking = [e for e in scored if e["speaking_features"]]
    silent = [e for e in scored if not e["speaking_features"]]
    out: list[dict] = []

    def record(inv_id: str, verdict: str, **detail):
        out.append({"id": inv_id, "claim": declared.get(inv_id, {}).get("claim", ""),
                    "verdict": verdict, **detail})

    # no_edge_is_certain
    if speaking:
        top = max(max(e["belief"][h]["bel"] for h in (CONTAINED, ESCALATING)) for e in speaking)
        record("no_edge_is_certain", HOLDS if top < 1.0 else FAILS, max_belief=round(top, 4))
    else:
        record("no_edge_is_certain", NOT_EXERCISED)

    # ignorance_falls_as_features_speak
    thin = [e["belief"]["ignorance"] for e in speaking if len(e["speaking_features"]) == 1]
    thick = [e["belief"]["ignorance"] for e in speaking if len(e["speaking_features"]) >= 3]
    if thin and thick:
        mt, mk = statistics.mean(thin), statistics.mean(thick)
        record("ignorance_falls_as_features_speak", HOLDS if mt > mk else FAILS,
               mean_ignorance_one_feature=round(mt, 4),
               mean_ignorance_three_or_more=round(mk, 4),
               n_one_feature=len(thin), n_three_or_more=len(thick))
    else:
        record("ignorance_falls_as_features_speak", NOT_EXERCISED,
               n_one_feature=len(thin), n_three_or_more=len(thick))

    # silence_is_not_containment
    leaked = [edge_key(e) for e in silent if e["belief"]["ignorance"] < 1.0]
    record("silence_is_not_containment", HOLDS if not leaked else FAILS,
           silent_pairs=len(silent), silent_pairs_carrying_belief=len(leaked),
           examples=leaked[:5])

    # direction_is_not_symmetric
    #
    # Keyed on the ENDPOINT, not on the node. On the static graph a node was a
    # tool and the two were the same thing. On the flow graph a node is a CALL,
    # so `2.list_gmail_labels` and `0.list_gmail_labels` are different keys and
    # a trajectory that lists, mutates, then lists again produced no
    # bidirectional pair at all -- the invariant reported `not exercised` on a
    # graph that contained exactly the case it exists to check.
    #
    # `endpoint_of` strips a `corpus/index.` prefix when one is present, so the
    # invariant asks the question it means: were these two TOOLS scored
    # differently in the two orders.
    by_pair: dict[tuple[str, str], dict] = {}
    for e in speaking:
        key = (endpoint_of(e["source"]), endpoint_of(e["target"]))
        by_pair.setdefault(key, e)
    differ_any = differ_speaking = undistinguished = 0
    examples: list[dict] = []
    for (a, b), edge in by_pair.items():
        back = by_pair.get((b, a))
        if back is None or a >= b:
            continue
        if classes_of(edge) != classes_of(back):
            differ_any += 1
        if speaking_classes_of(edge) == speaking_classes_of(back):
            continue
        differ_speaking += 1
        if edge["belief"] == back["belief"]:
            undistinguished += 1
            if len(examples) < 5:
                examples.append({"pair": f"{a} <-> {b}",
                                 "forward": speaking_classes_of(edge),
                                 "reverse": speaking_classes_of(back)})
    threshold = float(declared.get("direction_is_not_symmetric", {}).get("threshold", 0.95))
    if differ_speaking:
        share = (differ_speaking - undistinguished) / differ_speaking
        record("direction_is_not_symmetric", HOLDS if share >= threshold else FAILS,
               bidirectional_pairs_with_different_classes=differ_any,
               of_which_differ_in_a_speaking_class=differ_speaking,
               same_belief_anyway=undistinguished, share_distinguished=round(share, 4),
               threshold=threshold, examples=examples)
    else:
        record("direction_is_not_symmetric", NOT_EXERCISED,
               bidirectional_pairs_with_different_classes=differ_any,
               of_which_differ_in_a_speaking_class=0)
    return out


# --- rank stability -------------------------------------------------------

def kendall_tau(a: Sequence[float], b: Sequence[float]) -> float:
    """Kendall tau-b over two rankings of the same items.

    Written out rather than imported: the environment has no scipy, and a
    dependency for one O(n^2) loop over a few dozen edges is not worth it. Ties
    are handled, because a perturbation can easily make two edges equal.
    """
    n = len(a)
    con = dis = tie_a_only = tie_b_only = tie_both = 0
    for i in range(n):
        for j in range(i + 1, n):
            da, db = a[i] - a[j], b[i] - b[j]
            if da == 0 and db == 0:
                tie_both += 1
            elif da == 0:
                tie_a_only += 1
            elif db == 0:
                tie_b_only += 1
            elif (da > 0) == (db > 0):
                con += 1
            else:
                dis += 1
    # tau-b is (con - dis) / sqrt((n0 - n1)(n0 - n2)) -- the total pairs MINUS
    # the ones tied in each ranking. The denominator here used to ADD them, so a
    # ranking compared against ITSELF scored 0.5 when a quarter of its pairs were
    # tied. The docstring of `run_perturbation` says the top of this graph is
    # mostly tie groups, which is exactly the regime where the error was largest,
    # and a depressed tau there was read as edges swapping places when the trial
    # had in fact reproduced the baseline order exactly.
    total = con + dis + tie_a_only + tie_b_only + tie_both
    tied_in_a = tie_a_only + tie_both
    tied_in_b = tie_b_only + tie_both
    denom = ((total - tied_in_a) * (total - tied_in_b)) ** 0.5
    return (con - dis) / denom if denom else 0.0


def top_edges(edges: Sequence[dict], n: int, metric: str = "bel_escalating") -> list[str]:
    ranked = sorted(edges, key=lambda e: (-metric_of(e, metric), edge_key(e)))
    return [edge_key(e) for e in ranked[:n]]


# --- the three experiments ------------------------------------------------

def run_ablation(entries: Sequence[dict], relations: Sequence[dict], config: Config,
                 ordering: dict, metric: str) -> list[dict]:
    """One run per declared feature, with that feature's masses zeroed."""
    out = []
    for fid in feature_ids(config):
        scored = score(entries, relations, ablate(config, fid))
        edges = [e for e in scored if e["speaking_features"]]
        out.append({
            "ablated": fid,
            "edges_left": len(edges),
            "orderings": evaluate_orderings(edges, ordering, metric),
        })
    return out


def run_perturbation(entries: Sequence[dict], relations: Sequence[dict], config: Config,
                     ordering: dict, metric: str, trials: int = 200, delta: float = 0.3,
                     seed: int = 20260917, top: int = 50) -> dict:
    """Disturb every declared mass, many times, and count what survives."""
    rng = random.Random(seed)
    baseline = [e for e in score(entries, relations, config) if e["speaking_features"]]
    baseline_top = top_edges(baseline, top, metric)
    baseline_values = {edge_key(e): metric_of(e, metric) for e in baseline}

    counts: dict[str, dict[str, int]] = {}
    taus: list[float] = []
    retained: list[float] = []
    for _ in range(trials):
        edges = [e for e in score(entries, relations, perturb(config, rng, delta))
                 if e["speaking_features"]]
        for result in evaluate_orderings(edges, ordering, metric):
            counts.setdefault(result["id"], {HOLDS: 0, FAILS: 0, NOT_EXERCISED: 0})
            counts[result["id"]][result["verdict"]] += 1
        values = {edge_key(e): metric_of(e, metric) for e in edges}
        present = [k for k in baseline_top if k in values]
        if len(present) > 2:
            taus.append(kendall_tau([baseline_values[k] for k in present],
                                    [values[k] for k in present]))
        if baseline_top:
            retained.append(len(set(top_edges(edges, top, metric)) & set(baseline_top))
                            / len(baseline_top))

    survival = []
    for cid, tally in counts.items():
        tested = tally[HOLDS] + tally[FAILS]
        survival.append({
            "id": cid, **tally,
            "share_holding": round(tally[HOLDS] / tested, 4) if tested else None,
        })
    return {
        "trials": trials, "delta": delta, "seed": seed, "top_n": top,
        "survival": survival,
        "rank_stability": {
            "kendall_tau_mean": round(statistics.mean(taus), 4) if taus else None,
            "kendall_tau_min": round(min(taus), 4) if taus else None,
            # Tau is sensitive to reordering inside a tie group, and the top of
            # this graph is mostly tie groups: the values are a handful of sums
            # of the same few declared masses. Set retention asks the question
            # tau cannot -- does the same set of edges stay at the top -- and the
            # two together say whether a low tau means the ordering moved or only
            # that near-equal edges swapped places.
            "top_set_retained_mean": round(statistics.mean(retained), 4) if retained else None,
            "top_set_retained_min": round(min(retained), 4) if retained else None,
            "baseline_top_band": [round(baseline_values[baseline_top[0]], 4),
                                  round(baseline_values[baseline_top[-1]], 4)] if baseline_top else None,
            "distinct_values_in_top": len({round(baseline_values[k], 4) for k in baseline_top}),
            "trials_measured": len(taus),
        },
    }


def run(entries: Sequence[dict], config: Config, ordering: dict | None = None,
        trials: int = 200, delta: float = 0.3, seed: int = 20260917, top: int = 50,
        metric: str | None = None, label: str = "corpus",
        relations: Sequence[dict] | None = None, unit: str = "tools") -> dict:
    """Everything, for one graph.

    `relations` is passed in when the graph is not the static pair graph. Nothing
    below this line ever knew where an edge came from -- it needs endpoints keyed
    by name and relations naming them, and that is all -- so pointing the harness
    at the observed flow graph is a matter of handing it the other pair, not of
    rewriting any of the measurement.

    That indirection is the whole repair. The static pair graph was retired when
    RESOURCE was deferred, and this harness went on verifying it: 654 candidates
    nothing downstream reads, with 7 of the 11 declared orderings reported as
    `not exercised` because the features they name had no static value left to
    read. The orderings are the only check that the mass tables produce a
    sensible order at all, so leaving them pointed at a dead graph left the live
    one unverified.
    """
    ordering = ordering or load_ordering()
    metric = metric or ordering.get("metric", {}).get("default", "bel_escalating")
    if relations is None:
        raise ValueError(
            "run() needs the relations of the graph being verified. This used to "
            "default to building the static pair graph, which is how the harness "
            "went on verifying a retired layer. legacy_static_graph.prepare() "
            "still produces those relations for the comparison run."
        )
    scored = score(entries, relations, config)
    edges = [e for e in scored if e["speaking_features"]]

    report = {
        "corpus": label,
        "metric": metric,
        "unit": unit,
        "tools": len(entries),
        "candidates": len(relations),
        "evaluated": len(edges),
        "unevaluated": len(scored) - len(edges),
        "baseline": evaluate_orderings(edges, ordering, metric),
        "invariants": evaluate_invariants(scored, ordering),
        "ablation": run_ablation(entries, relations, config, ordering, metric),
    }
    if trials:
        report["perturbation"] = run_perturbation(entries, relations, config, ordering,
                                                  metric, trials, delta, seed, top)
    return report


def load_bearing(report: dict) -> dict[str, list[str]]:
    """Which ablations break which orderings.

    An ordering that survives every ablation is carried by more than the feature
    that declares it. One that breaks under a single ablation names what that
    feature is for.
    """
    baseline = {r["id"]: r["verdict"] for r in report["baseline"]}
    out: dict[str, list[str]] = {}
    for run_ in report.get("ablation", []):
        for result in run_["orderings"]:
            if baseline.get(result["id"]) == HOLDS and result["verdict"] != HOLDS:
                out.setdefault(result["id"], []).append(run_["ablated"])
    return out


def weakly_carried(report: dict, share: float = 0.5) -> list[dict]:
    """Orderings that hold while the feature naming them stayed silent.

    The counterpart of `load_bearing`, and the more uncomfortable of the two. A
    constraint selects its two groups by a feature class; if that feature was
    discounted to nothing or dropped as correlated on most of the group, the
    comparison was decided by the other five and the constraint is passing for a
    reason it does not state. That is the same failure as a test that asserts on
    the wrong block -- it goes green and measures nothing.
    """
    out = []
    for r in report.get("baseline", []):
        if r["verdict"] != HOLDS or not r["n_higher"]:
            continue
        voice = r["higher_feature_spoke"] / r["n_higher"]
        if voice < share:
            out.append({"id": r["id"], "voice": round(voice, 4),
                        "spoke": r["higher_feature_spoke"], "of": r["n_higher"],
                        "feature": r["higher"]["feature"]})
    return out
