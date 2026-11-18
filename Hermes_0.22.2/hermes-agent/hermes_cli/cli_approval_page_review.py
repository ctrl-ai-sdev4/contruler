"""Request-local display receipts and completeness checks; no permits or dispatch."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partialmethod
from threading import RLock


class ApprovalRequestState(dict):
    """Invalidate receipts at mutation time, even when original values return."""

    _review_fields = frozenset((
        "command", "description", "title", "choices", "require_complete_display",
        "approval_page_review"))

    def __init__(self, *args, **kwargs):
        # dict.__init__ also bypasses __setitem__ when called on an existing dict.
        self.update(*args, **kwargs)

    def _live_review(self):
        review = self.get("approval_page_review")
        if isinstance(review, ApprovalPageReview) and review._state is self and not review.closed:
            return review
        return None

    @contextmanager
    def _mutation(self):
        # Retry if a different review became bound while waiting for its lock.
        while True:
            review = self._live_review()
            if review is None:
                yield
                return
            with review._lock:
                if self._live_review() is not review:
                    continue
                yield
                return

    def _changed(self, key):
        if key in self._review_fields:
            review = self._live_review()
            if review is not None:
                _invalidate(review, reset_index=True)

    def __setitem__(self, key, value):
        if key not in self._review_fields:
            super().__setitem__(key, value)
            return
        with self._mutation():
            if key == "choices" and isinstance(value, list):
                # Detach incoming aliases; every live list mutation must go through
                # the request's own list and the same receipt-recording lock.
                if not (isinstance(value, _ApprovalChoices) and value._state is self
                        and self.get("choices") is value):
                    value = _ApprovalChoices(self, value)
            if key not in self or self[key] != value:
                self._changed(key)
            super().__setitem__(key, value)

    def __delitem__(self, key):
        with self._mutation():
            if key in self:
                self._changed(key)
            super().__delitem__(key)

    def update(self, *args, **kwargs):
        values = dict(*args, **kwargs)
        with self._mutation():
            for key, value in values.items():
                self[key] = value

    def __ior__(self, other):
        self.update(other)
        return self

    def pop(self, key, *default):
        if len(default) > 1:
            raise TypeError("pop expected at most 2 arguments")
        with self._mutation():
            if key in self:
                self._changed(key)
            return super().pop(key, *default)

    def popitem(self):
        with self._mutation():
            if not self:
                return super().popitem()
            key = next(reversed(self))
            value = self[key]
            self._changed(key)
            # Invalidation can add internal keys: remove the ORIGINAL last key.
            super().__delitem__(key)
            return key, value

    def clear(self):
        with self._mutation():
            self._changed("command")  # invalidate before removing the review binding
            super().clear()

    def setdefault(self, key, default=None):
        with self._mutation():
            if key not in self:
                self[key] = default
            return self[key]


class _ApprovalChoices(list):
    """A request-owned list compatible with Hermes' list checks and View updates."""

    def __init__(self, state, values):
        if hasattr(self, "_state"):
            raise TypeError("approval_choices_reinitialization")
        values = list(values)
        self._validate(values)
        self._state = state
        super().__init__(values)

    @staticmethod
    def _validate(values):
        # Protocol identifiers are immutable strings, never nested mutable aliases.
        if any(type(value) is not str for value in values):
            raise TypeError("approval_choices_must_be_strings")

    def _mutate(self, method, *args, **kwargs):
        with self._state._mutation():
            values = list(self)
            result = method(values, *args, **kwargs)
            self._validate(values)
            if values != self:
                if self._state.get("choices") is self:
                    self._state._changed("choices")
                # Commit only after invalidation, under the same request lock.
                # Staging also prevents a failing iterable/sort leaving partial data.
                super().__setitem__(slice(None), values)
            return result

    __setitem__ = partialmethod(_mutate, list.__setitem__)
    __delitem__ = partialmethod(_mutate, list.__delitem__)
    append = partialmethod(_mutate, list.append)
    extend = partialmethod(_mutate, list.extend)
    insert = partialmethod(_mutate, list.insert)
    pop = partialmethod(_mutate, list.pop)
    remove = partialmethod(_mutate, list.remove)
    clear = partialmethod(_mutate, list.clear)
    reverse = partialmethod(_mutate, list.reverse)
    sort = partialmethod(_mutate, list.sort)

    def __iadd__(self, values):
        self._mutate(list.extend, values)
        return self

    def __imul__(self, count):
        self._mutate(list.__imul__, count)
        return self


@dataclass(frozen=True, slots=True)
class PageDisplayReceipt:
    request_id: object = field(repr=False)
    generation: int
    page_index: int
    start_row: int
    end_row: int


@dataclass(eq=False, slots=True)
class ApprovalPageReview:
    """One callback's identity and generation, never shared by content equality."""

    _state: dict | None = field(repr=False)
    request_id: object = field(default_factory=object, init=False, repr=False)
    generation: int = field(default=0, init=False)
    page_index: int = field(default=0, init=False)
    closed: bool = field(default=False, init=False)
    _configuration: tuple | None = field(default=None, init=False, repr=False)
    _receipts: dict[int, PageDisplayReceipt] = field(default_factory=dict, init=False, repr=False)
    _lock: object = field(default_factory=RLock, init=False, repr=False)

    @property
    def receipts(self) -> tuple[PageDisplayReceipt, ...]:
        with self._lock:
            return tuple(self._receipts[index] for index in sorted(self._receipts))

    @property
    def verified_pages(self) -> frozenset[int]:
        with self._lock:
            return frozenset(self._receipts)


def begin_review(state):
    if state.get("approval_page_review") is not None:
        finish_review(state)
    if state.get("require_complete_display"):
        state["approval_page_review"] = ApprovalPageReview(state)
        state["approval_page_index"] = 0


def bound_review(owner):
    state = getattr(owner, "_approval_state", None)
    review = state.get("approval_page_review") if state else None
    if isinstance(review, ApprovalPageReview) and not review.closed and review._state is state:
        return review
    return None


def invalidate_review(owner, *, reset_index=True):
    """Invalidate even for a resize that returns to the same dimensions before repaint."""
    review = bound_review(owner)
    if review is None:
        return
    _invalidate(review, reset_index=reset_index)


def _invalidate(review, *, reset_index):
    with review._lock:
        state = review._state
        if state is None:
            return
        review.generation += 1
        review._configuration = None
        review._receipts.clear()
        review.page_index = 0
        if reset_index:
            state["approval_page_index"] = 0
        state["approval_page_frame"] = None
        state["display_complete"] = False


def synchronize_review(owner, frame):
    """Observe configuration changes; neither frame generation nor sync creates receipts."""
    review = bound_review(owner)
    if review is None:
        return False
    with review._lock:
        if review._configuration is not None and review._configuration != frame.configuration:
            invalidate_review(owner)
            review._configuration = frame.configuration
            return False
        review._configuration = frame.configuration
        return frame.request_id is review.request_id and frame.generation == review.generation


def finish_review(state):
    review = state.get("approval_page_review")
    if isinstance(review, ApprovalPageReview) and review._state is state:
        with review._lock:
            state.pop("approval_page_review", None)
            review.closed = True
            review.generation += 1
            review._receipts.clear()
            review._configuration = None
            review._state = None
            state.pop("approval_page_frame", None)
            state.pop("approval_page_index", None)
            state["display_complete"] = False


def _can_record(owner, state, review, frame):
    return all((
        owner._approval_state is state, bound_review(owner) is review,
        state.get("approval_page_frame") is frame,
        frame.request_id is review.request_id, frame.generation == review.generation,
        frame.configuration == review._configuration,
        frame.page_index == review.page_index == state.get("approval_page_index", 0),
        owner._app.output.get_size() == frame.size))


def _page_ranges(plan):
    """Check the entire page partition; fresh source/row equality is checked by the renderer."""
    ranges = {}
    start = 0
    for index, page in enumerate(plan.pages):
        if (type(page.index) is not int or page.index != index
                or type(page.start_row) is not int or page.start_row != start
                or not 0 < len(page.rows) <= plan.rows_per_page):
            return None
        if index < len(plan.pages) - 1 and len(page.rows) != plan.rows_per_page:
            return None
        ranges[index] = (start, start + len(page.rows))
        start += len(page.rows)
    return ranges or None


def _receipts_match(review, entries, ranges, current):
    seen = set()
    for key, receipt in entries:
        if (type(key) is not int or type(receipt) is not PageDisplayReceipt
                or type(receipt.page_index) is not int or receipt.page_index != key
                or key not in ranges or key in seen):
            return False
        if (receipt.request_id is not review.request_id
                or type(receipt.generation) is not int or receipt.generation != review.generation
                or type(receipt.start_row) is not int or type(receipt.end_row) is not int
                or (receipt.start_row, receipt.end_row) != ranges[key]):
            return False
        seen.add(key)
    return set(ranges) - {current} <= seen


def _request_context(state):
    # Copy the mutable choice list too; a retained list reference is not a snapshot.
    return (state["command"], state["description"], state.get("title"),
            tuple(state["choices"]), state.get("require_complete_display"))


def all_pages_are_complete(owner):
    """Prove all other pages by receipts and the CURRENT page by its actual screen now."""
    review = bound_review(owner)
    if review is None:
        return False
    try:
        # Reentrant: the existing current-page inspector synchronizes this same
        # review. No event-loop wait or rendering request occurs under the lock.
        with review._lock:
            state = owner._approval_state
            frame = state.get("approval_page_frame")
            if not state.get("require_complete_display") or frame is None:
                return False
            if (type(frame.page_index) is not int or type(frame.generation) is not int
                    or type(review.generation) is not int):
                return False
            generation = review.generation
            context = _request_context(state)
            if not _can_record(owner, state, review, frame):
                return False
            ranges = _page_ranges(frame.plan)
            if ranges is None or frame.page_index not in ranges:
                return False
            if len(ranges) == 1 and not state.get("display_complete", False):
                return False
            entries = tuple(review._receipts.items())
            if not _receipts_match(review, entries, ranges, frame.page_index):
                return False
            # This recomputes the full source/layout and inspects UIContent's
            # request/generation/page binding, viewport and final screen cells.
            # A past receipt for this page never substitutes for that inspection.
            if not owner._approval_current_page_is_complete():
                return False
            return (review.generation == generation and _can_record(owner, state, review, frame)
                    and _request_context(state) == context
                    and tuple(review._receipts.items()) == entries)
    except Exception:
        # Malformed records and renderer errors can contain private data.
        # Unknown state is a display failure; no error or approval data is logged.
        return False


def move_page(owner, direction):
    """Record only a verified departing page, then move one page and request repaint."""
    review = bound_review(owner)
    if review is None or type(direction) is not int or direction not in (-1, 1):
        return False
    try:
        with review._lock:
            state = owner._approval_state
            index = state.get("approval_page_index", 0)
            if type(index) is not int or index != review.page_index:
                invalidate_review(owner)
                return False
            frame = state.get("approval_page_frame")
            if frame is None:
                return False
            if not owner._approval_current_page_is_complete():
                invalidate_review(owner)
                return False
            if not _can_record(owner, state, review, frame):
                return False
            target = index + direction
            if not 0 <= target < len(frame.plan.pages):
                return False
            page = frame.plan.pages[index]
            review._receipts[index] = PageDisplayReceipt(
                review.request_id, review.generation, index, page.start_row, page.start_row + len(page.rows))
            review.page_index = target
            state["approval_page_index"] = target
            state["approval_page_frame"] = None
            state["display_complete"] = False
            return True
    except Exception:
        # Inspection/renderer errors can include private arguments; never log them.
        invalidate_review(owner, reset_index=False)
        return False
    finally:
        owner._app.invalidate()


def bind_page_keys(owner, bindings):
    from prompt_toolkit.filters import Condition

    active = Condition(lambda: bool(getattr(owner, "_approval_state", None))
                       and owner._approval_state.get("require_complete_display", False))
    bindings.add("pageup", filter=active)(lambda event: move_page(owner, -1))
    bindings.add("pagedown", filter=active)(lambda event: move_page(owner, 1))
