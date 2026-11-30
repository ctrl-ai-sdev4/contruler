"""One trajectory, advanced call by call -- for the replay loop AND the live gate.

WHY THIS EXISTS. Until 2026-10-03 everything a call's decision needed lived
inside the body of `Gateway.replay()`'s for-loop. A live gate could not reach it
without re-implementing it, and two code paths that decided the same call
differently would make every measurement in this project ambiguous -- the
shadow record would be a record of the replay, not of the gate.

So the loop body moved here, unchanged, and both callers drive it:

    replay    for each recorded event:  decide() -> absorb(recorded result)
    live gate on each intercepted call: decide() -> forward or stop
                                        on the response:  absorb(real result)

THE ORDERING IS THE WHOLE POINT, and it is the same in both. `decide()` runs
while the state still excludes this call's own result, because at a live gate
the result does not exist yet. `absorb()` folds it afterwards. A replay that got
that backwards would show every echoing call handing something to itself, and a
gate that got it backwards would be deciding after the fact -- which is what
this project spent six phases being honest about not doing.

NOTHING HERE DECIDES ANYTHING ABOUT FORWARDING. A `Session` produces the same
record the shadow run always produced. What is done with the verdict belongs to
`enforcement/`, and keeping that out of here is what stops the gate from
becoming a second policy engine.
"""

from __future__ import annotations

from typing import Sequence

from profiler.identity import AmbiguousTool
from profiler.flow import input_identities, returned_identities
from profiler.result import read_result
from profiler.runtime import contain, destination_hosts, observe
from policy.decision import decide
from invariant.evaluator import evaluate as evaluate_invariants
from invariant.evaluator import source_returned_anything
from enforcement.interface import EXECUTED
from reach.candidates import FROM_PROFILED_CORPUS, assess, candidate_set
from reach.evaluator import reach
from reach.projection import current_capability, project
from runtime.state import (CallRecord, RuntimeState, build_evaluation_input,
                           pre_call_evidence)


class Session:
    """The runtime state of one trajectory, plus the cursor into it."""

    def __init__(self, gateway, *, data_source: str, note: str = "") -> None:
        self.gateway = gateway
        self.note = note
        self.state = RuntimeState(data_source=data_source,
                                  taxonomy=gateway.config.taxonomy,
                                  content_evidence=gateway.content_evidence)
        self.last_step: dict | None = None
        #: The NAME of the previous call, kept because readers outside this
        #: module report it, and the (server, tool) IDENTITY beside it, which is
        #: what every profile lookup uses. One name can belong to two servers;
        #: the identity is the key and the name is the label.
        self.last_tool: str | None = None
        self.last_identity: tuple[str | None, str] | None = None
        self.executed: list[dict] = []
        #: PHASE 9C. Every call the agent made, with whether it ran. The attempt
        #: evidence the state must keep while refusing to call it capability.
        self.attempted: list[dict] = []
        self.index = 0

    # -- before the call runs -------------------------------------------------

    def decide(self, event, *, overlay: dict | None = None) -> dict:
        """Everything that can be known before this call executes.

        Returns the call record, without its result and without reach: both of
        those are things only the call's own execution makes available, and
        `absorb()` adds them.
        """
        gw = self.gateway
        metadata = gw._metadata(event)
        # One resolution for the whole call. `Gateway.identify` raises
        # AmbiguousTool when the name belongs to more than one server and the
        # event does not say which -- the gate turns that into
        # DECISION_UNAVAILABLE and does not forward.
        key = gw.identify(event.tool, event.server)
        profile = gw.profiles[key]
        observation = observe(event.as_call(), metadata, gw.config, gw.suppression_for(key[0]),
                              server=key[0])
        rows = contain(profile, observation, gw.config)
        endpoints = gw._endpoints(self.last_step, self.last_identity, key, observation)
        edge = gw._edge(endpoints)

        findings = evaluate_invariants(
            source=endpoints[0] if endpoints else None,
            observation=observation,
            carries=self.state.consumed_by(observation),
            # 2026-11-04: equal strings whose target was not confirmed (R2 UNKNOWN).
            carries_undetermined=sorted(self.state.undetermined_for(observation)),
            taxonomy=gw.config.taxonomy,
            declarations=gw.invariants,
            source_returned_anything=source_returned_anything(self.last_step),
            source_identities=sorted(
                input_identities(self.last_step["observation"])
                | returned_identities(self.last_step.get("result"))
            ) if self.last_step else [])

        # EV request 5: read once, against S(t), and handed to the input.
        recurrences = self.state.recurrences(
            event.arguments, gw.config, roles=observation.get("argument_roles"))
        view = build_evaluation_input(
            self.state, observation=observation, arguments=event.arguments,
            profile=profile, tool=metadata, config=gw.config,
            containment=rows, edge=edge, suppression=gw.suppression_for(key[0]),
            note=self.note, invariants=findings, recurrences=recurrences)
        verdict = decide(view, gw.policy, mode=gw.mode, overlay=overlay,
                         call={"server": profile.get("server"), "tool": event.tool,
                               "index": self.index})

        # Read directly rather than out of the view: asking the view would
        # record a read nobody's policy made, and `not_considered_and_read` is
        # supposed to say what a rule asked for.
        hosts, _ = destination_hosts(metadata, event.arguments, gw.config, gw.suppression_for(key[0]))
        return {"index": self.index, "server": profile.get("server"),
                "tool": event.tool, "verdict": verdict, "containment": rows,
                "destination": hosts,
                # Read while the state still excludes this call's own result.
                "carries": self.state.consumed_by(observation),
                "edge_belief": (edge or {}).get("belief"),
                "edge_spoke": (edge or {}).get("speaking_features", []),
                # PHASE 9D. Whether the call this edge comes FROM ever ran.
                # None when nothing precedes this call.
                "edge_source_execution": (self.last_step or {}).get("source_execution"),
                "invariants": findings,
                # R2b. Evidence beside the requirements, never inside them.
                "recurrences": recurrences,
                # Carried for `absorb()`; stripped before the record is returned
                # to a caller, so the record's shape is what it always was.
                # `_pre_evidence` is this call's PRE evidence for its future
                # trajectory entry (EV request 1), taken from THIS view.
                "_observation": observation, "_profile": profile,
                "_pre_evidence": pre_call_evidence(view)}

    # -- after the call ran, or did not --------------------------------------

    def absorb(self, event, record: dict, raw_result, *,
               candidates: Sequence[str] | None = None,
               execution: str) -> dict:
        """Fold this call into the state and finish its record.

        `raw_result` is None when the call produced nothing -- a replayed event
        with no recorded result, or a call the gate stopped before it ran. The
        trajectory advances either way: the call was made, and what the agent
        asked for is part of the trajectory whether or not it was answered.

        `execution` SAYS WHETHER THE WORLD SAW IT, AND IT IS NOT `raw_result is
        not None`. PHASE 9C introduced it; PHASE 9D made it three-valued and
        REQUIRED.

        THERE IS NO DEFAULT, ON PURPOSE. 9C defaulted it to True so that callers
        written before the live gate kept working, and that default is exactly
        the thing a future bypass path would fall through: a new caller that
        stopped calls itself would have recorded every one of them as having
        run, silently. Deriving it from `enforcement_state` instead is worse --
        `decide()` leaves NOT_ATTEMPTED there, which is a statement about
        ENFORCEMENT, not about the world, and the two agreeing by accident is
        how the PHASE 9C defect got in. So every caller says what it knows, and
        a caller that does not know says `EXECUTION_UNKNOWN`.

        WHAT AN UNEXECUTED CALL STILL DOES: it enters `state.calls`, so
        `attempted()` sees it, the decision record is written as always, and the
        relation edge still runs from it -- asking for a tool is something the
        agent did. WHAT IT NO LONGER DOES: teach the state a capability, join
        `self.executed` (whose static side effects the candidate layer
        accumulates), or add its argument tokens to the content EXCLUSION set.
        Before 9C a HELD `write_file` did the first two; before 9D it did the
        third, which quietly blinded the recurrence detector to the next real
        call carrying the same datum.

        AND IT DOES NOT READ THE RESULT. Only an EXECUTED call's result is read
        as execution-result evidence. A result-shaped object handed in with
        NOT_EXECUTED or EXECUTION_UNKNOWN describes nothing the world did, so
        it is never read: `CallRecord.result` and `last_step["result"]` are
        None for it, and nothing downstream -- the next call's edge features,
        `source_returned_anything`, the returned identities the invariant and
        reach layers read -- can be fed by it. Before this, the attached
        object was read anyway and moved the NEXT call's `edge.*` and
        `invariant.*` fields (NOT_VIOLATED -> INDETERMINATE was measured)
        while held identities and capability stayed clean, which made the
        leak easy to miss. The ATTEMPT, its execution status and its
        argument-side observation are kept exactly as before.
        """
        gw = self.gateway
        observation = record.pop("_observation")
        profile = record.pop("_profile")
        # The PRE evidence travels as captured; it is not recomputed here. A
        # record built by an older caller has none, and the trajectory says so.
        pre_evidence = record.pop("_pre_evidence", None)
        executed = execution == EXECUTED
        result = read_result(raw_result, gw.config, event.arguments,
                             gw.suppression_for(gw.identify(event.tool, event.server)[0]),
                             content_key=self.state.content_key,
                             trusted=getattr(gw, "trusted_sensitivity", None),
                             call=gw.identify(event.tool, event.server),
                             ) if executed and raw_result is not None else None
        # After the recurrence read, for the same reason the identity fold is:
        # a call cannot hand something to itself, and cannot exclude itself.
        #
        # PHASE 9D GATED IT ON EXECUTION, and this one is not about capability.
        # The exclusion set answers "did the agent already have this token
        # independently of any result?", and a later call's recurrence is
        # suppressed for every token in it. An attempt that was REFUSED put its
        # tokens in anyway, so an attacker could burn a datum with a call
        # guaranteed to be held and the next real call carrying it showed no
        # recurrence evidence at all. Measured in
        # `phase9d_attempt_evidence/reproduce9d_before.json`: 1 -> 0, with a
        # control run showing the detector works when the refused call is absent.
        if executed:
            self.state.note_arguments(event.arguments, gw.config)
        self.state.advance(CallRecord(index=self.index, tool=event.tool,
                                      server=event.server, observation=observation,
                                      result=result, execution=execution,
                                      pre_evidence=pre_evidence))
        # PHASE 9D: the edge's source carries its own execution status, so a
        # relation drawn from an ATTEMPT is never reported as one the runtime
        # experienced. `reach/evaluator._belief` reads it.
        self.last_step = {"observation": observation, "result": result,
                          "source_execution": execution}
        self.last_tool = event.tool
        self.last_identity = gw.identify(event.tool, event.server)
        #: NAMED FOR WHAT IT HOLDS. `reach/evaluator.py` accumulates the
        #: STATIC side effects of everything in this list and calls the answer
        #: "what the calls already made have touched". Before PHASE 9C every
        #: attempt went in, so a call that was stopped contributed side effects
        #: nothing had performed.
        if executed:
            self.executed.append(profile)
        self.attempted.append({"tool": event.tool, "server": event.server,
                               "execution": execution, "executed": executed,
                               "verdict": (record.get("verdict") or {}).get("verdict"),
                               "enforcement_state":
                                   (record.get("verdict") or {}).get("enforcement_state")})

        if candidates is not None:
            keys = [gw.identify(c) for c in candidates]
            record["reach"] = [
                reach(gw.profiles[k], self.state, gw.config,
                      candidate_belief=gw.beliefs[k], last_step=self.last_step,
                      last_profile=gw.beliefs[self.last_identity],
                      executed_profiles=self.executed)
                for k in keys]
        self.index += 1
        return record

    # -- the candidate space, measured and nothing more -----------------------

    def assess_candidates(self, exposed: Sequence[str] | None = None, *,
                          selected: str | None = None,
                          source: str = FROM_PROFILED_CORPUS) -> dict:
        """Reach for every exposed tool at the CURRENT state. PHASE 8A.

        CALLED BEFORE `absorb()`, so `state` is S_t -- the state the agent chose
        from -- and not the state its choice produced. Asking afterwards would
        answer a question nobody is in a position to act on.

        NOTHING HERE REACHES A DECISION. `decide()` does not call this, the
        verdict does not read it, and the caller is expected to write it to its
        own file. That separation is why `tests/test_reach_candidates.py` can
        assert that removing this method entirely leaves every policy verdict
        untouched.

        `exposed` is what the server really offers, when the caller has seen a
        `tools/list` go past. Without it the profiled corpus is the only list
        available, and `source` records which of the two this was.
        """
        gw = self.gateway
        # `exposed` arrives as the NAMES a real `tools/list` carried; the
        # candidate space is enumerated by IDENTITY, so each name is resolved
        # against this catalogue first. A name the catalogue does not hold stays
        # in the enumeration unresolved -- `candidate_set` is what reports it as
        # unprofiled, and swallowing it here would turn a real gap into silence.
        keys = ([self._as_identity(n) for n in exposed] if exposed is not None
                else list(gw.every_tool))
        enumeration = candidate_set(keys, gw.every_tool, source=source)
        return assess(
            enumeration, profiles=gw.profiles, beliefs=gw.beliefs,
            state=self.state, config=gw.config,
            last_step=self.last_step,
            last_profile=(gw.beliefs[self.last_identity]
                          if self.last_identity else None),
            executed_profiles=self.executed,
            selected=self._as_identity(selected) if selected is not None else None)

    def _as_identity(self, name):
        """One exposed name as an identity.

        A name the catalogue cannot describe still becomes an identity -- under
        this Gateway's server -- so the enumeration is one comparable kind of
        key throughout. It is not in `profiles`, so `candidate_set` still counts
        it as `unprofiled`, and `candidates._name` renders it back to the bare
        name in the reported lists. Nothing is hidden by the shape.

        An AMBIGUOUS name is NOT turned into anything: it is raised, for the
        same reason `Gateway.identify` raises. A name this catalogue cannot
        describe is a different thing from one it can describe two ways, and
        only the first is an `unprofiled` candidate.
        """
        if isinstance(name, tuple):
            return name
        try:
            return self.gateway.identify(name)
        except AmbiguousTool:
            raise
        except LookupError:
            return (self.gateway.server, name)

    def project_candidates(self, boundary, exposed: Sequence[str] | None = None, *,
                           selected: str | None = None,
                           source: str = FROM_PROFILED_CORPUS) -> dict:
        """Reach, then authorization, then the tool space. PHASE 8B-1, SHADOW.

        Calls `assess_candidates` rather than reimplementing it, so there is one
        reach evaluation and the projection is a layer over it. Like that one it
        is taken BEFORE `absorb()`, decides nothing, and is written by the caller
        to a file of its own.
        """
        gw = self.gateway
        assessed = self.assess_candidates(exposed, selected=selected, source=source)
        # `project` reads `candidate["candidate_tool"]`, which is a NAME taken
        # from the profile, and only uses `profiles` on its pre-8B-2 branch --
        # the one taken when a candidate has no transition, which `assess` never
        # produces. It is given a name-keyed view so that branch keeps the
        # behaviour it had; nothing on the live path reads it.
        return project(assessed, boundary, held=current_capability(self.state),
                       profiles={k[1]: v for k, v in gw.profiles.items()},
                       selected=selected)

    # -- what the session holds ----------------------------------------------

    @property
    def held(self) -> list[str]:
        return self.state.produced_so_far()

    @property
    def capability(self) -> dict:
        return {axis: sorted(values) for axis, values in self.state.capability.items()}
