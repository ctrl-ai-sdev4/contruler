"""Approval input and callback acceptance deadlines, using real rendered checks."""
from types import SimpleNamespace
import queue
import pytest
from test_escalate_renderer import Renderer
from hermes_cli import cli_modal_mixin as modal


def setup_renderer():
    r=Renderer();clock=[100.0]
    r.ns["_time"]=SimpleNamespace(monotonic=lambda:clock[0])
    return r,clock

@pytest.mark.parametrize("strict",[False,True])
@pytest.mark.parametrize("choice",["once","session","always"])
@pytest.mark.parametrize("when",[399.999,400.0,401.0])
def test_input_and_acceptance_boundary(strict,choice,when):
    r,clock=setup_renderer()
    def interact(owner,paint):clock[0]=when
    result,_=r.decide("notice","policy",require_complete_display=strict,choice=choice,interact=interact)
    assert result==(choice if when<400 else "timeout")


def test_real_screen_inspection_crossing_deadline_is_not_approval():
    r,clock=setup_renderer()
    def interact(owner,paint):
        clock[0]=399.999
        real=owner._approval_display_is_complete
        def inspect():
            valid=real()
            assert valid
            clock[0]=400.0
            return valid
        owner._approval_display_is_complete=inspect
    result,_=r.decide("notice","policy",require_complete_display=True,interact=interact)
    assert result=="timeout"

@pytest.mark.parametrize("choice",["once","session","always"])
@pytest.mark.parametrize("current",[400.0,0,None,float("nan")])
def test_queued_allow_is_rechecked_before_callback_cleanup(choice,current):
    r,clock=setup_renderer()
    original=r.ns["_approval_callback"]
    def callback(owner,*args,**kwargs):
        def poll(response_queue,deadline_attr):
            response_queue.put(choice)
            clock[0]=400.0
            owner._approval_deadline=current
            # Real shared poll returns queued input, as it always has.
            return modal.CLIModalMixin._poll_modal_queue(owner,response_queue,deadline_attr)
        owner._poll_modal_queue=poll
        return original(owner,*args,**kwargs)
    r.ns["_approval_callback"]=callback
    result,_=r.decide("notice","policy")
    assert result=="timeout"

@pytest.mark.parametrize("choice",["deny","cancelled"])
def test_late_safe_response_contracts_are_preserved(choice):
    r,clock=setup_renderer();original=r.ns["_approval_callback"]
    def callback(owner,*args,**kwargs):
        def poll(q,attr):clock[0]=401.0;return choice
        owner._poll_modal_queue=poll
        return original(owner,*args,**kwargs)
    r.ns["_approval_callback"]=callback
    assert r.decide("notice","policy")[0]==choice

@pytest.mark.parametrize("attr",["_clarify_deadline","_sudo_deadline"])
def test_other_modals_keep_queued_response_semantics(attr):
    owner=SimpleNamespace(_paint_now=lambda:None,**{attr:0})
    q=queue.Queue();q.put("answer")
    assert modal.CLIModalMixin._poll_modal_queue(owner,q,attr)=="answer"
    assert modal.CLIModalMixin._poll_modal_queue(owner,q,attr) is modal._TIMED_OUT


def test_new_request_cannot_consume_old_response_or_deadline():
    r,clock=setup_renderer();saved=[]
    def first(owner,paint):saved.append((owner._approval_state["response_queue"],owner._approval_deadline))
    assert r.decide("notice","policy",interact=first)[0]=="once"
    saved[0][0].put("once");clock[0]=401.0
    def second(owner,paint):
        assert owner._approval_deadline>saved[0][1]
        assert owner._approval_state["response_queue"] is not saved[0][0]
    assert r.decide("notice","policy",choice="deny",interact=second)[0]=="deny"
    assert saved[0][0].get_nowait()=="once"


def test_clock_exception_is_closed_and_not_logged(monkeypatch,caplog):
    def broken():raise RuntimeError("PRIVATE_CLOCK_ERROR")
    monkeypatch.setattr(modal,"_time",SimpleNamespace(monotonic=broken))
    assert not modal._approval_deadline_is_open(400,400)
    assert "PRIVATE_CLOCK_ERROR" not in caplog.text
