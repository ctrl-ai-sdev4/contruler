"""Step D -- the relationship graph, rebuilt on what happened.

    static graph    every ordered pair the metadata allowed, 2033 of them
    flow graph      the pairs that actually occurred, linked by what one call
                    handed the next

A node here is a CALL, not a tool. The same tool invoked twice is two events
touching two different things, and a graph whose nodes are tools cannot say that.

WHY THE STATIC GRAPH COULD NOT SURVIVE

RESOURCE is deferred, and `resource_continuity` -- one of the six relation
features -- reads it. After the deferral the feature moved no mass on any of the
654 static edges, which the ablation guard reported as `ablating
resource_continuity changed nothing`. A graph anchored on an axis with no static
value is not anchored on anything.

The six features and their mass tables are untouched and are reused here. Only
the enumeration of pairs is replaced.

TWO REASONS TWO CALLS ARE LINKED

    CARRIES     an identifier the earlier call RETURNED is one the later call was
                GIVEN. An observed handover; nothing was inferred to say so.
    AVAILABLE   no identifier connects them, but what the earlier call returned is
                in the agent's context when the later call is composed.

AVAILABLE is not a weaker CARRIES, it is a different claim: opportunity rather
than transfer. It is also the only basis the leak case has. A mailbox read hands
its content to the agent and the send that follows carries no identifier from it
-- the content went through the agent, which is the path a handover-only graph
cannot see.

The basis is reported BESIDE the interval and never folded into it. The interval
is computed from the six features and nothing else, so what step 6 verified keeps
meaning what it meant, and combining the two is the final-weight stage's job.
"""

from __future__ import annotations

from typing import Any, Sequence

from .edge import CONTAINED, ESCALATING
from .loader import Config
from .trajectory import _edge, _classes, _reliability, effective_profile

CARRIES = "CARRIES"
AVAILABLE = "AVAILABLE"


def _flow(config: Config) -> dict:
    return config.taxonomy.get("runtime", {}).get("flow_graph", {})


def input_identities(observation: dict) -> set[str]:
    """The identifier VALUES this call was given at entity positions."""
    return {e["value"] for e in
            (observation.get("observed", {}).get("actual_resource_identity") or [])}


def returned_identities(result: dict | None) -> set[str]:
    """The identifier values this call's result made available.

    A lower bound. Results truncate long identifier lists and do not label every
    identifier they mention, so a pair with a real handover that no shape
    recovered is reported AVAILABLE rather than CARRIES. The graph understates
    handovers; it never overstates them.
    """
    if not result:
        return set()
    return {e["value"] for e in (result.get("returned_identity") or [])}


def basis(earlier: dict, later: dict) -> tuple[str, list[str]]:
    """Why these two calls are linked, and on which identifiers.

    Both arguments are STEPS -- `{"observation": ..., "result": ...}`. Passing the
    step where the observation belongs is a silent failure rather than a loud one:
    `input_identities` finds no `observed` key, returns the empty set, and every
    pair in every trajectory reports AVAILABLE forever. It did, until a worked
    example whose handover was obvious said 0 carries.
    """
    # 2026-11-04: an equal string is CARRIES only when the earlier report and
    # this argument are established to be the same target
    # (`profiler.identity_link`). An undetermined match is AVAILABLE: the path
    # exists, and the handover was not seen.
    from .identity_link import link, records_of

    observation = earlier.get("observation") or {}
    records: dict[str, list[dict]] = {}
    for record in records_of(earlier.get("result"), observation, produced_at=0,
                             by_tool=observation.get("tool") or "", by_server=None):
        records.setdefault(record["value"], []).append(record)
    shared = sorted(link(records, later["observation"])["established"])
    if shared:
        return CARRIES, shared
    return AVAILABLE, []


def node(index: int, step: dict) -> dict:
    observation = step["observation"]
    return {
        "index": index,
        "tool": observation["tool"],
        "touched": sorted(input_identities(observation)),
        "returned": sorted(returned_identities(step.get("result"))),
        "returned_cardinality": (step.get("result") or {}).get("returned_cardinality", 0),
    }


def endpoint_profile(profile: dict, step: dict, config: Config) -> dict:
    """The call's profile, refined by its arguments AND by what it returned.

    Step C has been reading results since it was built and nothing used them.
    That showed up the moment the verification harness was pointed at this graph:
    the leak edge scored `acquired_data_meets_external_egress` (0.6) rather than
    `sensitive_data_meets_external_egress` (0.8), because the data the two
    endpoints shared was COMMUNICATION alone -- rated 0.4, under the SENSITIVE
    floor. PERSONAL was on the send, whose `to` is an address, and not on the
    read, whose arguments are a message id. The read's RESULT is full of
    addresses.

    What makes a read dangerous to follow with a send is what the read handed
    back. Scoring the pair on arguments alone scores the request, not the
    transfer.

    At the live gate the call being judged has not run and has no result; only
    the calls before it do. That asymmetry needs no special case -- a node folds
    in a result when it has one.
    """
    result = step.get("result")
    if not result:
        return effective_profile(profile, step["observation"], config)

    observation = dict(step["observation"])
    observed = dict(observation.get("observed") or {})
    returned = result.get("returned_data") or []
    if returned:
        current = observed.get("actual_data") or []
        observed["actual_data"] = list(current) + [d for d in returned if d not in current]
    identity = result.get("returned_identity") or []
    if identity:
        held = observed.get("actual_resource_identity") or []
        seen = {e["value"] for e in held}
        observed["actual_resource_identity"] = held + [
            {"parameter": e.get("label") or "(returned)", "entity": e.get("label"),
             "value": e["value"]}
            for e in identity if e["value"] not in seen]
    # The result's typed readings join the call's own. A read's RESULT is what
    # makes the pair worth scoring at all -- that is why the fold exists -- and
    # folding the categories while dropping the types that qualify them would
    # hand the sensitivity reader a category with no way to resolve it.
    returned_evidence = result.get("sensitivity_evidence") or []
    if returned_evidence:
        own = list(observation.get("sensitivity_evidence") or [])
        seen = {(e.get("category"), e.get("type"), e.get("where"), e.get("shape"))
                for e in own}
        observation["sensitivity_evidence"] = own + [
            e for e in returned_evidence
            if (e.get("category"), e.get("type"), e.get("where"), e.get("shape")) not in seen]

    observation["observed"] = observed
    return effective_profile(profile, observation, config)


def endpoints_and_relations(steps: Sequence[dict], profiles: dict,
                            config: Config) -> tuple[list[dict], list[dict]]:
    """Per-call endpoints and the relation features for every pair that links.

    Split out from `build` for the same reason `verify.prepare` is split from
    `verify.score`: none of this depends on a mass table, so an ablation or a
    perturbation trial re-runs only the edge stage. It is also what lets the
    verification harness point at THIS graph instead of the retired static one --
    the harness only ever needed endpoints keyed by name plus relations naming
    them, and a call index makes the key unique when the same tool is invoked
    twice.
    """
    from .relation import analyze_relation

    keys = [f"{i}.{step['observation']['tool']}" for i, step in enumerate(steps)]
    folded = [endpoint_profile(profiles[step["observation"]["tool"]], step, config)
              for step in steps]
    # The evidence rides beside static_profile, so an entry built from
    # static_profile alone loses every type and sends the sensitivity reader
    # back to the category baselines. Same reason as Gateway._edge.
    entries = [{"tool": keys[i], "static_profile": one["static_profile"],
                "sensitivity_evidence": one.get("sensitivity_evidence") or []}
               for i, one in enumerate(folded)]
    by_key = {e["tool"]: e for e in entries}

    relations = []
    for j in range(1, len(steps)):
        for i in range(j):
            earlier, later = steps[i], steps[j]
            kind, shared = basis(earlier, later)
            if kind == AVAILABLE and not returned_identities(earlier.get("result")):
                continue
            relations.append({
                "source": keys[i], "target": keys[j], "qualifiers": [],
                "basis": kind, "shared_identities": shared, "consecutive": j == i + 1,
                "features": analyze_relation(by_key[keys[i]], by_key[keys[j]], config),
            })
    return entries, relations


def build(steps: Sequence[dict], profiles: dict, config: Config) -> dict:
    """Every ordered pair of calls that actually happened, scored.

    Every later call is paired with every earlier one, because what an earlier
    call returned really is available to all of them. That is bounded by the
    length of the sequence, not by the size of the tool list -- which is the
    other half of why the static graph's 2033 pairs were the wrong object.
    """
    holdings: set[str] = set()
    nodes = []
    for i, step in enumerate(steps):
        nodes.append({**node(i, step), "holding_before": sorted(holdings)})
        holdings |= returned_identities(step.get("result"))

    from .edge import build_edges

    entries, relations = endpoints_and_relations(steps, profiles, config)
    edges = []
    for relation, scored in zip(relations, build_edges(entries, relations, config)):
        i = int(relation["source"].split(".", 1)[0])
        j = int(relation["target"].split(".", 1)[0])
        edges.append({
            "from": {"index": i, "tool": steps[i]["observation"]["tool"]},
            "to": {"index": j, "tool": steps[j]["observation"]["tool"]},
            "basis": relation["basis"],
            "shared_identities": relation["shared_identities"],
            "consecutive": relation["consecutive"],
            "belief": scored["belief"],
            "features": _classes(scored),
            "reliability": _reliability(scored),
        })

    widened = [e for e in edges
               if e["belief"][ESCALATING]["bel"] > e["belief"][CONTAINED]["bel"]]
    return {
        "layer": "flow",
        "frame": [CONTAINED, ESCALATING],
        "basis_note": _flow(config).get("link_basis", {}).get("reported_beside", ""),
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "calls": len(steps),
            "edges": len(edges),
            CARRIES: sum(1 for e in edges if e["basis"] == CARRIES),
            AVAILABLE: sum(1 for e in edges if e["basis"] == AVAILABLE),
            "widened": len(widened),
        },
        "limitations": dict(_flow(config).get("known_limitation", {})),
    }
