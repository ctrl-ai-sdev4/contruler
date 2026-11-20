"""Opt-in approval page rendering and current-page screen inspection, without receipts."""

from __future__ import annotations

from dataclasses import dataclass, field
import unicodedata

from prompt_toolkit.data_structures import Size
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent
from prompt_toolkit.utils import get_cwidth

from hermes_cli.cli_approval_pages import ApprovalPages, ApprovalPaginationError, build_approval_pages
from hermes_cli.cli_approval_page_review import bound_review, invalidate_review, synchronize_review
from hermes_cli.cli_render import _panel_box_width, _wrap_panel_cell_text


@dataclass(frozen=True, slots=True)
class ApprovalPageFrame:
    """Generated layout, not evidence of display; never a request/approval identity."""

    plan: ApprovalPages = field(repr=False)
    page_index: int
    size: Size
    available_height: int
    title: str = field(repr=False)
    choices: tuple[str, ...] = field(repr=False)
    fragments: tuple[tuple[str, str], ...] = field(repr=False)
    configuration: tuple = field(repr=False)
    request_id: object = field(repr=False)
    generation: int


class ApprovalPageControl(FormattedTextControl):
    """Bind actual Window content to its request/generation without mutating old paints."""

    def __init__(self, owner, fragments_fn):
        super().__init__(fragments_fn)
        self.owner = owner

    def create_content(self, width, height):
        content = super().create_content(width, height)
        state = self.owner._approval_state
        if not state or not state.get("require_complete_display"):
            return content
        # preferred_height also calls create_content. Never stamp the cached
        # object held by an earlier render_info: only a fresh clone can be used.
        tagged = UIContent(content.get_line, content.line_count, content.cursor_position,
                           content.menu_position, content.show_cursor)
        frame = state.get("approval_page_frame")
        tagged.approval_page_binding = None if frame is None else (
            frame.request_id, frame.generation, frame.page_index)
        return tagged


def _contains_window(container, window):
    return container is window or any(_contains_window(child, window) for child in container.get_children())


def _available_height(owner, size, reserved_below):
    # Measure the current footer siblings, excluding approval itself to avoid
    # recursive preferred_height calls. Keep Hermes' existing six-row reserve.
    siblings = owner._app.layout.container.get_children()
    approval = [child for child in siblings if _contains_window(child, owner._approval_window)]
    if len(approval) != 1:
        raise ApprovalPaginationError("approval_layout_unavailable")
    other_rows = sum(child.preferred_height(size.columns, size.rows).preferred
                     for child in siblings if child is not approval[0])
    return size.rows - max(reserved_below, other_rows)


class _PageIndexOutOfRange(ApprovalPaginationError):
    """Carry the candidate partition privately so only real reflow can recover."""

    def __init__(self, plan):
        super().__init__("invalid_page_index")
        self.plan = plan


def _page_indicator(translate, number, total):
    label = translate("cli.tui.approval_page", number=number, total=total)
    if total > 1:
        label += " · " + translate("cli.tui.approval_page_navigation")
    return label


def _paginate(state, columns, available, translate):
    indicator_rows = 1
    index = state.get("approval_page_index", 0)
    if type(index) is not int or index < 0:
        raise ApprovalPaginationError("invalid_page_index")
    while True:
        plan = build_approval_pages(state["command"], state["description"], columns=columns,
                                    rows_per_page=available - indicator_rows)
        count = len(plan.pages)
        # Reserve the widest page number, not the current one: changing an index
        # must never change page boundaries when a digit forces another UI row.
        widest = _wrap_panel_cell_text(_page_indicator(translate, count, count), columns, "")
        if len(widest) <= indicator_rows:
            # Bounds apply to the FINAL partition, after indicator wrapping settles.
            if index >= len(plan.pages):
                raise _PageIndexOutOfRange(plan)
            indicator = _wrap_panel_cell_text(
                _page_indicator(translate, index + 1, count), columns, "")
            return plan, index, indicator
        indicator_rows = len(widest)


def build_page_frame(owner, panel_type, choice_label, translate, reserved_below):
    """Recompute expected layout without marking anything visited, painted or approved."""
    state = owner._approval_state
    review = bound_review(owner)
    if review is None:
        raise ApprovalPaginationError("approval_request_unbound")
    size = owner._app.output.get_size()
    if size.columns <= 4 or size.rows <= 0:
        raise ApprovalPaginationError("insufficient_panel_space")
    title = state.get("title") or translate("cli.tui.approval_title")
    choices = tuple(state["choices"])
    labels = [f"{'❯' if i == state.get('selected', 0) else ' '} {i + 1}. {choice_label(choice)}"
              for i, choice in enumerate(choices)]
    if any(unicodedata.category(ch).startswith("C") and ch != "\n" for ch in title + "".join(labels)):
        raise ApprovalPaginationError("unsupported_characters")
    preview = _wrap_panel_cell_text(state["command"], 60, "")
    preview += _wrap_panel_cell_text(state["description"], 60, "") + labels
    box_width = min(_panel_box_width(title, preview, cell_width=True), size.columns - 2)
    columns = box_width - 2  # the panel adds two inner spaces and two border cells
    title_rows = _wrap_panel_cell_text(title, columns, "")
    choice_rows = [(i, row) for i, label in enumerate(labels)
                   for row in _wrap_panel_cell_text(label, columns, "")]
    height = _available_height(owner, size, reserved_below)
    plan, index, indicator = _paginate(state, columns, height - 2 - len(title_rows) - len(choice_rows), translate)
    panel = panel_type("class:approval-border", box_width, cell_width=True)
    for row in title_rows:
        panel.row("class:approval-title", row)
    for row in indicator:
        panel.row("class:approval-title", row)
    for row in plan.pages[index].rows:
        panel.row("class:approval-cmd" if row.source == "command" else "class:approval-desc", row.text)
    for i, row in choice_rows:
        panel.row("class:approval-selected" if i == state.get("selected", 0) else "class:approval-choice", row)
    configuration = (plan, size, height, title, choices,
                     tuple(label.replace("❯", " ") for label in labels),
                     _page_indicator(translate, 0, len(plan.pages)))
    return ApprovalPageFrame(plan, index, size, height, title, choices, tuple(panel.close()),
                             configuration, review.request_id, review.generation)


def _restart_after_reflow(owner, error):
    review = bound_review(owner)
    if review is None:
        return False
    with review._lock:
        previous = review._configuration
        index = owner._approval_state.get("approval_page_index")
        if (bound_review(owner) is not review or previous is None
                or type(index) is not int or index != review.page_index
                or not 0 <= index < len(previous[0].pages)
                or previous[0] == error.plan):
            return False
        # Both cursors and all old evidence are reset before any new frame.
        invalidate_review(owner)
        return True


def _build_render_frame(owner, panel_type, choice_label, translate, reserved_below):
    review = bound_review(owner)
    if review is None:
        raise ApprovalPaginationError("approval_request_unbound")
    with review._lock:
        try:
            frame = build_page_frame(owner, panel_type, choice_label, translate, reserved_below)
        except _PageIndexOutOfRange as error:
            if not _restart_after_reflow(owner, error):
                raise
            frame = build_page_frame(owner, panel_type, choice_label, translate, reserved_below)
        if not synchronize_review(owner, frame):
            frame = build_page_frame(owner, panel_type, choice_label, translate, reserved_below)
            if not synchronize_review(owner, frame):
                raise ApprovalPaginationError("approval_generation_changed")
        return frame


def render_approval_page(owner, panel_type, choice_label, translate, reserved_below):
    """Render one whole page or an explicit failure; never fall back to a truncated page."""
    state = owner._approval_state
    state["display_complete"] = False
    state["approval_page_frame"] = None
    try:
        frame = _build_render_frame(owner, panel_type, choice_label, translate, reserved_below)
    except Exception:
        # Layout/output/dependency failures can carry private input in their errors.
        # Only fixed UI text escapes; no exception or source data is logged.
        invalidate_review(owner, reset_index=False)
        fragments = [("class:approval-title", translate("cli.tui.approval_page_unavailable") + "\n")]
        fragments.extend(("class:approval-choice", f"{i + 1}. {choice_label(choice)}\n")
                         for i, choice in enumerate(state["choices"]))
        return fragments
    state["approval_page_frame"] = frame
    # This remains WHOLE-request completeness, never current-page completeness.
    state["display_complete"] = len(frame.plan.pages) == 1
    return list(frame.fragments)


def _visible_text(parts):
    # Number-key selection can move the cursor before the next repaint.
    return "".join(text.replace("❯", " ") if style in (
        "class:approval-choice", "class:approval-selected") else text
        for style, text, *_ in parts)


def _screen_is_complete(owner, frame, screen_matches, reserved_below):
    app, window = owner._app, owner._approval_window
    size, info = app.output.get_size(), window.render_info
    screen = app.renderer.last_rendered_screen
    if info is None or screen is None or app.renderer._last_size != size or frame.size != size:
        return False
    if getattr(info.ui_content, "approval_page_binding", None) != (
            frame.request_id, frame.generation, frame.page_index):
        return False
    position = screen.visible_windows_to_write_positions.get(window)
    if position is None:
        return False
    expected = _visible_text(frame.fragments)
    painted = "\n".join(_visible_text(info.ui_content.get_line(i)) for i in range(info.ui_content.line_count))
    lines = expected.splitlines()
    return all((
        painted == expected, window.horizontal_scroll == 0, info.vertical_scroll == 0,
        position.xpos >= 0, position.ypos >= 0,
        position.xpos + position.width <= size.columns,
        position.ypos + position.height <= size.rows,
        len(lines) <= min(info.window_height, frame.available_height, max(0, size.rows - reserved_below)),
        all(get_cwidth(line) <= min(info.window_width, size.columns, get_cwidth(lines[0])) for line in lines),
        screen_matches(screen, info),
        set(range(len(lines))) <= {row for row, col in info.visible_line_to_row_col.values() if col == 0}))


def current_page_is_complete(owner, panel_type, choice_label, translate, reserved_below, screen_matches):
    """Inspect the last painted page; a True result creates no receipt or permission."""
    try:
        state = owner._approval_state
        frame = state.get("approval_page_frame")
        if (not state.get("require_complete_display") or frame is None
                or getattr(owner, "_resize_recovery_pending", False)):
            return False
        expected = build_page_frame(owner, panel_type, choice_label, translate, reserved_below)
        if not synchronize_review(owner, expected):
            return False
        if frame.request_id is not expected.request_id or frame.generation != expected.generation:
            return False
        # Match the full source/layout too: identical repeated page text cannot
        # stand in for a different request, source range, or unpainted page index.
        if (frame.plan, frame.page_index, frame.size, frame.available_height, frame.title, frame.choices) != (
                expected.plan, expected.page_index, expected.size, expected.available_height,
                expected.title, expected.choices):
            return False
        if _visible_text(frame.fragments) != _visible_text(expected.fragments):
            return False
        return _screen_is_complete(owner, expected, screen_matches, reserved_below)
    except _PageIndexOutOfRange as error:
        # A key may inspect the old screen before reflow has painted. Discard
        # that screen and restart, but never count recovery as display evidence.
        if not _restart_after_reflow(owner, error):
            invalidate_review(owner, reset_index=False)
        return False
    except Exception:
        # Unverifiable renderer/output state is always a failure, never consent.
        invalidate_review(owner, reset_index=False)
        return False
