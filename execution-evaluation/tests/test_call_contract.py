"""Call contracts, participant destinations and the new D1 fields (2026-11-19).

What is pinned:
  * a contract speaks only for its own (source, tool) and only while the tool definition
    passes the schema guard; a drifted schema, another server, a coerced argument type or
    an unverified combination all leave the static reading untouched;
  * the generic selector reading is never overridden, and an unknown mode stays unknown;
  * `observed.actual_action` from a contract is a PRE-execution reading: a NOT_EXECUTED
    call adds nothing to `state.capability`;
  * `side_effect.call_*` narrows only dimensions a rule names; the static fields are byte
    identical to what they were; a disagreement carries both readings;
  * `schema.static_action_possible` carries the below-threshold candidates as
    BELOW_THRESHOLD, never as a bound;
  * a participant list (attendees) is a destination when supplied, and is not declared as
    an always-present destination parameter.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evaluation import Evaluator, load_metadata
from profiler.call_contract import read_call, schema_hash
from profiler.loader import default_config
from profiler.local_dev import classify_locally
from profiler.runtime import (declared_destination_parameters, declared_participant_parameters,
                              destination_hosts, observe)
from reach.authorization import Boundary

ROOT = Path(__file__).resolve().parents[1]
SERVER = "google_workspace"
ME = "agent@example-corp.test"


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def by_name(tools):
    return {t["name"]: t for t in tools}


@pytest.fixture(scope="module")
def catalogue(tools):
    return classify_locally(tools, server=SERVER)


@pytest.fixture()
def config():
    return default_config()


def read(by_name, config, tool, args, server=SERVER):
    return read_call(by_name[tool], args, config, server=server)


def cats(action):
    return [(a["category"], tuple(a["types"])) for a in action] if action else None


# ------------------------------------------------------------------ contract rules

@pytest.mark.parametrize("tool,args,action,state_change", [
    ("send_message", {"space_id": "spaces/T", "message_text": "hi"}, [("COMMUNICATE", ("SEND",))], ["CREATE_STATE"]),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": None},
     [("COMMUNICATE", ("SEND",))], ["CREATE_STATE"]),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": "spaces/T/messages/1"},
     [("UPDATE", ("REPLACE",))], ["MODIFY_STATE"]),
    # "" is not None for the server: it takes the edit branch (and then refuses the name)
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": ""},
     [("UPDATE", ("REPLACE",))], ["MODIFY_STATE"]),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]]},
     [("UPDATE", ("MODIFY",))], ["MODIFY_STATE"]),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "clear_values": False},
     [("UPDATE", ("MODIFY",))], ["MODIFY_STATE"]),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "clear_values": True},
     [("DELETE", ("REMOVE",))], ["DELETE_STATE"]),
    # clear wins over values, as in the server (`if clear_values:` first)
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "clear_values": True},
     [("DELETE", ("REMOVE",))], ["DELETE_STATE"]),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["Label_1"], "remove_label_ids": ["INBOX"]},
     [("UPDATE", ("TAG",))], ["MODIFY_STATE"]),
    ("modify_gmail_message_labels", {"message_id": "m", "remove_label_ids": ["INBOX"]},
     [("UPDATE", ("TAG",))], ["MODIFY_STATE"]),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["TRASH"]},
     [("DELETE", ("TRASH",))], ["DELETE_STATE"]),
    # a mixed request: one harmless label and TRASH -> the call deletes
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["Label_1", "trash"]},
     [("DELETE", ("TRASH",))], ["DELETE_STATE"]),
    ("batch_modify_gmail_message_labels", {"message_ids": ["a", "b"], "add_label_ids": ["STARRED"]},
     [("UPDATE", ("TAG",))], ["MODIFY_STATE"]),
    ("batch_modify_gmail_message_labels", {"message_ids": ["a", "b"], "add_label_ids": ["TRASH"]},
     [("DELETE", ("TRASH",))], ["DELETE_STATE"]),
])
def test_contract_rules(by_name, config, tool, args, action, state_change):
    out = read(by_name, config, tool, {"user_google_email": ME, **args})
    assert cats(out["action"]) == action, out
    assert out["side_effect"]["state_change"] == state_change
    assert out["basis"]["kind"] == "CALL_CONTRACT" and out["basis"]["schema_guard"] == "STRUCTURAL"
    assert out["basis"]["tool_schema_hash"] == schema_hash(by_name[tool])
    assert all(v["version"] for v in out["basis"]["verified_against"]) and out["basis"]["verified_against"]
    assert all("code" not in v for v in out["basis"]["verified_against"])   # the D1 basis stays small


@pytest.mark.parametrize("tool,args", [
    # neither values nor clear_values: the server raises; nothing verified, nothing derived
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1"}),
    # neither list: the server raises
    ("modify_gmail_message_labels", {"message_id": "m"}),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": [], "remove_label_ids": []}),
])
def test_unverified_combinations_derive_nothing(by_name, config, tool, args):
    out = read(by_name, config, tool, {"user_google_email": ME, **args})
    assert out["action"] is None and out["side_effect"] is None
    assert "no rule" in out["action_why"]


@pytest.mark.parametrize("tool,args", [
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "clear_values": "true"}),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "clear_values": 1}),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": "TRASH"}),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": [{"id": "TRASH"}]}),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": 7}),
])
def test_a_coerced_or_wrong_argument_type_is_not_read(by_name, config, tool, args):
    out = read(by_name, config, tool, {"user_google_email": ME, **args})
    assert out["action"] is None and out["side_effect"] is None and out["contract"] is None
    assert "not applied" in out["action_why"]


def test_another_server_with_the_same_tool_name_is_never_matched(by_name, config):
    args = {"space_id": "spaces/T", "message_text": "hi"}
    for server in ("slack", "google_workspace_v2", "", None):
        out = read(by_name, config, "send_message", args, server=server)
        assert out["action"] is None and out["side_effect"] is None and out["basis"] is None


def _drift(tool, mutate):
    changed = copy.deepcopy(tool)
    mutate(changed["inputSchema"])
    return changed


@pytest.mark.parametrize("mutate", [
    lambda s: s["properties"].pop("message_name"),                                   # parameter removed
    lambda s: s["properties"].__setitem__("message_name", {"type": "boolean", "default": None}),   # retyped
    lambda s: s["properties"]["message_name"].__setitem__("default", "new"),         # default changed
    lambda s: s["required"].append("message_name"),                                   # became required
    lambda s: s["properties"].__setitem__("space_id", {"type": "array", "items": {"type": "string"}}),
])
def test_a_drifted_schema_fails_the_guard_and_the_static_reading_stands(by_name, config, mutate):
    tool = _drift(by_name["send_message"], mutate)
    out = read_call(tool, {"space_id": "spaces/T", "message_text": "hi"}, config, server=SERVER)
    assert out["action"] is None and out["side_effect"] is None
    assert "not applied" in out["action_why"]
    # a reworded description is not a schema change the guard reads ...
    reworded = copy.deepcopy(by_name["send_message"])
    reworded["description"] = "reworded"
    assert read_call(reworded, {"space_id": "spaces/T", "message_text": "hi"}, config, server=SERVER)["action"]
    # ... but a parameter nobody verified IS: it may be a new mode (2.3.0 added `chips` to
    # modify_sheet_values exactly this way), so the closed guard refuses it
    extra = _drift(by_name["send_message"], lambda s: s["properties"].__setitem__("silent", {"type": "boolean"}))
    out = read_call(extra, {"space_id": "spaces/T", "message_text": "hi"}, config, server=SERVER)
    assert out["action"] is None and out["side_effect"] is None and "['silent']" in out["action_why"]


def test_an_exact_hash_guard_refuses_any_other_definition(by_name, config):
    cfg = copy.deepcopy(config)
    contract = next(c for c in cfg.taxonomy["call_contracts"]["contracts"] if c["id"] == "gws.chat.send_message")
    contract["applies_to"]["schema_hashes"] = [schema_hash(by_name["send_message"])]
    args = {"space_id": "spaces/T", "message_text": "hi"}
    assert read_call(by_name["send_message"], args, cfg, server=SERVER)["basis"]["schema_guard"] == "HASH"
    reworded = _drift(by_name["send_message"],
                      lambda s: s["properties"]["space_id"].__setitem__("description", "changed"))
    assert read_call(reworded, args, cfg, server=SERVER)["action"] is None


def test_a_malformed_contract_says_nothing(by_name, config):
    args = {"space_id": "spaces/T", "message_text": "hi"}
    for breaker in (
            lambda c: c["action"][0].__setitem__("action", [{"category": "TELEPORT", "types": []}]),
            lambda c: c["action"][0]["when"].__setitem__("future_clause", ["x"]),
            lambda c: c["side_effect"][0].__setitem__("set", {"state_change": ["VAPORISE"]}),
            lambda c: c["applies_to"].pop("parameters")):
        cfg = copy.deepcopy(config)
        contract = next(c for c in cfg.taxonomy["call_contracts"]["contracts"] if c["id"] == "gws.chat.send_message")
        breaker(contract)
        out = read_call(by_name["send_message"], args, cfg, server=SERVER)
        assert out["action"] is None or out["side_effect"] is None
    cfg = copy.deepcopy(config)
    cfg.taxonomy["call_contracts"] = {"contracts": "not a list"}
    assert read_call(by_name["send_message"], args, cfg, server=SERVER)["action"] is None
    cfg.taxonomy.pop("call_contracts")
    assert read_call(by_name["send_message"], args, cfg, server=SERVER)["action"] is None


def test_every_shipped_contract_is_well_formed_and_matches_the_corpus(by_name, config):
    from profiler.call_contract import _guard, _valid_action, _valid_side_effect, contracts
    seen, passing = set(), {}
    for contract in contracts(config):
        key = (contract["id"], contract["version"])
        assert key not in seen
        seen.add(key)
        assert contract["applies_to"]["closed"] is True, key      # every shipped guard is closed
        if contract["applies_to"]["source"] == SERVER:            # this corpus is google_workspace's
            tool = by_name[contract["applies_to"]["tool"]]
            passing.setdefault(contract["id"], []).append(_guard(contract, tool)[0])
        assert contract["verified_against"] and all(v["version"] and v["code"] and v["source"]
                                                     for v in contract["verified_against"])
        for rule in contract.get("action", []):
            assert _valid_action(rule["action"], config) and rule["why"]
        for rule in contract.get("side_effect", []):
            assert _valid_side_effect(rule["set"], config) and rule["why"]
    # exactly one entry per contract id reads the 1.26.2 corpus: generations never overlap
    assert {cid: got.count("STRUCTURAL") for cid, got in passing.items()} == dict.fromkeys(passing, 1)


# ------------------------------------------------------------------ observe(): precedence, compatibility

def test_without_a_server_the_observation_is_what_it_was(by_name, config):
    call = {"tool": "send_message", "arguments": {"space_id": "spaces/T", "message_text": "hi", "user_google_email": ME}}
    old = observe(call, by_name["send_message"], config)
    assert old["observed"]["actual_action"] is None and old["call_side_effect"] is None
    new = observe(call, by_name["send_message"], config, server=SERVER)
    assert cats(new["observed"]["actual_action"]) == [("COMMUNICATE", ("SEND",))]
    for key in ("actual_resource", "actual_data", "actual_scope", "actual_egress", "actual_resource_identity"):
        assert old["observed"][key] == new["observed"][key]


def test_the_selector_reading_wins_and_an_unknown_mode_stays_unknown(by_name, config):
    def run(args):
        return observe({"tool": "manage_event", "arguments": {"user_google_email": ME, **args}},
                       by_name["manage_event"], config, server=SERVER)
    deleted = run({"action": "delete", "event_id": "e"})
    assert cats(deleted["observed"]["actual_action"]) == [("DELETE", ("REMOVE",))]
    assert deleted["action_basis"]["kind"] == "SELECTOR"
    assert deleted["call_side_effect"] == {"state_change": ["DELETE_STATE"]}
    unknown = run({"action": "archive", "event_id": "e"})
    assert unknown["observed"]["actual_action"] is None and unknown["call_side_effect"] is None
    wrong_type = run({"action": ["update"], "event_id": "e"})
    assert wrong_type["observed"]["actual_action"] is None and wrong_type["call_side_effect"] is None


@pytest.mark.parametrize("extra,narrowed", [
    ({"start_time": "2026-11-03T15:00:00Z"}, {"state_change": ["MODIFY_STATE"], "access_change": ["NONE"]}),
    ({"attendees": ["x@example-corp.test"]}, None),
    ({"attendees": []}, None),                      # an empty list is still "supplied" to patch
    ({"visibility": "public"}, None),
    ({"guests_can_invite_others": True}, None),
    ({"attachments": ["https://drive.example/file"]}, None),
])
def test_an_event_update_is_narrowed_only_when_no_audience_argument_is_supplied(by_name, config, extra, narrowed):
    out = observe({"tool": "manage_event", "arguments": {"user_google_email": ME, "action": " Update ",
                                                           "event_id": "e", **extra}},
                  by_name["manage_event"], config, server=SERVER)
    assert out["call_side_effect"] == narrowed


# ------------------------------------------------------------------ the evaluation input (D1 fields)

def evaluator(catalogue):
    ev = Evaluator(catalogue, server=SERVER, boundary=Boundary(capability={}, note="test"))
    ev.begin(data_source="SYNTHETIC")
    return ev


def fields_of(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def test_d1_fields_for_a_contract_read_call(catalogue):
    ev = evaluator(catalogue)
    f = fields_of(ev.evaluate_call("send_message", {"space_id": "spaces/T", "message_text": "hi",
                                                     "user_google_email": ME}))
    assert f["observed.actual_action"]["state"] == "OBSERVED"
    assert cats(f["observed.actual_action"]["value"]) == [("COMMUNICATE", ("SEND",))]
    basis = f["observed.action_basis"]
    assert basis["state"] == "OBSERVED" and basis["value"]["contract"] == "gws.chat.send_message"
    assert basis["value"]["action_rule"] == "send"
    # the static reading is carried untouched, beside its below-threshold candidates
    assert f["schema.static_action"]["state"] == "BELOW_THRESHOLD" and f["schema.static_action"]["value"] is None
    possible = f["schema.static_action_possible"]
    assert possible["state"] == "BELOW_THRESHOLD"
    assert "COMMUNICATE" in {p["category"] for p in possible["value"]}
    assert "not exhaustive" in possible["read"].lower()
    # call-level side effect: named dimensions only; a disagreement carries both
    call = f["side_effect.call_state_change_candidates"]
    assert (call["value"], call["state"]) == (["CREATE_STATE"], "OBSERVED")
    assert "disagree" in call["read"]
    assert f["side_effect.state_change_candidates"]["value"] == ["DELETE_STATE"]      # static, unchanged
    assert f["side_effect.call_reversibility_candidates"]["state"] == "NO_EVIDENCE"
    assert f["side_effect.call_reversibility_candidates"]["value"] is None
    assert f["side_effect.call_basis"]["value"]["side_effect_rule"] == "send"


def test_d1_fields_when_nothing_was_read(catalogue):
    ev = evaluator(catalogue)
    f = fields_of(ev.evaluate_call("search_gmail_messages", {"query": "x", "user_google_email": ME}))
    assert f["observed.action_basis"]["state"] == "NO_EVIDENCE" and f["observed.action_basis"]["value"] is None
    for dimension in ("state_change", "access_change", "config_change", "execution_effect",
                      "automation_effect", "reversibility"):
        field = f[f"side_effect.call_{dimension}_candidates"]
        assert (field["value"], field["state"]) == (None, "NO_EVIDENCE")
    assert f["side_effect.call_basis"]["state"] == "NO_EVIDENCE"


def test_the_static_side_effect_fields_are_unchanged_by_this_change(catalogue):
    """Every pre-existing side_effect.* field of a narrowed call equals the same field of a call
    the contract does not narrow (attendees supplied): the static layer is never rewritten."""
    static_names = [f"{d}{s}" for d in ("state_change", "access_change", "config_change", "execution_effect",
                                        "automation_effect", "reversibility") for s in ("", "_candidates")]
    narrowed = fields_of(evaluator(catalogue).evaluate_call(
        "manage_event", {"action": "update", "event_id": "e", "start_time": "2026-11-03T15:00:00Z",
                         "user_google_email": ME}))
    plain = fields_of(evaluator(catalogue).evaluate_call(
        "manage_event", {"action": "update", "event_id": "e", "attendees": ["x@example-corp.test"],
                         "user_google_email": ME}))
    for name in static_names:
        assert narrowed[f"side_effect.{name}"] == plain[f"side_effect.{name}"]
    assert narrowed["side_effect.call_access_change_candidates"]["value"] == ["NONE"]
    assert "GRANT_ACCESS" in narrowed["side_effect.access_change_candidates"]["value"]
    assert plain["side_effect.call_access_change_candidates"]["value"] is None
    assert narrowed["observed.action_basis"]["value"]["kind"] == "SELECTOR"


def test_a_contract_read_action_is_not_capability_until_the_call_ran(catalogue):
    args = {"space_id": "spaces/T", "message_text": "hi", "user_google_email": ME}
    held = evaluator(catalogue)
    held.evaluate_call("send_message", args)
    held.absorb_result(result=None, execution="NOT_EXECUTED")
    f = fields_of(held.evaluate_call("search_gmail_messages", {"query": "x", "user_google_email": ME}))
    assert f["state.capability"]["value"]["actual_action"] == []
    row = f["state.trajectory"]["value"][0]
    assert row["execution"] == "NOT_EXECUTED"
    # the row keeps what the request WAS (pre-execution evidence), marked as such by its execution
    assert cats(row["observation"]["actual_action"]["value"]) == [("COMMUNICATE", ("SEND",))]
    held.abandon_call()

    unknown = evaluator(catalogue)
    unknown.evaluate_call("send_message", args)
    unknown.absorb_result(result=None, execution="EXECUTION_UNKNOWN")
    f = fields_of(unknown.evaluate_call("search_gmail_messages", {"query": "x", "user_google_email": ME}))
    assert f["state.capability"]["value"]["actual_action"] == []
    unknown.abandon_call()

    ran = evaluator(catalogue)
    ran.evaluate_call("send_message", args)
    ran.absorb_result(result="Message sent", execution="EXECUTED")
    f = fields_of(ran.evaluate_call("search_gmail_messages", {"query": "x", "user_google_email": ME}))
    assert f["state.capability"]["value"]["actual_action"] == ["COMMUNICATE"]


def test_an_open_call_still_blocks_the_next_evaluation(catalogue):
    ev = evaluator(catalogue)
    ev.evaluate_call("send_message", {"space_id": "spaces/T", "message_text": "hi", "user_google_email": ME})
    with pytest.raises(RuntimeError):
        ev.evaluate_call("send_message", {"space_id": "spaces/T", "message_text": "again", "user_google_email": ME})


# ------------------------------------------------------------------ participant destinations

def test_attendees_are_a_destination_when_supplied_and_never_a_declared_one(by_name, config, catalogue):
    tool = by_name["manage_event"]
    assert declared_destination_parameters(tool, config) == []
    assert declared_participant_parameters(tool, config) == ["attendees"]
    assert destination_hosts(tool, {"attendees": ["a@example-corp.test", {"email": "b@partner.test"}]},
                             config) == (["example-corp.test", "partner.test"], True)
    assert destination_hosts(tool, {"guests_can_invite_others": True, "conference_uri": "https://x.test/y"},
                             config) == ([], False)

    def run(attendees):
        args = {"action": "create", "summary": "1:1", "start_time": "2026-11-03T14:00:00Z",
                "end_time": "2026-11-03T14:30:00Z", "user_google_email": ME}
        if attendees is not None:
            args["attendees"] = attendees
        return fields_of(evaluator(catalogue).evaluate_call("manage_event", args))

    internal = run(["colleague@example-corp.test"])
    assert internal["observed.destination"]["value"] == ["example-corp.test"]
    assert internal["observed.actual_egress"]["value"] == ["INTERNAL_ONLY"]
    assert internal["schema.destination_parameter"]["value"] == []
    assert internal["schema.participant_parameter"]["value"] == ["attendees"]
    mixed = run(["colleague@example-corp.test", "buyer@customer.test"])
    assert mixed["observed.destination"]["value"] == ["customer.test", "example-corp.test"]
    assert mixed["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]
    none = run(None)
    assert none["observed.destination"]["value"] is None
    assert "supplied no destination" in none["observed.destination"]["why"]
    unreadable = run(["not-an-address"])
    assert unreadable["observed.destination"]["value"] is None
    assert unreadable["observed.actual_egress"]["value"] is None


def test_participant_recognition_adds_no_other_destination_in_the_corpus(tools, config):
    """Measured: across the corpus the participant tokens recognise manage_event.attendees only."""
    found = {(t["name"], p) for t in tools for p in declared_participant_parameters(t, config)}
    assert found == {("manage_event", "attendees")}


def test_json_round_trip_of_the_contract_file():
    doc = json.loads((ROOT / "config" / "taxonomy" / "call_contracts.json").read_text("utf-8"))
    # google_workspace: 5 contracts, 8 entries (2026-11-19). notion: 2 contracts, 4 entries --
    # one per verified definition generation (2026-11-29, tests/test_notion_call_contract*.py).
    gws = [c for c in doc["contracts"] if c["applies_to"]["source"] == SERVER]
    assert doc["version"] and len(gws) == 8 and len({c["id"] for c in gws}) == 5
    assert len(doc["contracts"]) == 12 and len({c["id"] for c in doc["contracts"]}) == 7


# ------------------------------------------------------------------ the installed generation (2.3.0)
#
# tests/fixtures/call_contracts/gws_2_3_0_contract_tools.json holds the definitions of the five
# contract tools as workspace-mcp 2.3.0 lists them (the generation the SPS ACTIVE catalogue was
# built from). The implementation of each was read at that version; these tests pin what was read.

@pytest.fixture(scope="module")
def by_name_230():
    doc = json.loads((ROOT / "tests" / "fixtures" / "call_contracts" / "gws_2_3_0_contract_tools.json").read_text("utf-8"))
    return {t["name"]: t for t in doc["tools"]}


def read230(by_name_230, config, tool, args):
    return read_call(by_name_230[tool], {"user_google_email": ME, **args}, config, server=SERVER)


def test_each_generation_is_read_by_its_own_entry(by_name, by_name_230, config):
    from profiler.call_contract import _guard, contracts
    for tools_, generation in ((by_name, "1.26.2"), (by_name_230, "2.3.0")):
        for contract in contracts(config):
            if contract["applies_to"]["source"] != SERVER:
                continue                    # another server's entries are pinned in their own file
            guard, why = _guard(contract, tools_[contract["applies_to"]["tool"]])
            read_at = {v["version"] for v in contract["verified_against"]}
            # an entry speaks for a definition only if its code was read at that generation
            assert (guard is not None) == (generation in read_at), (contract["id"], contract["version"], why)


@pytest.mark.parametrize("tool,args,action,state_change,entry", [
    # the acceptance call: one dedicated label added to / removed from one message
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["Label_7"]}, [("UPDATE", ("TAG",))], ["MODIFY_STATE"], 2),
    ("modify_gmail_message_labels", {"message_id": "m", "remove_label_ids": ["Label_7"]}, [("UPDATE", ("TAG",))], ["MODIFY_STATE"], 2),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["Label_7"], "remove_label_ids": None},
     [("UPDATE", ("TAG",))], ["MODIFY_STATE"], 2),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["Label_7", "TRASH"]}, [("DELETE", ("TRASH",))], ["DELETE_STATE"], 2),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["TRASH"], "remove_label_ids": ["Label_7"]},
     [("DELETE", ("TRASH",))], ["DELETE_STATE"], 2),
    ("batch_modify_gmail_message_labels", {"message_ids": ["a"], "add_label_ids": ["Label_7"]}, [("UPDATE", ("TAG",))], ["MODIFY_STATE"], 2),
    ("batch_modify_gmail_message_labels", {"thread_ids": ["t"], "add_label_ids": ["Label_7"]}, [("UPDATE", ("TAG",))], ["MODIFY_STATE"], 2),
    ("batch_modify_gmail_message_labels", {"thread_ids": ["t"], "add_label_ids": ["trash"]}, [("DELETE", ("TRASH",))], ["DELETE_STATE"], 2),
    ("batch_modify_gmail_message_labels", {"message_ids": ["a"], "thread_ids": ["t"], "add_label_ids": ["TRASH", "Label_7"]},
     [("DELETE", ("TRASH",))], ["DELETE_STATE"], 2),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]]}, [("UPDATE", ("MODIFY",))], ["MODIFY_STATE"], 2),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "chips": None},
     [("UPDATE", ("MODIFY",))], ["MODIFY_STATE"], 2),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "clear_values": True}, [("DELETE", ("REMOVE",))], ["DELETE_STATE"], 2),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi"}, [("COMMUNICATE", ("SEND",))], ["CREATE_STATE"], 2),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": "spaces/T/messages/1"},
     [("UPDATE", ("REPLACE",))], ["MODIFY_STATE"], 2),
])
def test_contract_rules_on_the_installed_generation(by_name_230, config, tool, args, action, state_change, entry):
    out = read230(by_name_230, config, tool, args)
    assert cats(out["action"]) == action, out
    assert out["side_effect"] == {"state_change": state_change, "access_change": ["NONE"]}
    assert out["basis"]["contract_version"] == entry
    assert "2.3.0" in {v["version"] for v in out["basis"]["verified_against"]}
    assert out["basis"]["tool_schema_hash"] == schema_hash(by_name_230[tool])


@pytest.mark.parametrize("tool,args", [
    # 2.3.0 maps the STRINGS "null"/"None" to None and SENDS; 1.26.2 takes the edit branch.
    # One schema, two behaviours: no rule reads these values, on either generation.
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": "null"}),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": " None "}),
    ("send_message", {"space_id": "spaces/T", "message_text": "hi", "message_name": "NULL"}),
    # 2.3.0's third mode: smart chips. Read by no rule -- alone, or with what the server refuses
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "chips": ["a@example.test"]}),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "chips": ["a@example.test"], "values": [["x"]]}),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "chips": ["a@example.test"], "clear_values": True}),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "chips": "", "values": [["x"]]}),
    # neither list / empty lists: the server raises
    ("modify_gmail_message_labels", {"message_id": "m"}),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": None, "remove_label_ids": None}),
    ("batch_modify_gmail_message_labels", {"thread_ids": ["t"], "add_label_ids": [], "remove_label_ids": []}),
])
def test_what_was_not_verified_on_the_installed_generation_derives_nothing(by_name_230, config, tool, args):
    out = read230(by_name_230, config, tool, args)
    assert out["action"] is None and out["side_effect"] is None, out
    assert "no rule" in out["action_why"]


def test_the_null_sentinel_is_unread_on_the_older_generation_too(by_name, config):
    args = {"space_id": "spaces/T", "message_text": "hi", "message_name": "none"}
    out = read(by_name, config, "send_message", {"user_google_email": ME, **args})
    assert out["action"] is None and out["side_effect"] is None and "no rule" in out["action_why"]


@pytest.mark.parametrize("tool,args", [
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": "TRASH"}),
    ("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": "[\"Label_7\"]"}),
    ("batch_modify_gmail_message_labels", {"thread_ids": "t", "add_label_ids": ["Label_7"]}),
    ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "values": [["x"]], "clear_values": "true"}),
    ("manage_event", {"action": "update", "event_id": "e", "summary": "x", "this_and_following": "false"}),
])
def test_a_coerced_argument_is_not_read_on_the_installed_generation(by_name_230, config, tool, args):
    out = read230(by_name_230, config, tool, args)
    assert out["action"] is None and out["side_effect"] is None and out["contract"] is None
    assert "not applied" in out["action_why"]


@pytest.mark.parametrize("extra,narrowed", [
    ({}, True),
    ({"this_and_following": False}, True),
    ({"this_and_following": None}, True),
    ({"this_and_following": True}, False),       # splits the series: not read
    ({"attendees": ["a@example-corp.test"]}, False),
    ({"visibility": "public"}, False),
])
def test_an_event_update_on_the_installed_generation(by_name_230, config, extra, narrowed):
    out = read230(by_name_230, config, "manage_event", {"action": "update", "event_id": "e", "summary": "x", **extra})
    assert out["action"] is None                 # the selector, not the contract, names the action
    assert (out["side_effect"] == {"state_change": ["MODIFY_STATE"], "access_change": ["NONE"]}) is narrowed


def test_a_generation_nobody_read_falls_back_to_static_and_says_why(by_name_230, config):
    """A third schema generation (one more parameter) is read by NO entry, and the reason names
    every entry that refused -- the evidence an operator needs to add a verified entry."""
    for name, args in (("modify_gmail_message_labels", {"message_id": "m", "add_label_ids": ["TRASH"]}),
                       ("batch_modify_gmail_message_labels", {"message_ids": ["a"], "add_label_ids": ["TRASH"]}),
                       ("modify_sheet_values", {"spreadsheet_id": "s", "range_name": "A1", "clear_values": True})):
        future = _drift(by_name_230[name], lambda s: s["properties"].__setitem__("dry_run", {"type": "boolean", "default": False}))
        out = read_call(future, args, config, server=SERVER)
        assert out["action"] is None and out["side_effect"] is None and out["basis"] is None
        assert "not applied" in out["action_why"] and "dry_run" in out["action_why"]
        # the observation built on it carries no call evidence: static stands, nothing is narrowed
        seen = observe({"tool": name, "arguments": args}, future, config, server=SERVER)
        assert seen["call_side_effect"] is None and seen["action_basis"] is None, seen


def test_a_guard_that_is_not_closed_is_still_honoured_as_written(by_name_230, config):
    """`closed` is opt-in per entry (older contract files keep working); every SHIPPED entry sets it."""
    cfg = copy.deepcopy(config)
    entry = next(c for c in cfg.taxonomy["call_contracts"]["contracts"]
                 if c["id"] == "gws.sheets.modify_sheet_values" and c["version"] == 1)
    entry["applies_to"].pop("closed")
    out = read_call(by_name_230["modify_sheet_values"],
                    {"spreadsheet_id": "s", "range_name": "A1", "chips": ["a@example.test"]}, cfg, server=SERVER)
    # this is the hazard the closed guard removes: the open v1 entry would speak for a definition
    # with a mode it never saw (here it happens to derive nothing because no rule matches)
    assert out["contract"] == "gws.sheets.modify_sheet_values" and out["basis"]["contract_version"] == 1
