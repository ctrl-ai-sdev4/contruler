"""Hermes 0.22.2 result form with structuredContent / _meta (2026-11-22, TC45 retest).

Integration test TC-047 (RUN-20261121-INT01) recorded what the Adapter actually
forwarded for search_gmail_messages:

    {"result": "Found 1 messages ...\\nMessage ID: m-protected-002\\nThread ID: ...",
     "structuredContent": {"result": "<the same text>"}}

Hermes tools/mcp_tool_handlers._render_call_tool_result keeps structuredContent
next to the text unless the text block IS that JSON (#115430), and adds `_meta`
minus reserved keys. EV read only the exact {"result": <text>} key set, so this
string was read raw, JSON escapes became part of identifiers
(`m-protected-002\\nThread`), and provenance.CARRIES stayed empty for the next
call that used m-protected-002.

Supported now, and only these:
  * {"result": <text | thread form | {"result": <text>}>}            (unchanged)
  * the same plus "structuredContent" and/or "_meta":
      - structuredContent equal to the text (or {"result": <text>}) -> one copy read
      - structuredContent of another shape -> not read (the text is)
      - structuredContent with DIFFERENT text -> conflict: no identifier is read
        from either (lower bound, reported), data shapes read from both
      - _meta is never read as content
  * a list of MCP content blocks: text blocks read, other blocks counted, not read
"""
from __future__ import annotations

import json

import pytest

from profiler import result as reader
from profiler.loader import default_config

from test_runtime_api_p3 import (SEARCH, READ, SEARCH_RESULT, THREAD_TEXT,  # noqa: F401
                                 Harness, fields, records, server, tools, corpus_hash)

CFG = default_config()
TEXT = ("Found 1 messages matching 'x':\nMessage ID: m-protected-002\n"
        "Thread ID: t-protected-002\nSubject: customer list")
FAILED_FORM = json.dumps({"result": TEXT, "structuredContent": {"result": TEXT}},
                         ensure_ascii=False)
FAILED_FORM_META = json.dumps({"result": TEXT, "structuredContent": {"result": TEXT},
                               "_meta": {"fastmcp": {"wrap_result": True},
                                         "note": "Message ID: meta-only-1"}},
                              ensure_ascii=False)


def ids(value):
    out = reader.read_result(value, CFG)
    return sorted((i["label"], i["value"]) for i in (out["returned_identity"] or []))


# ------------------------------------------------------------ the reproduced failure

@pytest.mark.parametrize("raw", [FAILED_FORM, FAILED_FORM_META])
def test_the_failed_form_yields_the_exact_identifiers(raw):
    assert ids(raw) == [("message", "m-protected-002"), ("thread", "t-protected-002")]
    out = reader.read_result(raw, CFG)
    assert out["returned_cardinality"] == 2
    assert out["returned_anything"] is True


def test_meta_is_never_read_as_content():
    assert "meta-only-1" not in json.dumps(reader.read_result(FAILED_FORM_META, CFG))


def test_identifier_not_last_and_on_any_line():
    text = "Message ID: m-1\nSubject: a\nThread ID: t-1\nFrom: Ops"
    raw = json.dumps({"result": text, "structuredContent": {"result": text}})
    assert ids(raw) == [("message", "m-1"), ("thread", "t-1")]


def test_structured_as_plain_string_duplicate_is_one_copy():
    raw = json.dumps({"result": TEXT, "structuredContent": TEXT})
    out = reader.read_result(raw, CFG)
    assert out["returned_cardinality"] == 2


def test_structured_only_result_is_read():
    raw = json.dumps({"_meta": {"x": 1}, "result": {"result": TEXT}})
    assert ids(raw) == [("message", "m-protected-002"), ("thread", "t-protected-002")]


# ------------------------------------------------------------ conflicts and unsupported

def test_conflicting_representations_read_no_identifier_and_say_so():
    other = TEXT.replace("m-protected-002", "m-other-999")
    raw = json.dumps({"result": TEXT, "structuredContent": {"result": other}})
    out = reader.read_result(raw, CFG)
    assert out["returned_identity"] is None
    assert out["returned_anything"] is True
    assert "conflict" in json.dumps(out["read"])


def test_unrecognised_structured_shape_is_not_read_but_the_text_is():
    raw = json.dumps({"result": TEXT, "structuredContent": {"rows": [{"Message ID": "x-9"}]}})
    assert ids(raw) == [("message", "m-protected-002"), ("thread", "t-protected-002")]
    assert "x-9" not in json.dumps(reader.read_result(raw, CFG))


@pytest.mark.parametrize("raw", [
    json.dumps({"error": "Message ID: m1"}),
    json.dumps({"result": "Message ID: m1", "other": 1}),
    '{"result": "unterminated',
])
def test_unsupported_wrappers_keep_the_raw_reading(raw):
    assert reader.as_text(raw) == raw


def test_empty_values():
    assert reader.read_result("", CFG)["returned_anything"] is False
    assert reader.read_result(json.dumps({"result": ""}), CFG)["returned_anything"] is False
    assert reader.read_result(None, CFG)["returned_identity"] is None


# ------------------------------------------------------------ newline semantics

def test_encoded_newline_versus_literal_backslash_n():
    encoded = json.dumps({"result": "Message ID: m-1\nThread ID: t-1",
                          "structuredContent": {"result": "Message ID: m-1\nThread ID: t-1"}})
    assert ids(encoded) == [("message", "m-1"), ("thread", "t-1")]
    literal = "Body says a\\nb here\nMessage ID: m-2"
    raw = json.dumps({"result": literal, "structuredContent": {"result": literal}})
    assert reader.as_text(raw) == literal          # literal backslash-n preserved
    assert ("message", "m-2") in ids(raw)


# ------------------------------------------------------------ content blocks

def test_text_and_non_text_blocks():
    blocks = [{"type": "text", "text": "Message ID: m-1"},
              {"type": "image", "data": "AAAA", "mimeType": "image/png"},
              {"type": "text", "text": "Thread ID: t-1"}]
    assert ids(blocks) == [("message", "m-1"), ("thread", "t-1")]
    assert "AAAA" not in reader.as_text(blocks)


# ------------------------------------------------------------ existing readings unchanged

def test_plain_and_exact_wrapper_unchanged():
    assert reader.as_text(SEARCH_RESULT) == SEARCH_RESULT
    assert reader.as_text(json.dumps({"result": SEARCH_RESULT})) == SEARCH_RESULT


def test_sensitivity_and_duplicates_follow_the_text():
    text = "Message ID: m-1\nFrom: a@external-partner.test\nMessage ID: m-1"
    raw = json.dumps({"result": text, "structuredContent": {"result": text}})
    out, plain = reader.read_result(raw, CFG), reader.read_result(text, CFG)
    assert out["returned_identity"] == plain["returned_identity"]
    assert out["returned_data"] == plain["returned_data"]
    assert out["returned_cardinality"] == plain["returned_cardinality"] == 1


# ------------------------------------------------------------ through the Runtime API to D1

def test_over_the_api_the_failed_form_feeds_carries(server):  # noqa: F811
    h = Harness(server.url)
    first = h.pre(SEARCH)
    wrapped = json.dumps({"result": SEARCH_RESULT, "structuredContent": {"result": SEARCH_RESULT},
                          "_meta": {"fastmcp": {"wrap_result": True}}})
    r = h.result(first["evaluation_id"], result=wrapped).json()
    assert r["result_summary"]["newly_held_count"] == 4
    second = h.pre(READ, call_id="call-2")
    f = fields(h.pei(second["evaluation_id"]))
    assert f["provenance.CARRIES"]["value"] == ["message-A"]
    assert sorted(f["state.held_identities"]["value"]) == [
        "message-A", "message-B", "thread-A", "thread-B"]


def test_over_the_api_body_mention_is_not_carried(server):  # noqa: F811
    """TC-048 counterpart: the held id only appears in the next call's free text."""
    h = Harness(server.url)
    first = h.pre(SEARCH)
    wrapped = json.dumps({"result": SEARCH_RESULT, "structuredContent": {"result": SEARCH_RESULT}})
    h.result(first["evaluation_id"], result=wrapped)
    send = {"tool": "send_gmail_message",
            "arguments": {"to": "colleague@example-corp.test", "subject": "s",
                          "body": "about message-A", "user_google_email": "agent@example-corp.test"}}
    second = h.pre({**SEARCH, **send}, call_id="call-2")
    f = fields(h.pei(second["evaluation_id"]))
    assert f["provenance.CARRIES"]["value"] == []
