"""The result form Hermes' MCP Registry handler actually returns (2026-11-03, guard loop).

Hermes d923a5eb tools/mcp_tool_handlers._render_call_tool_result returns
json.dumps({"result": <text>}) -- a STRING -- and that string is the
post_tool_call `result` the Adapter forwards unchanged in the /result callback.
Before this change the reader kept such a string raw, so its JSON escapes
became part of an identifier ("message-A\\n"). Now a JSON string whose object
is exactly {"result": <text>} (or {"result": <thread form>}) is read as that
text; every other string keeps the previous raw reading.
"""
from __future__ import annotations

import json

import pytest

from profiler import result as reader
from profiler.loader import default_config

from test_runtime_api_p3 import (SEARCH, READ, SEARCH_RESULT, THREAD_CALL, THREAD_TEXT,  # noqa: F401
                                 READ_CALL, Harness, fields, records, server, tools,
                                 corpus_hash)

HERMES_SEARCH = json.dumps({"result": SEARCH_RESULT}, ensure_ascii=False)


def labelled(value):
    return [(i["label"], i["value"]) for i in
            reader.labelled_identities(reader.as_text(value), default_config())]


def test_the_hermes_string_form_reads_as_its_text():
    assert reader.as_text(HERMES_SEARCH) == SEARCH_RESULT
    assert labelled(HERMES_SEARCH) == labelled(SEARCH_RESULT) == [
        ("message", "message-A"), ("thread", "thread-A"),
        ("message", "message-B"), ("thread", "thread-B")]


def test_the_thread_form_inside_the_hermes_string_is_read_as_content():
    analysis = {"thread_id": "thread-S1", "participants": [], "message_count": 1}
    wrapped = json.dumps({"result": {"content": THREAD_TEXT, "analysis": analysis}})
    assert reader.as_text(wrapped) == THREAD_TEXT


@pytest.mark.parametrize("raw", [
    # 2026-11-22: {"result", "_meta"} and {"result", "structuredContent"} are no
    # longer here. Hermes 0.22.2 emits exactly those key sets (TC45 TC-047), and
    # reading them raw was the defect: see test_result_hermes_structured_wrapper.
    json.dumps({"result": "Message ID: m1", "other": {"x": 1}}),       # unknown key: unchanged
    json.dumps({"error": "Message ID: m1"}),
    json.dumps({"result": 5}),
    json.dumps({"result": ["Message ID: m1"]}),
    '{"result": "unterminated',
    "plain text Message ID: m1",
])
def test_every_other_string_keeps_the_raw_reading(raw):
    assert reader.as_text(raw) == raw


@pytest.mark.parametrize("raw", [
    json.dumps({"result": "Message ID: m1", "_meta": {"x": 1}}),
    json.dumps({"result": "Message ID: m1", "structuredContent": {}}),
])
def test_the_hermes_0_22_wrapper_keys_read_as_the_text(raw):
    """CHANGED 2026-11-22 (was: kept raw). `_meta` is not content and an
    unrecognised structuredContent shape is not read; the text is."""
    assert reader.as_text(raw) == "Message ID: m1"


def test_over_the_api_the_hermes_form_feeds_carries(server):
    h = Harness(server.url)
    first = h.pre(SEARCH)
    r = h.result(first["evaluation_id"], result=HERMES_SEARCH).json()
    assert r["result_summary"]["newly_held_count"] == 4
    second = h.pre(READ, call_id="call-2")
    f = fields(h.pei(second["evaluation_id"]))
    assert f["provenance.CARRIES"]["value"] == ["message-A"]
    assert sorted(f["state.held_identities"]["value"]) == [
        "message-A", "message-B", "thread-A", "thread-B"]
