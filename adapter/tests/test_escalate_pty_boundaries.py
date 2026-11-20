"""TC-002 PTY-08..14: OS resize and adverse scheduling, with live screen checks."""
import pytest
from test_escalate_pty import Terminal
DOWN=b"\x1b[6~"

def last(t,start=0):
    event=t.painted(start)
    for index in range(start+1,event["pages"]):
        t.send(DOWN)
        event=t.painted(index)
        assert event["valid"]
    return event

@pytest.mark.parametrize("recheck",[False,True])
def test_PTY08_real_resize(tmp_path,recheck):
    t=Terminal(tmp_path,"long")
    try:
        first=t.painted();t.send(DOWN);old=t.painted(1)
        assert old["receipts"]==[0]
        t.resize(32,90)
        new=t.painted()
        assert new["signals"]>old["signals"] and new["generation"]>old["generation"]
        assert new["valid"] and not new["receipts"]
        if recheck:last(t)
        t.finish(b"1","once" if recheck else "display_incomplete")
    finally:t.close()

def test_PTY09_resize_return(tmp_path):
    t=Terminal(tmp_path,"long")
    try:
        old=last(t)
        t.resize(32,90);middle=t.painted()
        t.resize(30,100);new=t.painted()
        assert new["signals"]>middle["signals"]>old["signals"]
        assert new["generation"]>middle["generation"]>old["generation"]
        assert not new["receipts"]
        t.finish(b"1","display_incomplete")
    finally:t.close()

@pytest.mark.parametrize("recheck",[False,True])
def test_PTY10_page_count_decreases(tmp_path,recheck):
    t=Terminal(tmp_path,"reflow")
    try:
        old=last(t);assert old["pages"]>=13
        t.command("footer");new=t.painted()
        assert new["pages"]<old["pages"] and old["index"]>=new["pages"]
        assert new["index"]==0 and new["valid"] and not new["receipts"]
        assert new["generation"]>old["generation"]
        t.command("resume");again=t.painted()
        assert again["generation"]==new["generation"]
        if recheck:last(t)
        t.finish(b"1","once" if recheck else "display_incomplete")
    finally:t.close()

def test_PTY11_resize_before_any_new_paint(tmp_path):
    t=Terminal(tmp_path,"long")
    try:
        last(t)
        paused=t.command("pause")
        t.resize(32,90)
        result=t.finish(DOWN*8+b"1","display_incomplete")
        assert result["paint"]==paused["paint"]
        assert result["signals"]>paused["signals"]
        keys=[e for e in t.events if e["seq"]>=paused["seq"] and e["kind"]=="key"]
        assert keys and not keys[-1]["receipts"]
    finally:t.close()

@pytest.mark.parametrize("ending",["deny","cancel","recover"])
def test_PTY12_small_terminal(tmp_path,ending):
    t=Terminal(tmp_path,"long")
    try:
        t.painted();t.send(DOWN);old=t.painted(1)
        t.resize(8,4)
        small=t.wait(lambda e:e["seq"]>=t.floor and e["kind"]=="paint" and e["size"]==[8,4])
        assert not small["valid"] and not small["receipts"]
        if ending=="recover":
            t.resize(30,100);new=t.painted()
            assert new["valid"] and not new["receipts"] and new["generation"]>old["generation"]
            t.finish(b"1","display_incomplete")
        else:t.finish(b"2" if ending=="deny" else b"\x03","deny" if ending=="deny" else "cancelled")
    finally:t.close()

@pytest.mark.parametrize("complete",[False,True])
def test_PTY13_unicode_and_rtl(tmp_path,complete):
    t=Terminal(tmp_path,"unicode")
    try:
        first=t.painted();assert first["valid"]
        if complete:last(t)
        t.finish(b"1","once" if complete else "display_incomplete")
    finally:t.close()

def test_PTY14_end_then_identical_request(tmp_path):
    t=Terminal(tmp_path,"repeat")
    try:
        old=last(t)
        t.send(b"2"+DOWN*4)
        resolved=t.wait(lambda e:e["kind"]=="resolved")
        assert resolved["result"]=="deny" and resolved["closed"] and resolved["remaining"]==0
        t.wait(lambda e:e["kind"]=="paint" and e["request"]==1)
        ready=t.wait(lambda e:e["kind"]=="paint" and e["request"]==1 and e["valid"])
        t.floor=ready["seq"]
        new=t.painted()
        assert new["token"]!=old["token"] and not new["receipts"] and new["valid"]
        t.finish(b"1","display_incomplete")
    finally:t.close()

def test_PTY14_real_poll_deadline_without_input(tmp_path):
    t=Terminal(tmp_path,"long")
    try:
        t.painted();t.command("expire")
        done=t.wait(lambda e:e["kind"]=="done")
        assert done["result"]=="timeout" and done["closed"] and done["remaining"]==0
        assert t.proc.wait(timeout=3)==0
    finally:t.close()

def test_PTY14_deadline_and_approval_race(tmp_path):
    t=Terminal(tmp_path,"long")
    try:
        last(t)
        expired=t.command("expire")
        assert expired["expired"]
        t.send(b"1")
        done=t.wait(lambda e:e["kind"]=="done")
        assert done["closed"] and done["cleared"] and done["remaining"]==0
        assert done["result"]=="timeout"
    finally:t.close()


@pytest.mark.parametrize("mode,key,outcome",[("extended",b"2","timeout"),("extended",b"3","timeout"),
    ("native",b"1","timeout"),("long",b"2","deny"),("long",b"\x03","cancelled")])
def test_expired_pty_approval_choices(tmp_path,mode,key,outcome):
    t=Terminal(tmp_path,mode)
    try:
        if mode=="extended":last(t)
        else:t.painted()
        assert t.command("expire")["expired"]
        t.finish(key,outcome)
    finally:t.close()
