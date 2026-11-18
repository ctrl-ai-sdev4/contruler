"""TC-002 phase 2-A: real prompt_toolkit page painting, without navigation/receipts."""

import json
import logging

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.layout.screen import WritePosition
from prompt_toolkit.utils import get_cwidth

from test_escalate_renderer import Renderer
from hermes_cli import cli_approval_page_display as display
from hermes_cli.cli_approval_pages import ApprovalPaginationError
from hermes_cli.cli_footer_split import FooterSplit


@pytest.fixture(scope="module")
def renderer():
    return Renderer()


def decide(renderer, command="notice", description="policy", *, fault=None, **options):
    inspected = []

    def inspect(owner, frames):
        if fault:
            fault(owner)
        current = owner._approval_current_page_is_complete()
        whole = owner._approval_display_is_complete()
        inspected.append((current, whole))
        if current:
            assert_painted_source(owner)

    result, frames = renderer.decide(
        command, description, inspect=inspect, require_complete_display=True,
        allow_session=False, allow_permanent=False, **options)
    return result, frames, inspected[-1]


def assert_painted_source(owner):
    """Compare EVERY page row with the painted UIContent and its original source slice."""
    frame = owner._approval_state["approval_page_frame"]
    info = owner._approval_window.render_info
    painted = [text for i in range(info.ui_content.line_count)
               for style, text, *_ in info.ui_content.get_line(i)
               if style in ("class:approval-cmd", "class:approval-desc")]
    rows = frame.plan.pages[frame.page_index].rows
    assert painted == [row.text + " " * (frame.plan.columns - get_cwidth(row.text)) for row in rows]
    for row in rows:
        source = getattr(frame.plan, row.source)
        assert source[row.start:row.end] == row.text + ("\n" if row.hard_break else "")


def test_single_page_has_title_choices_page_number_and_complete_source(renderer):
    result, frames, verified = decide(renderer, description="  첫째 😀\n\n둘째 漢字  ",
                                      approval_title="CONTRULER 실행 승인 요청")
    assert result == "once"
    assert verified == (True, True)
    assert "CONTRULER 실행 승인 요청" in frames[-1]["panel"]
    assert "Page 1/1" in frames[-1]["panel"]
    assert frames[-1]["choices"] == ["once", "deny"]


def test_large_gmail_first_page_is_complete_but_whole_request_cannot_allow(renderer):
    description = json.dumps({
        "arguments": {"to": "review@example.invalid", "body": "한글 본문 😀\n\n" * 1200},
        "policy": {"risks": ["외부 전송 위험 " * 500], "unchecked": ["수신자 확인"]},
    }, ensure_ascii=False)
    assert len(description) > 9000
    result, frames, verified = decide(renderer, description=description)
    frame = frames[-1]["page_frame"]
    assert result == "display_incomplete"
    assert verified == (True, False)
    assert frame.page_index == 0
    assert len(frame.plan.pages) > 1
    assert f"Page 1/{len(frame.plan.pages)}" in frames[-1]["panel"]
    assert "description truncated" not in frames[-1]["panel"]
    assert frame.plan.description == description


def test_every_programmatically_selected_page_has_source_mapping_but_never_allows(renderer):
    # Programmatic indices exercise the rendering interface; no navigation keys exist.
    description = "repeat  漢字😀\n\n" * 80
    _, initial, _ = decide(renderer, description=description)
    count = len(initial[-1]["page_frame"].plan.pages)
    for index in range(count):
        result, frames, verified = decide(renderer, description=description, page_index=index)
        assert result == "display_incomplete"
        assert verified == (True, False)
        assert frames[-1]["page_frame"].page_index == index
        assert f"Page {index + 1}/{count}" in frames[-1]["panel"]


@pytest.mark.parametrize("sizes", [((100, 24),), ((48, 20),), ((32, 18),),
                                    ((100, 40), (40, 18)), ((40, 18), (100, 40))])
def test_dimensions_reflow_pages_using_actual_output_size(renderer, sizes):
    result, frames, verified = decide(renderer, description="한글😀 policy\n" * 100, sizes=sizes)
    assert result == "display_incomplete"
    assert verified == (True, False)
    for frame in frames:
        layout = frame["page_frame"]
        assert len(frame["panel"].splitlines()) <= layout.available_height
        assert all(get_cwidth(line) <= layout.size.columns for line in frame["panel"].splitlines())
    columns, rows = sizes[-1]
    assert frames[-1]["page_frame"].size == Size(rows=rows, columns=columns)


def test_footer_sibling_heights_are_reserved_in_addition_to_the_existing_minimum(renderer):
    _, normal, _ = decide(renderer, description="body " * 500)
    result, expanded, verified = decide(renderer, description="body " * 500, footer_rows=10)
    assert result == "display_incomplete"
    assert verified == (True, False)
    assert expanded[-1]["page_frame"].available_height == 14
    assert expanded[-1]["page_frame"].plan.rows_per_page < normal[-1]["page_frame"].plan.rows_per_page


@pytest.mark.parametrize("options", [
    {"missing_receipt": True}, {"viewport_rows": 4}, {"obscure": True},
    {"overflow": True}, {"inspection_error": True},
    {"selection_size": (32, 12)}, {"selection_size": (120, 40)},
    {"mutate": lambda state: state.update(description="CHANGED")},
    {"mutate": lambda state: state.update(title="CHANGED")},
    {"mutate": lambda state: state.update(approval_page_index=1)},
])
def test_current_page_itself_rejects_unpainted_or_unverifiable_content(renderer, options):
    result, _, verified = decide(renderer, description="policy " * 500, **options)
    assert result == "display_incomplete"
    assert verified == (False, False)


@pytest.mark.parametrize("kind", ["no_screen", "renderer_size", "horizontal_scroll", "vertical_scroll",
                                   "negative_position", "out_of_screen", "missing_position"])
def test_actual_renderer_state_checks_are_retained(renderer, kind):
    def fault(owner):
        app, window = owner._app, owner._approval_window
        if kind == "no_screen":
            app.renderer._last_screen = None
        elif kind == "renderer_size":
            app.renderer._last_size = Size(rows=1, columns=1)
        elif kind == "horizontal_scroll":
            window.horizontal_scroll = 1
        elif kind == "vertical_scroll":
            window.render_info.vertical_scroll = 1
        elif kind == "missing_position":
            app.renderer.last_rendered_screen.visible_windows_to_write_positions.pop(window)
        else:
            screen = app.renderer.last_rendered_screen
            pos = screen.visible_windows_to_write_positions[window]
            screen.visible_windows_to_write_positions[window] = WritePosition(
                -1 if kind == "negative_position" else pos.xpos, pos.ypos,
                pos.width if kind == "negative_position" else 1000, pos.height)
    result, _, verified = decide(renderer, fault=fault)
    assert result == "display_incomplete"
    assert verified == (False, False)


@pytest.mark.parametrize("index", [-1, True, "1", 999])
def test_invalid_page_index_never_produces_a_normal_page(renderer, index):
    result, frames, verified = decide(renderer, page_index=index)
    assert result == "display_incomplete"
    assert verified == (False, False)
    assert frames[-1]["page_frame"] is None
    assert "Approval page unavailable" in frames[-1]["panel"]


@pytest.mark.parametrize("size", [(32, 8), (4, 10), (2, 6)])
def test_insufficient_space_fails_closed(renderer, size):
    result, frames, verified = decide(renderer, sizes=(size,))
    assert result == "display_incomplete"
    assert verified == (False, False)
    assert frames[-1]["page_frame"] is None


@pytest.mark.parametrize("character", ["\x1b", "\t", "\u200d"])
def test_controls_and_invisible_characters_are_not_accepted_as_pages(renderer, character):
    result, frames, verified = decide(renderer, description="policy" + character)
    assert result == "display_incomplete"
    assert verified == (False, False)
    assert frames[-1]["page_frame"] is None


def test_page_builder_failure_emits_no_private_data_or_logs(renderer, monkeypatch, caplog):
    secret = "PRIVATE_GMAIL_ARGUMENT_OR_POLICY"
    def fail(*args, **kwargs):
        raise ApprovalPaginationError(secret)
    monkeypatch.setattr(display, "build_approval_pages", fail)
    with caplog.at_level(logging.DEBUG):
        result, frames, verified = decide(renderer, description=secret)
    assert result == "display_incomplete"
    assert verified == (False, False)
    assert secret not in frames[-1]["panel"]
    assert not caplog.records


def test_exception_during_screen_inspection_is_failure(renderer, monkeypatch):
    def fail(*args):
        raise RuntimeError("synthetic inspection failure")
    monkeypatch.setattr(display, "_screen_is_complete", fail)
    result, _, verified = decide(renderer)
    assert result == "display_incomplete"
    assert verified == (False, False)


def test_unchanged_visible_text_cannot_hide_an_off_page_source_change(renderer):
    description = "repeated policy " * 500 + "END_A"
    result, _, verified = decide(renderer, description=description,
                                  mutate=lambda state: state.update(description=description[:-1] + "B"))
    assert result == "display_incomplete"
    assert verified == (False, False)


def test_forged_whole_display_boolean_does_not_authorize_a_multi_page_request(renderer):
    result, _, verified = decide(renderer, description="policy " * 500,
                                  mutate=lambda state: state.update(display_complete=True))
    assert result == "display_incomplete"
    assert verified == (True, False)


@pytest.mark.parametrize("description,size", [("body " * 500, (100, 24)), ("policy", (32, 8)),
                                               ("policy\x1b", (100, 24))])
def test_deny_remains_available_for_multiple_pages_and_layout_failure(renderer, description, size):
    result, _, _ = decide(renderer, description=description, sizes=(size,), choice="deny")
    assert result == "deny"


def test_native_hermes_keeps_legacy_truncation_and_view_behavior(renderer):
    result, frames = renderer.decide("x" * 1600, "policy " * 500, view=True)
    assert result == "once"
    assert "command truncated" in frames[-1]["panel"]
    assert frames[-1]["page_frame"] is None
    assert "Page " not in frames[-1]["panel"]


def test_korean_page_label_is_localized_without_changing_source(renderer):
    def translate(key, **values):
        return "페이지 {number}/{total}".format(**values) if key == "cli.tui.approval_page" else key
    # The real renderer's namespace owns its translator, just like the CLI's live catalog.
    original = renderer.ns["t"]
    renderer.ns["t"] = lambda key, **values: translate(key, **values) if key == "cli.tui.approval_page" else original(key, **values)
    try:
        result, frames, verified = decide(renderer, description="한글 😀")
    finally:
        renderer.ns["t"] = original
    assert result == "once"
    assert verified == (True, True)
    assert "페이지 1/1" in frames[-1]["panel"]


def test_production_footer_container_preserves_the_full_current_page(renderer):
    result, frames, verified = decide(renderer, description="한글 body\n" * 100,
                                      root_type=FooterSplit, footer_rows=10)
    assert result == "display_incomplete"
    assert verified == (True, False)
    assert len(frames[-1]["panel"].splitlines()) <= 14


def test_footer_height_change_without_repaint_invalidates_current_page(renderer):
    def fault(owner):
        owner._app.layout.container.children[-1].height = 10
    result, _, verified = decide(renderer, fault=fault)
    assert result == "display_incomplete"
    assert verified == (False, False)


def test_page_number_digit_width_does_not_change_source_partition(renderer):
    original = renderer.ns["t"]
    renderer.ns["t"] = lambda key, **values: (
        ("p" * 22 + "{number}/{total}").format(**values)
        if key == "cli.tui.approval_page" else original(key, **values))
    try:
        plans = []
        for index in (0, 9):
            result, frames, verified = decide(renderer, description="body\n" * 800,
                                              sizes=((32, 24),), page_index=index)
            assert result == "display_incomplete"
            assert verified == (True, False)
            plans.append(frames[-1]["page_frame"].plan)
        assert plans[0] == plans[1]
    finally:
        renderer.ns["t"] = original
