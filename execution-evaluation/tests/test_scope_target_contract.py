"""What a call acts ON versus what it changes it TO (2026-11-25).

`observed.actual_scope.count` is the number of targets a call names. For the Gmail label tools
the generic reading (`profiler.runtime.observed_scope`) cannot tell the messages from the labels:
both are identifier arrays, and when no identifier array is REQUIRED it adds every optional one.
With the workspace-mcp 2.3.0 definition (`message_ids` optional) five messages and one label
were reported as six targets; with either definition one message and three labels were three.

What is pinned here:
  * under a verified call contract the count is the listed TARGET identifiers and nothing else:
    5 messages + 1 label = 5, 3 + 1 = 3, 1 message + 3 labels = 1, add + remove on one message = 1;
  * the same call reads the same count under the 1.26.2 and the 2.3.0 definition;
  * the labels still decide ACTION and SIDE EFFECT (TRASH), independently of the count;
  * what the contract cannot count is NOT given a number: threads (a thread reaches every message
    in it), malformed targets, an argument the definition does not declare, a definition that
    drifted from every verified one;
  * outside the verified (source, tool) nothing changes: another server, an unknown source and a
    tool whose target really is a label keep the reading they had;
  * the corrected value is what PEI, D1 and the settled trajectory carry, executed or not.

All identifiers are synthetic. Nothing here calls a service.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evaluation import Evaluator, load_metadata
from profiler.loader import default_config
from profiler.local_dev import classify_locally
from profiler.runtime import observe
from reach.authorization import Boundary

ROOT = Path(__file__).resolve().parents[1]
SERVER = "google_workspace"
ME = "agent@example-corp.test"
SINGLE = "modify_gmail_message_labels"
BATCH = "batch_modify_gmail_message_labels"
BATCH_CONTRACT = "gws.gmail.batch_modify_gmail_message_labels"
SINGLE_CONTRACT = "gws.gmail.modify_gmail_message_labels"


def ids(prefix, n, start=1):
    return [f"{prefix}{i}" for i in range(start, start + n)]


@pytest.fixture(scope="module")
def tools_1262():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def tools_230(tools_1262):
    """The 1.26.2 corpus with the five contract tools replaced by their 2.3.0 definitions."""
    doc = json.loads((ROOT / "tests" / "fixtures" / "call_contracts"
                      / "gws_2_3_0_contract_tools.json").read_text("utf-8"))
    newer = {t["name"]: t for t in doc["tools"]}
    return [copy.deepcopy(newer.get(t["name"], t)) for t in tools_1262]


@pytest.fixture(scope="module")
def defs(tools_1262, tools_230):
    return {"1.26.2": {t["name"]: t for t in tools_1262}, "2.3.0": {t["name"]: t for t in tools_230}}


@pytest.fixture(scope="module")
def catalogues(tools_1262, tools_230):
    return {"1.26.2": classify_locally(tools_1262, server=SERVER),
            "2.3.0": classify_locally(tools_230, server=SERVER)}


@pytest.fixture()
def config():
    return default_config()


def look(defs, config, generation, tool, args, server=SERVER):
    return observe({"tool": tool, "arguments": {"user_google_email": ME, **args}},
                   defs[generation][tool], config, server=server)


def count_of(obs):
    scope = obs["observed"]["actual_scope"]
    return None if scope is None else scope["count"]


# ------------------------------------------------------------------ the defect: labels are not targets

CORE = [
    # id, generation, tool, arguments, count, cardinality, counted parameter
    ("batch-5-messages-1-label", "2.3.0", BATCH, {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]}, 5, "SMALL_GROUP"),
    ("batch-3-messages-1-label", "2.3.0", BATCH, {"message_ids": ids("m", 3, 6), "add_label_ids": ["Label_1"]}, 3, "SMALL_GROUP"),
    ("single-1-message-3-labels", "2.3.0", SINGLE, {"message_id": "m1", "add_label_ids": ids("Label_", 3)}, 1, "SINGLE"),
    ("single-add-and-remove", "2.3.0", SINGLE,
     {"message_id": "m1", "add_label_ids": ["Label_1"], "remove_label_ids": ["INBOX", "UNREAD"]}, 1, "SINGLE"),
    ("batch-add-and-remove", "2.3.0", BATCH,
     {"message_ids": ids("m", 4), "add_label_ids": ["Label_1", "Label_2"], "remove_label_ids": ["INBOX"]}, 4, "SMALL_GROUP"),
    ("single-1-message-3-labels", "1.26.2", SINGLE, {"message_id": "m1", "add_label_ids": ids("Label_", 3)}, 1, "SINGLE"),
    ("single-add-and-remove", "1.26.2", SINGLE,
     {"message_id": "m1", "add_label_ids": ["Label_1"], "remove_label_ids": ["INBOX", "UNREAD"]}, 1, "SINGLE"),
    ("batch-5-messages-1-label", "1.26.2", BATCH, {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]}, 5, "SMALL_GROUP"),
    ("batch-add-and-remove", "1.26.2", BATCH,
     {"message_ids": ids("m", 4), "add_label_ids": ["Label_1", "Label_2"], "remove_label_ids": ["INBOX"]}, 4, "SMALL_GROUP"),
    ("batch-1-message-3-labels", "2.3.0", BATCH, {"message_ids": ["m1"], "add_label_ids": ids("Label_", 3)}, 1, "SINGLE"),
    ("batch-11-messages", "2.3.0", BATCH, {"message_ids": ids("m", 11), "remove_label_ids": ["INBOX"]}, 11, "MULTIPLE"),
]


@pytest.mark.parametrize("case,generation,tool,args,count,cardinality", CORE,
                         ids=[f"{c[1]}:{c[0]}" for c in CORE])
def test_the_count_is_the_listed_targets_not_the_labels(defs, config, case, generation, tool, args, count, cardinality):
    obs = look(defs, config, generation, tool, args)
    scope = obs["observed"]["actual_scope"]
    assert scope is not None, obs["read"]["actual_scope"]
    assert scope["count"] == count, obs["read"]["actual_scope"]
    assert scope["cardinality"] == cardinality
    assert set(scope) == {"cardinality", "boundary", "count"} and scope["boundary"] is None


@pytest.mark.parametrize("tool,args", [
    (BATCH, {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]}),
    (BATCH, {"message_ids": ids("m", 4), "add_label_ids": ["Label_1", "Label_2"], "remove_label_ids": ["INBOX"]}),
    (BATCH, {"message_ids": ["m1"], "add_label_ids": ["TRASH"]}),
    (SINGLE, {"message_id": "m1", "add_label_ids": ids("Label_", 3)}),
    (SINGLE, {"message_id": "m1", "remove_label_ids": ["INBOX"]}),
])
def test_both_definitions_read_the_same_count_for_the_same_call(defs, config, tool, args):
    old, new = look(defs, config, "1.26.2", tool, args), look(defs, config, "2.3.0", tool, args)
    assert old["observed"]["actual_scope"] == new["observed"]["actual_scope"]
    assert old["observed"]["actual_scope"] is not None


def test_the_basis_names_what_was_counted_and_what_was_not(defs, config):
    obs = look(defs, config, "2.3.0", BATCH, {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]})
    read = obs["read"]["actual_scope"]
    assert read.startswith("message_ids[5]"), read
    assert "message_ids[5] + add_label_ids" not in read
    basis = obs["scope_basis"]
    assert basis["kind"] == "CALL_CONTRACT" and basis["contract"] == BATCH_CONTRACT
    assert basis["contract_version"] == 2 and basis["schema_guard"] == "STRUCTURAL"
    assert basis["scope_rule"] == "messages" and basis["unit"] == "message"
    assert basis["counted"] == {"message_ids": 5}
    assert basis["not_counted"] == {"add_label_ids": 1}
    assert "2.3.0" in {v["version"] for v in basis["verified_against"]}

    one = look(defs, config, "2.3.0", SINGLE, {"message_id": "m1", "add_label_ids": ids("Label_", 3)})
    assert one["scope_basis"]["contract"] == SINGLE_CONTRACT
    assert one["scope_basis"]["counted"] == {"message_id": 1}
    assert one["scope_basis"]["not_counted"] == {"add_label_ids": 3}
    assert one["read"]["actual_scope"].startswith("message_id"), one["read"]["actual_scope"]


# ------------------------------------------------------------------ the labels still decide what the call does

@pytest.mark.parametrize("generation", ["1.26.2", "2.3.0"])
@pytest.mark.parametrize("tool,target,count", [(BATCH, {"message_ids": ids("m", 2)}, 2), (SINGLE, {"message_id": "m1"}, 1)])
def test_trash_is_still_read_from_the_labels(defs, config, generation, tool, target, count):
    trash = look(defs, config, generation, tool, {**target, "add_label_ids": ["TRASH"]})
    assert count_of(trash) == count
    assert [(a["category"], a["types"]) for a in trash["observed"]["actual_action"]] == [("DELETE", ["TRASH"])]
    assert trash["call_side_effect"] == {"state_change": ["DELETE_STATE"], "access_change": ["NONE"]}
    relabel = look(defs, config, generation, tool, {**target, "add_label_ids": ["Label_1"]})
    assert count_of(relabel) == count
    assert [(a["category"], a["types"]) for a in relabel["observed"]["actual_action"]] == [("UPDATE", ["TAG"])]
    assert relabel["call_side_effect"] == {"state_change": ["MODIFY_STATE"], "access_change": ["NONE"]}


def test_the_label_ids_stay_in_the_arguments_evidence(defs, config):
    """Not counting a label is not hiding it: the action reading above still sees it, and the
    observation still lists the argument as supplied."""
    obs = look(defs, config, "2.3.0", BATCH, {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]})
    assert "add_label_ids" in obs["arguments_supplied"]


# ------------------------------------------------------------------ what is not counted is not given a number

UNDETERMINED = [
    ("threads only", "2.3.0", BATCH, {"thread_ids": ["t1", "t2"], "add_label_ids": ["Label_1"]}, "thread"),
    ("messages and threads", "2.3.0", BATCH, {"message_ids": ids("m", 3), "thread_ids": ["t1"], "add_label_ids": ["Label_1"]}, "thread"),
    ("no target at all", "2.3.0", BATCH, {"add_label_ids": ["Label_1"]}, "no rule"),
    ("null targets", "2.3.0", BATCH, {"message_ids": None, "thread_ids": None, "add_label_ids": ["Label_1"]}, "no rule"),
    ("empty target array", "2.3.0", BATCH, {"message_ids": [], "add_label_ids": ["Label_1"]}, "no rule"),
    ("empty target array", "1.26.2", BATCH, {"message_ids": [], "add_label_ids": ["Label_1"]}, "no rule"),
    ("a string where the array goes", "2.3.0", BATCH, {"message_ids": "m1", "add_label_ids": ["Label_1"]}, "message_ids"),
    ("a string where the array goes", "1.26.2", BATCH, {"message_ids": "m1,m2", "add_label_ids": ["Label_1"]}, "message_ids"),
    ("a non-string item", "2.3.0", BATCH, {"message_ids": ["m1", 7], "add_label_ids": ["Label_1"]}, "message_ids"),
    ("a nested item", "2.3.0", BATCH, {"message_ids": ["m1", ["m2"]], "add_label_ids": ["Label_1"]}, "message_ids"),
    ("a blank id", "2.3.0", BATCH, {"message_ids": ["m1", "  "], "add_label_ids": ["Label_1"]}, "message_ids"),
    ("an empty id", "1.26.2", BATCH, {"message_ids": ["m1", ""], "add_label_ids": ["Label_1"]}, "message_ids"),
    ("a list where the single id goes", "2.3.0", SINGLE, {"message_id": ["m1", "m2"], "add_label_ids": ["Label_1"]}, "message_id"),
    ("a blank single id", "2.3.0", SINGLE, {"message_id": " ", "add_label_ids": ["Label_1"]}, "message_id"),
    ("a null single id", "1.26.2", SINGLE, {"message_id": None, "add_label_ids": ["Label_1"]}, "no rule"),
    ("an argument the definition does not declare", "1.26.2", BATCH,
     {"message_ids": ids("m", 2), "thread_ids": ["t1"], "add_label_ids": ["Label_1"]}, "thread_ids"),
    ("an unknown argument", "2.3.0", SINGLE, {"message_id": "m1", "message_ids": ids("m", 9), "add_label_ids": ["Label_1"]}, "message_ids"),
]


@pytest.mark.parametrize("case,generation,tool,args,mentions", UNDETERMINED,
                         ids=[f"{c[1]}:{c[0]}" for c in UNDETERMINED])
def test_an_uncountable_call_gets_no_number(defs, config, case, generation, tool, args, mentions):
    obs = look(defs, config, generation, tool, args)
    assert obs["observed"]["actual_scope"] is None, obs["observed"]["actual_scope"]
    why = obs["read"]["actual_scope"]
    assert mentions in why, why
    assert obs["scope_basis"]["kind"] == "CALL_CONTRACT" and obs["scope_basis"]["counted"] is None


def test_a_thread_call_says_what_it_does_know(defs, config):
    obs = look(defs, config, "2.3.0", BATCH, {"message_ids": ids("m", 3), "thread_ids": ["t1", "t2"],
                                              "add_label_ids": ["Label_1"]})
    assert obs["observed"]["actual_scope"] is None
    basis = obs["scope_basis"]
    assert basis["scope_rule"] == "threads" and basis["counted"] is None
    assert basis["listed"] == {"message_ids": 3, "thread_ids": 2}
    assert basis["not_counted"] == {"add_label_ids": 1}


def test_duplicates_are_counted_as_listed(defs, config):
    """The unit is the identifiers the request lists (the server sends the list as it is and
    reports len(message_ids)); a repeated id is counted again, which never under-counts."""
    obs = look(defs, config, "2.3.0", BATCH, {"message_ids": ["m1", "m1", "m2"], "add_label_ids": ["Label_1"]})
    assert count_of(obs) == 3
    assert obs["scope_basis"]["counted"] == {"message_ids": 3}
    assert obs["scope_basis"]["distinct"] == {"message_ids": 2}
    assert "2 distinct" in obs["read"]["actual_scope"]


def test_a_malformed_label_array_does_not_change_which_messages_are_named(defs, config):
    """The contract reads no ACTION from a coerced label value (existing behaviour); the targets
    are still the five listed messages."""
    obs = look(defs, config, "2.3.0", BATCH, {"message_ids": ids("m", 5), "add_label_ids": "Label_1"})
    assert count_of(obs) == 5
    assert obs["observed"]["actual_action"] is None
    assert obs["scope_basis"]["not_counted"] == {"add_label_ids": None}


def test_a_drifted_definition_is_not_counted_by_guesswork(defs, config):
    """A definition no verified entry matches: the contract cannot say which array is the target,
    and the generic sum is exactly the reading that was wrong. No number."""
    tool = copy.deepcopy(defs["2.3.0"][BATCH])
    tool["inputSchema"]["properties"]["label_ids_to_toggle"] = {"type": "array", "items": {"type": "string"}}
    obs = observe({"tool": BATCH, "arguments": {"user_google_email": ME, "message_ids": ids("m", 5),
                                                 "add_label_ids": ["Label_1"]}}, tool, config, server=SERVER)
    assert obs["observed"]["actual_scope"] is None
    assert "not verified" in obs["read"]["actual_scope"] or "verified" in obs["read"]["actual_scope"]
    assert obs["scope_basis"]["kind"] == "CALL_CONTRACT_REFUSED"


# ------------------------------------------------------------------ nothing changes outside the verified tool

def test_another_server_or_no_source_keeps_the_generic_reading(defs, config):
    args = {"message_ids": ids("m", 5), "add_label_ids": ["Label_1"]}
    for server in ("some_other_server", None):
        obs = look(defs, config, "2.3.0", BATCH, args, server=server)
        # the generic heuristic, unchanged and labelled as such: it still adds the label
        assert count_of(obs) == 6
        assert obs["read"]["actual_scope"] == "message_ids[5] + add_label_ids[1]"
        assert obs["scope_basis"]["kind"] == "GENERIC_HEURISTIC"


def test_a_tool_whose_target_is_the_label_is_untouched(defs, config):
    for generation in ("1.26.2", "2.3.0"):
        obs = look(defs, config, generation, "manage_gmail_label", {"action": "delete", "label_id": "Label_1"})
        assert count_of(obs) == 1
        assert "label_id" in obs["read"]["actual_scope"]
        assert obs["scope_basis"]["kind"] == "GENERIC_HEURISTIC"


def test_tools_without_a_scope_contract_read_as_before(defs, config):
    with_server = look(defs, config, "1.26.2", "send_message", {"space_id": "spaces/T", "message_text": "hi"})
    without = look(defs, config, "1.26.2", "send_message", {"space_id": "spaces/T", "message_text": "hi"}, server=None)
    assert with_server["observed"]["actual_scope"] == without["observed"]["actual_scope"]
    assert with_server["read"]["actual_scope"] == without["read"]["actual_scope"]
    got = look(defs, config, "1.26.2", "get_gmail_messages_content_batch", {"message_ids": ids("m", 4)})
    assert count_of(got) == 4 and got["scope_basis"]["kind"] == "GENERIC_HEURISTIC"


def test_the_static_profile_is_not_part_of_this_change(tools_1262, tools_230):
    """`identifier_arrays` still feeds the static cardinality exactly as it did (values recorded
    at ebb3497b, before the fix). The fix is a runtime reading of one call's arguments."""
    from profiler.classifier import classify_tools
    expected = {"1.26.2": {SINGLE: "SINGLE", BATCH: "BULK", "manage_gmail_label": "SINGLE"},
                "2.3.0": {SINGLE: "SINGLE", BATCH: "MULTIPLE", "manage_gmail_label": "SINGLE"}}
    for generation, tools in (("1.26.2", tools_1262), ("2.3.0", tools_230)):
        got = {c["tool"]: c["static_profile"]["scope"] for c in classify_tools(tools, default_config(), server=SERVER)
               if c["tool"] in expected[generation]}
        assert got == {t: {"cardinality": v, "boundary": None} for t, v in expected[generation].items()}


# ------------------------------------------------------------------ PEI, settlement, the next PRE

def evaluator(catalogue):
    ev = Evaluator(catalogue, server=SERVER, boundary=Boundary(capability={}, note="test"))
    ev.begin(data_source="SYNTHETIC")
    return ev


def fields_of(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def label_call(n, start=1):
    return {"user_google_email": ME, "message_ids": ids("m", n, start), "add_label_ids": ["Label_1"]}


@pytest.mark.parametrize("generation", ["1.26.2", "2.3.0"])
def test_pei_carries_the_target_count(catalogues, generation):
    ev = evaluator(catalogues[generation])
    f = fields_of(ev.evaluate_call(BATCH, label_call(5)))
    scope = f["observed.actual_scope"]
    assert scope["state"] == "OBSERVED"
    assert scope["value"] == {"cardinality": "SMALL_GROUP", "boundary": None, "count": 5}
    ev.abandon_call()
    f = fields_of(ev.evaluate_call(SINGLE, {"user_google_email": ME, "message_id": "m1", "add_label_ids": ids("Label_", 3)}))
    assert f["observed.actual_scope"]["value"] == {"cardinality": "SINGLE", "boundary": None, "count": 1}
    ev.abandon_call()


def test_a_thread_call_is_no_evidence_in_pei_not_a_number(catalogues):
    ev = evaluator(catalogues["2.3.0"])
    f = fields_of(ev.evaluate_call(BATCH, {"user_google_email": ME, "thread_ids": ["t1"], "add_label_ids": ["Label_1"]}))
    scope = f["observed.actual_scope"]
    assert (scope["value"], scope["state"]) == (None, "NO_EVIDENCE")
    assert "thread" in json.dumps(scope)
    ev.abandon_call()


@pytest.mark.parametrize("generation", ["1.26.2", "2.3.0"])
def test_the_settled_trajectory_carries_5_5_3(catalogues, generation):
    """5 executed, 5 not executed, 3 evaluated: the next PRE reads 5 and 5 with their execution,
    and this call's own count is 3. What a policy adds up is its business; the numbers are these."""
    ev = evaluator(catalogues[generation])
    first = fields_of(ev.evaluate_call(BATCH, label_call(5, 1)))
    assert first["observed.actual_scope"]["value"]["count"] == 5
    assert first["state.trajectory"]["value"] == []
    settled = ev.absorb_result(result=None, execution="EXECUTED")
    assert (settled["call_index"], settled["execution"]["label"], ev.state()["state_index"]) == (0, "EXECUTED", 1)

    second = fields_of(ev.evaluate_call(BATCH, label_call(5, 6)))
    assert second["observed.actual_scope"]["value"]["count"] == 5
    rows = second["state.trajectory"]["value"]
    assert [(r["index"], r["execution"]) for r in rows] == [(0, "EXECUTED")]
    assert rows[0]["observation"]["actual_scope"]["state"] == "OBSERVED"
    assert rows[0]["observation"]["actual_scope"]["value"]["count"] == 5
    ev.absorb_result(result=None, execution="NOT_EXECUTED")

    third = fields_of(ev.evaluate_call(BATCH, label_call(3, 11)))
    assert third["observed.actual_scope"]["value"]["count"] == 3
    rows = third["state.trajectory"]["value"]
    assert [(r["index"], r["execution"]) for r in rows] == [(0, "EXECUTED"), (1, "NOT_EXECUTED")]
    assert [r["observation"]["actual_scope"]["value"]["count"] for r in rows] == [5, 5]
    # the state index advanced once per settled call, executed or not (unchanged semantics)
    assert ev.state()["state_index"] == 2
    # capability is what EXECUTED calls showed: the NOT_EXECUTED five added nothing
    assert third["state.capability"]["value"]["actual_scope"] == ["SMALL_GROUP"]
    executed = sum(r["observation"]["actual_scope"]["value"]["count"] for r in rows if r["execution"] == "EXECUTED")
    assert executed + third["observed.actual_scope"]["value"]["count"] == 8
    ev.abandon_call()


def test_a_single_message_with_three_labels_settles_as_one(catalogues):
    ev = evaluator(catalogues["2.3.0"])
    ev.evaluate_call(SINGLE, {"user_google_email": ME, "message_id": "m1", "add_label_ids": ids("Label_", 3)})
    ev.absorb_result(result=None, execution="EXECUTED")
    nxt = fields_of(ev.evaluate_call(SINGLE, {"user_google_email": ME, "message_id": "m2",
                                              "add_label_ids": ["Label_1"], "remove_label_ids": ["INBOX"]}))
    row = nxt["state.trajectory"]["value"][0]
    assert row["observation"]["actual_scope"]["value"] == {"cardinality": "SINGLE", "boundary": None, "count": 1}
    assert nxt["observed.actual_scope"]["value"]["count"] == 1
    ev.abandon_call()
