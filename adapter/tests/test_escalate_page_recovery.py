"""TC-002 4-A-2: FooterSplit reconfiguration recovers without old receipts."""
import pytest
from test_escalate_renderer import Renderer
from test_escalate_page_navigation import exercise, DOWN, assert_closed
from test_escalate_page_approval import to_last_page
from hermes_cli.cli_footer_split import FooterSplit

@pytest.fixture(scope="module")
def renderer():
    return Renderer()

@pytest.mark.parametrize("finish", [False, True])
def test_last_of_thirteen_pages_recovers_after_footer_shrinks(renderer, finish):
    def script(d):
        assert to_last_page(d) == 13
        generation = d.review.generation
        d.owner._app.layout.container.children[-1].height = 6
        d.repaint()
        frame = d.state["approval_page_frame"]
        assert frame is not None
        assert len(frame.plan.pages) == 9
        assert frame.page_index == d.state["approval_page_index"] == d.review.page_index == 0
        assert d.review.generation > generation
        assert not d.review.receipts
        assert d.valid()
        generation = d.review.generation
        for _ in range(3):
            d.repaint()
            assert d.valid()
            assert d.review.generation == generation
            assert not d.review.receipts
        if finish:
            assert to_last_page(d) == 9
        d.send("1")
    result, _, d = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == ("once" if finish else "display_incomplete")
    assert_closed(d)

@pytest.mark.parametrize("start", [0, 1, "last"])
@pytest.mark.parametrize("footer", [6, 12])
def test_changed_layout_restarts_generation_even_when_old_index_is_valid(renderer, start, footer):
    def script(d):
        if start == "last":
            to_last_page(d)
        elif start == 1:
            d.send(DOWN)
            d.repaint()
        generation = d.review.generation
        d.owner._app.layout.container.children[-1].height = footer
        d.repaint()
        assert d.state["approval_page_frame"] is not None
        assert d.review.page_index == d.state["approval_page_index"] == 0
        assert d.review.generation > generation
        assert not d.review.receipts
        assert d.valid()
        d.send("2")
    result, _, d = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == "deny"
    assert_closed(d)

def test_repeated_layout_changes_and_return_do_not_restore_receipts(renderer):
    def script(d):
        for height in (6, 12, 10, 6):
            to_last_page(d)
            generation = d.review.generation
            d.owner._app.layout.container.children[-1].height = height
            d.repaint()
            assert d.valid()
            assert d.state["approval_page_index"] == d.review.page_index == 0
            assert d.review.generation > generation
            assert not d.review.receipts
        d.send("1")
    result, _, _ = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == "display_incomplete"

@pytest.mark.parametrize("key,outcome", [("1", "display_incomplete"), ("2", "deny"), ("\x03", "cancelled")])
def test_changed_layout_without_repaint_never_authorizes(renderer, key, outcome):
    def script(d):
        to_last_page(d)
        d.owner._app.layout.container.children[-1].height = 6
        d.send(key)
    result, _, d = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == outcome
    assert_closed(d)

def test_impossible_screen_then_resize_recovers(renderer):
    def script(d):
        to_last_page(d)
        d.resize_event(4, 8)
        d.repaint(4, 8)
        assert d.state.get("approval_page_frame") is None
        assert not d.valid()
        assert not d.review.receipts
        d.resize_event(100, 24)
        d.repaint(100, 24)
        assert d.valid()
        assert d.review.page_index == d.state["approval_page_index"] == 0
        assert not d.review.receipts
        to_last_page(d)
        d.send("1")
    result, _, _ = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == "once"

def test_shrink_to_single_page_needs_its_new_actual_screen(renderer):
    def script(d):
        assert len(d.state["approval_page_frame"].plan.pages) > 1
        to_last_page(d)
        generation = d.review.generation
        d.owner._app.layout.container.children[-1].height = 6
        d.repaint()
        assert len(d.state["approval_page_frame"].plan.pages) == 1
        assert d.state["approval_page_index"] == d.review.page_index == 0
        assert not d.review.receipts
        assert d.review.generation > generation
        assert d.valid()
        d.send("1")
    result, _, _ = exercise(renderer, script, footer_rows=16, description="policy\n" * 5, root_type=FooterSplit)
    assert result == "once"


def test_page_key_before_repaint_cannot_destroy_reflow_recovery(renderer):
    def script(d):
        to_last_page(d)
        d.owner._app.layout.container.children[-1].height = 6
        d.send(DOWN)
        assert not d.review.receipts
        assert d.state["approval_page_index"] == d.review.page_index == 0
        d.repaint()
        assert d.valid()
        assert not d.review.receipts
        to_last_page(d)
        d.send("1")
    result, _, _ = exercise(renderer, script, footer_rows=10, root_type=FooterSplit)
    assert result == "once"


def test_wrapped_page_indicator_preserves_a_valid_last_index(renderer, monkeypatch):
    original = renderer.ns["t"]
    def translate(key, **values):
        if key == "cli.tui.approval_page":
            return "p" * 62 + "{number}/{total}".format(**values)
        return original(key, **values)
    monkeypatch.setitem(renderer.ns, "t", translate)
    def script(d):
        count = to_last_page(d)
        generation, receipts = d.review.generation, d.review.receipts
        for _ in range(3):
            d.repaint()
            assert d.valid()
            assert d.state["approval_page_index"] == d.review.page_index == count - 1
            assert d.review.generation == generation
            assert d.review.receipts == receipts
        d.send("1")
    result, _, _ = exercise(renderer, script, root_type=FooterSplit)
    assert result == "once"
