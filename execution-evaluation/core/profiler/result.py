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
from . import trusted_sensitivity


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


#: The keys Hermes' MCP Registry handler may put in its JSON result string
#: (tools/mcp_tool_handlers._render_call_tool_result, Hermes 0.22.2): the text,
#: structuredContent kept beside it unless a text block is that same JSON
#: (#115430), and `_meta` minus reserved keys. `_meta` is metadata, never content.
_HERMES_WRAPPER_KEYS = frozenset({"result", "structuredContent", "_meta"})


def _text_form(value: Any) -> str | None:
    """The text of one DOCUMENTED text-bearing form, or None.

    A plain string; the thread-with-analysis object; `{"result": <either>}`
    (the measured server's structuredContent). Nothing else -- in particular
    not an arbitrary object, whose string fields are not joined together.
    """
    if isinstance(value, str):
        return value
    content = _thread_analysis_content(value)
    if content is not None:
        return content
    if isinstance(value, dict) and set(value) == {"result"}:
        inner = value["result"]
        if isinstance(inner, str):
            return inner
        return _thread_analysis_content(inner)
    return None


def _hermes_wrapper(decoded: Any) -> tuple[str, list[str], str] | None:
    """(identity text, data texts, note) for a Hermes wrapper object, or None.

    Only `{"result", "structuredContent"?, "_meta"?}` with a readable `result`.
    structuredContent equal to that text is the same result twice and is read
    once. structuredContent of an unrecognised shape is not read (the text is).
    structuredContent whose text DIFFERS is a conflict: neither is chosen, no
    identifier is read from either (a lower bound, reported), and both are
    scanned for data shapes so a category is not lost by refusing to choose.
    """
    if not (isinstance(decoded, dict) and "result" in decoded
            and set(decoded) <= _HERMES_WRAPPER_KEYS):
        return None
    primary = _text_form(decoded["result"])
    if primary is None:
        return None
    if "structuredContent" not in decoded:
        return primary, [primary], ("hermes wrapper" + (" (_meta not read)" if "_meta" in decoded else ""))
    other = _text_form(decoded["structuredContent"])
    if other is None:
        return primary, [primary], "hermes wrapper; structuredContent of an unrecognised shape was not read"
    if other == primary:
        return primary, [primary], "hermes wrapper; structuredContent duplicates the text and was read once"
    return "", [primary, other], ("conflict: result and structuredContent carry different text; "
                                  "no identifier was read from either")


def _content_blocks(result: Any) -> tuple[str, list[str], str] | None:
    """A list of MCP content blocks: text blocks read, other blocks counted, not read."""
    if not (isinstance(result, list) and result
            and all(isinstance(b, dict) and isinstance(b.get("type"), str) for b in result)):
        return None
    texts, other = [], 0
    for block in result:
        if block.get("type") == "text":
            if not _is_text_block(block):
                return None
            texts.append(as_text(block["text"]))
        else:
            other += 1
    joined = "\n".join(texts)
    # The data texts are the blocks themselves (their join is `joined`, as before), so
    # a block that is a JSON document can be recognised as one by `data_readings`.
    return joined, (texts or [joined]), (f"{len(texts)} text block(s) read" +
                              (f", {other} non-text block(s) not read" if other else ""))


def _has_non_text_block(result: Any) -> bool:
    return (_content_blocks(result) is not None
            and any(b.get("type") != "text" for b in result))


def normalized_result(result: Any) -> tuple[str, list[str], str | None]:
    """(text identifiers are read from, texts data shapes are read from, note).

    The two differ only on a conflict between representations, where the first
    is empty. See `as_text` for the forms read.
    """
    if result is None:
        return "", [], None
    if isinstance(result, str):
        if result[:1] == "{":
            try:
                decoded = json.loads(result)
            except (ValueError, RecursionError):
                return result, [result], None
            content = _thread_analysis_content(decoded)
            if content is not None:
                return content, [content], "thread form"
            wrapped = _hermes_wrapper(decoded)
            if wrapped is not None:
                return wrapped
        return result, [result], None
    blocks = _content_blocks(result)
    if blocks is not None:
        return blocks
    if isinstance(result, dict):
        wrapped = _hermes_wrapper(result)
        if wrapped is not None:
            return wrapped
        if isinstance(result.get("result"), str):
            return result["result"], [result["result"]], None
        content = _thread_analysis_content(
            result["result"] if set(result) == {"result"} else result)
        if content is not None:
            return content, [content], "thread form"
    flat = str(result)
    return flat, [flat], None


#: `[label](target)` of Markdown, label and target on one line. Bounded lengths keep the
#: search linear on a long run of brackets.
_MARKDOWN_LINK = re.compile(r"\[([^\]\n]{1,300})\]\(([^)\s]{1,2000})\)")
#: A JSON document decoded for its strings is walked this far and no further.
_DOCUMENT_MAX_NODES = 200_000


def _document_strings(text: str) -> str | None:
    """The string leaves and keys of a text that IS a JSON object or array, decoded.

    None when the text is not such a document. Notion's hosted MCP server returns
    one text block whose text is `{"metadata": ..., "title": ..., "text": "<page>"}`;
    read undecoded, every line break inside `text` is the two characters backslash-n,
    and the letter runs straight into whatever opens the next line.
    """
    if text.lstrip()[:1] not in ("{", "["):
        return None
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, (dict, list)):
        return None
    out: list[str] = []
    stack, nodes = [document], 0
    while stack:
        node = stack.pop()
        nodes += 1
        if nodes > _DOCUMENT_MAX_NODES:
            return None
        if isinstance(node, str):
            out.append(node)
        elif isinstance(node, dict):
            out.extend(k for k in node if isinstance(k, str))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return "\n".join(out)


def data_readings(texts: list[str]) -> tuple[list[str], list[str]]:
    """(the texts data shapes and content tokens are read from, which readings were added).

    2026-11-29. ADDITIVE ONLY: every text given comes back first and unchanged, so
    nothing that was found before is lost. Two further readings of the same result
    are appended when they differ from it, because a declared shape was measurably
    lost to the packaging rather than absent from the content:

      * `json document`: the decoded strings of a text that is itself a JSON object
        or array. In the escaped text a token or address that opens a line is glued
        to the `n` of the preceding backslash-n (`\\nNR-INC-1031` tokenises as
        `nNR-INC-1031`), so its digest never matches the same token in a later
        argument.
      * `markdown link labels`: `[label](target)` replaced by `label`. Notion's
        Markdown writes the address `minsu.kim@corp.example` as
        `[minsu.kim](http://minsu.kim)@corp.example`, which no address pattern can
        match.

    NOT used for identifiers: `returned_identity` keeps reading the single text
    `normalized_result` chose, exactly as before. A category and a token digest carry
    no position, so reading one result in two forms cannot invent a handover; an
    identifier does, and `as_text` says why a string is never edited for it.
    """
    out, notes = list(texts), []
    for text in texts:
        decoded = _document_strings(text)
        if decoded is not None and decoded not in out:
            out.append(decoded)
            if "json document" not in notes:
                notes.append("json document")
    for text in list(out):
        plain = _MARKDOWN_LINK.sub(r"\1", text)
        if plain != text and plain not in out:
            out.append(plain)
            if "markdown link labels" not in notes:
                notes.append("markdown link labels")
    return out, notes


def as_text(result: Any) -> str:
    """A result as the text it is.

    WIRE FORMS UNWRAPPED, AND ONLY THESE. Flattening with `str()` escapes
    newlines (`'Message ID: m1\\nFrom'`), and the identifier pattern then reads
    `m1\\nFrom` as the value: an identifier that never existed. So the forms
    the google_workspace MCP and Hermes are documented and observed to put on
    the wire are read as their text:
      * `{"result": "<text>"}` and the thread-with-analysis object in all its
        forms (FastMCP 3.4.7, 2026-11-03);
      * 2026-11-22 (TC45 TC-047): Hermes 0.22.2's
        `{"result": <text>, "structuredContent": ..., "_meta": ...}` -- see
        `_hermes_wrapper` for duplicates, unrecognised shapes and conflicts
        (a conflict reads as "": no text is chosen);
      * a list of MCP content blocks: text blocks joined, other blocks not read.
    Every other structure is flattened exactly as before, and every other JSON
    string keeps its raw reading. A string is never edited: decoding JSON turns
    an encoded newline into a newline, while a literal backslash-n inside the
    text stays two characters.
    """
    return normalized_result(result)[0]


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
                content_key: bytes | None = None, *,
                trusted: dict | None = None,
                call: tuple[str | None, str | None] | None = None) -> dict:
    """Everything a result can honestly say, and nothing of the result itself.

    `content_key` turns on EXACT_TOKEN_RECURRENCE extraction. It happens HERE,
    in the pass that already discards the text, because deferring it would mean
    keeping the text to defer it to. What survives is a keyed digest and a
    length per candidate token; no token string leaves this call.
    """
    text, data_texts, form_note = normalized_result(result)
    returned_text = "\n".join(data_texts)
    # 2026-11-30: an administrator's mapping for the document this result returned
    # (profiler/trusted_sensitivity). Read from the texts as returned, before any
    # added reading, and only for the mapped source and tool.
    trusted_levels, trusted_note = trusted_sensitivity.read(
        data_texts, arguments, trusted, *(call or (None, None)))
    data_texts, added_readings = data_readings(data_texts)
    data_text = "\n".join(data_texts)
    identities = labelled_identities(text, config)
    known = {e["value"] for e in identities}
    identities += [e for e in echoed_identities(text, arguments, config)
                   if e["value"] not in known]

    # The same value shapes the argument stage uses. An address is an address
    # whether it arrived as a parameter or came back in a result.
    data, shape_read, shape_evidence = observed_value_data(
        {"result": data_text}, config, suppression, mode="found_within")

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
        # A non-text content block (an image) is something returned even though
        # it has no text to read (2026-11-22: blocks are no longer str()-flattened).
        "returned_anything": bool(returned_text.strip()) or _has_non_text_block(result),
        # Keyed digests of this result's distinctive tokens, or None when the
        # channel is off. taxonomy/runtime.json content_evidence.
        "content_digests": (digests_of(data_text, content_key, config)
                            if content_key else None),
        # Result-side readings are LABELLED, never dropped: when the payload
        # genuinely is a set of addresses -- a contact export, a distribution
        # list -- excluding them would report that the call touched no data at
        # all. Prose carries no position, so the gateway cannot tell those from
        # the From header of the message being read. data.json axis_meaning
        # result_side_is_labelled_rather_than_excluded; the open question is
        # records/address_semantics.json F4.
        "sensitivity_evidence": shape_evidence,
        # None: no mapping applies or the document could not be bound. []: bound,
        # and no entry names it. Entries carry a level and where it came from.
        "trusted_sensitivity": trusted_levels,
        "read": {
            "returned_identity": (f"{len(identities)} identifier(s) recovered from "
                                  f"{len(text)} characters of text"
                                  if identities else "no identifier was labelled in the result"),
            "returned_data": shape_read or ["no returned value matched a declared shape"],
            "cardinality_caveat": _block(config).get("known_limitation", {}).get("truncation", ""),
            **({"result_form": form_note} if form_note else {}),
            **({"data_readings": "also read as: " + ", ".join(added_readings)} if added_readings else {}),
            **({"trusted_sensitivity": trusted_note} if trusted_note else {}),
        },
    }
