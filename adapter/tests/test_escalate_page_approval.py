"""TC-002 phase 3: all-page approval through actual callback, screen cells and keys."""

import asyncio
from dataclasses import replace
import json

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.layout.screen import Char

from test_escalate_renderer import Renderer
from test_escalate_page_navigation import Driver, DOWN, UP, exercise, assert_closed
from hermes_cli import cli_approval_page_review as review_module


@pytest.fixture(scope="module")
def renderer():
    return Renderer()


def to_last_page(d):
    count = len(d.state["approval_page_frame"].plan.pages)
    assert count > 1
    for index in range(count - 1):
        assert d.state["approval_page_index"] == index
        d.send(DOWN)
        d.repaint()
    assert d.state["approval_page_index"] == count - 1
    assert d.review.verified_pages == set(range(count - 1))
    return count


def verify_last_by_leaving_and_returning(d):
    count = to_last_page(d)
    d.send(UP)
    d.repaint()
    d.send(DOWN)
    d.repaint()
    assert d.review.verified_pages == set(range(count))
    return count


def test_last_page_can_be_approved_directly_without_a_past_receipt_for_it(renderer):
    def script(d):
        count = to_last_page(d)
        assert count - 1 not in d.review.verified_pages
        assert d.valid()
        assert d.owner._approval_display_is_complete()
        # Checking completeness does not turn frame generation into a receipt.
        assert count - 1 not in d.review.verified_pages
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "once"
    assert_closed(driver)


def test_approval_from_a_previous_page_rechecks_that_current_screen(renderer):
    def script(d):
        count = to_last_page(d)
        d.send(UP)
        d.repaint()
        assert d.review.verified_pages == set(range(count))
        assert d.owner._approval_display_is_complete()
        d.send("\r")  # actual Enter -> existing selected Allow once
    result, _, driver = exercise(renderer, script)
    assert result == "once"
    assert_closed(driver)


@pytest.mark.parametrize("description", [
    json.dumps({"arguments": {"to": "review@example.invalid", "body": "메일 본문 漢字😀\n\n" * 900},
                "policy": {"title": "승인", "risks": ["외부 전송 위험 " * 400]}}, ensure_ascii=False),
    json.dumps({"body": "x" * 15000, "policy": "한글 😀 e\u0301" * 100}, ensure_ascii=False),
])
def test_long_gmail_and_unbroken_json_allow_only_after_every_page(renderer, description):
    assert len(description) > 9000
    def script(d):
        assert not d.owner._approval_display_is_complete()
        to_last_page(d)
        d.send("1")
    result, _, driver = exercise(renderer, script, description=description)
    assert result == "once"
    assert_closed(driver)


@pytest.mark.parametrize("location", ["first", "middle", "last"])
def test_a_missing_other_page_never_allows_even_with_a_valid_current_screen(renderer, location):
    def script(d):
        if location == "first":
            assert d.valid()
        else:
            count = to_last_page(d)
            missing = 0 if location == "last" else (count - 1) // 2
            d.review._receipts.pop(missing)
            assert d.valid()
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("kind", [
    "token", "generation", "page_index", "start_row", "end_row", "duplicate",
    "extra_page", "malformed", "boolean_index", "boolean_generation", "bad_current_receipt",
])
def test_receipt_count_cannot_substitute_for_identity_generation_and_exact_ranges(renderer, kind):
    def script(d):
        count = verify_last_by_leaving_and_returning(d)
        before = len(d.review.receipts)
        index = count - 1 if kind == "bad_current_receipt" else 0
        receipt = d.review._receipts[index]
        if kind == "token":
            bad = replace(receipt, request_id=object())
        elif kind == "generation":
            bad = replace(receipt, generation=receipt.generation + 1)
        elif kind == "page_index":
            bad = replace(receipt, page_index=count)
        elif kind == "start_row":
            bad = replace(receipt, start_row=receipt.start_row + 1)
        elif kind in ("end_row", "bad_current_receipt"):
            bad = replace(receipt, end_row=receipt.end_row + 1)
        elif kind == "duplicate":
            bad = d.review._receipts[1]
        elif kind == "boolean_index":
            bad = replace(receipt, page_index=False)
        elif kind == "boolean_generation":
            bad = replace(receipt, generation=False)
        elif kind == "extra_page":
            d.review._receipts[count] = replace(receipt, page_index=count)
            bad = receipt
        else:
            bad = {"page_index": 0}
        d.review._receipts[index] = bad
        assert len(d.review._receipts) >= before
        assert d.valid()  # the failure must be in history, not an unpainted last page
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("kind", ["duplicate_index", "row_gap", "empty_page", "missing_page"])
def test_page_partition_must_match_page_identifiers_and_row_ranges(renderer, kind):
    def script(d):
        to_last_page(d)
        frame = d.state["approval_page_frame"]
        pages = list(frame.plan.pages)
        if kind == "duplicate_index":
            pages[1] = replace(pages[1], index=0)
        elif kind == "row_gap":
            pages[1] = replace(pages[1], start_row=pages[1].start_row + 1)
        elif kind == "empty_page":
            pages[1] = replace(pages[1], rows=())
        else:
            pages.pop()
        d.state["approval_page_frame"] = replace(frame, plan=replace(frame.plan, pages=tuple(pages)))
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


def obscure_current(d):
    info = d.owner._approval_window.render_info
    row = next(i for i in range(info.ui_content.line_count)
               if any(part[0] == "class:approval-desc" for part in info.ui_content.get_line(i)))
    y, x = info._rowcol_to_yx[row, 0]
    d.owner._app.renderer.last_rendered_screen.data_buffer[y][x + 3] = Char("X")


@pytest.mark.parametrize("kind", [
    "obscured", "clipped", "missing_info", "missing_screen", "size", "renderer_size",
    "horizontal_scroll", "vertical_scroll", "inspection_error", "resize_pending",
])
def test_even_a_previously_verified_last_page_needs_a_valid_screen_at_approval(renderer, kind):
    def script(d):
        verify_last_by_leaving_and_returning(d)
        assert d.owner._approval_display_is_complete()
        window, app = d.owner._approval_window, d.owner._app
        if kind == "obscured":
            obscure_current(d)
        elif kind == "clipped":
            window.render_info.window_height = 2
        elif kind == "missing_info":
            window.render_info = None
        elif kind == "missing_screen":
            app.renderer._last_screen = None
        elif kind == "size":
            app.output.size = Size(rows=20, columns=80)
        elif kind == "renderer_size":
            app.renderer._last_size = Size(rows=1, columns=1)
        elif kind == "horizontal_scroll":
            window.horizontal_scroll = 1
        elif kind == "vertical_scroll":
            window.render_info.vertical_scroll = 1
        elif kind == "inspection_error":
            del window.render_info._rowcol_to_yx[0, 0]
        else:
            d.owner._resize_recovery_pending = True
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("kind", ["description", "title", "choices", "footer", "resize", "resize_return", "control"])
def test_changed_source_or_display_context_discards_approval_evidence(renderer, kind):
    def script(d):
        to_last_page(d)
        if kind in ("description", "title"):
            before = d.state[kind]
            d.state[kind] = (before or "") + " changed"
            d.state[kind] = before
            d.repaint()
        elif kind == "choices":
            before = d.state["choices"]
            d.state["choices"] = ["once", "deny", "view"]
            d.state["choices"] = before
            d.repaint()
        elif kind == "footer":
            d.owner._app.layout.container.children[-1].height = 10
        elif kind in ("resize", "resize_return"):
            d.resize_event(32, 12)
            if kind == "resize_return":
                d.resize_event(100, 24)
                d.repaint()
        else:
            d.state["description"] += "\x1b"
            d.repaint()
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


def test_rapid_keys_and_fragment_generation_do_not_approve_unpainted_pages(renderer):
    def script(d):
        d.send(DOWN * 10)
        assert d.state["approval_page_index"] == 1
        with d.context():
            d.owner._get_approval_display_fragments()
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("same_content", [True, False])
def test_a_previous_requests_receipts_cannot_be_reused(renderer, same_content):
    saved = []
    def first(d):
        to_last_page(d)
        saved.append(tuple(d.review._receipts.items()))
    result, _, _ = exercise(renderer, first)
    assert result == "once"
    def second(d):
        to_last_page(d)
        d.review._receipts.clear()
        d.review._receipts.update(saved[0])
        assert d.valid()
        d.send("1")
    description = "policy 漢字😀\n" * 100 if same_content else "different policy\n" * 100
    result, _, driver = exercise(renderer, second, description=description)
    assert result == "display_incomplete"
    assert_closed(driver)


def test_replaced_request_state_cannot_reuse_the_bound_review(renderer):
    def script(d):
        to_last_page(d)
        d.owner._approval_state = review_module.ApprovalRequestState(d.state)
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("kind", ["generation", "source", "size", "request", "choices", "receipts", "exception"])
def test_changes_during_current_screen_verification_fail_closed(renderer, kind):
    def script(d):
        to_last_page(d)
        real = d.owner._approval_current_page_is_complete
        def inspect_then_change():
            valid = real()  # actual renderer inspection, never a forced True
            if kind == "generation":
                d.review.generation += 1
            elif kind == "source":
                d.state["description"] += " changed"
            elif kind == "size":
                d.owner._app.output.size = Size(rows=20, columns=80)
            elif kind == "request":
                d.owner._approval_state = review_module.ApprovalRequestState(d.state)
            elif kind == "choices":
                d.state["choices"].append("view")
            elif kind == "receipts":
                d.review._receipts.pop(0)
            else:
                raise RuntimeError("synthetic inspection failure")
            return valid
        d.owner._approval_current_page_is_complete = inspect_then_change
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("choice,key", [("session", "2"), ("always", "3")])
@pytest.mark.parametrize("complete", [False, True])
def test_other_complete_display_approval_choices_cannot_bypass_page_review(renderer, choice, key, complete):
    drivers = []
    def interact(owner, paint):
        d = Driver(renderer, owner, paint)
        drivers.append(d)
        if complete:
            to_last_page(d)
        d.send(key)
    async def run():
        return renderer.decide("notice", "policy 漢字😀\n" * 100,
                               require_complete_display=True, allow_session=True,
                               allow_permanent=True, interact=interact)
    result, _ = asyncio.run(run())
    assert result == (choice if complete else "display_incomplete")
    assert_closed(drivers[0])
