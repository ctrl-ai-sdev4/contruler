"""Which identifiers an EXECUTED result teaches, from which result forms.

THE CONTRACT THIS ENCODES (google_workspace MCP, v1.26.2 source and tests;
published outputSchema; wire form observed with the pinned FastMCP 3.4.7):
  * 121 of 123 tools return TEXT. On the wire: `content[0].text` is the text,
    `structuredContent` is `{"result": "<text>"}`.
  * `get_gmail_thread_content(include_analysis=True)` returns exactly
    `{"content": <the same labelled text>, "analysis": {...}}`. On the wire:
    `structuredContent` is `{"result": {...}}` and `content[0].text` is that
    object as a JSON string.
  * Identifiers in results are LABELLED text (`Message ID:`, `Thread ID:`,
    `Draft ID:`, `Attachment ID:`, ...). No Gmail tool returns a bare JSON
    `{"id": ...}` object, so none is read as one.

Defect reproduced before the as_text change: the structured / JSON-text /
MCP-text-block forms were flattened with str(), newlines became the two
characters `\\n`, and the identifier pattern read `message-S1\\nFrom` as an
UNLABELLED identifier -- held identities that never existed, and CARRIES lost.
All fixtures are SYNTHETIC.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evaluation import Evaluator, load_metadata
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from profiler.result import labelled_identities, read_result

ROOT = Path(__file__).resolve().parents[1]
SERVER = "google_workspace"
TEXT = ("Thread ID: thread-S1\nSubject: SYNTHETIC\n\n=== Message 1 ===\n"
        "Message ID: message-S1\nFrom: a@example.invalid\nTo: b@example.invalid\n\n"
        "=== Message 2 ===\nMessage ID: message-S2\nFrom: b@example.invalid\n")
CLEAN = [("thread", "thread-S1"), ("message", "message-S1"), ("message", "message-S2")]
THREAD = {"content": TEXT,
          "analysis": {"thread_id": "thread-S1", "thread_subject": "SYNTHETIC",
                       "last_sender": "b@example.invalid",
                       "participants": ["a@example.invalid", "b@example.invalid"],
                       "message_count": 2, "ball_in_court_of": "me",
                       "excluded_drafts": 0}}
DOCUMENTED_FORMS = {
    "text": TEXT,
    "structured_text": {"result": TEXT},
    "thread_structured": {"result": THREAD},
    "thread_return_value": THREAD,
    "thread_json_text": json.dumps(THREAD, separators=(",", ":")),
    "mcp_text_blocks": [{"type": "text", "text": TEXT}],
    "mcp_text_block_of_thread_json": [{"type": "text", "text": json.dumps(THREAD)}],
}


@pytest.fixture(scope="module")
def cfg():
    return default_config()


def ids(result, cfg):
    read = read_result(result, cfg)
    return [(e["label"], e["value"]) for e in (read["returned_identity"] or [])], read


# ------------------------------------------------------ text: unchanged

@pytest.mark.parametrize("text,expected", [
    ("  1. Message ID: message-A\n     Thread ID: thread-A\n",
     [("message", "message-A"), ("thread", "thread-A")]),
    ("Email sent! Message ID: 18f2a1b3.", [("message", "18f2a1b3")]),
    ("Draft created! Draft ID: r-123456", [("draft", "r-123456")]),
    ("Message IDs: m-0001, m-0002, m-0003",
     [("message", "m-0001"), ("message", "m-0002"), ("message", "m-0003")]),
    ("Message IDs: m-0001,m-0002 ,  m-0003.",
     [("message", "m-0001"), ("message", "m-0002"), ("message", "m-0003")]),
    # stops at prose, at a shorter / differently shaped token, at a separator
    ("Message IDs: m-0001, m-0002, and then prose",
     [("message", "m-0001"), ("message", "m-0002")]),
    ("Message IDs: m-0001, m2, m-0003", [("message", "m-0001")]),
    ("Message IDs: m-0001, m-0002) trailing",
     [("message", "m-0001"), ("message", "m-0002")]),
    # duplicates collapse, first occurrence keeps its place
    ("Message IDs: m-0001, m-0001, m-0002",
     [("message", "m-0001"), ("message", "m-0002")]),
    # the tail is read only after a PLURAL label
    ("Message ID: m-0001, m-0002", [("message", "m-0001")]),
    ("Message ID: unknown", []),
])
def test_text_identifiers_are_read_as_before(cfg, text, expected):
    got, read = ids(text, cfg)
    assert got == expected
    assert read["returned_cardinality"] == len({v for _, v in expected})


def test_one_value_with_two_labels_counts_once(cfg):
    got, read = ids("Message ID: same-0001\nThread ID: same-0001", cfg)
    assert got == [("message", "same-0001"), ("thread", "same-0001")]
    assert read["returned_cardinality"] == 1


# -------------------------------------- documented structured forms

@pytest.mark.parametrize("form", sorted(DOCUMENTED_FORMS))
def test_documented_forms_read_exactly_like_their_text(cfg, form):
    got, read = ids(DOCUMENTED_FORMS[form], cfg)
    assert got == CLEAN, form
    assert read["returned_cardinality"] == 3
    assert read["returned_data"] == ["PERSONAL"]
    assert all("\\n" not in value for _, value in got)


def test_nothing_is_read_out_of_the_analysis_object(cfg):
    """`analysis` is derived metadata; an id placed only there is not taught."""
    thread = {"content": "Subject: SYNTHETIC\n",
              "analysis": {"thread_id": "thread-ONLY-IN-ANALYSIS"}}
    got, _ = ids({"result": thread}, cfg)
    assert got == []


# ---------------------------------------- what must NOT be read as an id

@pytest.mark.parametrize("result", [
    {"id": "message-1"},
    {"messages": [{"id": "m-0001", "threadId": "t-0001"}],
     "resultSizeEstimate": 1},
    {"request_id": "req-0001", "user_id": "user-0001"},
    json.dumps({"id": "message-1"}),
    [{"type": "image", "data": "AAAA", "mimeType": "image/png"}],
])
def test_bare_json_ids_are_not_identifiers(cfg, result):
    got, read = ids(result, cfg)
    assert got == []
    assert read["returned_cardinality"] == 0
    # a non-empty result with no labelled identifier is "returned something,
    # none recognised" -- not proof that nothing was returned
    assert read["returned_anything"] is True


def test_empty_results_say_nothing_was_returned(cfg):
    for empty in ("", "   ", {"result": ""}, [{"type": "text", "text": ""}]):
        _, read = ids(empty, cfg)
        assert read["returned_cardinality"] == 0
        assert read["returned_anything"] is False, empty


def test_a_shape_that_only_resembles_the_contract_is_not_unwrapped(cfg):
    """Exactly {"content","analysis"} with (str, dict) -- nothing broader."""
    for near in ({"content": TEXT, "analysis": {}, "extra": 1},
                 {"content": 5, "analysis": {}},
                 {"result": THREAD, "isError": False}):
        got, _ = ids(near, cfg)
        assert got != CLEAN


# ------------------------------------------- through the evaluator: CARRIES

@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER)


def next_pei(tools, classified, result, execution, next_message_id):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER), server=SERVER)
    ev.begin()
    ev.evaluate_call("get_gmail_thread_content",
                     {"thread_id": "thread-S1",
                      "user_google_email": "agent@example.invalid"})
    ev.absorb_result(result=result, execution=execution)
    pre = ev.evaluate_call("get_gmail_message_content",
                           {"message_id": next_message_id,
                            "user_google_email": "agent@example.invalid"})
    return {f["field"]: f["value"] for f in pre["policy_evaluation_input"]["fields"]}


@pytest.mark.parametrize("form", ["text", "thread_structured", "thread_json_text",
                                  "mcp_text_blocks"])
def test_carries_needs_the_returned_id_in_the_identifier_argument(tools, classified,
                                                                  form):
    result = DOCUMENTED_FORMS[form]
    carried = next_pei(tools, classified, result, "EXECUTED", "message-S1")
    assert carried["provenance.CARRIES"] == ["message-S1"]
    assert sorted(carried["state.held_identities"]) == [
        "message-S1", "message-S2", "thread-S1"]
    other = next_pei(tools, classified, result, "EXECUTED", "message-ZZZZ")
    assert other["provenance.CARRIES"] in (None, [])


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_unexecuted_documented_forms_still_teach_nothing(tools, classified, execution):
    null = next_pei(tools, classified, None, execution, "message-S1")
    for form in ("thread_structured", "thread_json_text", "mcp_text_blocks"):
        attached = next_pei(tools, classified, DOCUMENTED_FORMS[form], execution,
                            "message-S1")
        assert attached == null, form
        assert attached["state.held_identities"] in (None, [])


# --------------------------------------------- the plural list stays linear

def test_long_plural_id_lists_are_read_in_linear_time():
    """Before the fix `_tail` re-sliced the remaining text per element and per
    plural label (512 KiB: ~0.54 s, ~3.7x per doubling; 2 MiB would be ~7 s).
    Runs in a subprocess with a hard timeout so a regression fails, not hangs."""
    n = 2 * 1024 * 1024
    script = f"""
import json, sys, time
sys.path.insert(0, {str(ROOT / 'core')!r})
from profiler.loader import default_config
from profiler.result import labelled_identities
cfg = default_config()
cases = {{
  "one_long_list": ("Message IDs: " + ", ".join(f"m{{i:07d}}" for i in range({n} // 10)))[:{n}],
  "many_plural_labels": ("x Message IDs: m0000001 " * ({n} // 24))[:{n}],
  "long_list_of_duplicates": ("Message IDs: " + ", ".join(f"m{{i % 50:07d}}" for i in range({n} // 10)))[:{n}],
}}
out = {{}}
for k, t in cases.items():
    t0 = time.perf_counter(); found = labelled_identities(t, cfg)
    out[k] = [time.perf_counter() - t0, len(found), len({{e["value"] for e in found}})]
print(json.dumps(out))
"""
    try:
        run = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True,
                             text=True, timeout=30, cwd=str(ROOT),
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        pytest.fail("plural identifier lists are superlinear again")
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout.strip().splitlines()[-1])
    for case, (seconds, found, distinct) in out.items():
        assert seconds < 2.0, (case, seconds)       # ~0.3 s linear at 2 MiB
    assert out["long_list_of_duplicates"][1] == out["long_list_of_duplicates"][2]
    assert out["long_list_of_duplicates"][2] <= 51   # 50 values (+1 cut at the end)
