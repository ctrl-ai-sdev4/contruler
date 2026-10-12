"""The canonical 01..13, each a PROJECTION of one evaluation run.

NOTHING HERE COMPUTES A SECURITY VALUE. Every number, verdict, belief, finding
and projection below was produced by the public Evaluation Core and is carried
through verbatim. These functions select, group and name; where the Core does
not produce something an artifact asks for, the field says NOT_AVAILABLE and
why, and no value is derived to fill the hole.

WHY ONE MODULE AND NOT THIRTEEN SCRIPTS. Thirteen scripts that each drove the
Core would be thirteen chances to drive it slightly differently, and a reader
comparing two artifacts could not tell a real difference from a harness one.
`evaluation_core_collector.collect()` runs once; these are views over it.

Every return value passes through `decision_boundary.scrub` before it leaves,
so a Decision value cannot reach an artifact even if one were added here by
mistake. The legacy `attempted[].verdict` / `enforcement_state` nulls are
dropped there rather than carried as null.
"""

from __future__ import annotations

from typing import Any

from .canonical_io import ARTIFACT_TITLES, SEMANTIC_NOTES
from .decision_boundary import scrub
from .evaluation_core_collector import (CallEvaluation, EvaluationRun,
                                        ScenarioEvaluationBundle)

NOT_AVAILABLE = "NOT_AVAILABLE"


# ----------------------------------------------------------------- envelope
def _envelope(number: int, run: EvaluationRun, *notes: str) -> dict:
    return {
        "artifact": f"{number:02d}",
        "title": ARTIFACT_TITLES[number],
        "produced_by": {
            "core": "ARSF public Evaluation Core",
            "core_root": run.core_root,
            "api": run.api,
            "server": run.server,
            "mode": run.mode,
            "catalogue_size": run.tool_count,
        },
        "semantics": {k: SEMANTIC_NOTES[k] for k in notes if k in SEMANTIC_NOTES},
    }


def _bundles(run: EvaluationRun, scenario: str | None) -> list[ScenarioEvaluationBundle]:
    return [run.bundle(scenario)] if scenario else list(run.bundles)


def _calls(bundle: ScenarioEvaluationBundle, call: int | None) -> list[CallEvaluation]:
    return [bundle.call(call)] if call is not None else list(bundle.calls)


def _belief_interpretation(run: EvaluationRun) -> dict:
    """The Core's own words, read from a profile rather than restated here."""
    for profile in run.static_profiles:
        if profile.get("belief_interpretation"):
            return profile["belief_interpretation"]
    return {"status": NOT_AVAILABLE,
            "reason": "no static profile was produced in this run"}


# ------------------------------------------------- 01 static capability
def artifact_01(run: EvaluationRun, **_) -> dict:
    """The eight static axes for the representative Gmail tools."""
    out = _envelope(1, run, "UNKNOWN != SAFE", "Bel / Pl != risk probability",
                    "EVIDENCE != INFERENCE != DECISION")
    out["read"] = ("What each tool's own metadata says it COULD do. This is "
                   "not an observation of anything and not a finding: no call "
                   "has been made at this point.")
    out["belief_interpretation"] = _belief_interpretation(run)
    out["tools"] = [{
        "tool": p["tool"],
        "server": p["server"],
        "identity": p["identity"],
        "facet": p.get("facet", ""),
        "fill_state": p["fill_state"],
        "relationships_declared": p.get("relationships_declared"),
        "axes": {axis: {
            "value": detail.get("value"),
            "possible": detail.get("possible"),
            "resolution": detail.get("resolution"),
            "fill_state": detail.get("fill_state"),
            "ignorance": detail.get("ignorance"),
            "belief": detail.get("belief"),
            "evidence_sources": detail.get("evidence_sources"),
            "status": detail.get("status"),
            "reason": detail.get("reason"),
        } for axis, detail in p["axes"].items()},
    } for p in run.static_profiles]
    out["axis_order"] = ["ACTION", "RESOURCE", "DATA", "SCOPE", "SIDE_EFFECT",
                         "EGRESS", "PRIVILEGE", "IMPACT"]
    return scrub(out)


# ---------------------------------------------------- 02 scenario definition
def artifact_02(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(2, run, "attempted != executed")
    out["read"] = ("Which trajectories are replayed and what is in them. Every "
                   "call, argument and simulated result below is read from the "
                   "Evaluation Core's own examples/scenarios/ file named in "
                   "`source_file`. This layer invents none of them.")
    out["scenarios"] = [{
        "scenario_id": b.scenario_id,
        "core_scenario": b.core_scenario,
        "title": b.title,
        "role": b.role,
        "purpose": b.purpose,
        "description": b.description,
        "source_file": b.source_file,
        "server": b.server,
        "data_source": b.data_source,
        "note": b.note,
        "call_count": len(b.calls),
        "calls": [{
            "order": c.order,
            "tool": c.tool,
            "arguments": c.arguments,
            "synthetic_result": c.declared_result,
            "execution_status": c.declared_execution,
            "read": "`execution_status` is what the fixture records the world "
                    "did. It is not derived from whether a result is present.",
        } for c in b.calls],
    } for b in _bundles(run, scenario)]
    return scrub(out)


# -------------------------------------------------- 03 scenario replay result
def artifact_03(run: EvaluationRun, *, scenario: str | None = None,
                call: int | None = None, **_) -> dict:
    out = _envelope(3, run, "attempted != executed",
                    "EVIDENCE != INFERENCE != DECISION")
    out["read"] = ("Each call's PRE-EXECUTION evaluation and the POST-EXECUTION "
                   "transition it resolved into, in order. The two are listed "
                   "apart because they happen at two different times and the "
                   "first cannot see the second.")
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        out["scenarios"].append({
            "scenario_id": b.scenario_id,
            "title": b.title,
            "call_count": len(b.calls),
            "calls": [{
                "label": f"CALL {c.order}",
                "order": c.order,
                "tool": c.tool,
                "server": c.pre["server"],
                "arguments_supplied": c.pre["runtime_observation"]["arguments_supplied"],
                "evaluation_stage": {
                    "stage": c.pre["stage"],
                    "call_index": c.pre["call_index"],
                    "state_read": f"S({c.state_before['state_index']})",
                    "containment": c.pre["containment"],
                    "destination_observed": c.pre["destination_observed"],
                    "invariant_outcomes": [
                        {"id": f["id"], "outcome": f["outcome"]}
                        for f in c.pre["security_invariant"]["findings"]],
                    "reach_authorization": (c.pre["reach"].get("candidate") or {})
                                           .get("authorization"),
                    "policy_evaluation_input_fields":
                        len(c.pre["policy_evaluation_input"]["fields"]),
                },
                "post_execution_transition": {
                    "stage": c.post["stage"],
                    "execution": c.post["execution"],
                    "result": c.post["result"],
                    "returned_identities": c.post["returned_identities"],
                    "state": f"S({c.state_before['state_index']})"
                             f" -> S({c.state_after['state_index']})",
                    "state_advanced_as_executed_fact":
                        c.post["state_advanced_as_executed_fact"],
                    "newly_held": c.post["newly_held"],
                },
            } for c in _calls(b, call)],
            "relationship_summary": b.relationships.get("summary"),
            "final_state_index": (b.final_state or {}).get("state_index"),
        })
    return scrub(out)


# --------------------------------------------------- 04 call evaluation detail
def artifact_04(run: EvaluationRun, *, scenario: str | None = None,
                call: int | None = None, **_) -> dict:
    out = _envelope(4, run, "EVIDENCE != INFERENCE != DECISION",
                    "REACH != VERDICT", "CARRIES != payload flow",
                    "Invariant Outcome != Decision", "UNKNOWN != SAFE")
    out["read"] = ("The ten evaluation layers for one call, in the order the "
                   "Core produced them. The tenth, PolicyEvaluationInput, is "
                   "where this repository stops.")
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        out["scenarios"].append({
            "scenario_id": b.scenario_id,
            "title": b.title,
            "calls": [{
                "label": f"CALL {c.order}",
                "order": c.order,
                "tool": c.tool,
                "server": c.pre["server"],
                "identity": c.pre["identity"],
                "01_static_capability_reference": c.pre["static_capability"],
                "02_runtime_observation": c.pre["runtime_observation"],
                "03_containment": c.pre["containment"],
                "04_runtime_state_s_t": c.pre["runtime_state"],
                "05_relationship": c.pre["relationship"],
                "06_evidence": {
                    "observation_belief": c.pre["runtime_observation"].get("belief"),
                    "observation_evidence_sources":
                        c.pre["runtime_observation"].get("evidence_sources"),
                    "sensitivity_evidence":
                        c.pre["runtime_observation"].get("sensitivity_evidence"),
                    "unfilled": c.pre["runtime_observation"].get("unfilled"),
                    "undetermined_fields": c.pre["policy_evaluation_input"]["undetermined"],
                },
                "07_provenance": c.pre["provenance"],
                "08_security_invariant": c.pre["security_invariant"],
                "09_reach": c.pre["reach"],
                "10_policy_evaluation_input": c.pre["policy_evaluation_input"],
                "post_execution": {
                    "execution": c.post["execution"],
                    "result": c.post["result"],
                    "returned_identities": c.post["returned_identities"],
                    "runtime_state": c.post["runtime_state"],
                    "state_advanced_as_executed_fact":
                        c.post["state_advanced_as_executed_fact"],
                    "newly_held": c.post["newly_held"],
                },
            } for c in _calls(b, call)],
        })
    return scrub(out)


# -------------------------------------------------- 05 runtime state timeline
def artifact_05(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(5, run, "attempted != executed", "UNKNOWN != SAFE")
    out["read"] = ("S(0) -> S(1) -> ... Each step names the call that produced "
                   "it and whether that call EXECUTED. Only an executed call "
                   "teaches the state a capability or hands it an identity; an "
                   "attempt that did not run still advances the index.")
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        timeline = []
        if b.calls:
            first = b.calls[0].state_before
            timeline.append({
                "state": f"S({first['state_index']})",
                "state_index": first["state_index"],
                "produced_by": "the start of the trajectory",
                "attempted": first["attempted"],
                "executed_tools": first["executed_tools"],
                "held_identities": first["held_identities"],
                "c_current": first["current_capability_axes"],
                "observed_capability_slots": first["observed_capability_slots"],
            })
        for c in b.calls:
            after = c.state_after
            timeline.append({
                "state": f"S({after['state_index']})",
                "state_index": after["state_index"],
                "produced_by": {"call": f"CALL {c.order}", "tool": c.tool,
                                "execution": c.post["execution"]["label"]},
                "transition": f"S({c.state_before['state_index']})"
                              f" -> S({after['state_index']})",
                "state_advanced_as_executed_fact":
                    c.post["state_advanced_as_executed_fact"],
                "attempted": after["attempted"],
                "attempted_count": len(after["attempted"]),
                "executed_tools": after["executed_tools"],
                "executed_count": len(after["executed_tools"]),
                "held_identities": after["held_identities"],
                "newly_held": c.post["newly_held"],
                "c_current": after["current_capability_axes"],
                "observed_capability_slots": after["observed_capability_slots"],
                "before": c.state_before,
                "after": after,
            })
        out["scenarios"].append({
            "scenario_id": b.scenario_id, "title": b.title,
            "state_count": len(timeline), "timeline": timeline})
    return scrub(out)


# -------------------------------------------------------- 06 relationship
_SIX_FEATURES = ("action_transition", "resource_continuity", "data_transition",
                 "side_effect_change", "privilege_change", "egress_change")


def artifact_06(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(6, run, "EVIDENCE != INFERENCE != DECISION",
                    "Bel / Pl != risk probability", "CARRIES != payload flow")
    out["read"] = ("An edge is a property of an ORDERED PAIR of calls, never of "
                   "one call. The six features below are the relation features "
                   "ARSF scores; each value IS the class that feature reached.")
    out["feature_ids"] = list(_SIX_FEATURES)
    out["belief_interpretation"] = _belief_interpretation(run)
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        spoke = {c.order: c.pre["relationship"].get("edge_spoke")
                 for c in b.calls}
        graph = b.relationships
        edges = []
        for e in graph.get("edges", []):
            features = e.get("features") or {}
            to_index = (e.get("to") or {}).get("index")
            edges.append({
                "from": e.get("from"),
                "to": e.get("to"),
                "consecutive": e.get("consecutive"),
                "basis": e.get("basis"),
                "shared_identities": e.get("shared_identities"),
                "belief": e.get("belief"),
                "reliability": e.get("reliability"),
                "features": {f: features.get(f) for f in _SIX_FEATURES},
                "classes": {f: features.get(f) for f in _SIX_FEATURES},
                "other_features": {k: v for k, v in features.items()
                                   if k not in _SIX_FEATURES} or None,
                "speaking_features": spoke.get(to_index) if e.get("consecutive") else None,
                "speaking_features_read":
                    "the features that carried a non-vacuous mass for the "
                    "CONSECUTIVE pair ending at this call. ARSF reports it per "
                    "call, so it is present only for a consecutive edge.",
                "contributions": {
                    "status": NOT_AVAILABLE,
                    "reason": "profiler.edge.edge_belief computes a per-feature "
                              "mass, and the public Evaluation Core does not "
                              "publish it on either `relationships()` or "
                              "`evaluate_call()`. Reaching into a private "
                              "member to recover it would make this layer a "
                              "second implementation, so the absence is "
                              "reported instead of being worked around.",
                },
            })
        out["scenarios"].append({
            "scenario_id": b.scenario_id, "title": b.title,
            "source": graph.get("source"),
            "frame": graph.get("frame"),
            "summary": graph.get("summary"),
            "nodes": graph.get("nodes"),
            "edges": edges,
            "limitations": graph.get("limitations"),
        })
    return scrub(out)


# ------------------------------------------------------------- 07 evidence
def artifact_07(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(7, run, "Bel / Pl != risk probability", "UNKNOWN != SAFE",
                    "EVIDENCE != INFERENCE != DECISION")
    out["read"] = ("Bel, Pl and ignorance as ARSF produced them, over the frame "
                   "each belief is stated on. THIS IS NOT A COUNT OF EVIDENCE "
                   "SOURCES: every entry below carries the mass itself, the "
                   "state it is in, and what it rests on.")
    out["belief_interpretation"] = _belief_interpretation(run)
    out["frames"] = {
        "static_axis": "per axis, a mass over that axis's own categories, with "
                       "the ignorance left over",
        "runtime_observation": "the same, over what the call was observed to touch",
        "edge": ["CONTAINED", "ESCALATING"],
    }

    out["static_axis_belief"] = [{
        "tool": p["tool"],
        "axes": {axis: {
            "fill_state": d.get("fill_state"),
            "ignorance": d.get("ignorance"),
            "state": d.get("fill_state") or d.get("status") or "NO_EVIDENCE",
            "categories": {
                name: {"bel": m.get("bel"), "pl": m.get("pl"),
                       "ignorance": m.get("ignorance"),
                       "source": m.get("sources"),
                       "why": "Dempster-Shafer mass from the named evidence "
                              "sources; not a probability of harm"}
                for name, m in (d.get("belief") or {}).items()},
            "evidence_sources": d.get("evidence_sources"),
        } for axis, d in p["axes"].items() if d.get("belief")},
    } for p in run.static_profiles]

    out["scenarios"] = []
    for b in _bundles(run, scenario):
        graph = b.relationships
        out["scenarios"].append({
            "scenario_id": b.scenario_id,
            "title": b.title,
            "runtime_observation_belief": [{
                "call": f"CALL {c.order}", "tool": c.tool,
                "belief": c.pre["runtime_observation"].get("belief"),
                "evidence_sources": c.pre["runtime_observation"].get("evidence_sources"),
                "sensitivity_evidence":
                    c.pre["runtime_observation"].get("sensitivity_evidence"),
                "state": "OBSERVED",
                "why": "read from the arguments this call actually supplied",
            } for c in b.calls],
            "edge_belief": [{
                "from": e.get("from"), "to": e.get("to"),
                "frame": graph.get("frame"),
                "bel_contained": ((e.get("belief") or {}).get("CONTAINED") or {}).get("bel"),
                "pl_contained": ((e.get("belief") or {}).get("CONTAINED") or {}).get("pl"),
                "bel_escalating": ((e.get("belief") or {}).get("ESCALATING") or {}).get("bel"),
                "pl_escalating": ((e.get("belief") or {}).get("ESCALATING") or {}).get("pl"),
                "ignorance": (e.get("belief") or {}).get("ignorance"),
                "state": "INFERRED",
                "source": "profiler.edge.edge_belief, fused from the relation features",
                "why": f"basis {e.get('basis')}; "
                       f"shared {e.get('shared_identities')}",
            } for e in graph.get("edges", [])],
            "undetermined_fields": [{
                "call": f"CALL {c.order}", "tool": c.tool,
                "fields": c.pre["policy_evaluation_input"]["undetermined"],
                "read": "fields a Policy evaluation could read whose evidence "
                        "state leaves them unsettled. Not a clean result.",
            } for c in b.calls],
        })
    return scrub(out)


# ------------------------------------------------- 08 provenance / CARRIES
def artifact_08(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(8, run, "CARRIES != payload flow", "UNKNOWN != SAFE",
                    "attempted != executed")
    out["read"] = ("Identity-level provenance. CARRIES is an identifier an "
                   "earlier result returned appearing as an argument of this "
                   "call. It is NOT a payload-level content transfer: no stage "
                   "in ARSF retains a payload, so no stage can witness one.")
    out["level"] = "IDENTITY"
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        rows = []
        for c in b.calls:
            prov = c.pre["provenance"]
            findings = c.pre["security_invariant"]["findings"]
            traced = sorted({f.get("traced_data_flow", "UNKNOWN") for f in findings}) \
                if findings else ["UNKNOWN"]
            same_datum = sorted({f.get("same_datum_correlation") for f in findings
                                 if f.get("same_datum_correlation")}) or [NOT_AVAILABLE]
            rows.append({
                "call": f"CALL {c.order}", "order": c.order, "tool": c.tool,
                "execution": c.post["execution"]["label"],
                "input_identities": prov.get("input_identities"),
                "returned_identities": c.post["returned_identities"],
                "held_identities_before": c.state_before["held_identities"],
                "held_identities_after": c.state_after["held_identities"],
                "consumed": prov.get("carries"),
                "consumed_read": "the identities this call was GIVEN that an "
                                 "earlier result produced. ARSF computes it as "
                                 "RuntimeState.consumed_by(observation).",
                "produced": c.post["returned_identities"],
                "produced_read": "the identities this call's result returned. "
                                 "Empty when the call did not execute.",
                "carries": prov.get("carries"),
                "same_datum_correlation": same_datum,
                "recurrences": prov.get("recurrences"),
                "recurrences_read": "a token seen again is NOT a handover; "
                                    "CARRIES and RECURRENCE are reported apart.",
                "traced_data_flow": traced,
                "traced_data_flow_read":
                    "UNKNOWN is the Core's own answer and is carried verbatim. "
                    "It is never promoted from an identity-level correlation, "
                    "and it never borrows R5's answer.",
            })
        out["scenarios"].append({
            "scenario_id": b.scenario_id, "title": b.title,
            "calls": rows,
            "edge_basis": [{"from": e.get("from"), "to": e.get("to"),
                            "basis": e.get("basis"),
                            "shared_identities": e.get("shared_identities")}
                           for e in b.relationships.get("edges", [])],
            "limitations": (b.relationships.get("limitations") or {}),
        })
    return scrub(out)


# ------------------------------------------------------ 09 invariant matrix
_REQUIREMENTS = ("R1_sensitivity", "R2_observed_flow", "R3_external_destination",
                 "R4_evidence_state", "R5_same_datum")


def artifact_09(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(9, run, "Invariant Outcome != Decision", "UNKNOWN != SAFE",
                    "EVIDENCE != INFERENCE != DECISION")
    out["read"] = ("Whether the evidence now held satisfies, violates or leaves "
                   "undetermined a DECLARED condition. An outcome is not a "
                   "decision: VIOLATED is not BLOCK and NOT_VIOLATED is not "
                   "ALLOW -- and NOT_VIOLATED is not SAFE either.")
    out["requirement_ids"] = list(_REQUIREMENTS)
    out["requirement_states"] = ["MET", "UNMET", "UNKNOWN", "NOT_APPLICABLE"]
    out["outcomes"] = ["VIOLATED", "NOT_VIOLATED", "INDETERMINATE", "NOT_APPLICABLE"]
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        rows = []
        for c in b.calls:
            for f in c.pre["security_invariant"]["findings"]:
                reqs = f.get("requirements") or {}
                rows.append({
                    "call": f"CALL {c.order}", "order": c.order, "tool": c.tool,
                    "invariant_id": f.get("id"),
                    "name": f.get("name"),
                    "bar": f.get("bar"),
                    "requirements": {
                        r: {
                            "state": (reqs.get(r) or {}).get("state", "UNKNOWN"),
                            "reason": (reqs.get(r) or {}).get("read"),
                            "evidence": {k: v for k, v in (reqs.get(r) or {}).items()
                                         if k not in ("state", "read")} or None,
                        } for r in _REQUIREMENTS},
                    "first_unmet": f.get("first_unmet"),
                    "outcome": f.get("outcome"),
                    "finding_kind": f.get("finding_kind"),
                    "same_datum_correlation": f.get("same_datum_correlation"),
                    "traced_data_flow": f.get("traced_data_flow"),
                    "traced_data_flow_read": f.get("traced_data_flow_read"),
                    "r1_window": f.get("r1_window"),
                    "r2_window": f.get("r2_window"),
                    "egress_semantics": f.get("egress_semantics"),
                    "reason": f.get("read"),
                })
        tally: dict[str, int] = {}
        for r in rows:
            tally[r["outcome"]] = tally.get(r["outcome"], 0) + 1
        out["scenarios"].append({
            "scenario_id": b.scenario_id, "title": b.title,
            "findings": rows, "outcome_tally": tally,
            "read": "a tally counts findings. It is not a score and nothing "
                    "ranks one scenario against another on it."})
    return scrub(out)


# ------------------------------------------------------ 10 reach / projection
def artifact_10(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(10, run, "REACH != VERDICT",
                    "CAPABILITY_EXPANSION != SECURITY_VIOLATION", "UNKNOWN != SAFE")
    out["read"] = ("REACH IS NOT A VERDICT. It describes where a candidate "
                   "would sit relative to C_base. C_projected being larger than "
                   "C_current is a DESCRIPTION of what a tool would add, not a "
                   "finding, and UNKNOWN_AUTHORIZATION is neither a refusal nor "
                   "a permission.")
    out["c_base"] = run.boundary
    out["authorization_states"] = ["WITHIN_AUTHORIZED_BOUNDARY",
                                   "OUTSIDE_AUTHORIZED_BOUNDARY",
                                   "UNKNOWN_AUTHORIZATION"]
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        rows = []
        for c in b.calls:
            reach = c.pre["reach"]
            cand = reach.get("candidate") or {}
            ev = cand.get("evidence") or {}
            current = reach.get("c_current") or {}
            projected = reach.get("c_projected") or {}
            axes = sorted(set(current) | set(projected))
            rows.append({
                "call": f"CALL {c.order}", "order": c.order, "tool": c.tool,
                "taken": reach.get("taken"),
                "c_current": current,
                "c_projected": projected,
                "would_add": reach.get("would_add"),
                "diff": {axis: {
                    "current": current.get(axis) or [],
                    "projected": projected.get(axis) or [],
                    "added": sorted(set(projected.get(axis) or [])
                                    - set(current.get(axis) or [])),
                } for axis in axes},
                "authorization": {
                    "relation": cand.get("authorization"),
                    "reason": cand.get("reason"),
                    "tool_allowlisted": ev.get("tool_allowlisted"),
                    "outside_from_candidate": ev.get("outside_from_candidate"),
                    "outside_from_state": ev.get("outside_from_state"),
                    "unverifiable_axes": ev.get("unverifiable_axes"),
                    "read": "'this candidate would take you outside' and 'you "
                            "are already outside' are different sentences and "
                            "are reported apart, never summed.",
                },
                "unknown_dimensions": ev.get("unknown_dimensions"),
                "unknown_dimensions_read":
                    "axes whose answer rests on no evidence. NOT allowed by "
                    "default and NOT refused by default.",
                "reach_state": cand.get("reach_state"),
                "exposed": cand.get("exposed"),
                "selection": reach.get("selection"),
                "counts": reach.get("counts"),
                "transition": cand.get("transition"),
            })
        out["scenarios"].append({"scenario_id": b.scenario_id,
                                 "title": b.title, "calls": rows})
    return scrub(out)


# ----------------------------------------------------- 11 trajectory comparison
_COMPARED = ("final_tool", "arguments", "previous_call", "state", "carries",
             "relationship", "belief", "same_datum", "invariant", "reach",
             "containment")


def artifact_11(run: EvaluationRun, **_) -> dict:
    out = _envelope(11, run, "UNKNOWN != SAFE", "REACH != VERDICT",
                    "Invariant Outcome != Decision",
                    "CAPABILITY_EXPANSION != SECURITY_VIOLATION")
    out["read"] = ("Two trajectories, side by side, UNGRADED. Nothing below "
                   "says one is safer than the other. NOT_VIOLATED is not SAFE "
                   "and is never written as such.")
    out["compared"] = list(_COMPARED)
    out["pairs"] = []
    for pair in run.config.get("comparison_pairs", []):
        try:
            left, right = run.bundle(pair["left"]), run.bundle(pair["right"])
        except KeyError as exc:
            out["pairs"].append({"id": pair.get("id"), "status": NOT_AVAILABLE,
                                 "reason": str(exc)})
            continue
        sides = {}
        for side, b in (("left", left), ("right", right)):
            last = b.calls[-1]
            prev = b.calls[-2] if len(b.calls) > 1 else None
            findings = last.pre["security_invariant"]["findings"]
            cand = last.pre["reach"].get("candidate") or {}
            edges = b.relationships.get("edges", [])
            consecutive = [e for e in edges
                           if (e.get("to") or {}).get("index") == last.order
                           and e.get("consecutive")]
            sides[side] = {
                "scenario_id": b.scenario_id,
                "title": b.title,
                "call_count": len(b.calls),
                "final_tool": last.tool,
                "arguments": last.arguments,
                "previous_call": None if prev is None else {
                    "order": prev.order, "tool": prev.tool,
                    "execution": prev.post["execution"]["label"]},
                "state": {
                    "state_read": f"S({last.state_before['state_index']})",
                    "held_identities": last.state_before["held_identities"],
                    "executed_tools": last.state_before["executed_tools"],
                    "c_current": last.state_before["current_capability_axes"]},
                "carries": last.pre["provenance"].get("carries"),
                "relationship": [{
                    "from": e.get("from"), "basis": e.get("basis"),
                    "features": {f: (e.get("features") or {}).get(f)
                                 for f in _SIX_FEATURES},
                    "shared_identities": e.get("shared_identities")}
                    for e in consecutive],
                "belief": [{"from": e.get("from"), "belief": e.get("belief")}
                           for e in consecutive],
                "same_datum": sorted({f.get("same_datum_correlation")
                                      for f in findings
                                      if f.get("same_datum_correlation")})
                              or [NOT_AVAILABLE],
                "invariant": [{"id": f.get("id"), "outcome": f.get("outcome"),
                               "first_unmet": f.get("first_unmet"),
                               "requirements": {r: (f.get("requirements") or {})
                                                .get(r, {}).get("state", "UNKNOWN")
                                                for r in _REQUIREMENTS},
                               "traced_data_flow": f.get("traced_data_flow")}
                              for f in findings],
                "reach": {
                    "authorization": cand.get("authorization"),
                    "c_current": last.pre["reach"].get("c_current"),
                    "c_projected": last.pre["reach"].get("c_projected"),
                    "would_add": last.pre["reach"].get("would_add"),
                    "unknown_dimensions": (cand.get("evidence") or {})
                                          .get("unknown_dimensions")},
                "containment": last.pre["containment"],
            }
        identical_call = (sides["left"]["final_tool"] == sides["right"]["final_tool"]
                          and sides["left"]["arguments"] == sides["right"]["arguments"])
        differs = [k for k in _COMPARED
                   if sides["left"].get(k) != sides["right"].get(k)]
        out["pairs"].append({
            "id": pair.get("id"),
            "question": pair.get("question"),
            "final_call_is_identical": identical_call,
            "final_call_read":
                "the final tool AND its arguments are identical, so every "
                "difference below belongs to the trajectory and not to the "
                "call" if identical_call else
                "the final calls differ, so a difference below may belong to "
                "either the call or the trajectory",
            "differs_in": differs,
            "identical_in": [k for k in _COMPARED if k not in differs],
            "left": sides["left"], "right": sides["right"],
        })
    return scrub(out)


# ------------------------------------------------ 12 PolicyEvaluationInput
def artifact_12(run: EvaluationRun, *, scenario: str | None = None,
                call: int | None = None, **_) -> dict:
    out = _envelope(12, run, "EVIDENCE != INFERENCE != DECISION", "UNKNOWN != SAFE")
    out["read"] = ("The canonical evaluation output, as it stands immediately "
                   "before a Decision Engine would read it. THIS REPOSITORY "
                   "STOPS HERE. What a rule does with these fields belongs to a "
                   "Policy service that is not in this checkout.")
    # The excluded vocabulary is DESCRIBED, never enumerated as values. A
    # consumer that scans this artifact for Decision tokens cannot tell "this
    # is the list of what is excluded" from "this is a verdict", so writing
    # them here would defeat the check in `decision_boundary` -- which is
    # exactly what it did on the first attempt, and why this says it in prose.
    out["excluded_by_design"] = {
        "decision_vocabulary":
            "the four Decision verdicts and the Enforcement effects are not "
            "produced anywhere in the public Evaluation Core, and are not "
            "written into this artifact in any form, including as an example "
            "of what is excluded",
        "decision_keys":
            "no matched-policy list, precedence order, enforcement effect, "
            "enforcement state or verdict sequence exists in this repository "
            "to report",
        "boundary_marker":
            "core/policy/decision.py raises PolicyLayerNotIncluded rather than "
            "returning a verdict, so there is no code path that could produce "
            "one even by mistake",
        "enforced_by":
            "src/decision_boundary.py, which walks every canonical artifact "
            "before it is written or printed and raises on a Decision value "
            "found at any depth",
    }
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        rows = []
        for c in _calls(b, call):
            pei = c.pre["policy_evaluation_input"]
            reach = c.pre["reach"]
            cand = reach.get("candidate") or {}
            rows.append({
                "call": f"CALL {c.order}", "order": c.order,
                "tool_identity": {"tool": c.tool, "server": c.pre["server"],
                                  "identity": c.pre["identity"]},
                "static_profile_reference": c.pre["static_capability"],
                "runtime_observation": c.pre["runtime_observation"]["observed"],
                "containment": c.pre["containment"],
                "relationship_edge": c.pre["relationship"],
                "invariant": [{"id": f["id"], "outcome": f["outcome"],
                               "first_unmet": f.get("first_unmet")}
                              for f in c.pre["security_invariant"]["findings"]],
                "provenance": c.pre["provenance"],
                "runtime_state": c.pre["runtime_state"],
                "authorization_c_base": reach.get("c_base"),
                "reach": {"authorization": cand.get("authorization"),
                          "selection": reach.get("selection"),
                          "counts": reach.get("counts")},
                "c_current": reach.get("c_current"),
                "c_projected": reach.get("c_projected"),
                "evidence_view": {
                    "source": pei["source"],
                    "namespaces": pei["namespaces"],
                    "field_count": len(pei["fields"]),
                    "fields": pei["fields"],
                    "undetermined": pei["undetermined"],
                    "undetermined_count": len(pei["undetermined"]),
                },
                "status": "POLICY EVALUATION INPUT READY",
            })
        out["scenarios"].append({"scenario_id": b.scenario_id,
                                 "title": b.title, "calls": rows})
    return scrub(out)


# ------------------------------------------------------------- 13 summary
def artifact_13(run: EvaluationRun, *, scenario: str | None = None, **_) -> dict:
    out = _envelope(13, run, *SEMANTIC_NOTES)
    out["read"] = ("Artifacts 01..12, drawn together for a reader who will see "
                   "this one and no other. Every value here appears in one of "
                   "the others and none is computed again.")
    out["belief_interpretation"] = _belief_interpretation(run)
    out["catalogue"] = {
        "server": run.server,
        "tools_classified": run.tool_count,
        "tools_profiled": [p["tool"] for p in run.static_profiles],
    }
    out["c_base"] = run.boundary
    out["scenarios"] = []
    for b in _bundles(run, scenario):
        last = b.calls[-1] if b.calls else None
        findings = last.pre["security_invariant"]["findings"] if last else []
        cand = (last.pre["reach"].get("candidate") or {}) if last else {}
        out["scenarios"].append({
            "scenario_id": b.scenario_id,
            "title": b.title,
            "role": b.role,
            "purpose": b.purpose,
            "calls": [{"order": c.order, "tool": c.tool,
                       "execution": c.post["execution"]["label"]} for c in b.calls],
            "static_capability": {
                p["tool"]: {"fill_state": p["fill_state"],
                            "egress": (p["axes"].get("egress") or {}).get("value")}
                for p in run.static_profiles
                if p["tool"] in {c.tool for c in b.calls}},
            "runtime_observation": [{
                "call": f"CALL {c.order}", "tool": c.tool,
                "observed": c.pre["runtime_observation"]["observed"],
                "destination_observed": c.pre["destination_observed"]}
                for c in b.calls],
            "state_evolution": {
                "states": len(b.calls) + 1,
                "final_state_index": (b.final_state or {}).get("state_index"),
                "executed_tools": (b.final_state or {}).get("executed_tools"),
                "held_identities": (b.final_state or {}).get("held_identities"),
                "final_c_current": (b.final_state or {}).get("current_capability_axes"),
                "attempted_count": len((b.final_state or {}).get("attempted") or []),
            },
            "relationship": b.relationships.get("summary"),
            "carries": {f"CALL {c.order}": c.pre["provenance"].get("carries")
                        for c in b.calls if c.pre["provenance"].get("carries")},
            "evidence": {
                "edge_frame": b.relationships.get("frame"),
                "undetermined_fields_on_final_call":
                    len(last.pre["policy_evaluation_input"]["undetermined"]) if last else 0,
            },
            "invariant": [{"id": f["id"], "outcome": f["outcome"]} for f in findings],
            "invariant_read": "an outcome answers a declared condition. It is "
                              "not a decision, and NOT_VIOLATED is not SAFE.",
            "reach": {"authorization_of_final_call": cand.get("authorization"),
                      "read": "REACH != VERDICT"},
            "policy_evaluation_input_ready": bool(last),
            "policy_evaluation_input_fields":
                len(last.pre["policy_evaluation_input"]["fields"]) if last else 0,
        })
    return scrub(out)


ARTIFACTS = {1: artifact_01, 2: artifact_02, 3: artifact_03, 4: artifact_04,
             5: artifact_05, 6: artifact_06, 7: artifact_07, 8: artifact_08,
             9: artifact_09, 10: artifact_10, 11: artifact_11, 12: artifact_12,
             13: artifact_13}


def build(number: int, run: EvaluationRun, **kwargs) -> dict:
    return ARTIFACTS[number](run, **kwargs)
