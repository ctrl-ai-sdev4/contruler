"""Real PTY approval to actual Adapter permit/dispatch/probe with loopback Guard."""
import pytest
from test_escalate_pty import Terminal
from test_escalate_pty_boundaries import last

@pytest.mark.parametrize("mode,key,choice,count",[
 ("int-once",b"1","once",1),("int-partial",b"1","display_incomplete",0),
 ("int-deny",b"2","deny",0),("int-cancel",b"\x03","cancelled",0),
 ("int-timeout",b"1","timeout",0),("int-args",b"1","once",0),
 ("int-handler",b"1","once",0),("int-duplicate",b"1","once",1),
 ("int-call",b"1","once",0),("int-session",b"1","once",0),("int-tool",b"1","once",0)])
def test_adapter_with_real_pty(tmp_path,mode,key,choice,count):
    t=Terminal(tmp_path,mode)
    try:
        first=t.painted();assert first["pages"]>1 and first["valid"]
        if mode not in ("int-partial","int-deny","int-cancel"):last(t)
        if mode=="int-timeout":assert t.command("expire")["expired"]
        result=t.finish(key,choice)
        assert result["entries"]==result["link_entries"]==result["link_exits"]==count
        assert result["args_match"] and result["handler_ids_match"]
        # A foreign call's refusal cannot be attributed as a gate refusal on the
        # original record. Its existing conservative result is UNKNOWN, never EXECUTED.
        expected="EXECUTION_UNKNOWN" if mode in ("int-call","int-session") else "EXECUTED" if count else "NOT_EXECUTED"
        assert result["execution"]==result["callback_execution"]==expected
        assert result["ack"]=="ACKED" and result["ids_match"] and result["result_posts"]==1
        if mode in ("int-call","int-session","int-tool"):
            assert result["pre_permit"]=="ISSUED" and result["permit"]!="CONSUMED"
            assert result["dispatch_refused"]
            if mode in ("int-call","int-session"):assert result["probe_ids_mismatched"]
        else:assert result["permit"]==("CONSUMED" if count else None)
        if mode=="int-duplicate":assert result["duplicate_refused"]
        if choice in ("display_incomplete","cancelled","timeout"):assert result["outcome"]=="user_decision_failed"
        if choice=="deny":assert result["outcome"]=="user_denied"
        assert result["consumed"]==bool(count)
        if count:assert result["pre_permit"]=="ISSUED" and result["probe"] and result["issued"]
    finally:t.close()
