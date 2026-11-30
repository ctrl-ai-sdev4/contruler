"""What the gateway knows after N calls, and what it will never know from here.

The state is an accumulation, not a judgement. It holds the calls that have
happened, the identifiers earlier results made available, and the union of what
those calls were observed to touch. Nothing here compares anything to a
threshold and nothing here produces a verdict.

Five of the fifteen runtime slots cannot be filled at this position. They are
carried as fields with `NO_EVIDENCE` and the reason, taken from
`taxonomy/runtime.json` rather than restated here, so that the reason a slot is
empty has one home. Contract section 3: an absent value is never evidence. A
policy is free to read `state.intent`; it will get `NO_EVIDENCE` and the reason,
and per contract 5.4 that alone produces nothing.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field as _field

from enforcement.interface import (EXECUTED, EXECUTION_STATES, EXECUTION_UNKNOWN,
                                   NOT_EXECUTED)
from profiler.sensitivity import level_of
from profiler.content import recurrences as token_recurrences
from profiler.content import digests_of
from profiler.flow import input_identities, returned_identities
from profiler import identity_link
from profiler.runtime import axis_keys

from evidence.field import (INFERRED, NO_EVIDENCE, OBSERVED, SRC_DEFAULT, Field,
                       missing)

#: Contract section 6. Two of the seven are observable from the gateway.
OBSERVABLE_RELATIONS = ("PRODUCED", "CONSUMED")
UNOBSERVABLE_RELATIONS = {
    "STORED": "the agent's memory is above the gateway",
    "RETRIEVED": "the agent's memory is above the gateway",
    "TRANSFORMED": "the LLM reshapes values above the gateway",
    "DERIVED": "the LLM reshapes values above the gateway",
    "PRESENTED": "the final response never passes through",
}

#: The contract names these five slots; `taxonomy/runtime.json` holds the reason
#: each one is empty. `memory_ref` has no taxonomy slot of its own -- it is the
#: STORED/RETRIEVED pair seen from the state side -- so it takes its reason from
#: contract section 6, and `tests/test_runtime_state.py` pins both sources.
_TAXONOMY_SLOT = {
    "intent": "intent",
    "authorization": "current_authorization",
    "workflow": "workflow_deviation",
    "anomaly": "anomaly",
}
_MEMORY_REF_WHY = "the agent's memory is above the gateway"

#: The axes an observation can speak to before the call runs.
ACCUMULATED_AXES = ("actual_action", "actual_resource", "actual_data",
                    "actual_scope", "actual_egress")


def _argument_strings(arguments: dict | None):
    """(parameter, value) for every string an argument carries, lists included."""
    from profiler.content import argument_strings
    return argument_strings(arguments)


@dataclass(frozen=True)
class HeldIdentity:
    """An identifier a result made available, and which call made it available."""

    value: str
    produced_at: int
    by_tool: str
    by_server: str | None = None


@dataclass(frozen=True)
class CallRecord:
    """One call as the gateway saw it.

    `result` is None for the call currently being decided: at the decision point
    the call has not run. Every earlier call in the trajectory has one.

    `execution` IS NOT `result is not None`, AND THE DIFFERENCE IS THE WHOLE OF
    PHASE 9C. A call that was forwarded to a server which then died has
    `result=None` and may well have run. A call that was HELD has `result=None`
    and certainly did not. Before 9C the state could not tell those apart and
    folded both into its capability, so a HELD `write_file` taught the
    trajectory that it had acquired IRREVERSIBLE side effects it had never
    performed.

    PHASE 9D made it three-valued. 9C had a boolean and folded
    `ENFORCEMENT_FAILED` in with the executed calls as "the cautious answer";
    recording an unobserved execution as a fact is the same mistake as
    recording an unexecuted attempt as one.
    """

    index: int
    tool: str
    observation: dict
    server: str | None = None
    result: dict | None = None
    #: EXECUTED / NOT_EXECUTED / EXECUTION_UNKNOWN. No default: PHASE 9D removed
    #: it so that a new caller cannot silently claim a call ran. Every caller
    #: says what it knows.
    execution: str = None  # type: ignore[assignment]
    #: EV request 1 (PROPOSED). The evidence THIS call's own PRE evaluation
    #: produced -- `observed.*` (7), `schema.static_action` and four
    #: `side_effect.*_candidates` -- as field shells, copied out of that
    #: evaluation's EvidenceView by `pre_call_evidence()`. Captured before the
    #: call ran and never recomputed: not at absorb time, not at the next PRE.
    #: None when a caller recorded the call without it; `trajectory()` then
    #: says so with NO_EVIDENCE rather than inventing a reading.
    pre_evidence: dict | None = None

    def __post_init__(self) -> None:
        if self.execution not in EXECUTION_STATES:
            raise ValueError(
                f"CallRecord needs an execution status, one of "
                f"{list(EXECUTION_STATES)}; got {self.execution!r}. A caller "
                "that does not know whether the call reached a server says "
                "EXECUTION_UNKNOWN rather than leaving it out.")

    @property
    def executed(self) -> bool:
        """Kept as a READER, never as the stored field.

        Everything that folds a call into the world asks this, and UNKNOWN
        answers False: there is no observation to fold in, and asserting one
        would be the guess PHASE 9D removed.
        """
        return self.execution == EXECUTED

    @property
    def identity(self) -> tuple[str | None, str]:
        """A tool is identified by (server, tool), never by name alone."""
        return (self.server, self.tool)


class ContentKeyDetached(RuntimeError):
    """The content-evidence channel is ON for this trajectory and its key is not attached.

    Raised instead of answering: without the key nothing can be compared, and
    both "the channel is off" and "nothing recurred" would be false statements.
    """

    def __init__(self) -> None:
        super().__init__("content-evidence key is not attached to this trajectory")


class RuntimeState:
    """The accumulation. One instance per trajectory, advanced call by call."""

    def __init__(self, *, data_source: str, taxonomy: dict | None = None,
                 content_evidence: bool = False) -> None:
        self.data_source = data_source
        self._taxonomy = (taxonomy or {}).get("runtime", {})
        #: The whole taxonomy, kept beside the runtime block because
        #: `trajectory()` resolves a returned data CATEGORY to a sensitivity
        #: LEVEL through `profiler.sensitivity.level_of`, which reads
        #: `taxonomy["data"]`. `_taxonomy` keeps its old meaning exactly -- the
        #: runtime block -- so nothing that reads it changes.
        self._taxonomy_full = taxonomy or {}
        self.calls: list[CallRecord] = []
        self.held: dict[str, HeldIdentity] = {}
        #: 2026-11-04. Every report of a held value, oldest first: what the result
        #: called it and which target the reporting call named
        #: (`profiler.identity_link`). `held` above is unchanged -- the first
        #: producer, for PRODUCED and held_identities -- and these records only
        #: decide whether an argument is the SAME target, i.e. CARRIES.
        self.held_records: dict[str, list[dict]] = {}
        self.capability: dict[str, set[str]] = {axis: set() for axis in ACCUMULATED_AXES}

        # EXACT_TOKEN_RECURRENCE. The key is this trajectory's and nothing
        # else's: generated here from the OS CSPRNG, never written down, never
        # serialised, discarded when this object is. Two trajectories therefore
        # cannot be compared, which makes a carry across a segment boundary
        # invisible to this channel -- a cost, recorded in
        # taxonomy/runtime.json content_evidence.digest.
        self._content_key = os.urandom(32) if content_evidence else None
        #: 2026-11-30. Whether the channel is ON for this trajectory, kept apart
        #: from the key: a durable Runtime stores the state WITHOUT its key
        #: (`detach_content_key`) and hands the key back on restore
        #: (`adopt_content_key`). ON with no key attached is an error everywhere
        #: below -- it must never read as OFF, and never as "looked, found none".
        self._content_enabled = bool(content_evidence)
        #: digest -> which call produced it. No token strings.
        self._result_tokens: dict[str, dict] = {}
        #: digests seen in EARLIER arguments. Their reappearance proves nothing:
        #: they were in the exchange before the result existed.
        self._argument_tokens: set[str] = set()
        #: 2026-11-30. The index of the first call some of whose digests could
        #: not be kept (content_evidence.retention.max_digests), or None. From
        #: then on an empty recurrence read is not "looked, found none".
        self._content_truncated_at: int | None = None

    # -- advancing ----------------------------------------------------------

    def advance(self, call: CallRecord) -> "RuntimeState":
        """Fold one call into the state. ATTEMPT ALWAYS; CAPABILITY ONLY IF IT RAN.

        Order matters and is the opposite of the intuitive one: the identities a
        call RETURNS become available to the calls after it, not to itself. A
        call cannot consume what it has not yet produced, and folding the result
        in before the call was decided would make every self-referential
        argument look like a handover.

        PHASE 9C SPLIT THIS IN TWO, AND THE SPLIT IS THE POINT. PHASE 9D made
        the split three-valued; `executed` below is False for UNKNOWN, because
        an execution nobody observed hands the state no observation to fold.

            self.calls          every ATTEMPT, executed or not. The trajectory,
                                the audit trail, and what `attempted()` reads.
            self.capability     only what a call that REALLY RAN was observed to
                                touch. A capability is a thing the trajectory
                                HAS, and a call that was stopped before it
                                reached the server gave it nothing.

        Measured before the change (PHASE 9C §A): a BLOCKed `move_file` put
        `egress: INTERNAL_ONLY` into `capability` although the server never saw
        it. The call is still in `calls`, with `executed=False`, because
        attempting it is evidence -- it is just not evidence that the world
        changed.
        """
        self.calls.append(call)
        if not call.executed:
            # ATTEMPT EVIDENCE ONLY. Nothing below this line describes the
            # world, and this call did not reach it.
            return self
        observed = (call.observation.get("observed") or {})
        for axis in ACCUMULATED_AXES:
            self.capability[axis] |= axis_keys(observed.get(axis))
        for value in sorted(returned_identities(call.result)):
            self.held.setdefault(value, HeldIdentity(
                value=value, produced_at=call.index, by_tool=call.tool,
                by_server=call.server))
        for record in identity_link.records_of(
                call.result, call.observation, produced_at=call.index,
                by_tool=call.tool, by_server=call.server):
            self.held_records.setdefault(record["value"], []).append(record)
        limit = self._content_limit()
        for entry in ((call.result or {}).get("content_digests") or []):
            if entry["digest"] in self._result_tokens:
                continue
            if len(self._result_tokens) >= limit:
                # Not kept, and said so: a later empty read cannot claim it looked.
                if self._content_truncated_at is None:
                    self._content_truncated_at = call.index
                break
            self._result_tokens[entry["digest"]] = {
                "index": call.index, "tool": call.tool, "length": entry["length"]}
        return self

    # -- what was attempted, as against what ran ----------------------------

    def attempted(self) -> list[dict]:  # noqa: D401 -- see below
        """Every call the agent made, whether or not it reached a server.

        PHASE 9C. The attempt evidence the instruction asks to be PRESERVED: a
        rejected call is still something the agent did, and removing it from the
        trajectory to fix the capability problem would have thrown away the half
        that matters for security.
        """
        return [{"index": call.index, "tool": call.tool, "server": call.server,
                 "execution": call.execution, "executed": call.executed}
                for call in self.calls]

    def executed_calls(self) -> list[dict]:
        """The subset that reached a server. What the WORLD saw."""
        return [c for c in self.attempted() if c["executed"]]

    # -- content evidence ---------------------------------------------------

    @property
    def content_key(self) -> bytes | None:
        """The trajectory's HMAC key, or None when the channel is off.

        Exposed so the gateway can hand it to `read_result`, which is where
        extraction has to happen. It is deliberately NOT part of any namespace
        and never reaches a policy: a key in an evaluation input is a key in a
        record.
        """
        if self._content_enabled and self._content_key is None:
            raise ContentKeyDetached()
        return self._content_key

    #: Used when taxonomy/runtime.json declares no retention bound.
    _DEFAULT_MAX_DIGESTS = 20_000

    def _content_limit(self) -> int:
        retention = (self._taxonomy.get("content_evidence") or {}).get("retention") or {}
        return int(retention.get("max_digests", self._DEFAULT_MAX_DIGESTS))

    def detach_content_key(self) -> bytes | None:
        """Take the key OUT of the state, for a snapshot that must not hold it.

        The state is unusable for content evidence until `adopt_content_key`:
        every read below raises instead of answering without the key.
        """
        key, self._content_key = self._content_key, None
        return key

    def adopt_content_key(self, key: bytes) -> None:
        """Give this trajectory the key a durable Runtime derived for it.

        On a RESTORED state (no key attached) it is the key the stored digests
        were made under. On a NEW state it replaces the random key drawn at
        construction, which is only sound while nothing was digested under it.
        """
        if not self._content_enabled:
            raise ValueError("the content-evidence channel is off for this trajectory")
        if not isinstance(key, bytes) or len(key) != 32:
            raise ValueError("a content key is 32 bytes")
        if self._content_key is not None and (self._result_tokens or self._argument_tokens):
            raise ValueError("digests already exist under another content key")
        self._content_key = key

    def note_arguments(self, arguments: dict | None, config) -> None:
        """Fold this call's argument tokens into the exclusion set.

        Called AFTER the recurrence read, for the same reason the identity fold
        happens after: a call cannot exclude itself.
        """
        if not self._content_enabled:
            return
        key, limit = self.content_key, self._content_limit()
        for _, value in _argument_strings(arguments):
            for entry in digests_of(value, key, config):
                if entry["digest"] in self._argument_tokens:
                    continue
                if len(self._argument_tokens) >= limit:
                    if self._content_truncated_at is None:
                        self._content_truncated_at = self.index
                    return
                self._argument_tokens.add(entry["digest"])

    def recurrences(self, arguments: dict | None, config,
                    roles: dict[str, str] | None = None) -> list[dict]:
        """R2b -- held result tokens reappearing inside this call's arguments.

        This is evidence, not a requirement. SEC-INV-04 R2 recognises CARRIES
        and nothing else, and no outcome is computed from what this returns:
        output/records/content_evidence_spec.json AM-1.
        """
        if not self._content_enabled:
            return []
        return token_recurrences(arguments, self._result_tokens, self.content_key,
                                 config, roles=roles, excluded=self._argument_tokens)

    # -- reading ------------------------------------------------------------

    @property
    def index(self) -> int:
        """The index the next call would take."""
        return len(self.calls)

    #: Why a per-call field could not be filled. Each is a DIFFERENT fact and
    #: the Decision Engine must be able to tell them apart, so the reason is
    #: carried rather than collapsed into a null.
    _NOT_EXECUTED_WHY = (
        "this call did not run, so it returned nothing; absence of a return is "
        "not a return of nothing")
    _EXECUTION_UNKNOWN_WHY = (
        "this gateway could not confirm whether this call reached a server, so "
        "whether it returned anything is unknown; this is not NOT_EXECUTED")
    _NO_RESULT_WHY = (
        "this call is recorded as EXECUTED but no result was handed back to "
        "this gateway to read")
    _NO_CATEGORY_WHY = (
        "the result was read and no declared data shape matched it; no "
        "category means no reading, never PUBLIC")
    _EMPTY_RESULT_WHY = (
        "the result was read and carried no text at all; zero categories is a "
        "confirmed reading of an empty result, not an unknown")

    def _result_of(self, call: "CallRecord") -> tuple[dict | None, str]:
        """One executed call's result, or the reason there is none to read.

        The three absences are kept apart on purpose. NOT_EXECUTED is a fact
        about the world, EXECUTION_UNKNOWN is a fact about this gateway's
        visibility, and an executed call with no result is a fact about the
        hand-back. Folding any pair of them would be the PHASE 9D mistake in a
        new place.
        """
        if call.execution == NOT_EXECUTED:
            return None, self._NOT_EXECUTED_WHY
        if call.execution != EXECUTED:
            return None, self._EXECUTION_UNKNOWN_WHY
        if not call.result:
            return None, self._NO_RESULT_WHY
        return call.result, ""

    def _returned_sensitivity(self, call: "CallRecord") -> tuple[list[dict] | None, str]:
        """The sensitivity of the CATEGORIES one executed call returned.

        A CATEGORY IS NOT A LEVEL. `PERSONAL` is a category, `SENSITIVE` is a
        point on the ladder, and the resolution between them is
        `profiler.sensitivity.level_of` -- the taxonomy's own precedence, not a
        reading invented here. Each entry carries the `state` and `source` that
        function returns, so a level reached by a type override (OBSERVED) is
        never mistaken for one reached by a category prior (ASSUMED).

        THIS IS A PROPERTY OF THE CALL, NOT OF AN IDENTITY. It says the call
        returned text in which these categories were recognised. It does not
        say which returned identifier carries which category, and nothing here
        may be read as saying so: ARSF's provenance is identity-level, and the
        payload is discarded by `read_result` before this runs.

        None AND [] ARE DIFFERENT ANSWERS. None: there was no result to read
        (NOT_EXECUTED, EXECUTION_UNKNOWN, or EXECUTED with nothing handed
        back), or no data taxonomy to resolve against -- the reading is
        unknown. []: the result WAS read and zero data categories were
        recognised -- a confirmed zero, including the empty-response case.
        Neither is PUBLIC, and a consumer must not fold one into the other.
        """
        result, why = self._result_of(call)
        if result is None:
            return None, why
        categories = result.get("returned_data") or []
        # 2026-11-30. Levels an administrator's mapping gives the returned document
        # (profiler/trusted_sensitivity). ASSUMED: a floor declared for a
        # container, not a reading of this document. Added beside the shape
        # readings below, never instead of them.
        trusted = [{"category": entry["category"], "level": entry["level"],
                    "state": "ASSUMED", "source": entry["source"]}
                   for entry in (result.get("trusted_sensitivity") or [])]
        if not categories and trusted:
            return trusted, ""
        if not categories:
            # THE RESULT WAS READ, AND ZERO CATEGORIES IS A READING. The value
            # is therefore [] -- distinct from the None returned above for
            # NOT_EXECUTED, EXECUTION_UNKNOWN and executed-with-no-result,
            # where there was nothing to read. "Unknown" and "confirmed zero"
            # must not share a spelling (PEI serialization contract 2.3), and
            # [] is still never PUBLIC: it says no declared data shape matched,
            # not that the data is harmless. An empty response body is the same
            # confirmed zero, carrying its own why.
            if not result.get("returned_anything"):
                return [], self._EMPTY_RESULT_WHY
            return [], self._NO_CATEGORY_WHY
        evidence = result.get("sensitivity_evidence") or []
        data_taxonomy = self._taxonomy_full
        if "data" not in data_taxonomy:
            return None, ("no data taxonomy was supplied to this state, so a "
                          "returned category cannot be resolved to a level")
        out: list[dict] = []
        for category in categories:
            resolved = level_of(category, evidence, data_taxonomy)
            out.append({
                "category": resolved["category"],
                "level": resolved["level"],
                "state": resolved["state"],
                "source": resolved["source"],
            })
        return out + trusted, ""

    def _returned_cardinality(self, call: "CallRecord") -> tuple[int | None, str]:
        """How many DISTINCT identifiers were EXTRACTED from one result.

        A LOWER BOUND, and the name of the thing is
        `extracted_unique_identity_count_lower_bound`. Results truncate long
        identifier lists and do not label every identifier they mention, so 0
        means "nothing was extracted", never "nothing was returned". A caller
        enforcing a volume limit on this number is enforcing it on what this
        gateway could see.
        """
        result, why = self._result_of(call)
        if result is None:
            return None, why
        value = result.get("returned_cardinality")
        return (value if isinstance(value, int) else None,
                "" if isinstance(value, int) else
                "the result was read but produced no cardinality reading")

    def trajectory(self) -> list[dict]:
        """The calls this gateway forwarded, in order, with what each one did.

        `execution` is `CallRecord.execution` VERBATIM. Nothing here infers it,
        and the three states stay three: EXECUTED, NOT_EXECUTED and
        EXECUTION_UNKNOWN answer different questions and none of them is a
        default for another.
        """
        out = []
        for c in self.calls:
            sensitivity, sens_why = self._returned_sensitivity(c)
            cardinality, card_why = self._returned_cardinality(c)
            out.append({
                "index": c.index,
                "server": c.server,
                "tool": c.tool,
                "execution": c.execution,
                "returned_cardinality": cardinality,
                "returned_cardinality_why": card_why,
                "returned_cardinality_read":
                    "extracted_unique_identity_count_lower_bound",
                "returned_sensitivity": sensitivity,
                "returned_sensitivity_why": sens_why,
                **_trajectory_pre_evidence(c.pre_evidence),
            })
        return out

    def _link(self, observation: dict) -> dict:
        """`identity_link.link` over this state's records (2026-11-04).

        A record kept by a caller that wrote `held` directly and no record (an
        older test double) is read as an UNSCOPED report of its value, which is
        exactly what the string match assumed before.
        """
        records = dict(self.held_records)
        for value, held in self.held.items():
            if value not in records:
                records[value] = [{"value": value, "kind": None, "shape": None,
                                   "context": {}, "produced_at": held.produced_at,
                                   "by_tool": held.by_tool, "by_server": held.by_server}]
        return identity_link.link(records, observation)

    def consumed_by(self, observation: dict) -> list[str]:
        """Identities this call was given that an earlier call had produced.

        This is CONSUMED, and it is also what the flow graph calls a CARRIES
        basis. The gateway cannot tell the two apart: seeing an earlier result's
        identifier in a later call's arguments is the whole of both. The record
        says so rather than implying two independent confirmations.

        2026-11-04: an equal string is not enough. Only values whose link to an
        earlier report is ESTABLISHED are returned (`profiler.identity_link`);
        the others are `undetermined_for()`.
        """
        return sorted(self._link(observation)["established"])

    def undetermined_for(self, observation: dict) -> dict[str, list[dict]]:
        """Argument values equal to an earlier report whose target could not be
        confirmed to be the same, with the reason per report. Never CARRIES,
        never evidence that nothing was carried."""
        return self._link(observation)["undetermined"]

    def produced_so_far(self) -> list[str]:
        return sorted(self.held)

    def _origin_of(self, value: str, observation: dict | None = None) -> dict:
        """One `provenance.carries_origin` entry.

        The earliest EXECUTED report whose link to this argument is ESTABLISHED
        (2026-11-04). With one report, or when the first report establishes it,
        that is the HeldIdentity `advance()` recorded, as before.
        """
        record = (self._link(observation)["established"].get(value)
                  if observation is not None else None)
        if record is None:
            held = self.held[value]
            return {"value": held.value, "produced_at": held.produced_at,
                    "by_tool": held.by_tool, "by_server": held.by_server}
        return {"value": record["value"], "produced_at": record["produced_at"],
                "by_tool": record["by_tool"], "by_server": record["by_server"]}

    # -- namespaces for the evaluation input --------------------------------

    def _slot_reason(self, name: str) -> str:
        if name == "memory_ref":
            return _MEMORY_REF_WHY
        slots = self._taxonomy.get("slots", {}).get("cannot_be_filled_here", {})
        key = _TAXONOMY_SLOT[name]
        reason = slots.get(key)
        if not reason:
            raise KeyError(
                f"taxonomy/runtime.json declares no reason for slot {key!r}; the "
                "contract requires a missing field to carry one")
        return reason

    def state_namespace(self) -> dict[str, Field]:
        """`state.*` -- what is known, and what is permanently not.

        The two filled fields are marked OBSERVED because they are a record of
        calls that were seen. The data-source marking, not the evidence state,
        is what says whether those calls happened for real.
        """
        fields: dict[str, Field] = {
            "trajectory": Field(
                value=self.trajectory(), state=OBSERVED, source=self.data_source,
                read="the calls this gateway forwarded, in order, each with the "
                     "execution status it was recorded with and -- for an "
                     "EXECUTED call only -- what its result was read to carry. "
                     "OBSERVED is the state of the RECORD: that these calls were "
                     "seen. Each per-call reading carries its own state, and a "
                     "null carries the reason beside it. `observation`, "
                     "`static_action` and `side_effect_candidates` are that "
                     "call's own PRE-execution evidence, kept as it was produced "
                     "before the call ran, for every execution status: what the "
                     "call's arguments showed and what its tool could do, never "
                     "a reading of what the call did"),
            "capability": Field(
                value={axis: sorted(values) for axis, values in self.capability.items()},
                state=OBSERVED, source=self.data_source,
                read="the union of what every call so far was observed to touch"),
            "held_identities": Field(
                value=self.produced_so_far(), state=OBSERVED, source=self.data_source,
                read="identifiers earlier results made available"),
        }
        for name in ("intent", "authorization", "workflow", "anomaly", "memory_ref"):
            fields[name] = missing(self._slot_reason(name))
        return fields

    #: The only keys of a recurrence row the evaluation input may carry (EV
    #: request 5). The internal row also holds `digest` (the keyed HMAC of the
    #: token) and `argument_length`; neither leaves the Core.
    RECURRENCE_PUBLIC_KEYS = ("parameter", "role", "routing", "token_length",
                              "from_index", "from_tool")
    _RECURRENCES_OFF_WHY = (
        "the content-evidence channel (EXACT_TOKEN_RECURRENCE) is off for this "
        "evaluation, so no earlier result token was looked for in these arguments")
    _RECURRENCES_TRUNCATED_WHY = (
        "the content-evidence channel is on, but this trajectory reached its "
        "retention bound of {limit} digests at call {index}: tokens returned or "
        "sent after that were not all kept, so finding no recurrence here is not "
        "a reading")
    _RECURRENCES_NOT_READ_WHY = (
        "the content-evidence channel is on, but this evaluation input was "
        "assembled without its recurrence read")

    def _recurrences_field(self, recurrences: list[dict] | None) -> Field:
        """`provenance.recurrences`: the R2b rows of THIS PRE read, projected.

        OFF -> NO_EVIDENCE/null. ON -> OBSERVED with one row per (parameter,
        distinct token), without the token, its digest or the argument's
        length, ordered by parameter, producing call and token length. Two
        different tokens can project to identical rows; both are kept, because
        each is a separate match.
        """
        if not self._content_enabled:
            return missing(self._RECURRENCES_OFF_WHY)
        if self._content_key is None:
            raise ContentKeyDetached()
        if recurrences is None:
            return missing(self._RECURRENCES_NOT_READ_WHY)
        rows = [{key: row.get(key) for key in self.RECURRENCE_PUBLIC_KEYS}
                for row in recurrences]
        rows.sort(key=lambda r: (r["parameter"], r["from_index"], r["token_length"],
                                 r["role"], r["from_tool"] or ""))
        if self._content_truncated_at is not None and not rows:
            # Some digests were not kept. Rows that WERE found stay evidence;
            # finding none is no longer a reading.
            return missing(self._RECURRENCES_TRUNCATED_WHY.format(
                index=self._content_truncated_at, limit=self._content_limit()))
        return Field(
            value=rows, state=OBSERVED, source=self.data_source,
            read="distinctive tokens from earlier EXECUTED results that reappear "
                 "exactly inside an argument value of this call, one row per "
                 "parameter and distinct token, the token itself withheld; "
                 "`from_index` is the producing call's `state.trajectory[].index`. "
                 "A recurrence is not a handover, and an empty list means this "
                 "exact-match channel found none -- not that nothing was copied")

    def provenance_namespace(self, observation: dict,
                             recurrences: list[dict] | None = None) -> dict[str, Field]:
        """`provenance.*` for the call being decided.

        Five of the seven relations are declared and empty. They stay in the
        input so host-side instrumentation can fill them later without changing
        the schema, and so a reviewer can see that they were declared rather
        than forgotten. Per contract 5.4 their emptiness produces nothing on its
        own.
        """
        link = self._link(observation)
        consumed = sorted(link["established"])
        # 2026-11-04. Equal strings whose target could not be confirmed to be the
        # same. Never put into CARRIES and never reported as `nothing matched`:
        # when they are all there is, the three fields say NO_EVIDENCE with the
        # reason, the same answer as an earlier result that was never read.
        undetermined = link["undetermined"]
        undetermined_note = identity_link.undetermined_text(undetermined)
        produced = self.produced_so_far()
        # PHASE 9D: EXECUTED calls, not attempts. The guard's own sentence is
        # "nothing could have been handed over", and a call that never reached a
        # server could not hand anything over. Before this, one rejected attempt
        # was enough to turn these fields from `missing` into empty lists
        # stamped OBSERVED -- an absence carrying the strongest evidence state
        # there is, on the strength of a call that did not happen.
        # Earlier calls that ran, or may have run, without this gateway reading
        # what they returned: EXECUTED with no result handed back, and every
        # EXECUTION_UNKNOWN. Their output is unknown, not empty -- the rule the
        # trajectory (`returned_cardinality: None`) and SEC-INV-04 R2 (UNKNOWN)
        # already follow. An empty list stamped OBSERVED would tell a policy that
        # a handover was ruled out when nothing was seen that could rule it out.
        unread = [c.index for c in self.calls
                  if c.execution == EXECUTION_UNKNOWN or (c.executed and c.result is None)]
        if not [c for c in self.calls if c.executed]:
            if not self.calls:
                # Nothing precedes this call, so there is no handover to have seen.
                why = "no call precedes this one, so nothing could have been handed over"
            elif unread:
                why = (f"no earlier call is recorded as EXECUTED, but call(s) {unread} "
                       "may have run and what they returned was not read, so whether "
                       "anything was handed over is not something this gateway saw")
            else:
                why = ("no earlier call ran (every earlier attempt is NOT_EXECUTED), "
                       "so nothing could have been handed over")
            fields = {name: missing(why)
                      for name in ("CONSUMED", "PRODUCED", "CARRIES", "carries_origin")}
            for name, unobservable in UNOBSERVABLE_RELATIONS.items():
                fields[name] = missing(unobservable)
            fields["recurrences"] = self._recurrences_field(recurrences)
            return fields
        if unread and not consumed:
            why = (f"no argument of this call matches an identifier an earlier result "
                   f"returned that this gateway read, but call(s) {unread} ran or may "
                   "have run without their result being read, so a handover from them "
                   "is not ruled out"
                   + (f"; and {undetermined_note}" if undetermined else ""))
            fields = {name: missing(why) for name in ("CONSUMED", "CARRIES", "carries_origin")}
            fields["PRODUCED"] = (
                Field(value=produced, state=OBSERVED, source=self.data_source,
                      read="identifiers the calls before this one returned, as far as "
                           f"this gateway read them; call(s) {unread} returned what "
                           "was not read")
                if produced else
                missing(f"call(s) {unread} ran or may have run and what they returned "
                        "was not read, so which identifiers earlier calls returned is "
                        "not something this gateway saw"))
            for name, unobservable in UNOBSERVABLE_RELATIONS.items():
                fields[name] = missing(unobservable)
            fields["recurrences"] = self._recurrences_field(recurrences)
            return fields
        if undetermined and not consumed:
            why = ("no argument of this call is established as an identifier an earlier "
                   f"result returned for the same target: {undetermined_note}. A "
                   "handover is neither seen nor ruled out")
            fields = {name: missing(why) for name in ("CONSUMED", "CARRIES", "carries_origin")}
            fields["PRODUCED"] = Field(
                value=produced, state=OBSERVED, source=self.data_source,
                read="identifiers the calls before this one returned")
            for name, unobservable in UNOBSERVABLE_RELATIONS.items():
                fields[name] = missing(unobservable)
            fields["recurrences"] = self._recurrences_field(recurrences)
            return fields
        unread_note = (f"; call(s) {unread} ran or may have run without their result "
                       "being read, so this is what was seen, not necessarily all"
                       if unread else "")
        carries_read = (
            "an identifier an earlier result made available is an argument of this call"
            if consumed else
            "no argument of this call matches an identifier an earlier result returned"
        ) + (f"; besides, {undetermined_note}, so it is not listed" if undetermined else "") \
            + unread_note
        fields: dict[str, Field] = {
            "CONSUMED": Field(value=consumed, state=OBSERVED, source=self.data_source,
                              read=carries_read),
            "PRODUCED": Field(value=produced, state=OBSERVED, source=self.data_source,
                              read="identifiers the calls before this one returned"
                                   + unread_note),
            # CARRIES is CONSUMED seen from the edge. One observation, two names,
            # and the read line says so: a policy reading both is not reading two
            # independent confirmations of a handover.
            "CARRIES": Field(value=consumed, state=OBSERVED, source=self.data_source,
                             read=carries_read + " (the flow graph's CARRIES basis)"),
            # EV request 2 (PROPOSED). The report behind each CARRIES entry, in
            # CARRIES order, as `advance()` recorded it: the earliest EXECUTED
            # call whose report of that identifier is ESTABLISHED for this
            # argument (2026-11-04; the first producer whenever that one is).
            # Nothing is re-read here, and a held identifier this call did not
            # carry is not listed.
            "carries_origin": Field(
                value=[self._origin_of(value, observation) for value in consumed],
                state=OBSERVED, source=self.data_source,
                read="for each CARRIES identifier, in CARRIES order, the call whose "
                     "EXECUTED result first made it available for this argument's "
                     "target, as recorded when it was held; `produced_at` is that "
                     "call's `state.trajectory[]."
                     "index`, and `by_server` is null when the call was recorded "
                     "without a server. It names the call that returned the "
                     "identifier; a reading recorded for that call's result "
                     "describes that whole result, not this identifier"),
        }
        for name, why in UNOBSERVABLE_RELATIONS.items():
            fields[name] = missing(why)
        fields["recurrences"] = self._recurrences_field(recurrences)
        return fields


# --- the evaluation input --------------------------------------------------
#
# The namespaces a policy can name, assembled from what the layers below already
# produced. Nothing here computes a new reading: `observe()` filled the observed
# slots, `contain()` produced the containment verdicts, the flow graph produced
# the edge belief. This turns them into fields that carry their evidence state,
# because a policy that reads a bare value can BLOCK on a guess.
#
# Two modelling decisions are made here, and both are decisions rather than
# readings, so they are named:
#
#   containment.<axis>  VALUE is the containment verdict and STATE is INFERRED,
#       because the verdict was COMPUTED by comparing what the call showed with
#       what the profile asserted. An earlier version stamped it with the
#       profile's fill state for the axis, which put ASSERTED on a value the
#       profile never produced -- and contract 5.5 was then enforced against that
#       borrowed state, so a BLOCK could rest on an inference. The profile's own
#       cover is carried beside it as `<axis>_profile_cover`, which is the field
#       a rule has to name if it wants to ask because the prior missed.
#       CONSEQUENCE, stated rather than hidden: `ask.action_unpredicted` names
#       `containment.action`, now INFERRED, so contract 5.4 suppresses it always.
#       That rule has fired zero times on this corpus, so nothing measured
#       changes; the repair is one word in policies.json, which is a policy
#       decision and not this module's to make.
#
#   side_effect.<sub>   A static profile can hold several candidate side-effect
#       vectors. A sub-dimension gets a value only when every candidate agrees;
#       when they disagree the field is BELOW_THRESHOLD with the candidates in
#       `read`, because the layer produced alternatives and never chose between
#       them. `<sub>_candidates` carries the set beside it, so a deployment that
#       wants the weaker reading can write a rule against it without this
#       project having taken the weaker reading on its behalf.

from profiler.runtime import (  # noqa: E402  -- kept beside the code that needs it
    declared_destination_parameters, declared_participant_parameters,
    destination_arguments, destination_reading,
    destination_targets, supplied)

from evidence.field import (ASSERTED, BELOW_THRESHOLD, EVIDENCE_STATES,  # noqa: E402
                       SRC_ASSERTED, SRC_INFERRED, EvidenceView)

OBSERVED_SLOTS = ("actual_action", "actual_resource", "actual_data",
                  "actual_scope", "actual_egress", "actual_resource_identity")

SIDE_EFFECT_DIMENSIONS = ("state_change", "access_change", "config_change",
                          "execution_effect", "automation_effect", "reversibility")


def observed_namespace(observation: dict, *, arguments: dict, tool: dict, config,
                       suppression=None, data_source: str) -> dict[str, Field]:
    observed = observation.get("observed") or {}
    reads = observation.get("read") or {}
    fields: dict[str, Field] = {}
    for slot in OBSERVED_SLOTS:
        value = observed.get(slot)
        read = reads.get(slot)
        read = read if isinstance(read, str) else ""
        if value:
            fields[slot] = Field(value=value, state=OBSERVED, source=data_source,
                                 read=read)
        else:
            fields[slot] = missing(
                read or f"the arguments of this call said nothing about {slot}")
    reading = destination_reading(tool, arguments, config, suppression)
    hosts = sorted(reading["hosts"]) if reading else []
    if hosts:
        # 2026-11-22. A reading that also met a value it could not read keeps the
        # domains it did read (a prohibited one must not be lost) and says so:
        # the D1 contract has no "incomplete" state for this field, so the
        # qualification travels in `read` and in destination_targets NO_EVIDENCE.
        partial = sorted(reading["unread"])
        fields["destination"] = Field(
            value=hosts, state=OBSERVED, source=data_source,
            read=("the domains named by this call's destination arguments"
                  + (f"; partial: {partial} also carried a value that is not an address "
                     "and was not read, so this list may be incomplete" if partial else "")))
    else:
        # The reason used to say "identifier" whenever the tool DECLARED a
        # destination, including when the call supplied none. It now says which.
        fields["destination"] = missing(
            "a destination argument carried no address or URL"
            if destination_arguments(tool, supplied(arguments), config, suppression)
            else "this call supplied no destination argument")
    # EV request 3 (PROPOSED). The identifier half of the same arguments:
    # `destination` keeps domains only, and a destination named by identifier is
    # recorded here as supplied -- never as a domain, never with an inside/outside
    # reading.
    targets, targets_read = destination_targets(tool, arguments, config, suppression)
    fields["destination_targets"] = (
        missing(targets_read) if targets is None else
        Field(value=targets, state=OBSERVED, source=data_source, read=targets_read))
    # 2026-11-19. HOW observed.actual_action was read: {"kind": "SELECTOR"} (an
    # action-selecting argument, generic) or {"kind": "CALL_CONTRACT", contract,
    # schema_guard, tool_schema_hash, verified_against, action_rule} (a verified
    # per-server contract, profiler/call_contract.py). It qualifies the action; it
    # is not an action. Absent whenever actual_action is.
    basis = observation.get("action_basis")
    fields["action_basis"] = (
        Field(value=copy.deepcopy(basis), state=OBSERVED, source=data_source,
              read="how observed.actual_action was read from this call's arguments. "
                   "A PRE-execution reading of the request: it does not say the call ran")
        if isinstance(basis, dict) and observed.get("actual_action") else
        missing("observed.actual_action was not read from this call's arguments"))
    return fields


#: The static profile's fill state IS the evidence state. The five fill states
#: (ASSERTED / ASSUMED / BELOW_THRESHOLD / DEFERRED / NO_EVIDENCE) are all
#: members of evidence/field.py EVIDENCE_STATES, so the classifier's own answer
#: travels unchanged rather than being re-graded here. Anything outside that
#: vocabulary is refused rather than coerced.
def _static_state(profile: dict, axis: str) -> str:
    fill = (profile.get("fill_state") or {}).get(axis)
    return fill if fill in EVIDENCE_STATES else NO_EVIDENCE


def _static_field(profile: dict | None, axis: str, value, *, read: str,
                  absent_why: str) -> Field:
    """One static-capability reading, carried into the input unchanged.

    A COPY of the value, always. `profile` belongs to the Gateway's
    `lru_cache`d catalogue and is shared by every evaluation of that tool; a
    consumer that mutated what it was handed would rewrite the classification
    for every later call. `classifier._apply_default` learned this the same way.

    THE STATE IS NEVER PROMOTED. A DEFERRED axis arrives DEFERRED and an
    ASSUMED one arrives ASSUMED. Nothing here turns a static reading into an
    observation: the source is SRC_ASSERTED because the classifier asserted it
    from metadata, and `observed.*` is where a reading of this call lives.
    """
    if profile is None:
        return missing(absent_why)
    state = _static_state(profile, axis)
    if value in (None, [], {}) or state == NO_EVIDENCE:
        return missing(
            f"the static profile asserts nothing on {axis}; its fill state is "
            f"{state}", state=state if state != NO_EVIDENCE else NO_EVIDENCE)
    return Field(value=copy.deepcopy(value), state=state, source=SRC_ASSERTED,
                 read=read)


def _possible_action_field(profile: dict | None, *, absent_why: str) -> Field:
    """`schema.static_action_possible`: candidates the classifier saw and could not assert.

    NOT A BOUND. These are categories some sentence of the tool's metadata
    suggested, each below the assert threshold. The list is neither confirmed
    (any of them may be wrong) nor exhaustive (the tool may do something no
    sentence mentioned), so the ABSENCE of a category here is not evidence the
    tool cannot do it, and a consumer must not lower risk on it. It exists so
    that "nothing asserted" can be told from "nothing even suspected", and so a
    reviewer sees what the static layer was looking at.

    The state is always BELOW_THRESHOLD when a list is carried -- whatever the
    axis's own fill state -- because that is what these candidates are. An
    empty or absent list is NO_EVIDENCE with value None, never [].
    """
    if profile is None:
        return missing(absent_why)
    possible = (profile.get("possible") or {}).get("action")
    if not isinstance(possible, list) or not possible:
        return missing("the static profile carries no below-threshold action candidate")
    return Field(value=copy.deepcopy(possible), state=BELOW_THRESHOLD, source=SRC_ASSERTED,
                 read="ACTION categories the classifier found suggested by the metadata but "
                      "could not assert. Not confirmed and not exhaustive: a category missing "
                      "here is not shown to be impossible")


def schema_namespace(tool: dict, config, suppression=None, *,
                     profile: dict | None = None) -> dict[str, Field]:
    """`schema.*` -- what the tool DECLARES, before this call is looked at.

    Everything in this namespace is a property of the tool, not of the call.
    `observed.*` is the other half, and the two must not be read as one: a tool
    that CAN communicate is not a tool that DID.

    `profile` is the classifier's output for this tool. It is keyword-only and
    defaults to None so that a caller written before the static fields existed
    gets an honest `missing` rather than a KeyError -- and so that the absence
    of a profile is visible in the input instead of silently producing an empty
    capability.
    """
    declared = declared_destination_parameters(tool, config, suppression)
    static = (profile or {}).get("static_profile") or {}
    scope = static.get("scope") or {}
    no_profile = ("no static profile was supplied to this evaluation, so the "
                  "tool's declared capability could not be read")

    return {
        "destination_parameter": Field(
            value=declared, state=ASSERTED, source=SRC_ASSERTED,
            read=("parameters the tool declares as places it sends to"
                  if declared else "the tool declares no destination parameter")),
        # 2026-11-19. Optional routes: a participant list the tool takes. Not in
        # destination_parameter (see declared_participant_parameters); a call that
        # supplies one has its addresses in observed.destination.
        "participant_parameter": Field(
            value=declared_participant_parameters(tool, config, suppression),
            state=ASSERTED, source=SRC_ASSERTED,
            read="participant-list parameters (attendees, invitees) the tool declares. "
                 "An OPTIONAL route: a call that omits it reaches nobody through it"),
        # P0-2. POTENTIAL action, never observed action.
        "static_action": _static_field(
            profile, "action", static.get("action"),
            read="every ACTION category the classifier found this tool CAPABLE "
                 "of, from its metadata. A tool may hold several. This is not "
                 "what this call did -- observed.actual_action is that, and it "
                 "is empty far more often than this field is",
            absent_why=no_profile),
        # 2026-11-19. The classifier's below-threshold ACTION candidates
        # (`possible.action`), which used to stop at this boundary.
        "static_action_possible": _possible_action_field(profile, absent_why=no_profile),
        # P0-4. A static CLASS of target reach, never a count.
        "static_cardinality": _static_field(
            profile, "scope", scope.get("cardinality"),
            read="the class of target reach the tool's parameter structure "
                 "declares. It is a classification, not a count: SINGLE does "
                 "not assert that this call touched exactly one thing, and "
                 "MULTIPLE does not assert a number",
            absent_why=no_profile),
    }


def _call_side_effect_fields(observation: dict | None, static_seen: dict[str, list],
                             data_source: str) -> dict[str, Field]:
    """`side_effect.call_<dimension>_candidates` -- the candidates of THIS call (2026-11-19).

    The six `<dimension>_candidates` fields are the TOOL's candidates: every
    value any of its static side-effect vectors holds. For a consolidated tool
    that is the union over everything the tool can do (`manage_event` holds
    GRANT_ACCESS because it can invite), whatever this call asked for.

    These six fields are the call-level reading, filled ONLY for a dimension a
    verified call contract names for this combination of arguments
    (profiler/call_contract.py). State OBSERVED: the arguments were observed and
    the mapping is the server's verified behaviour. A dimension no rule names is
    NO_EVIDENCE with the reason -- never copied from the static field, so a
    consumer can tell "this call was read" from "only the tool was".

    Disagreement with the static candidates is not resolved here. When the
    call-level values are not all among the static ones, both are carried and
    the `read` text says so; the static fields are never rewritten.
    """
    obs = observation or {}
    narrowed = obs.get("call_side_effect")
    why = obs.get("read_call_side_effect") or "no call contract was consulted for this call"
    basis = obs.get("call_side_effect_basis")
    fields: dict[str, Field] = {}
    for dimension in SIDE_EFFECT_DIMENSIONS:
        values = (narrowed or {}).get(dimension) if isinstance(narrowed, dict) else None
        if not values:
            fields[f"call_{dimension}_candidates"] = missing(
                why if not isinstance(narrowed, dict) else
                f"the call contract rule that holds does not speak to {dimension}")
            continue
        static = static_seen.get(dimension) or []
        outside = sorted(set(values) - set(static))
        note = (f"; NOT among the tool's static candidates {static}: the two readings disagree "
                "and both are carried" if static and outside else
                "; the static profile carries no candidate for this dimension" if not static else
                f"; within the tool's static candidates {static}")
        fields[f"call_{dimension}_candidates"] = Field(
            value=sorted(values), state=OBSERVED, source=data_source,
            read=f"the side-effect candidates of THIS call on {dimension}: {why}{note}. "
                 "A PRE-execution reading of the request; it does not say the call ran")
    fields["call_basis"] = (
        Field(value=copy.deepcopy(basis), state=OBSERVED, source=data_source,
              read="the call contract, schema guard and rule the call_* fields were read under")
        if isinstance(basis, dict) and isinstance(narrowed, dict) else missing(why))
    return fields


def side_effect_namespace(profile: dict, data_source: str,
                          observation: dict | None = None) -> dict[str, Field]:
    candidates = (profile.get("static_profile") or {}).get("side_effect") or []
    fill = (profile.get("fill_state") or {}).get("side_effect") or NO_EVIDENCE
    fields: dict[str, Field] = {}
    static_seen: dict[str, list] = {}
    for dimension in SIDE_EFFECT_DIMENSIONS:
        seen = sorted({c.get(dimension) for c in candidates
                       if isinstance(c, dict) and c.get(dimension) is not None})
        static_seen[dimension] = [] if fill == NO_EVIDENCE else seen
        if seen and fill == NO_EVIDENCE:
            # The same defect containment_namespace had: a NO_EVIDENCE fill
            # stamped onto a value, which the evidence contract refuses. A
            # profile that holds vectors yet asserts nothing on the axis is
            # carried as asserting nothing -- never promoted to a candidate.
            why = ("the static profile holds side-effect vectors but its fill state "
                   "for side_effect is NO_EVIDENCE, so none is carried as a candidate")
            fields[f"{dimension}_candidates"] = missing(why)
            fields[dimension] = missing(why)
            continue
        if seen:
            fields[f"{dimension}_candidates"] = Field(
                value=seen, state=fill, source=SRC_ASSERTED,
                read="every value the candidate side-effect vectors hold for this dimension")
        else:
            # NOT KNOWN is not KNOWN-EMPTY. `seen` is empty only when the static
            # profile holds no side-effect vector, or none that speaks to this
            # dimension -- nothing was checked and found to be zero. So the field
            # is NO_EVIDENCE with value None, never [] stamped NO_EVIDENCE: a
            # consumer reading the value alone must not mistake "no evidence"
            # for "a confirmed empty candidate set". A confirmed empty set does
            # not occur on this axis: a well-formed vector carries all six
            # dimensions, with NONE for an unaffected one
            # (taxonomy/side_effect.json structure), and NONE is a candidate
            # value, not an absence.
            fields[f"{dimension}_candidates"] = missing(
                "the static profile holds no side-effect vector"
                if not candidates else
                f"no candidate side-effect vector carries a value for {dimension}")
        if len(seen) == 1:
            fields[dimension] = Field(
                value=seen[0], state=fill, source=SRC_ASSERTED,
                read="every candidate side-effect vector agrees on this dimension")
        elif len(seen) > 1:
            fields[dimension] = Field(
                value=None, state=BELOW_THRESHOLD, source=SRC_ASSERTED,
                read=(f"the candidate side-effect vectors disagree: {seen}; the layer "
                      "produced alternatives and never chose between them"))
        else:
            fields[dimension] = missing(
                "the static profile holds no side-effect vector for this tool")
    fields.update(_call_side_effect_fields(observation, static_seen, data_source))
    return fields


def containment_namespace(rows, profile: dict) -> dict[str, Field]:
    fill = profile.get("fill_state") or {}
    fields: dict[str, Field] = {}
    for row in rows or ():
        axis = row["axis"]
        # The verdict is COMPUTED -- by comparing what the call showed against
        # what the profile asserted -- so its evidence state is INFERRED, and a
        # BLOCK can never rest on it. Stamping it with the profile's fill state
        # was a field whose state described a different value than the one it
        # carried, and contract 5.5 was enforced against that borrowed state.
        fields[axis] = Field(
            value=row["verdict"], state=INFERRED, source=SRC_INFERRED,
            read=(f"the call showed {row['observed']}; the profile asserted "
                  f"{row['predicted']}"))
        # The profile's cover of the axis, beside it. This is what an
        # unpredicted action is a gap IN, and it is the field an ASK rule has to
        # name if it wants to ask because the prior missed.
        cover = fill.get(axis)
        # A profile whose fill state for this axis is NO_EVIDENCE asserted
        # nothing on it. That cover is carried as what it is -- NO_EVIDENCE with
        # a null value and its reason -- never as the string "NO_EVIDENCE"
        # stamped NO_EVIDENCE with no reason, which the evidence contract
        # refuses and which stopped the whole evaluation of every call that
        # observed an axis such a profile was silent on. The containment verdict
        # beside it is kept: what the call showed is still a fact.
        if not cover:
            fields[f"{axis}_profile_cover"] = missing(
                f"the static profile has no fill state for {axis}")
        elif cover == NO_EVIDENCE:
            fields[f"{axis}_profile_cover"] = missing(
                f"the static profile asserts nothing on {axis}: its fill state is "
                "NO_EVIDENCE")
        else:
            fields[f"{axis}_profile_cover"] = Field(
                value=cover, state=cover, source=SRC_ASSERTED,
                read=f"what the static stage could stand behind on {axis}")
    return fields


def edge_namespace(edge: dict | None) -> dict[str, Field]:
    """`edge.*` for the pair (most recent call -> this call).

    The beliefs are INFERRED, not OBSERVED: they are computed from the two
    endpoints' static profiles by the relation features. That state is what
    keeps contract 5.5 honest without a special case -- a BLOCK can never rest
    on an edge belief, because an edge belief is never ASSERTED or OBSERVED.

    `contributions` is the per-feature detail the edge already carries, passed
    through rather than summarised. Until 2026-10-03 this namespace exposed four
    fields and `profiler/edge.py` computed a fifth thing nobody downstream could
    see: each feature's CLASS. `speaking_features` holds feature IDS --
    `data_transition` -- and the class is the security-relevant reading of that
    dimension -- `acquired_data_meets_external_egress`. A dimension is an index;
    a class is a finding about it, and collapsing the second into the first threw
    away the part a policy would want to name.

    Nothing is recomputed here. `edge["contributions"]` is the same list
    `edge_belief()` built, carried forward; a second relationship calculation
    beside the first would be two answers to one question.
    """
    if not edge:
        why = "no call precedes this one, so there is no edge to score"
        return {name: missing(why)
                for name in ("speaking_features", "contributions", "classes",
                             "ESCALATING", "CONTAINED", "ignorance")}
    belief = edge.get("belief") or {}
    spoke = edge.get("speaking_features") or []
    rows = edge.get("contributions") or []
    read = "the relation features that reached a class on this edge"
    return {
        "speaking_features": Field(value=list(spoke), state=INFERRED,
                                   source=SRC_INFERRED, read=read)
        if spoke else missing("no relation feature could speak to this edge"),
        # Same evidence state as the beliefs they produced, and for the same
        # reason: a class is read off two static profiles, never observed at the
        # gate. Contract 5.5 therefore forbids a BLOCK resting on one, and that
        # holds without a special case the day a rule starts naming classes.
        "contributions": Field(value=list(rows), state=INFERRED,
                               source=SRC_INFERRED,
                               read="every relation feature on this edge, each with "
                                    "the class it reached and the mass it carried")
        if rows else missing("the edge carries no feature contributions"),
        # The flat index a rule can actually name. `contributions` is the
        # lossless carrier and holds dicts, which the condition language cannot
        # look inside; `classes` is the same answer in the shape `contains`
        # reads. It is DERIVED FROM `contributions` in one line, never computed
        # a second way.
        #
        # SPEAKING FEATURES ONLY. A feature can reach a class and carry no
        # belief at all -- `alpha` 0, every bit of mass left on the frame. Its
        # class is a reading, and `contributions` keeps it, but a policy
        # condition resting on it would be resting on something the mass says
        # nothing about. `speaking_features` is the project's existing answer to
        # "which features underwrite anything", and this follows it.
        "classes": Field(
            value=sorted({c["class"] for c in rows
                          if c.get("class") and c["feature"] in set(spoke)}),
            state=INFERRED, source=SRC_INFERRED,
            read="the classes reached by the features that SPOKE on this edge")
        if spoke else missing("no relation feature could speak to this edge, so "
                              "no class is underwritten by any belief"),
        "ESCALATING": Field(value=(belief.get("ESCALATING") or {}).get("bel"),
                            state=INFERRED, source=SRC_INFERRED,
                            read="Bel(ESCALATING) on this edge"),
        "CONTAINED": Field(value=(belief.get("CONTAINED") or {}).get("bel"),
                           state=INFERRED, source=SRC_INFERRED,
                           read="Bel(CONTAINED) on this edge"),
        "ignorance": Field(value=belief.get("ignorance"), state=INFERRED,
                           source=SRC_INFERRED,
                           read="the mass this edge left on the frame"),
    }


def invariant_namespace(findings) -> dict[str, Field]:
    """`invariant.*` -- what the security invariants concluded about this call.

    WHY THIS NAMESPACE EXISTS. Until 2026-10-03 the findings were attached
    BESIDE the verdict, after `decide()` had already returned. No policy could
    read one, which was deliberate while the layer was new. The cost was that a
    reviewer could not tell a policy that ignored the finding from a policy that
    could not see it.

    WHY EVERY FIELD IS INFERRED. A finding is a conclusion drawn from evidence,
    not an observation of the call. Contract 5.5 therefore forbids a BLOCK
    resting on one, and that holds the day a rule starts reading these without
    anybody adding a special case. `same_datum_correlation` is INFERRED for the
    same reason even though the identities under it were observed: the
    correlation is what was concluded FROM them.

    WHAT A READER MAY NOT DO WITH THESE. `outcome == VIOLATED` does not imply
    `same_datum_correlation == ESTABLISHED`, and it never implies
    `traced_data_flow == ESTABLISHED` -- nothing retains a payload, so that one
    is UNKNOWN always. The fields are separate because the facts are separate;
    reading one off another is the collapse the whole slice exists to prevent.

    NOTHING HERE IS READ BY ANY RULE TODAY. `config/policy/policies.json` names
    none of these paths, and `tests/test_policy_semantic_visibility.py` asserts
    it. Reachable and unread is the intended state of this phase.
    """
    rows = list(findings or [])
    if not rows:
        why = "no invariant was evaluated for this call"
        return {name: missing(why) for name in (
            "ids", "violated", "outcome", "first_unmet", "finding_kind",
            "same_datum_correlation", "traced_data_flow", "egress_semantics",
            "requirements_met", "requirements_unmet", "requirements_unknown")}

    def field(value, read):
        return Field(value=value, state=INFERRED, source=SRC_INFERRED, read=read)

    # One invariant is defined today. The list fields are keyed by id so that a
    # second one needs no new namespace; the scalar fields describe the single
    # defined invariant and say so.
    first = rows[0]
    requirements = first.get("requirements") or {}
    by_state = {state: sorted(n for n, r in requirements.items()
                              if r.get("state") == state)
                for state in ("MET", "UNMET", "UNKNOWN")}

    def requirement_field(state):
        names = by_state[state]
        return (field(names, f"the requirements of {first['id']} answered {state}")
                if requirements else
                missing(f"{first['id']} evaluated no requirement, so none answered {state}"))

    return {
        "ids": field(sorted(r["id"] for r in rows),
                     "the invariants evaluated for this call"),
        "violated": field(sorted(r["id"] for r in rows if r.get("outcome") == "VIOLATED"),
                          "the invariants whose outcome is VIOLATED"),
        "outcome": field(first.get("outcome"), f"the outcome of {first['id']}"),
        "first_unmet": (field(first.get("first_unmet"),
                              "the first requirement, in the declared order, that was "
                              "not met -- a diagnostic, not a cause")
                        if first.get("first_unmet") else
                        missing("no requirement was left unmet, so none is first")),
        "finding_kind": (field(first.get("finding_kind"),
                               "whether the finding is one datum's journey or two "
                               "things that happened near each other")
                         if first.get("finding_kind") else
                         missing("no call precedes this one, so the finding is about "
                                 "nothing and has no kind")),
        "same_datum_correlation": field(
            first.get("same_datum_correlation"),
            "whether the protected datum is the datum this call was handed. "
            "IDENTITY-LEVEL at best; never a witnessed content transfer"),
        "traced_data_flow": field(
            first.get("traced_data_flow"),
            "whether a protected VALUE was witnessed crossing. No stage retains a "
            "payload, so this is UNKNOWN and is never borrowed from the line above"),
        "egress_semantics": field(
            first.get("egress_semantics"),
            "which egress layer the invariant's destination requirement read"),
        "requirements_met": requirement_field("MET"),
        "requirements_unmet": requirement_field("UNMET"),
        "requirements_unknown": requirement_field("UNKNOWN"),
    }


#: EV request 1 (PROPOSED). Which fields of a call's PRE evaluation the
#: trajectory keeps for that call, and under which keys. The source paths are
#: the namespaces above; nothing here computes a value of its own.
TRAJECTORY_OBSERVATION_SLOTS = OBSERVED_SLOTS + ("destination",)
TRAJECTORY_SIDE_EFFECT_CANDIDATES = {
    "access_change": "side_effect.access_change_candidates",
    "state_change": "side_effect.state_change_candidates",
    "reversibility": "side_effect.reversibility_candidates",
    "automation_effect": "side_effect.automation_effect_candidates",
}
_NO_PRE_EVIDENCE_WHY = (
    "this call was recorded without its PRE-execution evaluation evidence; it is "
    "not reconstructed afterwards from the arguments or the metadata")


def _shell(field_: Field) -> dict:
    """A field as the PEI carries it, minus its path: value/state/source and,
    when present, read/why. A deep copy, so nothing later can reach back into
    the evaluation that produced it."""
    record = field_.as_record("_")
    record.pop("field", None)
    return copy.deepcopy(record)


def pre_call_evidence(view: EvidenceView) -> dict:
    """The part of ONE call's PRE evaluation its trajectory entry will carry.

    Called right after `build_evaluation_input()` for that call, before the
    call runs. The fields are read from the view's own table rather than
    through `view.get()`, which would record a read no policy made. Each shell
    is copied exactly -- value, state, source, read, why -- so an unknown stays
    NO_EVIDENCE/null and a candidate stays a candidate.
    """
    table = view._fields

    def shell(path: str) -> dict:
        found = table.get(path)
        return _shell(found if found is not None else missing(
            f"`{path}` was not filled when this call was evaluated"))

    return {
        "observation": {slot: shell(f"observed.{slot}")
                        for slot in TRAJECTORY_OBSERVATION_SLOTS},
        "static_action": shell("schema.static_action"),
        "side_effect_candidates": {key: shell(path) for key, path
                                   in TRAJECTORY_SIDE_EFFECT_CANDIDATES.items()},
    }


def _trajectory_pre_evidence(pre_evidence: dict | None) -> dict:
    """The three EV-request-1 keys of one trajectory entry."""
    if pre_evidence is not None:
        return copy.deepcopy(pre_evidence)
    absent = _shell(missing(_NO_PRE_EVIDENCE_WHY))
    return {
        "observation": {slot: dict(absent) for slot in TRAJECTORY_OBSERVATION_SLOTS},
        "static_action": dict(absent),
        "side_effect_candidates": {key: dict(absent)
                                   for key in TRAJECTORY_SIDE_EFFECT_CANDIDATES},
    }


def build_evaluation_input(state: "RuntimeState", *, observation: dict, arguments: dict,
                           profile: dict, tool: dict, config, containment=(),
                           edge: dict | None = None, suppression=None,
                           note: str = "", invariants=(),
                           recurrences: list[dict] | None = None) -> EvidenceView:
    """Assemble the namespaces one call's decision may read.

    `invariants` defaults to empty, and the namespace then reports that no
    invariant was evaluated -- not that none fired. A caller that has not been
    updated gets an honest absence rather than a silent clean bill.
    """
    return EvidenceView({
        "observed": observed_namespace(observation, arguments=arguments, tool=tool,
                                       config=config, suppression=suppression,
                                       data_source=state.data_source),
        "schema": schema_namespace(tool, config, suppression, profile=profile),
        "side_effect": side_effect_namespace(profile, state.data_source, observation),
        "containment": containment_namespace(containment, profile),
        "edge": edge_namespace(edge),
        "invariant": invariant_namespace(invariants),
        "provenance": state.provenance_namespace(observation, recurrences=recurrences),
        "state": state.state_namespace(),
    }, data_source=state.data_source, note=note)
