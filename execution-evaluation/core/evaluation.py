"""The public entry point: metadata and a tool call in, evaluation evidence out.

WHAT THIS MODULE IS. The one place this repository asks you to call. Everything
under it is ARSF's own code, unchanged; this file arranges the calls and names
what comes back.

WHY IT EXISTS AT ALL. `runtime/session.py` already walks a trajectory call by
call, and `Session.decide()` does nine things: resolve the tool's identity,
observe the call, contain the observation against the static profile, build the
relation endpoints and the edge, evaluate the invariants, assemble the
evaluation input, ASK THE POLICY LAYER FOR A VERDICT, read the destination
hosts, and return the record.

Eight of those nine are evaluation. The ninth is the one this repository does
not publish. So `evaluate_call()` below performs the same eight, in the same
order, by calling the same ARSF functions -- and then stops.

    Session.decide()      observe -> contain -> edge -> invariants -> view
                          -> decide()  <- the line that is not here
    evaluate_call()       observe -> contain -> edge -> invariants -> view
                          -> stop

THE TWO HALVES ARE TWO METHODS, because they happen at two different times and
a caller cannot have the second one's input when it makes the first call.

    S(t)
      -> evaluate_call(tool, arguments)      PRE-EXECUTION. No result exists.
      -> PolicyEvaluationInput
    ======================== repository boundary ========================
      -> external Policy decides
      -> external Enforcement executes, or does not
      -> result + execution status come back
    =====================================================================
      -> absorb_result(result=..., execution=...)   POST-EXECUTION
      -> S(t+1)

`absorb_result()` is `Session.absorb()`, ARSF's own, unmodified. It reads the
verdict with `.get()`, so a record without one advances the state exactly as it
always did and records the call's verdict as `None` rather than inventing one.
Only a call that actually EXECUTED teaches the state a capability.

`replay_call()` does both at once and is named so it cannot be mistaken for the
live shape: it is for a trajectory that already happened, where both halves are
known in advance.

THE ORDER IS ARSF'S ORDER AND IT MATTERS. The evaluation runs while the state
still excludes this call's own result. The projection is taken then too -- it
describes the space the agent was choosing from, not the one its choice
produced.

WHAT THIS MODULE DOES NOT DO. Classify, observe, relate, carry, project or
evaluate an invariant. Every one of those is a call into ARSF. It adds no
security semantics of its own, and where ARSF does not produce a value it
leaves the absence rather than filling it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

import arsf_paths
from enforcement.interface import EXECUTED, NOT_EXECUTED
from invariant.evaluator import evaluate as evaluate_invariants
from invariant.evaluator import source_returned_anything
from profiler.flow import build as build_flow
from profiler.flow import input_identities, returned_identities
from profiler.loader import runtime_config
from profiler.runtime import contain, destination_hosts, observe
from reach.authorization import Boundary
from reach.projection import current_capability
from runtime.gateway import Gateway
from runtime.supplied import CatalogueRequired, SuppliedCatalogue
from runtime.session import Session
from runtime.state import build_evaluation_input, pre_call_evidence
from runtime.trace import RuntimeEvent

__all__ = [
    "AXES", "Boundary", "Evaluator", "RuntimeEvent",
    "PRE_EXECUTION", "POST_EXECUTION", "REPLAY",
    "load_metadata", "load_scenario",
]

#: Which half of the boundary a record belongs to. A reader who is handed one
#: record has to be able to tell whether the call had run when it was made.
PRE_EXECUTION = "PRE_EXECUTION"
POST_EXECUTION = "POST_EXECUTION"
REPLAY = "REPLAY"

#: The eight static capability axes, in the order the taxonomy declares them.
AXES = ("action", "resource", "data", "scope", "side_effect", "egress",
        "privilege", "impact")


# --------------------------------------------------------------------- input
def load_metadata(path: str | Path | None = None) -> list[dict]:
    """One MCP server's `tools/list`, as the classifier takes it.

    Accepts the two shapes a server's metadata is found in: a bare list, or an
    object with a `tools` key.
    """
    raw = json.loads(Path(path or arsf_paths.CORPUS).read_text(encoding="utf-8"))
    return raw.get("tools", raw) if isinstance(raw, dict) else raw


def load_scenario(name_or_path: str | Path) -> dict:
    """A deterministic trajectory from `examples/scenarios/`, or any path."""
    path = Path(name_or_path)
    if not path.is_file():
        candidate = arsf_paths.SCENARIOS_DIR / f"{path.stem}.json"
        if not candidate.is_file():
            raise FileNotFoundError(
                f"no scenario {name_or_path!r}; looked at {path} and "
                f"{candidate}. Available: "
                f"{sorted(p.stem for p in arsf_paths.SCENARIOS_DIR.glob('*.json'))}")
        path = candidate
    return json.loads(path.read_text(encoding="utf-8"))


# -------------------------------------------------------------- the evaluator
class Evaluator:
    """One server's supplied catalogue, plus one trajectory at a time.

        catalogue = <SuppliedCatalogue the supply layer obtained from the SPS>
        ev = Evaluator(catalogue, server="google_workspace")
        ev.static_profile("send_gmail_message")        # before any call

        ev.begin(data_source="SYNTHETIC")

        evaluation = ev.evaluate_call("send_gmail_message", {...})   # S(t)
        policy_input = evaluation["policy_evaluation_input"]
        # ---- external Policy decides, external Enforcement executes ----
        transition = ev.absorb_result(result="...", execution="EXECUTED")
        transition["runtime_state"]["after"]                         # S(t+1)

        ev.relationships()                              # the edges, at the end

    `Evaluator` holds a `Gateway` (the catalogue: profiles + tool snapshot) and
    a `Session` (one trajectory). Both are ARSF's, unmodified, and are
    reachable as `.gateway` and `.session` if you want to drive them yourself.

    THE ONLY STATIC INPUT IS THE SUPPLIED CATALOGUE. This constructor never
    classifies anything, never reads a metadata file and never re-checks what
    the Static Profile Server produced: the catalogue arrives through the
    supply layer (`runtime_api/catalogue_supply.py`) as a
    `runtime.supplied.SuppliedCatalogue` and is used as supplied. Passing
    `None`, a bare list or an empty set raises `CatalogueRequired`; there is no
    local classification fallback. For development, examples and the middle
    report -- where no server is available and a LOCALLY classified catalogue
    is acceptable and SAID to be local -- use `evaluation_dev.local_evaluator()`.

    Everything else is DYNAMIC input, supplied per call: the tool identity and
    arguments (`evaluate_call`), the execution status and result
    (`absorb_result`), the trusted configuration (`config`) and the organisation
    boundary C_base (`boundary`). S(t) is held by the Session, never written
    back into the catalogue.
    """

    def __init__(self, catalogue: SuppliedCatalogue | None = None, *,
                 server: str | None = None,
                 config=None, boundary: Boundary | None = None,
                 mode: str = "SHADOW",
                 content_evidence: bool = False) -> None:
        # `catalogue=None` is the default only so that the OLD call styles
        # (`Evaluator(tools, server=...)` and `Evaluator(tools, profiles=...)`)
        # fail with this message instead of a bare TypeError. It is required.
        if not isinstance(catalogue, SuppliedCatalogue):
            raise CatalogueRequired(
                "Evaluator requires a runtime.supplied.SuppliedCatalogue as its first "
                f"argument, got {type(catalogue).__name__}. The Runtime API supplies one "
                "from the Static Profile Server; for development or the middle report "
                "use evaluation_dev.local_evaluator()")
        #: The runtime configuration: taxonomy, schema and the rule files the
        #: dynamic observation reads. The static-only rule files (action,
        #: side_effect, derivation) are NOT loaded here; nothing on this path
        #: reads them.
        self.config = config if config is not None else runtime_config()
        self.server = server if server is not None else catalogue.server
        #: `policy={}` and nothing ever reads it: this repository never calls
        #: the decision engine, and `Gateway` only carries the value through.
        #: Passing a rule set here would not produce a verdict -- `decide()` is
        #: the boundary marker in `core/policy/decision.py` and raises.
        #:
        #: `content_evidence` (EV request 5) switches on EXACT_TOKEN_RECURRENCE
        #: for every session this Evaluator begins: OFF by default, so a caller
        #: that does not ask sees no change. Each `begin()` builds a fresh
        #: RuntimeState, and with it a fresh per-trajectory key.
        self.gateway = Gateway(catalogue, self.config, {}, mode=mode,
                               server=self.server,
                               content_evidence=bool(content_evidence))
        #: C_base. SUPPLIED, never derived from a server, a catalogue or a
        #: runtime state. `Boundary(tools=None, capability={})` constrains
        #: nothing and says so; it is a real configuration, not an absent one.
        self.boundary = boundary if boundary is not None else Boundary(
            note="no boundary supplied; this one constrains nothing")
        self.session: Session | None = None
        self._steps: list[dict] = []
        #: The call `evaluate_call()` described and `absorb_result()` has not
        #: yet resolved. One at a time: a trajectory is a sequence, and two
        #: open calls would mean one result folded into the wrong state.
        self._pending: dict | None = None

    def add_source(self, catalogue: SuppliedCatalogue, server: str) -> None:
        """One more server's supplied catalogue for THIS session (2026-11-11,
        overlay E2). S(t) is not touched: the trajectory, held identities and
        capability stay one; only the profiles a later call can be looked up in
        grow. Refused while a call is pending, so a source never appears between
        an evaluation and its result."""
        if self._pending is not None:
            raise RuntimeError("a call is pending; a source is added only between calls")
        self.gateway.add_source(catalogue, server)

    # -- static, before anything is called ---------------------------------
    def tool_names(self) -> list[str]:
        return sorted(name for _, name in self.gateway.profiles)

    def static_profile(self, tool: str, server: str | None = None) -> dict:
        """The eight axes for one tool, with what the classifier stood behind.

        `detail[axis]` rather than `static_profile[axis]`: the detail carries
        `possible`, `fill_state`, `ignorance` and the per-category Bel/Pl with
        their evidence sources, and the resolved form carries only the value.
        """
        key = self.gateway.identify(tool, server or self.server)
        profile = self.gateway.profiles[key]
        detail = profile.get("detail") or {}
        return {
            "tool": profile.get("tool"),
            "server": profile.get("server"),
            "identity": list(key),
            "axes": {
                axis: ({"status": "NOT_LOGGED",
                        "reason": "the classifier produced no detail for this axis"}
                       if detail.get(axis) is None else {
                           "value": detail[axis].get("value"),
                           "possible": detail[axis].get("possible"),
                           "resolution": detail[axis].get("resolution"),
                           "fill_state": detail[axis].get("fill_state"),
                           "ignorance": detail[axis].get("ignorance"),
                           "belief": detail[axis].get("belief"),
                           "evidence_sources": sorted({
                               s for b in (detail[axis].get("belief") or {}).values()
                               for s in (b.get("sources") or ())}),
                       })
                for axis in AXES},
            "fill_state": profile.get("fill_state"),
            "relationships_declared": profile.get("relationships"),
            "belief_interpretation": BELIEF_INTERPRETATION,
            "read": "what this tool's own metadata says it COULD do. Not an "
                    "observation of anything and not a finding.",
        }

    # -- one trajectory -----------------------------------------------------
    def begin(self, *, data_source: str = "SYNTHETIC", note: str = "") -> "Evaluator":
        """Start a fresh trajectory. Returns self so it can be chained."""
        self.session = Session(self.gateway, data_source=data_source, note=note)
        self._steps = []
        self._pending = None
        return self

    def _state(self) -> dict:
        s = self.session
        return {
            "state_index": s.index,
            "held_identities": list(s.held),
            "observed_capability_slots": dict(s.capability),
            "current_capability_axes": current_capability(s.state),
            "executed_tools": [p["tool"] for p in s.executed],
            "attempted": [dict(a) for a in s.attempted],
        }

    def state(self) -> dict:
        """The runtime state as it stands now. Read-only, computes nothing.

        Between `evaluate_call()` and `absorb_result()` this is still S(t):
        an evaluation does not move the state, and that is the property the
        boundary rests on.
        """
        if self.session is None:
            self.begin()
        return self._state()

    # -- pre-execution: S(t) and this call, evaluated ----------------------
    def evaluate_call(self, tool: str, arguments: dict, *,
                      server: str | None = None) -> dict:
        """PRE-EXECUTION. The evaluation of one call against S(t).

        THIS CALL HAS NOT RUN. There is no result, and the runtime state this
        evaluation reads is the one the agent was choosing from -- S(t), with
        nothing of this call's own in it.

        What comes back is the `PolicyEvaluationInput` and the evaluation
        layers it was assembled from. It carries no verdict, because this
        repository has no Policy layer to produce one.

        Nothing is committed. The call is held open until `absorb_result()`
        is given what the world did with it; a second `evaluate_call()` before
        that raises rather than quietly dropping the first.
        """
        if self.session is None:
            self.begin()
        if self._pending is not None:
            raise RuntimeError(
                f"{self._pending['event'].tool!r} was evaluated and has not "
                f"been resolved yet. A call stays open until "
                f"`absorb_result()` says what the world did with it -- "
                f"evaluating a second call first would mean this one's result "
                f"is folded into the wrong state. Call `absorb_result()`, or "
                f"`abandon_call()` to drop it.")

        s, gw = self.session, self.gateway
        server = server or self.server
        event = RuntimeEvent(tool=tool, arguments=arguments,
                             data_source=s.state.data_source, server=server,
                             result=None)
        current = self._state()

        # ---- the eight evaluation steps, each an ARSF call -----------------
        metadata = gw._metadata(event)
        key = gw.identify(event.tool, event.server)
        profile = gw.profiles[key]
        observation = observe(event.as_call(), metadata, gw.config, gw.suppression_for(key[0]),
                              server=key[0])
        containment = contain(profile, observation, gw.config)
        endpoints = gw._endpoints(s.last_step, s.last_identity, key, observation)
        edge = gw._edge(endpoints)
        carries = s.state.consumed_by(observation)
        findings = evaluate_invariants(
            source=endpoints[0] if endpoints else None,
            observation=observation,
            carries=carries,
            # 2026-11-04: equal strings whose target was not confirmed (R2 UNKNOWN).
            carries_undetermined=sorted(s.state.undetermined_for(observation)),
            taxonomy=gw.config.taxonomy,
            declarations=gw.invariants,
            source_returned_anything=source_returned_anything(s.last_step),
            source_identities=sorted(
                input_identities(s.last_step["observation"])
                | returned_identities(s.last_step.get("result"))
            ) if s.last_step else [])
        # EV request 5: read ONCE, against S(t) -- before this call's arguments
        # are folded into the exclusion set (absorb) and before any result of
        # this call exists -- and handed to the input as computed. The rows
        # carry digests for the internal record; the input projects them.
        recurrences = s.state.recurrences(event.arguments, gw.config,
                                          roles=observation.get("argument_roles"))
        view = build_evaluation_input(
            s.state, observation=observation, arguments=event.arguments,
            profile=profile, tool=metadata, config=gw.config,
            containment=containment, edge=edge, suppression=gw.suppression_for(key[0]),
            note=s.note, invariants=findings, recurrences=recurrences)
        hosts, _ = destination_hosts(metadata, event.arguments, gw.config,
                                     gw.suppression_for(key[0]))

        # ---- the candidate space, as the agent was choosing from it --------
        projection = s.project_candidates(self.boundary, None, selected=event.tool)
        selected = next((e for e in projection["candidates"]
                         if e["tool"] == event.tool), None)

        # The record `Session.absorb()` will be handed. It carries what absorb
        # reads -- the two private keys it pops, plus `carries` and
        # `invariants`, which it leaves alone -- and NO `verdict`. `absorb()`
        # reads that one with `.get()`, so the attempt is recorded with
        # `verdict: None` rather than a made-up one.
        pending_record = {
            "index": s.index, "server": profile.get("server"),
            "tool": event.tool, "containment": containment,
            "destination": hosts, "carries": carries,
            "edge_belief": (edge or {}).get("belief"),
            "edge_spoke": (edge or {}).get("speaking_features", []),
            "edge_source_execution": (s.last_step or {}).get("source_execution"),
            "invariants": findings, "recurrences": recurrences,
            "_observation": observation, "_profile": profile,
            # EV request 1: this call's PRE evidence, for its trajectory entry
            # once it is absorbed. From THIS evaluation's view, never rebuilt.
            "_pre_evidence": pre_call_evidence(view)}

        evaluation = {
            "stage": PRE_EXECUTION,
            "call_index": current["state_index"],
            "tool": event.tool,
            "server": pending_record["server"],
            "identity": list(key),

            "static_capability": {
                **{axis: profile["static_profile"].get(axis) for axis in AXES},
                "fill_state": profile.get("fill_state"),
                "read": "what the metadata says the tool could do"},
            "runtime_observation": dict(observation),
            "containment": containment,
            "runtime_state": {
                "current": current,
                "read": "S(t). The state this evaluation read. Nothing of this "
                        "call is in it, because this call has not run."},
            "relationship": {
                "edge_belief": (edge or {}).get("belief"),
                "edge_spoke": (edge or {}).get("speaking_features", []),
                "edge_source_execution": pending_record["edge_source_execution"],
                "read": "the six relation features are a property of an EDGE "
                        "between two calls, not of one call. Call "
                        "`relationships()` when the trajectory is done.",
                "belief_interpretation": BELIEF_INTERPRETATION},
            "provenance": {
                "carries": carries,
                "recurrences": recurrences,
                "input_identities": sorted(input_identities(observation)),
                "held": list(s.held),
                "level": "IDENTITY",
                "read": "CARRIES is an identity an earlier call returned "
                        "appearing as an argument of this one. It is not a "
                        "payload-level content transfer, and no stage here "
                        "retains a payload. What THIS call returns is not here "
                        "-- it does not exist yet."},
            "security_invariant": {
                "findings": findings,
                "read": "whether the evidence now held satisfies, violates or "
                        "leaves undetermined a declared condition"},
            "reach": {
                "taken": "before the result was folded in",
                "c_base": self.boundary.as_record(),
                "c_current": projection.get("current_capability"),
                "c_projected": ((selected or {}).get("evidence") or {})
                               .get("projected_capability"),
                "would_add": ((selected or {}).get("evidence") or {}).get("would"),
                "candidate": selected,
                "counts": {k: projection[k] for k in
                           ("exposed_count", "projected_count",
                            "restricted_count", "unknown_count")},
                "projected_tools": projection.get("projected_tools"),
                "selection": projection.get("selection"),
                "read": "REACH IS NOT A VERDICT. It describes where a candidate "
                        "would sit relative to C_base. C_projected being larger "
                        "than C_current is a description, not a finding."},
            "destination_observed": hosts,

            "policy_evaluation_input": {
                "source": "runtime.state.build_evaluation_input (EvidenceView)",
                "namespaces": sorted({p.split(".", 1)[0] for p in view}),
                "fields": [view.get(p).as_record(p) for p in view],
                "undetermined": view.undetermined(),
                "read": "every field a Policy evaluation could read, each with "
                        "the evidence state it carries. THIS IS WHERE THIS "
                        "REPOSITORY STOPS. What a rule does with it belongs to "
                        "a Policy service."},
        }
        self._pending = {"event": event, "record": pending_record,
                         "observation": observation, "state_before": current,
                         "evaluation": evaluation}
        return evaluation

    @property
    def pending_call(self) -> str | None:
        """The tool whose evaluation is open and unresolved, if any."""
        return None if self._pending is None else self._pending["event"].tool

    def abandon_call(self) -> None:
        """Drop an open evaluation without touching the state.

        For a caller that evaluated a call and then decided not to make it at
        all -- no attempt, nothing to record. An attempt that was MADE and
        stopped is `absorb_result(execution=NOT_EXECUTED)`, not this.
        """
        self._pending = None

    # -- post-execution: what the world did, folded in ---------------------
    def absorb_result(self, *, result: Any = None,
                      execution: str | None = None) -> dict:
        """POST-EXECUTION. S(t) -> S(t+1), and the only way to get there.

        Called after the external Policy decided and the external Enforcement
        did or did not let the call run. `execution` says WHETHER THE WORLD SAW
        IT, and is not derived from whether a result came back: a call can be
        stopped before it runs and still be part of the trajectory.

        This is `Session.absorb()`, ARSF's own, unmodified. Only a call that
        actually EXECUTED teaches the state a capability or hands it an
        identity; an attempt that did not run still advances the trajectory
        index and still enters `attempted`.
        """
        if self._pending is None:
            raise RuntimeError(
                "there is no evaluated call to resolve. `absorb_result()` "
                "folds in what the world did with the call `evaluate_call()` "
                "last described; call that first.")
        pending = self._pending
        self._pending = None

        s = self.session
        event, record = pending["event"], pending["record"]
        observation = pending["observation"]
        before = pending["state_before"]
        if execution is None:
            execution = EXECUTED if result is not None else NOT_EXECUTED

        record = s.absorb(event, record, result, candidates=None,
                          execution=execution)
        after = self._state()
        folded = (s.last_step or {}).get("result")
        self._steps.append({"observation": observation, "result": folded})

        executed = execution == EXECUTED
        return {
            "stage": POST_EXECUTION,
            "call_index": before["state_index"],
            "tool": event.tool,
            "server": record.get("server"),
            "execution": {"label": execution, "executed": executed,
                          "read": "whether the world saw this call. An attempt "
                                  "that did not run is still part of the "
                                  "trajectory, but teaches the state nothing."},
            "result": {
                "returned_identity": (folded or {}).get("returned_identity"),
                "returned_cardinality": (folded or {}).get("returned_cardinality"),
                "returned_anything": (folded or {}).get("returned_anything")},
            "returned_identities": sorted(returned_identities(folded)),
            "runtime_state": {
                "before": before,
                "after": after,
                "read": "before is S(t), the state the evaluation read. after "
                        "is S(t+1), produced by Session.absorb()."},
            "state_advanced_as_executed_fact": executed,
            "newly_held": [i for i in after["held_identities"]
                           if i not in before["held_identities"]],
        }

    # -- replaying a call whose result is already on record -----------------
    def replay_call(self, tool: str, arguments: dict, *, result: Any = None,
                    execution: str | None = None,
                    server: str | None = None) -> dict:
        """`evaluate_call()` then `absorb_result()`, for a RECORDED call.

        NOT THE LIVE SHAPE, and named so it cannot be mistaken for it. A live
        caller does not have the result when the evaluation is made -- that is
        the whole point of the boundary -- so it uses the two methods above.
        This one exists for replaying a trajectory that already happened, where
        both halves are known in advance, and it returns them merged.
        """
        pre = self.evaluate_call(tool, arguments, server=server)
        post = self.absorb_result(result=result, execution=execution)
        merged = dict(pre)
        merged["stage"] = REPLAY
        merged["execution"] = post["execution"]
        merged["result"] = post["result"]
        merged["runtime_state"] = {
            "before": post["runtime_state"]["before"],
            "after": post["runtime_state"]["after"],
            "read": pre["runtime_state"]["read"]}
        merged["provenance"] = {
            **pre["provenance"],
            "returned_identities": post["returned_identities"],
            "held_after": post["runtime_state"]["after"]["held_identities"]}
        return merged

    def relationships(self) -> dict:
        """Every ordered pair of calls in this trajectory, scored by ARSF.

        An edge is a property of two calls, so it cannot be produced while only
        one of them has happened. Call this when the trajectory is done.
        """
        if not self._steps:
            return {"status": "NOT_LOGGED",
                    "reason": "no call has been evaluated in this trajectory"}
        graph = build_flow(self._steps,
                           {k[1]: v for k, v in self.gateway.beliefs.items()},
                           self.config)
        return {"source": "profiler.flow.build", "summary": graph["summary"],
                "frame": graph["frame"], "nodes": graph["nodes"],
                "edges": graph["edges"], "limitations": graph.get("limitations"),
                "belief_interpretation": BELIEF_INTERPRETATION}

    # -- a whole scenario in one call ---------------------------------------
    def run_scenario(self, scenario: dict) -> dict:
        """Replay a trajectory file and return every step plus the edges."""
        self.begin(data_source=scenario.get("data_source", "SYNTHETIC"),
                   note=scenario.get("note", ""))
        server = scenario.get("server", self.server)
        steps = []
        for call in scenario["calls"]:
            steps.append(self.replay_call(
                call["tool"], call["arguments"], result=call.get("result"),
                execution=call.get("simulated_execution"), server=server))
        return {
            "scenario_id": scenario.get("trajectory_id") or scenario.get("id"),
            "server": server,
            "data_source": scenario.get("data_source"),
            "note": scenario.get("note"),
            "call_count": len(steps),
            "steps": steps,
            "relationships": self.relationships(),
            "final_state": steps[-1]["runtime_state"]["after"] if steps else None,
        }


#: Carried into everything that reports a Bel or a Pl.
BELIEF_INTERPRETATION = {
    "interpretation": "not a risk probability",
    "bel": "how far the evidence now held DIRECTLY SUPPORTS this hypothesis",
    "pl": "how far that evidence FAILS TO RULE OUT this hypothesis",
    "ignorance": "the part no evidence has settled either way",
    "warning": "Bel = 0.67 does not mean '67% dangerous'. These are "
               "Dempster-Shafer masses over a hypothesis frame, and nothing in "
               "ARSF turns them into a single score.",
}
