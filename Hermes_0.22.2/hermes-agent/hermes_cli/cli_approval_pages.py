"""Lossless approval-body pagination; deliberately disconnected from approval decisions.

Columns and rows describe usable *body* space, after the caller reserves UI chrome.
Offsets are Python string indices within each original field, never byte/cell indices.
Constructing a plan proves neither rendering nor human review. Plans contain no visit,
receipt, selection or authorization state, and must not be used as request identities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
import unicodedata

from prompt_toolkit.utils import get_cwidth

from hermes_cli.cli_render import _wrap_panel_cell_text


class ApprovalPaginationError(ValueError):
    """Pagination failed; the message is a fixed reason, never approval content."""


@dataclass(frozen=True, slots=True)
class ApprovalRow:
    """One display row covering ``source[start:end]`` including any hard newline.

    ``text`` excludes that newline; a soft wrap adds no source character.
    Empty/trailing paragraphs have empty rows, including zero-length final spans.
    """

    source: Literal["command", "description"]
    start: int
    end: int
    text: str = field(repr=False)
    hard_break: bool


@dataclass(frozen=True, slots=True)
class ApprovalPage:
    """An ordered, contiguous slice of the plan's display rows (zero-based)."""

    index: int
    start_row: int
    rows: tuple[ApprovalRow, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ApprovalPages:
    """Immutable, request-local data; repr intentionally omits source and page text."""

    command: str = field(repr=False)
    description: str = field(repr=False)
    columns: int
    rows_per_page: int
    pages: tuple[ApprovalPage, ...] = field(repr=False)


def _source_rows(source: Literal["command", "description"], text: str,
                 columns: int) -> tuple[ApprovalRow, ...]:
    # Match the existing complete-display gate: controls/format characters cannot
    # receive reliable visual evidence. JSON's literal backslash escapes are fine.
    if any(unicodedata.category(char).startswith("C") and char != "\n" for char in text):
        raise ApprovalPaginationError("unsupported_characters")
    rows = []
    offset = 0
    # Use the cell wrapper directly: _wrap_panel_text_keep_ws clamps to >=8,
    # which would silently enlarge a narrower caller-supplied body width.
    for wrapped in _wrap_panel_cell_text(text, columns, ""):
        end = offset + len(wrapped)
        if get_cwidth(wrapped) > columns:
            raise ApprovalPaginationError("row_exceeds_columns")
        if text[offset:end] != wrapped:
            raise ApprovalPaginationError("source_mismatch")
        hard_break = text[end:end + 1] == "\n"
        end += int(hard_break)
        rows.append(ApprovalRow(source, offset, end, wrapped, hard_break))
        offset = end
    if not rows or offset != len(text):
        raise ApprovalPaginationError("source_mismatch")
    return tuple(rows)


def build_approval_pages(command: str, description: str, *, columns: int,
                         rows_per_page: int) -> ApprovalPages:
    """Partition both fields, command first, without adding separators or truncating.

    ``columns`` is a positive cell width; ``rows_per_page`` is a positive count of
    usable body rows. Each field occupies at least one row, even when empty.
    Call again for changed display conditions; no plan or approval state is reused.
    There are no content-length/page-count limits. Invalid inputs, unsupported
    characters, unfit glyphs or a non-lossless wrap raise ApprovalPaginationError.
    Allocation/dependency failures propagate; callers must fail closed on errors.
    """
    if not isinstance(command, str) or not isinstance(description, str):
        raise ApprovalPaginationError("invalid_source_type")
    if type(columns) is not int or columns <= 0:
        raise ApprovalPaginationError("invalid_columns")
    if type(rows_per_page) is not int or rows_per_page <= 0:
        raise ApprovalPaginationError("invalid_rows_per_page")
    rows = _source_rows("command", command, columns) + _source_rows("description", description, columns)
    pages = tuple(
        ApprovalPage(index, start, rows[start:start + rows_per_page])
        for index, start in enumerate(range(0, len(rows), rows_per_page)))
    return ApprovalPages(command, description, columns, rows_per_page, pages)
