"""The enforcement vocabulary, and the one place (mode, verdict) is mapped.

WHY THIS IS A SEPARATE VOCABULARY. `policy/_meta.json` already defines four
verdicts, and a fifth value in that set would make "what was decided" and "what
happened" one question. They are two:

    ALLOW + FORWARDED                 decided to allow, and it ran
    HOLD  + FORWARDED                 decided to hold, and it ran anyway.
                                      This is SHADOW mode, and it is the honest
                                      description of every measurement this
                                      project took before 2026-10-03.
    HOLD  + HELD_BEFORE_EXECUTION     decided to hold, and it did not run
    ALLOW + ENFORCEMENT_FAILED        decided to allow, and the forward failed

The second row is the one that matters. It was previously recorded as
`enforced: False`, a literal that could not distinguish "we did not try" from
"we tried and nothing happened". Every row above would have carried the same
`false`.
"""

from __future__ import annotations

#: No gate was involved. A replay forwards nothing, so every replayed call is
#: this -- which is more than `enforced: False` said, because it names WHY.
NOT_ATTEMPTED = "NOT_ATTEMPTED"

#: The call reached the server. Says nothing about the verdict: in SHADOW every
#: call is forwarded whatever was decided, and that is the point of SHADOW.
FORWARDED = "FORWARDED"

#: The call did not reach the server, and the decision is why.
BLOCKED_BEFORE_EXECUTION = "BLOCKED_BEFORE_EXECUTION"
HELD_BEFORE_EXECUTION = "HELD_BEFORE_EXECUTION"
APPROVAL_REQUIRED = "APPROVAL_REQUIRED"

#: ADDED 2026-10-03, PHASE 7B (DEC-9). The gate could not reach a verdict at all:
#: the tool is not in the metadata corpus, the policy raised, or the trajectory
#: could not be established in time. The call was stopped.
#:
#: THIS IS NOT A BLOCK, AND THE DISTINCTION IS CONTRACT 5.5. A BLOCK is a
#: deployment's declared prohibition resting on ASSERTED or OBSERVED evidence.
#: What happened here is the opposite -- there was no evidence to rest on --
#: and recording it as a BLOCK would convert ignorance into a prohibition, which
#: is the one thing this project has refused to do since the first corpus. The
#: record carries `verdict: null`, because no verdict was reached.
#:
#: The call is still not forwarded, in ENFORCE. That is an availability decision
#: of the enforcement layer, not a policy claim about the call.
DECISION_UNAVAILABLE = "DECISION_UNAVAILABLE"

#: The gate meant to forward and could not. NOT a stop: the call may or may not
#: have reached the server, and a gate that reported this as a block would be
#: claiming a protection it did not provide.
ENFORCEMENT_FAILED = "ENFORCEMENT_FAILED"

STATES = (NOT_ATTEMPTED, FORWARDED, BLOCKED_BEFORE_EXECUTION,
          HELD_BEFORE_EXECUTION, APPROVAL_REQUIRED, DECISION_UNAVAILABLE,
          ENFORCEMENT_FAILED)

#: The states that assert the server never saw the call. `ENFORCEMENT_FAILED` is
#: deliberately absent: it is the one state that makes no claim either way.
STOPPED_BEFORE_EXECUTION = frozenset({BLOCKED_BEFORE_EXECUTION,
                                      HELD_BEFORE_EXECUTION,
                                      APPROVAL_REQUIRED,
                                      DECISION_UNAVAILABLE})

#: ADDED 2026-10-03, PHASE 7B. The approval LIFECYCLE, which is not the
#: enforcement state and must never be collapsed into it.
#:
#:     PENDING    an ASK was stopped and a handle was issued; nobody has answered
#:     APPROVED   a person released THIS pending call, by handle
#:     CONSUMED   the approval was spent on one forward and cannot be spent again
#:
#: `APPROVED != FORWARDED`. An approval authorises a forward; it does not
#: perform one, and the forward can still fail. Only the server knows whether
#: the request arrived, which is why `enforcement_state` is recorded separately
#: and checked against the server's own log.
PENDING = "PENDING"
APPROVED = "APPROVED"
CONSUMED = "CONSUMED"
APPROVAL_STATES = (PENDING, APPROVED, CONSUMED)

SHADOW = "SHADOW"
ENFORCE = "ENFORCE"
MODES = (SHADOW, ENFORCE)

#: verdict -> the state a stop under that verdict produces. ASK is here on
#: purpose: `ASK != ALLOW`, and a gate that forwarded an ASK because no approval
#: workflow exists yet would be answering "I do not know" with "go ahead".
_STOP_STATE = {
    "BLOCK": BLOCKED_BEFORE_EXECUTION,
    "HOLD": HELD_BEFORE_EXECUTION,
    "ASK": APPROVAL_REQUIRED,
}


class EnforcementError(ValueError):
    pass


def intended(mode: str, verdict: str) -> str:
    """What the gate INTENDS to do. Not what happened -- see `achieved`.

    Split from the outcome on purpose. A function that returned the final state
    would have to guess that the forward succeeded, and a gate that assumed its
    own success is a gate that reports protections it did not deliver.
    """
    if mode not in MODES:
        raise EnforcementError(f"unknown mode {mode!r}; one of {list(MODES)}")
    if mode == SHADOW:
        # Every call is forwarded, whatever was decided. The verdict is still
        # computed and still recorded; it simply does not reach the forwarding.
        return FORWARDED
    return _STOP_STATE.get(verdict, FORWARDED)


def forwards(state: str) -> bool:
    """Does this intended state mean the call goes to the server."""
    return state == FORWARDED


#: WHETHER THE WORLD SAW THE CALL. Three answers, because there are three.
#:
#:     EXECUTED            it reached a server; whatever it does, it did
#:     NOT_EXECUTED        ARSF stopped it; the server never saw it
#:     EXECUTION_UNKNOWN   nobody knows -- the forward itself failed
#:
#: PHASE 9C had two, and folded UNKNOWN in with EXECUTED as "the cautious
#: answer". PHASE 9D removed that: `UNKNOWN != EXECUTED`, and recording an
#: unobserved execution as a fact is the same mistake as recording an unexecuted
#: attempt as one -- it is just pointing the other way. The caution now lives in
#: the CONSUMERS, which treat UNKNOWN as "no observation to fold in", and the
#: record keeps the three apart so a reader is never guessing which it was.
EXECUTED = "EXECUTED"
NOT_EXECUTED = "NOT_EXECUTED"
EXECUTION_UNKNOWN = "EXECUTION_UNKNOWN"
EXECUTION_STATES = (EXECUTED, NOT_EXECUTED, EXECUTION_UNKNOWN)


def execution_status(state: str) -> str:
    """What the world saw, from the enforcement state. Never a guess.

    `forwards()` answers a question about an INTENTION, asked before anything is
    sent. This answers a question about the WORLD, asked afterwards, and the two
    are not the same field: a call can be intended to forward and then fail to.

    `ENFORCEMENT_FAILED` IS THE WHOLE REASON THIS RETURNS THREE THINGS. It is
    the one state where nobody knows whether the bytes arrived (DEC-12, which is
    why `reached_the_server` is null for it). It gets `EXECUTION_UNKNOWN`, and
    no consumer is allowed to read that as either of the other two.
    """
    if state == ENFORCEMENT_FAILED:
        return EXECUTION_UNKNOWN
    return NOT_EXECUTED if state in STOPPED_BEFORE_EXECUTION else EXECUTED
