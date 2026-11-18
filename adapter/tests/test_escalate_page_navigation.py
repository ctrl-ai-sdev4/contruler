"""TC-002 phase 2-B: actual key processing, painted pages and request-local receipts."""

import asyncio
from contextlib import contextmanager
import json
import os
import shutil
import threading
from types import MethodType
from unittest.mock import patch

import pytest
from prompt_toolkit.application.current import set_app
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input.vt100_parser import Vt100Parser
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys

from test_escalate_renderer import Renderer
from hermes_cli import cli_approval_page_review as review_module
from hermes_cli import cli_terminal_mixin as terminal


@pytest.fixture(scope="module")
def renderer():
    return Renderer()


class Driver:
    """Use the production overlay bindings through the VT parser and KeyProcessor."""

    def __init__(self, renderer, owner, paint):
        self.renderer, self.owner, self._paint = renderer, owner, paint
        self.state = owner._approval_state
        self.review = self.state.get("approval_page_review")
        for name, function in renderer.ns.items():
            if name.startswith("_tui_") or name == "_clear_active_overlays_for_interrupt":
                setattr(owner, name, MethodType(function, owner))
        for name in ("_clarify_state", "_connection_state", "_slash_confirm_state", "_model_picker_state",
                     "_command_palette_state", "_sudo_state", "_secret_state"):
            setattr(owner, name, None)
        owner._clarify_freetext = owner._voice_recording = owner._agent_running = False
        owner._voice_lock, owner._voice_recorder, owner.agent = threading.Lock(), None, None
        owner._close_model_picker = owner._close_command_palette = lambda: None
        # Other overlay handlers are inactive; approval handlers above are real.
        for name in renderer.ns["_tui_bind_overlay_navigation"].__code__.co_names:
            if name.startswith("_tui_") and not hasattr(owner, name):
                setattr(owner, name, lambda *args: lambda event: None)
        bindings = KeyBindings()
        owner._tui_bind_overlay_navigation(bindings)
        bindings.add("enter")(owner._tui_enter_overlay)
        bindings.add("c-c")(owner._tui_handle_ctrl_c)
        owner._app.key_bindings = bindings
        self.parser = Vt100Parser(owner._app.key_processor.feed)

    @contextmanager
    def context(self):
        size = self.owner._app.output.get_size()
        with set_app(self.owner._app), patch.object(
                shutil, "get_terminal_size", return_value=os.terminal_size((size.columns, size.rows))):
            yield

    def send(self, data):
        with self.context():
            self.parser.feed(data)
            self.owner._app.key_processor.process_keys()

    def repaint(self, columns=None, rows=None):
        size = self.owner._app.output.get_size()
        self.owner._resize_recovery_pending = False
        self._paint(columns or size.columns, rows or size.rows)

    def valid(self):
        with self.context():
            return self.owner._approval_current_page_is_complete()

    def resize_event(self, columns, rows):
        # Execute the real resize entry point; only timer/terminal I/O is suppressed.
        owner = self.owner
        owner._last_resize_width = owner._app.output.get_size().columns
        owner._app.output.size = Size(rows=rows, columns=columns)
        owner._restart_debounce_timer = lambda *args: None
        owner._recover_after_resize = lambda *args: None
        with patch.object(terminal, "_hold_paints", lambda: None):
            terminal.CLITerminalMixin._schedule_resize_recovery(owner, owner._app, lambda: None)


def exercise(renderer, script, *, description="policy 漢字😀\n" * 100, **options):
    drivers = []

    def interact(owner, paint):
        driver = Driver(renderer, owner, paint)
        drivers.append(driver)
        return script(driver)

    async def run():
        return renderer.decide("notice", description, interact=interact,
                               require_complete_display=True, allow_session=False,
                               allow_permanent=False, **options)

    result, frames = asyncio.run(run())
    return result, frames, drivers[0]


DOWN, UP = "\x1b[6~", "\x1b[5~"


def assert_closed(driver):
    assert driver.owner._approval_state is None
    assert driver.owner._approval_deadline == 0
    assert driver.review.closed
    assert driver.review._state is None
    assert driver.review.receipts == ()
    assert "approval_page_review" not in driver.state
    assert "approval_page_frame" not in driver.state
    assert "approval_page_index" not in driver.state


def test_real_page_keys_verify_departing_pages_and_preserve_choice_numbers(renderer):
    def script(d):
        deadline = d.owner._approval_deadline
        assert d.review.verified_pages == frozenset()
        assert d.valid()
        d.send(UP)
        assert d.state["approval_page_index"] == 0
        assert not d.review.receipts
        d.send(DOWN)
        assert d.state["approval_page_index"] == 1
        assert d.review.verified_pages == {0}
        assert not d.valid()  # repaint has not happened
        d.repaint()
        assert "Page 2/" in "".join(text for _, text in d.state["approval_page_frame"].fragments)
        d.send(UP)
        assert d.state["approval_page_index"] == 0
        assert d.review.verified_pages == {0, 1}
        assert d.state["choices"] == ["once", "deny"]
        assert d.state["selected"] == 0
        assert d.owner._approval_deadline == deadline
        assert d.state["response_queue"].empty()
        d.repaint()
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


def test_rapid_repeated_page_down_cannot_skip_unpainted_pages(renderer):
    def script(d):
        d.send(DOWN * 5)
        assert d.state["approval_page_index"] == 1
        assert d.review.verified_pages == {0}
        d.repaint()
        d.send(DOWN)
        assert d.state["approval_page_index"] == 2
        assert d.review.verified_pages == {0, 1}
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


@pytest.mark.parametrize("kind", ["missing_info", "no_screen", "obscured", "clipped", "exception"])
def test_failed_real_screen_verification_never_records_or_advances(renderer, kind):
    def script(d):
        window, app = d.owner._approval_window, d.owner._app
        if kind == "missing_info":
            window.render_info = None
        elif kind == "no_screen":
            app.renderer._last_screen = None
        elif kind == "obscured":
            from prompt_toolkit.layout.screen import Char
            info = window.render_info
            row = next(i for i in range(info.ui_content.line_count)
                       if any(part[0] == "class:approval-desc" for part in info.ui_content.get_line(i)))
            y, x = info._rowcol_to_yx[row, 0]
            app.renderer.last_rendered_screen.data_buffer[y][x + 3] = Char("X")
        elif kind == "clipped":
            window.render_info.window_height = 2
        else:
            del window.render_info._rowcol_to_yx[0, 0]
        d.send(DOWN)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
    result, _, driver = exercise(renderer, script)
    assert result == "display_incomplete"
    assert_closed(driver)


def test_no_render_information_from_the_start_creates_no_receipts(renderer):
    def script(d):
        d.state["approval_page_frame"] = None
        d.send(DOWN * 3)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
    exercise(renderer, script)


def test_index_tampering_cannot_confirm_skipped_pages(renderer):
    def script(d):
        d.send(DOWN)
        d.repaint()
        d.state["approval_page_index"] = 3
        d.repaint()
        assert d.valid()  # real display is valid, but movement provenance is not
        d.send(DOWN)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
        assert d.state["approval_page_frame"] is None
    exercise(renderer, script)


def test_receipts_bind_request_generation_and_exact_row_range(renderer):
    def script(d):
        frame = d.state["approval_page_frame"]
        page = frame.plan.pages[0]
        d.send(DOWN)
        receipt, = d.review.receipts
        assert receipt.request_id is d.review.request_id is frame.request_id
        assert receipt.generation == d.review.generation == frame.generation
        assert (receipt.page_index, receipt.start_row, receipt.end_row) == (
            0, page.start_row, page.start_row + len(page.rows))
        d.repaint()
        d.send(UP)
        d.repaint()
        d.send(DOWN)
        assert d.review.verified_pages == {0, 1}  # revisit does not invent another page
    exercise(renderer, script)


@pytest.mark.parametrize("same_content", [True, False])
def test_separate_requests_never_reuse_history_or_previous_frames(renderer, same_content):
    prior = []
    def first(d):
        prior.append(d.state["approval_page_frame"])
        d.send(DOWN)
        assert d.review.verified_pages == {0}
    _, _, first_driver = exercise(renderer, first)
    assert_closed(first_driver)

    def second(d):
        assert d.review.request_id is not first_driver.review.request_id
        assert not d.review.receipts
        d.state["approval_page_frame"] = prior[0]
        assert not d.valid()
        d.send(DOWN)
        assert not d.review.receipts
        d.repaint()
        d.send(DOWN)
        assert d.review.verified_pages == {0}
    description = "policy 漢字😀\n" * 100 if same_content else "different body\n" * 100
    _, _, second_driver = exercise(renderer, second, description=description)
    assert_closed(second_driver)


@pytest.mark.parametrize("round_trip", [False, True])
@pytest.mark.parametrize("size", [(32, 12), (100, 30)])
def test_resize_event_discards_history_even_if_size_returns_without_repaint(renderer, round_trip, size):
    def script(d):
        d.send(DOWN)
        d.repaint()
        generation = d.review.generation
        d.resize_event(*size)
        assert not d.review.receipts
        assert d.review.generation > generation
        assert d.state["approval_page_frame"] is None
        d.send(DOWN)
        assert not d.review.receipts
        if round_trip:
            d.resize_event(100, 24)
        d.repaint(100, 24)
        assert not d.review.receipts
        assert d.valid()
        d.send(DOWN)
        assert d.review.verified_pages == {0}
    exercise(renderer, script)


def test_resize_pending_blocks_recording_even_with_a_painted_frame(renderer):
    def script(d):
        d.owner._resize_recovery_pending = True
        d.send(DOWN)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
    exercise(renderer, script)


@pytest.mark.parametrize("field", ["command", "description", "title"])
def test_source_change_and_restore_before_repaint_cannot_restore_receipts(renderer, field):
    def script(d):
        d.send(DOWN)
        d.repaint()
        generation = d.review.generation
        before = d.state[field]
        d.state.update({field: (before or "") + "changed"})
        d.state[field] = before
        assert not d.review.receipts
        assert d.review.generation > generation
        d.repaint()
        assert not d.review.receipts
    exercise(renderer, script)


def test_footer_configuration_change_invalidates_generation(renderer):
    def script(d):
        d.send(DOWN)
        d.repaint()
        generation = d.review.generation
        d.owner._app.layout.container.children[-1].height = 10
        assert not d.valid()
        assert not d.review.receipts
        assert d.review.generation > generation
        d.repaint()
        assert d.valid()
    exercise(renderer, script)


def test_all_pages_of_large_gmail_request_allow_once_after_returning_to_a_previous_page(renderer):
    description = json.dumps({"body": "메일 본문 漢字😀\n" * 1000,
                              "policy": "외부 전송 정책 " * 300}, ensure_ascii=False)
    assert len(description) > 9000
    def script(d):
        count = len(d.state["approval_page_frame"].plan.pages)
        for index in range(count - 1):
            assert d.state["approval_page_index"] == index
            d.send(DOWN)
            assert d.review.verified_pages == set(range(index + 1))
            d.repaint()
        d.send(DOWN)  # last-page boundary is not a departure or confirmation
        assert d.state["approval_page_index"] == count - 1
        assert d.review.verified_pages == set(range(count - 1))
        d.send(UP)
        assert d.review.verified_pages == set(range(count))
        d.repaint()
        assert d.valid()
        assert d.owner._approval_display_is_complete()
        d.send("1")  # actual unchanged Allow once key
    result, _, driver = exercise(renderer, script, description=description)
    assert result == "once"
    assert_closed(driver)


@pytest.mark.parametrize("outcome", ["deny", "cancel", "timeout", "callback_error"])
def test_every_exit_clears_request_state_and_receipts(renderer, outcome):
    captured = []
    def script(d):
        captured.append(d)
        d.send(DOWN)
        assert d.review.receipts
        if outcome == "deny":
            d.send("2")
        elif outcome == "cancel":
            d.send("\x03")
        elif outcome == "timeout":
            return renderer.ns["_TIMED_OUT"]
        else:
            raise RuntimeError("synthetic callback failure")
    if outcome == "callback_error":
        with pytest.raises(RuntimeError, match="synthetic callback failure"):
            exercise(renderer, script)
        assert_closed(captured[0])
    else:
        result, _, d = exercise(renderer, script)
        assert result == {"deny": "deny", "cancel": "cancelled", "timeout": "timeout"}[outcome]
        assert_closed(d)


@pytest.mark.parametrize("size", [(32, 12), (4, 10)])
def test_small_terminal_never_confirms_unverifiable_pages_and_deny_works(renderer, size):
    def script(d):
        d.send(DOWN * 3)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
        d.send("2")
    result, _, driver = exercise(renderer, script, sizes=(size,))
    assert result == "deny"
    assert_closed(driver)


def test_single_page_approval_is_unchanged_and_boundary_keys_do_not_mark_it(renderer):
    def script(d):
        d.send(DOWN + UP)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == 0
        d.send("1")
    result, _, driver = exercise(renderer, script, description="short")
    assert result == "once"
    assert_closed(driver)


def test_native_hermes_page_keys_are_inactive_and_have_no_review_state(renderer):
    def script(owner, paint):
        d = Driver(renderer, owner, paint)
        assert d.review is None
        with d.context():
            for key in (Keys.PageDown, Keys.PageUp):
                assert not any(binding.filter() for binding in owner._app.key_bindings.get_bindings_for_keys((key,)))
        d.send(DOWN + UP)
        assert "approval_page_frame" not in d.state
        assert "approval_page_review" not in d.state
        d.send("1")
    async def run():
        return renderer.decide("native", "policy", interact=script)
    result, _ = asyncio.run(run())
    assert result == "once"


def test_screen_failure_after_prior_confirmation_discards_receipts(renderer):
    def script(d):
        d.send(DOWN)
        d.repaint()
        assert d.review.verified_pages == {0}
        generation = d.review.generation
        d.owner._approval_window.render_info = None
        d.send(DOWN)
        assert not d.review.receipts
        assert d.review.generation > generation
        assert d.state["approval_page_index"] == 0
    exercise(renderer, script)


def test_fragment_generation_and_layout_measurement_cannot_retag_an_old_paint(renderer):
    def script(d):
        old_content = d.owner._approval_window.render_info.ui_content
        old_binding = old_content.approval_page_binding
        review_module.invalidate_review(d.owner)
        with d.context():
            d.owner._get_approval_display_fragments()  # new frame, no painting
            measured = d.owner._approval_window.content.create_content(100, None)
        assert measured is not old_content
        assert old_content.approval_page_binding == old_binding
        assert measured.approval_page_binding != old_binding
        assert not d.valid()
        d.send(DOWN)
        assert not d.review.receipts
        d.repaint()
        assert d.valid()
        d.send(DOWN)
        assert d.review.verified_pages == {0}
    exercise(renderer, script)


def test_identical_text_from_another_requests_ui_content_is_not_display_evidence(renderer):
    prior = []
    exercise(renderer, lambda d: prior.append(d.owner._approval_window.render_info.ui_content))
    def script(d):
        info = d.owner._approval_window.render_info
        assert [info.ui_content.get_line(i) for i in range(info.ui_content.line_count)] == [
            prior[0].get_line(i) for i in range(prior[0].line_count)]
        info.ui_content = prior[0]
        assert not d.valid()
        d.send(DOWN)
        assert not d.review.receipts
    exercise(renderer, script)
