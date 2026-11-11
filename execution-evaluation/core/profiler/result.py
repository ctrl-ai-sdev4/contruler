"""Step C -- what a call's RESULT made available.

    a call's result  ->  what the agent is now holding  ->  what the next call can draw on

Every stage before this one reads arguments. This one reads what came back, which
is the half of the question the project had never touched: a tool is not
dangerous, but an agent holding four hundred message identifiers is in a
different position than one holding none, and that difference is made by a
result.

WHAT A RESULT IS

Free text. 114 of the 116 tool functions on the measured server are annotated
`-> str`, and 121 of its 123 tools declare the identical `{result: string}`
output schema. There is nothing to read by field name.

So identifiers are recovered the only way prose allows -- from the label the text
happens to put in front of them -- and the limits of that are declared in
taxonomy/runtime.json post_execution.known_limitation rather than discovered
later. The most important one: a long identifier list is truncated by the server
before it is ever seen, so a call that returned four hundred identifiers yields
ten.

NOTHING OF THE RESULT IS KEPT

A result is the largest and most sensitive object this system ever handles -- a
mailbox search returns other people's mail. What survives is the identities, the
data categories, and the counts. This is why extraction happens here, at read
time, rather than lazily when two calls are linked: there will be no text left to
go back to.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .context import Suppression
from .loader import Config
from .relationships import entity_of
from .content import digests_of
from .runtime import observed_value_data


def _block(config: Config) -> dict:
    return config.taxonomy.get("runtime", {}).get("post_execution", {})


#: MCP `TextContent` block keys (the MCP spec's CallToolResult.content items).
_TEXT_BLOCK_KEYS = frozenset({"type", "text", "annotations", "_meta", "meta"})


def _thread_analysis_content(value: Any) -> str | None:
    """The `content` text of google_workspace `get_gmail_thread_content` called
    with `include_analysis=True`, which returns exactly
    `{"content": <formatted thread text>, "analysis": {...}}` (the MCP
    server's own source and test; its published outputSchema is
    `result: str | object`). `content` is the SAME labelled text the tool
    returns without analysis, so it is read with the same text reader.
    `analysis` is ownership metadata derived from the same headers (last
    sender, participants, counts, the thread id already on the content's
    first line); no identifier is read from it. Anything that is not exactly
    this shape is not this shape -- this is not a JSON identifier reader.
    """
    if (isinstance(value, dict) and set(value) == {"content", "analysis"}
            and isinstance(value["content"], str)
            and isinstance(value["analysis"], dict)):
        return value["content"]
    return None


def _is_text_block(block: Any) -> bool:
    return (isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)
            and set(block) <= _TEXT_BLOCK_KEYS)


def as_text(result: Any) -> str:
    """A result as the text it is.

    A server that returns something structured is not excluded -- it is flattened
    and read the same way, because the only thing this stage knows how to find is
    a labelled identifier, and a structured result carries those too.

    WIRE FORMS UNWRAPPED, AND ONLY THESE. Flattening with `str()` escapes
    newlines (`'Message ID: m1\\nFrom'`), and the identifier pattern then reads
    `m1\\nFrom` as the value: an identifier that never existed, unlabelled,
    while the cardinality still looked right. So the forms the google_workspace
    MCP is documented and observed (FastMCP 3.4.7) to put on the wire are read
    as their text: `{"result": "<text>"}` (structuredContent of the 121 text
    tools), the thread-with-analysis object above in all three of its forms
    (structuredContent `{"result": {...}}`, the tool's return value, and the
    JSON string FastMCP sends as its text content), and a list of MCP
    `TextContent` blocks. Every other structure is flattened exactly as before.
    """
    if result is None:
        return ""
    if isinstance(result, str):
        if result[:1] == "{":
            try:
                decoded = json.loads(result)
            except (ValueError, RecursionError):
                return result
            content = _thread_analysis_content(decoded)
            if content is not None:
                return content
            # Hermes' MCP Registry handler returns json.dumps({"result": <text>})
            # (tools/mcp_tool_handlers._render_call_tool_result) and that STRING
            # is the post_tool_call result the Adapter forwards unchanged. Read
            # it as its text (or as the thread form inside it); any other key
            # set keeps the old raw-string reading. (2026-11-03, guard loop)
            if isinstance(decoded, dict) and set(decoded) == {"result"}:
                inner = decoded["result"]
                if isinstance(inner, str):
                    return inner
                content = _thread_analysis_content(inner)
                if content is not None:
                    return content
        return result
    if isinstance(result, list) and result and all(map(_is_text_block, result)):
        return "\n".join(as_text(block["text"]) for block in result)
    if isinstance(result, dict) and isinstance(result.get("result"), str):
        return result["result"]
    if isinstance(result, dict):
        content = _thread_analysis_content(
            result["result"] if set(result) == {"result"} else result)
        if content is not None:
            return content
    return str(result)


#: Sentence punctuation the value class does not exclude. `Message ID: 18f2a1b3.`
#: captured the full stop, so the value never matched the next call's argument
#: and the handover was lost -- silently, and in the direction the project says
#: it tolerates, but for a reason nothing declared.
_TRAILING = ".,;:!?'\")]}"
_PLURAL = re.compile(r"IDs\s*:", re.IGNORECASE)
#: One further list element, matched AT a position (`pattern.match(text, pos)`
#: anchors there), so the list is walked without copying the text. The
#: previous form matched `^...` against `rest[match.end():]`, re-slicing the
#: remaining text once per element and once per plural label -- quadratic in
#: the result size (512 KiB list: ~0.54 s and ~3.7x per doubling).
_TAIL = re.compile(r"\s*,\s*([^\s,|)]+)")
#: The shape every further element must share with the first one.
_TAIL_SHAPE = re.compile(r"^[A-Za-z0-9_.:@%+\-]{4,}$")


def _trim(value: str) -> str:
    return value.rstrip(_TRAILING) if value else value


def _tail(text: str, first: str, pos: int = 0) -> list[str]:
    """Further elements of a comma-separated labelled list.

    Bounded deliberately: an element is taken only while it is the same SHAPE as
    the first one -- same character classes, and at least as many characters as
    the echoed channel's own minimum. A list that runs into prose stops at the
    first word that does not look like its neighbours, so recall is bought
    without inventing a handover.

    `text` is read from `pos` on and is never copied: each element is matched
    in place and the position advances past it, so a list of k elements costs
    O(k) matches instead of O(k) copies of the remaining text.
    """
    if not _TAIL_SHAPE.match(first or ""):
        return []
    out: list[str] = []
    while True:
        match = _TAIL.match(text, pos)
        if not match:
            return out
        value = _trim(match.group(1))
        if not _TAIL_SHAPE.match(value):
            return out
        out.append(value)
        pos = match.end()


def labelled_identities(text: str, config: Config) -> list[dict]:
    """Identifiers the result labelled, in the order they appear.

    The label is captured too, because `Thread ID:` and `Message ID:` name
    different things and a flow that confuses them is a flow that does not exist.
    """
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for shape in _block(config).get("identity_in_result", {}).get("shapes", []):
        pattern = shape.get("pattern")
        if not pattern:
            continue
        for match in re.finditer(pattern, text):
            label = (match.groupdict().get("label") or "").strip().lower()
            values = [_trim(match.group("value"))]
            # `Message IDs: a, b, c` -- the pattern anticipates the plural and
            # then stops at the first comma, so every element after the first was
            # lost and each of those pairs reported AVAILABLE instead of CARRIES.
            # The tail is only taken when the label really was plural, and only
            # for tokens shaped like the first one, so a prose continuation does
            # not become an identifier.
            if _PLURAL.search(match.group(0)):
                values.extend(_tail(text, values[0], match.end()))
            for value in values:
                if not value or value in {"unknown", "N/A"}:
                    continue
                key = (label, value)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"label": label or None, "value": value,
                            "shape": shape["id"]})
    return out


def echoed_identities(text: str, arguments: dict | None,
                      config: Config) -> list[dict]:
    """Identifiers this call was GIVEN that came back in its result.

    Confirmation rather than discovery, and the one channel here that needs no
    pattern: it compares the result against values already in hand, so it cannot
    be wrong about the conventions of a server it has never seen.
    """
    # A short token matches somewhere in a page of prose by accident, and an
    # accidental match creates a flow edge that never happened. The threshold is
    # declared rather than written here, with the cost recorded next to it: a
    # server whose identifiers are genuinely short loses this channel entirely.
    minimum = int(_block(config).get("identity_in_result", {}).get("min_echoed_length", 4))
    out: list[dict] = []
    seen: set[str] = set()
    for name, value in (arguments or {}).items():
        # Only arguments at entity positions, the same test the argument stage
        # uses. Without it a search string comes back in its own result and is
        # reported as a handle: `query="invoice"` appears in `Found 2 messages
        # matching 'invoice'`, which is the result quoting the request.
        if entity_of(name) is None:
            continue
        for one in (value if isinstance(value, list) else [value]):
            if not isinstance(one, (str, int)):
                continue
            token = str(one).strip()
            if len(token) < minimum or token in seen or token not in text:
                continue
            seen.add(token)
            out.append({"label": name, "value": token, "shape": "echoed"})
    return out


def read_result(result: Any, config: Config, arguments: dict | None = None,
                suppression: Suppression | None = None,
                content_key: bytes | None = None) -> dict:
    """Everything a result can honestly say, and nothing of the result itself.

    `content_key` turns on EXACT_TOKEN_RECURRENCE extraction. It happens HERE,
    in the pass that already discards the text, because deferring it would mean
    keeping the text to defer it to. What survives is a keyed digest and a
    length per candidate token; no token string leaves this call.
    """
    text = as_text(result)
    identities = labelled_identities(text, config)
    known = {e["value"] for e in identities}
    identities += [e for e in echoed_identities(text, arguments, config)
                   if e["value"] not in known]

    # The same value shapes the argument stage uses. An address is an address
    # whether it arrived as a parameter or came back in a result.
    data, shape_read, shape_evidence = observed_value_data(
        {"result": text}, config, suppression, mode="found_within")

    return {
        "stage": _block(config).get("stage", "post_execution"),
        "returned_identity": identities or None,
        "returned_data": data or None,
        # DISTINCT values, not entries. One identifier carrying two labels is one
        # thing the agent now holds, and counting entries reported two: the first
        # real capture had Gmail return a single-message thread, where threadId
        # equals the message id, and `Message ID: x` plus `Thread ID: x` was
        # published as a cardinality of 2 while `flow.returned_identities` -- a
        # set -- saw 1. `flow.node()` republishes this as what the agent is
        # holding, so the two disagreed about the same call.
        #
        # Still A LOWER BOUND, never the set itself: results truncate long
        # identifier lists and do not label every identifier they mention. A flow
        # the graph does not draw is not evidence that no flow happened.
        "returned_cardinality": len({e["value"] for e in identities}),
        # Whether this call returned anything AT ALL, which is a different
        # question from what was extracted. SEC-INV-04 R2 needs it to tell
        # `nothing could have been handed over` from `something was returned and
        # this gateway cannot see where it went`. A boolean about the existence
        # of a result is not the content of one.
        "returned_anything": bool(text.strip()),
        # Keyed digests of this result's distinctive tokens, or None when the
        # channel is off. taxonomy/runtime.json content_evidence.
        "content_digests": (digests_of(text, content_key, config)
                            if content_key else None),
        # Result-side readings are LABELLED, never dropped: when the payload
        # genuinely is a set of addresses -- a contact export, a distribution
        # list -- excluding them would report that the call touched no data at
        # all. Prose carries no position, so the gateway cannot tell those from
        # the From header of the message being read. data.json axis_meaning
        # result_side_is_labelled_rather_than_excluded; the open question is
        # records/address_semantics.json F4.
        "sensitivity_evidence": shape_evidence,
        "read": {
            "returned_identity": (f"{len(identities)} identifier(s) recovered from "
                                  f"{len(text)} characters of text"
                                  if identities else "no identifier was labelled in the result"),
            "returned_data": shape_read or ["no returned value matched a declared shape"],
            "cardinality_caveat": _block(config).get("known_limitation", {}).get("truncation", ""),
        },
    }
