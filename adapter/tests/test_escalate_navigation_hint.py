"""Page navigation guidance is opt-in, budgeted and actually painted."""
import pytest
from test_escalate_renderer import Renderer
from test_escalate_page_navigation import exercise
from test_escalate_page_approval import to_last_page
from hermes_cli.cli_footer_split import FooterSplit

@pytest.fixture(scope="module")
def renderer():
    return Renderer()

@pytest.mark.parametrize("size", [(100,24),(48,24),(32,30)])
def test_multi_page_hint_is_painted_and_full_review_allows(renderer,size):
    def script(d):
        frame=d.state["approval_page_frame"]
        assert len(frame.plan.pages)>1
        painted="\n".join("".join(p[1] for p in d.owner._approval_window.render_info.ui_content.get_line(i))
                          for i in range(d.owner._approval_window.render_info.ui_content.line_count))
        assert "PageUp/PageDown" in painted
        assert len("".join(p[1] for p in frame.fragments).splitlines())<=frame.available_height
        assert d.valid()
        to_last_page(d)
        d.send("1")
    result,_,_=exercise(renderer,script,sizes=(size,),root_type=FooterSplit)
    assert result=="once"

@pytest.mark.parametrize("strict",[False,True])
def test_single_page_and_native_approval_have_no_navigation_hint(renderer,strict):
    result,frames=renderer.decide("notice","short",require_complete_display=strict)
    assert result=="once"
    assert "PageUp/PageDown" not in frames[-1]["panel"]

def test_changed_hint_discards_old_layout_evidence(renderer,monkeypatch):
    def script(d):
        to_last_page(d)
        generation=d.review.generation
        original=renderer.ns["t"]
        monkeypatch.setitem(renderer.ns,"t",lambda key,**values:
            "PageUp/PageDown: changed" if key=="cli.tui.approval_page_navigation" else original(key,**values))
        assert not d.valid()
        assert d.review.generation>generation
        assert not d.review.receipts
        d.send("1")
    result,_,_=exercise(renderer,script,root_type=FooterSplit)
    assert result=="display_incomplete"


@pytest.mark.parametrize("language",["ko","de","ar"])
def test_real_catalog_hint_fits_narrow_renderer(renderer,monkeypatch,language):
    import hermes_yaml as yaml
    from test_escalate_renderer import HERMES
    catalog=yaml.safe_load((HERMES/"locales"/(language+".yaml")).read_text())
    hint=catalog["cli"]["tui"]["approval_page_navigation"]
    original=renderer.ns["t"]
    monkeypatch.setitem(renderer.ns,"t",lambda key,**values:
        hint if key=="cli.tui.approval_page_navigation" else original(key,**values))
    def script(d):
        assert hint in d.state["approval_page_frame"].configuration[-1]
        assert d.valid()
        to_last_page(d)
        d.send("1")
    result,_,_=exercise(renderer,script,sizes=((32,30),),root_type=FooterSplit)
    assert result=="once"
