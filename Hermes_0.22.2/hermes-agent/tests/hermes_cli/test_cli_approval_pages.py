"""TC-002 phase 1: original text coverage, independent of UI/approval or services."""

from dataclasses import FrozenInstanceError
import json
import logging
import random

import pytest
from prompt_toolkit.utils import get_cwidth

from hermes_cli import cli_approval_pages as pagination
from hermes_cli.cli_approval_pages import ApprovalPaginationError, build_approval_pages
from hermes_cli.cli_render import _wrap_panel_cell_text, _wrap_panel_text_keep_ws


def assert_lossless(plan, command, description):
    """Check every original character, its field/offset, page order and cell budget."""
    assert (plan.command, plan.description) == (command, description)
    sources = {"command": command, "description": description}
    offsets = {name: 0 for name in sources}
    recovered = {name: [] for name in sources}
    displayed = {name: [] for name in sources}
    row_count = 0
    description_started = False
    for index, page in enumerate(plan.pages):
        assert page.index == index
        assert page.start_row == row_count
        assert 0 < len(page.rows) <= plan.rows_per_page
        if index < len(plan.pages) - 1:
            assert len(page.rows) == plan.rows_per_page
        for row in page.rows:
            if row.source == "description":
                description_started = True
            else:
                assert not description_started
            original = sources[row.source]
            assert row.start == offsets[row.source]
            assert row.start <= row.end <= len(original)
            fragment = row.text + ("\n" if row.hard_break else "")
            assert original[row.start:row.end] == fragment
            assert get_cwidth(row.text) <= plan.columns
            offsets[row.source] = row.end
            recovered[row.source].append(fragment)
            displayed[row.source].append(row.text)
        row_count += len(page.rows)
    assert plan.pages
    for name, original in sources.items():
        assert offsets[name] == len(original)
        assert "".join(recovered[name]) == original
        assert displayed[name] == _wrap_panel_cell_text(original, plan.columns, "")
        if plan.columns >= 8:
            assert displayed[name] == _wrap_panel_text_keep_ws(original, plan.columns, cell_width=True)


def test_short_request_fits_one_page():
    plan = build_approval_pages("Allow once", "Short policy", columns=40, rows_per_page=4)
    assert len(plan.pages) == 1
    assert_lossless(plan, "Allow once", "Short policy")


def test_long_description_spans_pages():
    description = "policy sentence " * 500
    plan = build_approval_pages("notice", description, columns=40, rows_per_page=5)
    assert len(plan.pages) > 1
    assert_lossless(plan, "notice", description)


def test_large_synthetic_gmail_arguments_and_policy_are_fully_mapped():
    arguments = {
        "to": "review@example.invalid", "subject": '합성 "승인" \\ TEST',
        "body": ("첫 문장  repeated sentence\n\n둘째 문장 😀 漢字  " * 400),
        "nested": [None, False, 0, {"empty": "", "spaces": "  "}],
    }
    policy = {"title": "메일 발송 승인", "risks": ["외부 전송 위험 " * 300] * 2,
              "unchecked": ["수신자 미확인", "본문 미확인"], "extra": {"value": 1}}
    description = json.dumps({"arguments": arguments, "policy": policy}, ensure_ascii=False)
    assert len(description) > 9000
    plan = build_approval_pages("Allow once / Deny", description, columns=64, rows_per_page=8)
    assert len(plan.pages) > 1
    assert_lossless(plan, "Allow once / Deny", description)
    recovered = "".join(row.text + ("\n" if row.hard_break else "")
                        for page in plan.pages for row in page.rows if row.source == "description")
    assert json.loads(recovered) == {"arguments": arguments, "policy": policy}


@pytest.mark.parametrize("columns,rows_per_page", [(1, 1), (7, 3), (64, 8)])
def test_unbroken_string_has_no_length_cap(columns, rows_per_page):
    command, description = "C" * 257, "x" * 20001
    plan = build_approval_pages(command, description, columns=columns, rows_per_page=rows_per_page)
    assert_lossless(plan, command, description)


@pytest.mark.parametrize("text", [
    "", " ", "  leading and trailing  ", "\n", "\n\n", "a\n\nb\n",
    "abcd\n\nabcdefgh\n", "same sentence\nsame sentence\nsame sentence",
    '  {"quote": "\\\"", "slash": "\\\\", "newline": "\\n", "tab": "\\t"}  ',
])
@pytest.mark.parametrize("rows_per_page", [1, 3])
def test_spaces_blank_lines_repeated_text_and_json_preserve_every_character(text, rows_per_page):
    plan = build_approval_pages(text, text, columns=4, rows_per_page=rows_per_page)
    assert_lossless(plan, text, text)


@pytest.mark.parametrize("columns", [2, 3, 8, 17])
def test_wide_and_combining_unicode_uses_hermes_cell_metrics(columns):
    command, description = "한글漢字😀e\u0301⚠️" * 7, "  끝 😀 \n\n" * 13
    plan = build_approval_pages(command, description, columns=columns, rows_per_page=3)
    assert_lossless(plan, command, description)


def test_newline_on_exact_wrap_and_page_boundaries_is_not_a_soft_wrap():
    command, description = "abcd\nefgh\n", "\nijklmnop\n\n"
    plan = build_approval_pages(command, description, columns=4, rows_per_page=1)
    assert_lossless(plan, command, description)
    command_rows = [row for page in plan.pages for row in page.rows if row.source == "command"]
    assert [(row.start, row.end, row.hard_break) for row in command_rows] == [
        (0, 5, True), (5, 10, True), (10, 10, False)]


def test_changed_width_and_height_rebuild_from_the_same_original_fields():
    command, description = "한글 command " * 10, "repeat\n\n" * 50
    plans = [build_approval_pages(command, description, columns=width, rows_per_page=height)
             for width, height in [(32, 5), (9, 2), (32, 2), (32, 5)]]
    for plan in plans:
        assert_lossless(plan, command, description)
    assert len(plans[0].pages) < len(plans[1].pages)
    assert len(plans[0].pages) < len(plans[2].pages)
    assert plans[0] == plans[-1]
    assert plans[0] is not plans[-1]


def test_plans_are_independent_immutable_request_data():
    first = build_approval_pages("command", "policy", columns=8, rows_per_page=1)
    second = build_approval_pages("command", "policy", columns=8, rows_per_page=1)
    assert first is not second
    assert first.pages is not second.pages
    assert first.pages[0].rows[0] is not second.pages[0].rows[0]
    with pytest.raises(FrozenInstanceError):
        first.pages[0].rows[0].text = "changed"
    with pytest.raises(FrozenInstanceError):
        first.columns = 100
    assert_lossless(second, "command", "policy")


@pytest.mark.parametrize("dimension", ["columns", "rows_per_page"])
@pytest.mark.parametrize("value", [0, -1, True, False, 1.5, "8", None])
def test_invalid_or_insufficient_body_dimensions_fail_explicitly(dimension, value):
    options = {"columns": 8, "rows_per_page": 2, dimension: value}
    with pytest.raises(ApprovalPaginationError, match=f"^invalid_{dimension}$"):
        build_approval_pages("command", "policy", **options)


@pytest.mark.parametrize("source", ["command", "description"])
def test_non_string_fields_fail_without_echoing_the_value(source):
    sources = {"command": "notice", "description": "policy", source: {"secret": "private"}}
    with pytest.raises(ApprovalPaginationError, match="^invalid_source_type$"):
        build_approval_pages(**sources, columns=8, rows_per_page=2)


def test_a_glyph_wider_than_the_body_fails_instead_of_truncating_or_enlarging():
    with pytest.raises(ApprovalPaginationError, match="^row_exceeds_columns$"):
        build_approval_pages("notice", "한", columns=1, rows_per_page=2)


@pytest.mark.parametrize("character", ["\t", "\r", "\x1b", "\x00", "\u200d", "\ud800"])
def test_unverifiable_characters_follow_the_existing_gate(character):
    with pytest.raises(ApprovalPaginationError, match="^unsupported_characters$"):
        build_approval_pages("notice", "secret" + character, columns=40, rows_per_page=2)


@pytest.mark.parametrize("wrapped", [[], ["secre"], ["secret", "secret"], ["SECRET"], ["secret", "lost"]])
def test_non_lossless_wrapper_results_never_return_partial_pages(monkeypatch, wrapped):
    monkeypatch.setattr(pagination, "_wrap_panel_cell_text", lambda *_: wrapped)
    with pytest.raises(ApprovalPaginationError, match="^source_mismatch$"):
        build_approval_pages("secret", "policy", columns=40, rows_per_page=2)


def test_creation_and_failure_emit_no_logs_or_output_and_repr_omits_text(caplog, capsys):
    secret = "PRIVATE_ARGUMENT_POLICY_7c45"
    with caplog.at_level(logging.DEBUG):
        plan = build_approval_pages(secret, secret * 500, columns=8, rows_per_page=2)
        with pytest.raises(ApprovalPaginationError) as error:
            build_approval_pages(secret, secret + "\x1b", columns=8, rows_per_page=2)
    assert not caplog.records
    assert capsys.readouterr() == ("", "")
    assert secret not in str(error.value)
    for item in (plan, *plan.pages, *(row for page in plan.pages for row in page.rows)):
        assert "PRIVATE" not in repr(item)


def test_varied_generated_requests_preserve_complete_source_positions():
    rng = random.Random(2002)
    alphabet = 'abc  \n한漢😀e\u0301"{}[]\\:0'
    for _ in range(50):
        command = "".join(rng.choices(alphabet, k=rng.randrange(80)))
        description = "".join(rng.choices(alphabet, k=rng.randrange(400)))
        plan = build_approval_pages(command, description, columns=rng.randrange(2, 40),
                                    rows_per_page=rng.randrange(1, 10))
        assert_lossless(plan, command, description)
