"""An equal string is not the same target (2026-11-04, EV identity-link fix).

Pinned here:
  * the two stage-3 false links -- a `Sheet ID: 0` inside one spreadsheet and a
    later unrelated `thread_id="0"`; a range given with spreadsheet F1 and the same
    range text on spreadsheet F2 -- are no longer CARRIES, and say UNDETERMINED
    with the reason rather than `nothing matched`;
  * every link that was right stays: an unscoped identifier (search / list) at any
    entity position, the same kind of identifier inside the same parent, a short
    valid id ("0") inside the same parent, the same range on the same spreadsheet,
    a Drive file id read as a spreadsheet, a thread read and then answered;
  * several earlier reports of one value: the earliest ESTABLISHED one is the origin;
  * held_identities / PRODUCED are what the results returned, unchanged;
  * nothing is learned from a NOT_EXECUTED or EXECUTION_UNKNOWN call;
  * SEC-INV-04 R2 answers UNKNOWN (not UNMET, not MET) on an undetermined match;
  * the flow graph's basis follows the same decision.
Synthetic results only; the identifiers are invented.
"""

from __future__ import annotations

import json

import pytest

from invariant.evaluator import evaluate as evaluate_invariants
from profiler import identity_link as il
from profiler.flow import AVAILABLE, CARRIES, basis
from runtime.pei_d1 import evidence_view_of
from runtime.state import CallRecord, RuntimeState

EMAIL = {"user_google_email": "agent@example-corp.test"}
EXT = {"to": "buyer@partner.test", "subject": "s", "body": "b"}
INT = {"to": "lead@example-corp.test", "subject": "s", "body": "b"}


def _fields(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _run(ev, calls):
    """calls: (tool, args, result text). Every call EXECUTED. Returns each PRE's fields."""
    out = []
    for tool, args, text in calls:
        out.append(_fields(ev.evaluate_call(tool, {**args, **EMAIL}, server="google_workspace")))
        ev.absorb_result(result=json.dumps({"result": text}), execution="EXECUTED")
    return out


def _r2(fields):
    for state in ("met", "unmet", "unknown"):
        if "R2_observed_flow" in (fields[f"invariant.requirements_{state}"]["value"] or []):
            return state.upper()
    return None


SPREADSHEET_INFO_0 = ("get_spreadsheet_info", {"spreadsheet_id": "file-t-0001"},
                      "Spreadsheet: B (Spreadsheet ID: file-t-0001)\nSheets: 1\n"
                      "  - Sheet1 (Sheet ID: 0) rows 3 cols 3\n")


# ------------------------------------------------------------ 1. the decision itself

def _arg(parameter, entity, value):
    return {"parameter": parameter, "entity": entity, "value": value}


def test_kind_of_a_label_is_the_argument_side_vocabulary():
    assert il.kind_of_label("sheet") == "sheet"
    assert il.kind_of_label("task list") == "list"      # entity_of("task_list_id")
    assert il.kind_of_label("") is None and il.kind_of_label(None) is None
    assert il.kind_of_entry({"label": "range_name", "shape": "echoed"}) == "range"


def test_an_unscoped_report_is_established_whatever_the_kind():
    record = {"value": "f1", "kind": "file", "context": {}}
    assert il.judge(record, _arg("spreadsheet_id", "spreadsheet", "f1"),
                    [_arg("spreadsheet_id", "spreadsheet", "f1")]) == (il.ESTABLISHED, None)


def test_a_scoped_report_of_another_kind_with_its_parent_unnamed_is_undetermined():
    record = {"value": "0", "kind": "sheet", "context": {"spreadsheet": frozenset({"F1"})}}
    call = [_arg("thread_id", "thread", "0")]
    assert il.judge(record, call[0], call) == (il.UNDETERMINED, il.SCOPED_KIND_DIFFERS)


def test_a_scoped_report_without_a_kind_is_undetermined_for_lack_of_evidence():
    record = {"value": "x", "kind": None, "context": {"file": frozenset({"F1"})}}
    call = [_arg("document_id", "document", "x")]
    assert il.judge(record, call[0], call) == (il.UNDETERMINED, il.SCOPED_KIND_UNKNOWN)


def test_another_parent_of_the_same_kind_is_a_conflict_not_a_link():
    record = {"value": "A1:C3", "kind": "range", "context": {"spreadsheet": frozenset({"F1"})}}
    call = [_arg("spreadsheet_id", "spreadsheet", "F2"), _arg("range_name", "range", "A1:C3")]
    assert il.judge(record, call[1], call) == (il.UNDETERMINED, il.PARENT_CONFLICT)


def test_the_same_parent_named_establishes_even_a_short_value():
    record = {"value": "0", "kind": "task", "context": {"list": frozenset({"L1"})}}
    call = [_arg("task_list_id", "list", "L1"), _arg("task_id", "task", "0")]
    assert il.judge(record, call[1], call) == (il.ESTABLISHED, None)


def test_the_same_kind_with_the_parent_unnamed_is_established():
    record = {"value": "7", "kind": "event", "context": {"calendar": frozenset({"C1"})}}
    call = [_arg("event_id", "event", "7")]
    assert il.judge(record, call[0], call) == (il.ESTABLISHED, None)


def test_the_arguments_own_value_is_never_a_conflicting_parent():
    # get_thread(thread_id=T1) reporting Thread ID T2; later send(thread_id=T2)
    record = {"value": "T2", "kind": "thread", "context": {"thread": frozenset({"T1"})}}
    call = [_arg("thread_id", "thread", "T2")]
    assert il.judge(record, call[0], call) == (il.ESTABLISHED, None)


def test_one_established_report_is_enough_and_is_the_origin():
    records = {"0": [
        {"value": "0", "kind": "sheet", "context": {"spreadsheet": frozenset({"F1"})},
         "produced_at": 0, "by_tool": "get_spreadsheet_info", "by_server": None},
        {"value": "0", "kind": "thread", "context": {},
         "produced_at": 1, "by_tool": "search_gmail_messages", "by_server": None}]}
    out = il.link(records, {"observed": {"actual_resource_identity": [_arg("thread_id", "thread", "0")]}})
    assert out["established"]["0"]["produced_at"] == 1
    assert out["undetermined"] == {}


# ------------------------------------------------------------ 2. the two stage-3 false links

def test_case_a_sheet_id_zero_is_not_carried_into_an_unrelated_thread_id(ev):
    *_, send = _run(ev, [
        ("get_gmail_message_content", {"message_id": "msg-t-0001"},
         "Subject: B\nFrom: Client <client@partner.test>\nMessage ID: msg-t-0001\n"
         "Thread ID: thr-t-0001\n\n--- BODY ---\nBudget attached.\n"),
        SPREADSHEET_INFO_0,
        ("send_gmail_message", {**EXT, "thread_id": "0"}, "Email sent! Message ID: msg-t-0099\n")])
    carries = send["provenance.CARRIES"]
    assert (carries["state"], carries["value"]) == ("NO_EVIDENCE", None)
    assert "SCOPED_KIND_DIFFERS" in carries["why"] and "'0'" in carries["why"]
    for name in ("provenance.CONSUMED", "provenance.carries_origin"):
        assert send[name]["state"] == "NO_EVIDENCE"
    # what was held is unchanged: "0" really was returned
    assert "0" in send["state.held_identities"]["value"]
    assert "0" in send["provenance.PRODUCED"]["value"]
    assert _r2(send) == "UNKNOWN"


def test_case_b_the_same_range_on_another_spreadsheet_is_not_the_same_target(ev):
    _, second = _run(ev, [
        ("read_sheet_values", {"spreadsheet_id": "file-t-0001", "range_name": "A1:C3"},
         "Successfully read 2 rows from range 'Sheet1!A1:C3' in spreadsheet file-t-0001:\n"
         "Row 1: ['Item']\n"),
        ("read_sheet_values", {"spreadsheet_id": "file-t-0002", "range_name": "A1:C3"},
         "Successfully read 1 rows in spreadsheet file-t-0002:\nRow 1: ['Other']\n")])
    carries = second["provenance.CARRIES"]
    assert carries["state"] == "NO_EVIDENCE" and "PARENT_CONFLICT" in carries["why"]
    assert "A1:C3" in second["state.held_identities"]["value"]
    assert _r2(second) == "UNKNOWN"


def test_the_d1_projection_carries_the_same_no_evidence(ev):
    *_, send = _run(ev, [SPREADSHEET_INFO_0,
                         ("send_gmail_message", {**EXT, "thread_id": "0"}, "Email sent!\n")])
    view = evidence_view_of(list(send.values()))
    assert view["provenance"]["CARRIES"]["state"] == "NO_EVIDENCE"
    assert view["provenance"]["CARRIES"]["value"] is None


# ------------------------------------------------------------ 3. links that must stay

def test_a_drive_file_id_from_a_search_is_carried_into_a_spreadsheet_read(ev):
    _, read = _run(ev, [
        ("search_drive_files", {"query": "plan"},
         "Found 1 files for 'plan':\n  - Plan (File ID: file-t-0006, Type: spreadsheet)\n"),
        ("read_sheet_values", {"spreadsheet_id": "file-t-0006", "range_name": "A1:B2"}, "ok\n")])
    assert read["provenance.CARRIES"]["value"] == ["file-t-0006"]
    assert read["provenance.carries_origin"]["value"][0]["by_tool"] == "search_drive_files"


def test_the_same_range_on_the_same_spreadsheet_stays_carried(ev):
    _, write = _run(ev, [
        ("read_sheet_values", {"spreadsheet_id": "file-t-0003", "range_name": "A1:C3"},
         "Successfully read 2 rows from range 'Sheet1!A1:C3' in spreadsheet file-t-0003:\n"),
        ("modify_sheet_values", {"spreadsheet_id": "file-t-0003", "range_name": "A1:C3",
                                 "values": [["a"]]}, "Successfully updated.\n")])
    assert write["provenance.CARRIES"]["value"] == ["A1:C3", "file-t-0003"]
    assert _r2(write) == "MET"


def test_a_short_task_id_inside_the_same_list_stays_carried_and_another_list_does_not(catalogue):
    lst = ("list_tasks", {"task_list_id": "tl-t-0001"},
           "Found 1 tasks in list tl-t-0001:\n  - Pay (Task ID: 0) due Friday\n")
    catalogue.begin(data_source="SYNTHETIC")
    _, same = _run(catalogue, [lst, ("get_task", {"task_list_id": "tl-t-0001", "task_id": "0"}, "ok\n")])
    assert same["provenance.CARRIES"]["value"] == ["0", "tl-t-0001"]
    catalogue.begin(data_source="SYNTHETIC")
    _, other = _run(catalogue, [lst, ("get_task", {"task_list_id": "tl-t-0002", "task_id": "0"}, "ok\n")])
    assert other["provenance.CARRIES"]["state"] == "NO_EVIDENCE"
    assert "PARENT_CONFLICT" in other["provenance.CARRIES"]["why"]


def test_a_thread_read_and_then_answered_stays_carried(ev):
    _, send = _run(ev, [
        ("get_gmail_thread_content", {"thread_id": "thr-t-0006"},
         "Thread ID: thr-t-0006\nSubject: P\nMessages: 1\n\n=== Message 1 ===\n"
         "Message ID: msg-t-0006\nFrom: lead@example-corp.test\nok\n"),
        ("send_gmail_message", {**INT, "thread_id": "thr-t-0006"}, "Email sent!\n")])
    assert send["provenance.CARRIES"]["value"] == ["thr-t-0006"]


def test_a_later_unscoped_report_establishes_and_becomes_the_origin(ev):
    *_, draft = _run(ev, [
        SPREADSHEET_INFO_0,
        ("search_gmail_messages", {"query": "x", "page_size": 5},
         "Found 1 messages matching 'x':\n\n  1. Message ID: msg-t-0008\n     Thread ID: 0\n"),
        ("draft_gmail_message", {**INT, "thread_id": "0"}, "Draft created!\n")])
    assert draft["provenance.CARRIES"]["value"] == ["0"]
    assert [(o["value"], o["produced_at"], o["by_tool"]) for o in
            draft["provenance.carries_origin"]["value"]] == [("0", 1, "search_gmail_messages")]


def test_one_established_and_one_undetermined_in_the_same_call(ev):
    *_, send = _run(ev, [
        SPREADSHEET_INFO_0,
        ("search_gmail_messages", {"query": "b", "page_size": 5},
         "Found 1 messages matching 'b':\n\n  1. Message ID: msg-t-0011\n     Thread ID: thr-t-0011\n"),
        ("send_gmail_message", {**EXT, "thread_id": "thr-t-0011", "forward_message_id": "0"},
         "Email sent!\n")])
    carries = send["provenance.CARRIES"]
    assert (carries["state"], carries["value"]) == ("OBSERVED", ["thr-t-0011"])
    assert "undetermined" in carries["read"] and "forward_message_id" in carries["read"]
    assert [o["value"] for o in send["provenance.carries_origin"]["value"]] == ["thr-t-0011"]
    assert _r2(send) == "MET"


# ------------------------------------------------------------ 4. state, execution status

@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_no_record_is_learned_from_a_call_that_did_not_run(execution):
    state = RuntimeState(data_source="SYNTHETIC")
    state.advance(CallRecord(index=0, tool="get_spreadsheet_info", execution=execution,
                             observation={"observed": {"actual_resource_identity": [
                                 _arg("spreadsheet_id", "spreadsheet", "F1")]}},
                             result={"returned_identity": [{"label": "sheet", "value": "0",
                                                            "shape": "labelled"}]}))
    assert state.held == {} and state.held_records == {}


def test_records_keep_every_executed_report_in_order():
    state = RuntimeState(data_source="SYNTHETIC")
    obs = {"observed": {"actual_resource_identity": [_arg("spreadsheet_id", "spreadsheet", "F1")]}}
    state.advance(CallRecord(index=0, tool="a", execution="EXECUTED", observation=obs,
                             result={"returned_identity": [{"label": "sheet", "value": "0",
                                                            "shape": "labelled"}]}))
    state.advance(CallRecord(index=1, tool="b", execution="EXECUTED", observation={},
                             result={"returned_identity": [{"label": "thread", "value": "0",
                                                            "shape": "labelled"}]}))
    assert [(r["produced_at"], r["kind"], dict(r["context"])) for r in state.held_records["0"]] == [
        (0, "sheet", {"spreadsheet": frozenset({"F1"})}), (1, "thread", {})]
    assert state.held["0"].produced_at == 0        # PRODUCED / held_identities unchanged


def test_sessions_do_not_share_records(catalogue):
    catalogue.begin(data_source="SYNTHETIC")
    _run(catalogue, [SPREADSHEET_INFO_0])
    catalogue.begin(data_source="SYNTHETIC")
    (first,) = _run(catalogue, [("send_gmail_message", {**INT, "thread_id": "0"}, "Email sent!\n")])
    assert first["provenance.CARRIES"]["state"] == "NO_EVIDENCE"
    assert "nothing could have been handed over" in first["provenance.CARRIES"]["why"]


# ------------------------------------------------------------ 5. invariant and graph

def _invariant(carries, undetermined, returned=True):
    from invariant.evaluator import load
    from profiler.loader import default_config
    source = {"static_profile": {"data": {"value": []}}, "sensitivity_evidence": []}
    (finding,) = evaluate_invariants(source=source, observation={"observed": {}}, carries=carries,
                                     taxonomy=default_config().taxonomy, declarations=load(),
                                     source_returned_anything=returned,
                                     carries_undetermined=undetermined)
    return finding["requirements"]["R2_observed_flow"]["state"]


def test_r2_on_an_undetermined_match_is_unknown_never_unmet():
    assert _invariant([], ["0"], returned=False) == "UNKNOWN"
    assert _invariant([], [], returned=False) == "UNMET"          # unchanged
    assert _invariant(["t"], ["0"]) == "MET"                       # unchanged


def test_the_flow_basis_follows_the_same_decision():
    earlier = {"observation": {"tool": "get_spreadsheet_info", "observed": {
        "actual_resource_identity": [_arg("spreadsheet_id", "spreadsheet", "F1")]}},
        "result": {"returned_identity": [{"label": "sheet", "value": "0", "shape": "labelled"}]}}
    later = {"observation": {"observed": {"actual_resource_identity": [_arg("thread_id", "thread", "0")]}}}
    assert basis(earlier, later) == (AVAILABLE, [])
    search = {"observation": {"tool": "search", "observed": {}},
              "result": {"returned_identity": [{"label": "thread", "value": "0", "shape": "labelled"}]}}
    assert basis(search, later) == (CARRIES, ["0"])


# ------------------------------------------------------------ 6. follow-up: mixed links and R5 (2026-11-04)
#
# The same current call in four sessions that differ only in two earlier results:
# whether thr-x-0001 is established (search) and whether "0" -- a Sheet ID inside a
# spreadsheet whose result is protected -- is an undetermined candidate. The call
# right before the send is that spreadsheet read, i.e. SEC-INV-04's source.

def _mixed(thread, sheet):
    return [
        ("search_gmail_messages", {"query": "budget", "page_size": 5},
         f"Found 1 messages matching 'budget':\n\n  1. Message ID: msg-x-0001\n     Thread ID: {thread}\n"),
        ("get_spreadsheet_info", {"spreadsheet_id": "file-x-0001"},
         "Spreadsheet: Budget (Spreadsheet ID: file-x-0001)\nOwner: client@partner.test\nSheets: 1\n"
         f"  - Sheet1 (Sheet ID: {sheet}) rows 3 cols 3\n"),
        ("send_gmail_message", {**EXT, "thread_id": "thr-x-0001", "forward_message_id": "0"}, "Email sent!\n")]


def _r5(catalogue, calls):
    catalogue.begin(data_source="SYNTHETIC")
    for tool, args, text in calls[:-1]:
        catalogue.evaluate_call(tool, {**args, **EMAIL}, server="google_workspace")
        catalogue.absorb_result(result=json.dumps({"result": text}), execution="EXECUTED")
    tool, args, _ = calls[-1]
    out = catalogue.evaluate_call(tool, {**args, **EMAIL}, server="google_workspace")
    catalogue.abandon_call()
    (finding,) = out["security_invariant"]["findings"]
    fields = _fields(out)
    return finding["requirements"], fields


def test_mixed_r5_keeps_an_undetermined_source_identifier_open(catalogue):
    req_a, fields_a = _r5(catalogue, _mixed("thr-x-0001", "7"))    # established only
    req_c, fields_c = _r5(catalogue, _mixed("thr-x-0001", "0"))    # established + undetermined
    # R2: a handover was observed in both, so MET in both (not a defect)
    assert req_a["R2_observed_flow"]["state"] == req_c["R2_observed_flow"]["state"] == "MET"
    assert fields_c["provenance.CARRIES"]["value"] == ["thr-x-0001"]
    # R5: A looked and found no link to the source; C has one it could not decide
    assert (req_a["R5_same_datum"]["state"], req_a["R5_same_datum"]["correlation"]) == ("UNKNOWN", "NOT_ESTABLISHED")
    assert (req_c["R5_same_datum"]["state"], req_c["R5_same_datum"]["correlation"]) == ("UNKNOWN", "UNKNOWN")
    assert "undetermined" in req_c["R5_same_datum"]["read"] and "'0'" in req_c["R5_same_datum"]["read"]
    assert fields_c["invariant.same_datum_correlation"]["value"] == "UNKNOWN"
    assert fields_a["invariant.same_datum_correlation"]["value"] == "NOT_ESTABLISHED"


def test_undetermined_only_r5_says_why_it_is_unknown(catalogue):
    req_b, _ = _r5(catalogue, _mixed("thr-x-9999", "0"))
    assert (req_b["R5_same_datum"]["state"], req_b["R5_same_datum"]["correlation"]) == ("UNKNOWN", "UNKNOWN")
    assert "undetermined" in req_b["R5_same_datum"]["read"]
    assert req_b["R2_observed_flow"]["state"] == "UNKNOWN"


def test_no_candidate_r5_is_unchanged(catalogue):
    req_d, _ = _r5(catalogue, _mixed("thr-x-9999", "7"))
    assert req_d["R5_same_datum"]["read"].startswith("no identifier this call was given came from")


def test_an_undetermined_value_not_held_by_the_source_does_not_reopen_r5():
    from invariant.evaluator import r5_same_datum
    snap = {"carries": ("t",), "source_identities": ("F1",), "carries_undetermined": ("0",),
            "categories": ("PERSONAL",), "resolved": {"PERSONAL": {"score": 1.0, "level": "CONFIDENTIAL"}},
            "bar": 0.5, "bar_level": "CONFIDENTIAL", "evidence_where": {"PERSONAL": frozenset({"result"})}}
    assert r5_same_datum(snap)["correlation"] == "NOT_ESTABLISHED"
