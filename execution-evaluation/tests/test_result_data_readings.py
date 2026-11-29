"""Result packaging must not hide a declared data shape or a distinctive token (2026-11-29).

Measured on the Notion hosted MCP server's `fetch` result (tests/fixtures/results/
notion_fetch_synthetic_20261129.json, synthetic pages):

  * the one text block is a JSON document, so read as text every line break inside it is the two
    characters backslash-n and a token that opens a line tokenises with the `n` glued on
    (`nNR-INC-1031`): its digest never equals the digest of `NR-INC-1031` in a later argument;
  * Notion's Markdown returns the address minsu.kim@synthetic-corp.example as
    `[minsu.kim](http://minsu.kim)@synthetic-corp.example`, which no address pattern matches, so
    `returned_data` was None and the next call's `returned_sensitivity` was [].

`profiler.result.data_readings` adds two readings of the same result for data shapes and content
tokens only. What is pinned: the lost readings are found, nothing that was found before is lost,
identifiers are read exactly as before, and nothing that is not a declared shape is invented (the
word CONFIDENTIAL is not a level, an empty reading is never PUBLIC).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from profiler.content import digest, tokens
from profiler.loader import default_config
from profiler.result import as_text, data_readings, normalized_result, read_result

ROOT = Path(__file__).resolve().parents[1]
PAGES = json.loads((ROOT / "tests" / "fixtures" / "results" / "notion_fetch_synthetic_20261129.json").read_text("utf-8"))["pages"]
KEY = b"k" * 32
EMAIL, TOKEN = "owner@synthetic-corp.example", "NR-INC-1031"


@pytest.fixture(scope="module")
def cfg():
    return default_config()


def hermes(text, structured=None, meta=None):
    """tools/mcp_tool_handlers._render_call_tool_result (Hermes 0.22.2)."""
    payload = {"result": text}
    if structured is not None:
        payload["structuredContent"] = structured
    if meta is not None:
        payload["_meta"] = meta
    return json.dumps(payload, ensure_ascii=False)


def notion(body, ascii_only=False):
    return json.dumps({"metadata": {"type": "page"}, "title": "synthetic", "text": f"<page>\n<content>\n{body}\n</content>\n</page>",
                       "cover": None}, ensure_ascii=ascii_only, separators=(",", ":"))


def holds(read, token, cfg):
    return any(d["digest"] == digest(token, KEY, cfg) for d in read["content_digests"] or [])


def read(result, cfg):
    return read_result(result, cfg, content_key=KEY)


FORMS = {
    "notion text": lambda b: notion(b),
    "notion text, ascii-escaped": lambda b: notion(b, ascii_only=True),
    "content blocks": lambda b: [{"type": "text", "text": notion(b)}],
    "two content blocks": lambda b: [{"type": "text", "text": "status: ok"}, {"type": "text", "text": notion(b)}],
    "hermes wrapper": lambda b: hermes(notion(b)),
    "hermes wrapper, other structuredContent and _meta": lambda b: hermes(notion(b), {"pageId": "p"}, {"vendor/x": 1}),
    "FastMCP result object": lambda b: {"result": notion(b)},
}


# ---------------------------------------------------------------- the two measured losses

def test_the_captured_notion_page_with_a_link_split_address_is_read(cfg):
    for packed in (PAGES["A"], hermes(PAGES["A"]), [{"type": "text", "text": PAGES["A"]}]):
        r = read(packed, cfg)
        assert r["returned_data"] == ["PERSONAL"]
        assert [(e["category"], e["type"], e["shape"]) for e in r["sensitivity_evidence"]] == [("PERSONAL", "Email", "address_in_text")]
        assert "markdown link labels" in r["read"]["data_readings"]
        assert holds(r, TOKEN, cfg)


@pytest.mark.parametrize("form", FORMS, ids=list(FORMS))
def test_a_token_and_an_address_that_open_a_line_are_read(cfg, form):
    body = f"header\n{TOKEN}\n{EMAIL}\n한글{TOKEN[:-1]}2 끝"
    r = read(FORMS[form](body), cfg)
    assert r["returned_data"] == ["PERSONAL"]
    assert holds(r, TOKEN, cfg), "the token that opens a line"
    assert holds(r, TOKEN[:-1] + "2", cfg), "the token right after a non-ASCII character"
    assert "json document" in r["read"]["data_readings"]


def test_the_escaped_reading_alone_misses_them(cfg):
    """Why the decoded reading is needed: the same text, tokenised undecoded."""
    escaped = notion(f"header\n{TOKEN}\nend")
    assert TOKEN not in tokens(escaped, cfg) and "n" + TOKEN in tokens(escaped, cfg)


# ---------------------------------------------------------------- additive, and only for data

@pytest.mark.parametrize("result", [
    "Subject: s\nFrom: a@synthetic-corp.example\nMessage ID: m-123456\n\nBGT-7781-FY approved.\n",
    hermes("Message ID: m-123456\nINV-88214 open"),
    {"result": "Message IDs: m-1000001, m-1000002"},
    '{"content": "Thread ID: t-9000001\\nINV-88214", "analysis": {"n": 1}}',
    '{"a": "INV-88214", "b": [1, {"c": "x@synthetic-corp.example"}]}',
    "{not json at all INV-88214",
    [{"type": "text", "text": "Message ID: m-123456"}, {"type": "image", "data": "..."}],
    "", None, {"k": 12345678},
], ids=["gmail text", "hermes gmail", "fastmcp object", "thread form", "json string", "broken json",
        "blocks with image", "empty", "none", "dict"])
def test_everything_found_before_is_still_found_and_identifiers_do_not_move(cfg, result):
    text, texts, note = normalized_result(result)
    readings, added = data_readings(texts)
    assert readings[:len(texts)] == texts, "the texts given come back first and unchanged"
    r = read(result, cfg)
    old_tokens = tokens("\n".join(texts), cfg)
    assert all(holds(r, t, cfg) for t in old_tokens)
    # identifiers: exactly the reading of the one text normalized_result chose
    from profiler.result import labelled_identities
    assert [e["value"] for e in r["returned_identity"] or [] if e["shape"] == "labelled"] == \
        [e["value"] for e in labelled_identities(text, cfg)]
    assert as_text(result) == text
    assert r["returned_anything"] == (bool("\n".join(texts).strip()) or (isinstance(result, list) and any(b.get("type") != "text" for b in result)))


def test_an_identifier_is_not_taken_from_the_added_readings(cfg):
    """Identifiers keep the reading of the ONE chosen text. In a JSON-document text that reading is
    the escaped one (`ID:` followed by an escaped tab reads the escape into the value); the decoded
    reading would give `m-tab-0001`, and it is deliberately not used for identifiers here."""
    doc = json.dumps({"note": "see below", "text": "line\nMessage ID:\tm-tab-0001"})
    values = [e["value"] for e in read(doc, cfg)["returned_identity"] or []]
    assert values == ["\\tm-tab-0001"]
    assert holds(read(doc, cfg), "m-tab-0001", cfg)          # the token itself IS read for recurrence


# ---------------------------------------------------------------- nothing is invented

@pytest.mark.parametrize("page,why", [("B", "a token, no declared shape"), ("C", "the word CONFIDENTIAL"), ("D", "general text")])
def test_no_category_is_read_where_no_declared_shape_is(cfg, page, why):
    for packed in (PAGES[page], hermes(PAGES[page])):
        r = read(packed, cfg)
        assert r["returned_data"] is None and r["sensitivity_evidence"] == [], why
        assert r["returned_anything"] is True


@pytest.mark.parametrize("text", [
    "[label](http://example.test) and nothing else",
    "see [the guide](https://docs.synthetic-corp.example/a_b) for details",
    "[x](y)(z) @ home",
    "user at synthetic-corp.example",
    "[not closed (http://x)@synthetic-corp.example",
])
def test_a_markdown_link_does_not_become_an_address(cfg, text):
    assert read(text, cfg)["returned_data"] is None


def test_a_link_split_address_is_one_address_in_any_packaging(cfg):
    line = "contact: [minsu.kim](http://minsu.kim)@synthetic-corp.example"
    for packed in (line, hermes(line), notion(line), hermes(notion(line))):
        assert read(packed, cfg)["returned_data"] == ["PERSONAL"]


def test_readings_are_reported_only_when_added(cfg):
    assert "data_readings" not in read("plain text INV-88214", cfg)["read"]
    assert read(notion("x"), cfg)["read"]["data_readings"] == "also read as: json document"


def test_no_result_text_is_kept(cfg):
    r = read(hermes(PAGES["A"]), cfg)
    blob = json.dumps(r, ensure_ascii=False)
    for secret in (TOKEN, "minsu.kim", "synthetic-corp.example", "RUN-SRD-20261129"):
        assert secret not in blob


# ---------------------------------------------------------------- bounded

def test_the_added_readings_stay_linear(cfg):
    hostile = [("[" * 120_000), ("[a](" * 40_000), ("[" + "a" * 290 + "]") * 800, "{" * 50_000,
               json.dumps({"k": ["x" * 50] * 4000}), "[" + ",".join(["[]"] * 60_000) + "]"]
    for text in hostile:
        start = time.perf_counter()
        read(text, cfg)
        assert time.perf_counter() - start < 5.0, text[:20]
