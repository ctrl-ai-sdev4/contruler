"""D1 wrapping: the legacy `fields[]` PEI, re-spelled as `evidence_view`.

WHAT THIS MODULE IS. A pure serialization seam for the Decision Engine's D1
request shape (PEI serialization contract v1.1, PROPOSED). It takes the field
records ARSF already produced and the identifiers a TRUSTED CALLER supplies,
and arranges them. It computes no evidence, promotes no state, and invents no
value: every entry of `evidence_view` is byte-for-byte the record that was in
`fields[]`, minus the `field` key that the nesting now spells.

WHAT THIS MODULE REFUSES TO DO, BY CONSTRUCTION.

  * It does not read tool arguments at all, so `subject` cannot be guessed
    from them. The subject is Host-authenticated identity; it arrives whole,
    from the caller, already marked `source: HOST`, or it is absent. An
    absent subject means the Decision Engine treats the organization boundary
    as unknown -- that honest absence is the contract's own fallback and is
    not this module's to paper over.
  * It does not compute `evaluation_digest`. The canonical-bytes rule is not
    agreed (contract 6.1 proposes echo-only; JCS is deferred), and a digest
    minted under a private rule would verify nothing. A caller that has a
    digest under an agreed rule passes it through; otherwise `integrity` is
    omitted.
  * It does not talk to anything. No transport, no response handling, no
    retries: the confirmed flow has the Decision Engine's answer going to
    Enforcement, and nothing here presumes otherwise.

WHY THE IDENTIFIERS COME FROM OUTSIDE. `request_id`, `evaluation_id`,
`session_id`, `call_id`, the tool identity, `static_profile_ref` and the
authorization context are facts about the DEPLOYMENT -- which process asked,
under which session, against which published profile and boundary release.
ARSF's evaluation does not know them and must not make them up; a made-up
profile_version would turn the audit trail into fiction. `D1Context` is the
seam where the integrating layer states them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

__all__ = ["D1Context", "D1ContextError", "evidence_view_of", "to_d1"]

#: The eight namespaces a PEI carries. contract 3: unknown areas are rejected
#: by the consumer, so an unknown first segment here is an assembly bug worth
#: stopping on rather than shipping.
AREAS = ("observed", "schema", "side_effect", "containment",
         "edge", "invariant", "provenance", "state")

#: The field-shell keys the contract knows (2.2). `field` is the legacy
#: spelling of the path and is consumed by the nesting itself.
_SHELL_KEYS = ("value", "state", "source", "read", "why")


class D1ContextError(ValueError):
    """The caller did not supply what a D1 request cannot be made without."""


@dataclass(frozen=True)
class D1Context:
    """What the trusted integrating layer must say about one evaluation.

    Everything here is DEPLOYMENT context, not evidence. Nothing in it is
    derived from tool arguments, and there is deliberately no constructor
    argument that would accept them.
    """

    request_id: str
    evaluation_id: str
    session_id: str
    call_id: str
    mcp_server_id: str | None
    tool_name: str
    profile_id: str
    profile_version: str
    schema_version: str = "1.1"
    trajectory_index: int | None = None
    profile_digest: str | None = None
    #: Host-authenticated subject, passed WHOLE (contract 4.7), or None.
    subject: Mapping[str, Any] | None = None
    boundary_id: str | None = None
    boundary_version: str | None = None
    c_base: Mapping[str, Any] | None = None
    #: The reach block as ARSF computed it (c_current / c_projected /
    #: would_add / authorization_result / unknown_dimensions), or None for {}.
    reach: Mapping[str, Any] | None = None
    #: A digest computed by the caller under an AGREED byte rule, or None.
    #: This module never computes one.
    evaluation_digest: str | None = None
    #: 2026-11-11 (overlay E3): "mcp" (default; the tool block is exactly as
    #: before) or "built_in" -- then mcp_server_id is None and the tool block
    #: says origin built_in, which PD maps to "builtin/<tool_name>".
    tool_origin: str = "mcp"

    def __post_init__(self) -> None:
        if self.tool_origin not in ("mcp", "built_in"):
            raise D1ContextError("tool_origin must be 'mcp' or 'built_in'")
        if self.tool_origin == "built_in" and self.mcp_server_id is not None:
            raise D1ContextError("a built_in tool carries no mcp_server_id")
        for name in ("request_id", "evaluation_id", "session_id", "call_id",
                     "mcp_server_id", "tool_name", "profile_id",
                     "profile_version", "schema_version"):
            if name == "mcp_server_id" and self.tool_origin == "built_in":
                continue
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise D1ContextError(
                    f"{name} is required and must be a non-empty string; the "
                    "integrating layer states it, this module cannot invent it")
        if self.trajectory_index is not None and (
                not isinstance(self.trajectory_index, int)
                or self.trajectory_index < 0):
            raise D1ContextError("trajectory_index must be a non-negative integer")
        if self.subject is not None:
            if self.subject.get("source") != "HOST":
                raise D1ContextError(
                    "subject must be Host-authenticated (source: HOST), passed "
                    "whole by the caller; a subject built from tool arguments "
                    "is the bypass the contract names, and this module will "
                    "not carry one")
            if self.subject.get("state") not in ("VERIFIED", "NOT_PROVIDED"):
                raise D1ContextError(
                    "subject.state must be VERIFIED or NOT_PROVIDED")


def evidence_view_of(fields: Sequence[Mapping[str, Any]]) -> dict:
    """`fields[]` records, nested as `evidence_view.<area>.<name>`.

    PURE RE-SPELLING. Each record keeps exactly the shell keys it carried --
    value, state, source, and read/why when present -- with no value touched,
    no state promoted, and nothing recomputed. `state.trajectory` therefore
    stays ONE field whose `value` holds the array, which is the agreed
    reading of the `state.trajectory[].x` notation.
    """
    view: dict[str, dict[str, dict]] = {}
    for record in fields:
        path = record.get("field")
        if not isinstance(path, str) or "." not in path:
            raise D1ContextError(
                f"a fields[] record must name its dotted path; got {path!r}")
        area, name = path.split(".", 1)
        if area not in AREAS:
            raise D1ContextError(
                f"{path!r} is not under a PEI namespace; one of {list(AREAS)}")
        if name in view.get(area, {}):
            raise D1ContextError(
                f"duplicate field path {path!r}: the legacy list may not name "
                "one path twice, and nesting would silently keep only one")
        shell = {key: record[key] for key in _SHELL_KEYS if key in record}
        if "value" not in shell or "state" not in shell:
            raise D1ContextError(f"{path!r} is missing value or state")
        view.setdefault(area, {})[name] = shell
    return view


def to_d1(fields: Sequence[Mapping[str, Any]], context: D1Context) -> dict:
    """One D1 request body (contract v1.1 section 3), assembled and nothing more.

    `authorization.boundary_id` / `boundary_version` are emitted as keys even
    when null -- the contract requires the keys -- and `reach` is emitted as
    `{}` when the caller supplied none, which the contract allows and the
    Decision Engine currently reads from no rule. `integrity` appears only
    when the caller supplied a digest (see module docstring).
    """
    pei: dict[str, Any] = {
        "schema_version": context.schema_version,
        "evaluation_id": context.evaluation_id,
        "session_id": context.session_id,
        "call_id": context.call_id,
        "tool": ({"mcp_server_id": context.mcp_server_id, "tool_name": context.tool_name}
                 if context.tool_origin == "mcp" else
                 {"origin": "built_in", "mcp_server_id": None, "tool_name": context.tool_name}),
        "static_profile_ref": {"profile_id": context.profile_id,
                               "profile_version": context.profile_version},
        "evidence_view": evidence_view_of(fields),
        "authorization": {"boundary_id": context.boundary_id,
                          "boundary_version": context.boundary_version},
        "reach": dict(context.reach) if context.reach is not None else {},
    }
    if context.trajectory_index is not None:
        pei["trajectory_index"] = context.trajectory_index
    if context.profile_digest is not None:
        pei["static_profile_ref"]["profile_digest"] = context.profile_digest
    if context.subject is not None:
        pei["subject"] = dict(context.subject)
    if context.c_base is not None:
        pei["authorization"]["c_base"] = dict(context.c_base)
    body: dict[str, Any] = {"request_id": context.request_id,
                            "policy_evaluation_input": pei}
    if context.evaluation_digest is not None:
        body["integrity"] = {"evaluation_digest": context.evaluation_digest}
    return body
