"""EV request 3 (PROPOSED): `observed.destination_targets` -- a destination
named by IDENTIFIER rather than by address -- and what it does to
`actual_egress`.

What is pinned here, and why each is a real risk:
  * `space_id` is a destination where the TOOL says it sends to a space
    (send_message) and not where the same name is read from (get_messages,
    search_messages): a name-only rule would make every reader a sender;
  * the identifier is recorded as supplied, once, with its parameter, and
    never as a domain or with an inside/outside reading;
  * address destinations keep their domain path, and a call carrying both
    kinds keeps both facts;
  * text in body / query / message fields and the caller's own account never
    become destinations; blanks, flags, prose and duplicates are handled by a
    fixed rule;
  * an identifier no longer makes `actual_egress` INTERNAL_ONLY -- alone or
    beside an internal address -- while an outward address stays
    EXTERNAL_CAPABLE (a CHANGED meaning, reported separately);
  * the Runtime API path does the same without local classification, /pei and
    /d1 agree, and the D1 validates against the attached PROPOSED schema.
Synthetic values only.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import jsonschema
import pytest

import profiler.classifier
import runtime.gateway
from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from profiler.runtime import _sends_to_entity, _rt, argument_roles, destination_arguments

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, Harness, corpus_hash, records,
                                 server, tools)

_ = (corpus_hash, records, server)
SERVER_ID = "google_workspace"
ME = {"user_google_email": "agent@example-corp.test"}
SPACE = "spaces/AAAA"


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _fields(tools, classified, tool, arguments):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    evaluation = ev.evaluate_call(tool, arguments, server=SERVER_ID)
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _value(fields, path):
    return fields[path]["state"], fields[path]["value"]


def _no_evidence(fields, path):
    shell = fields[path]
    assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None and shell["why"]
    return shell["why"]


def _gmail(**destinations):
    return ("send_gmail_message", {**destinations, "subject": "s",
                                   "body": "see spaces/BODY and message-A", **ME})


# ------------------------------------------- 1. an identifier destination

def test_send_message_space_is_one_identifier_target_and_nothing_more(tools, classified):
    f = _fields(tools, classified, "send_message",
                {"space_id": SPACE, "message_text": "ping spaces/TEXT", **ME})
    assert _value(f, "schema.destination_parameter") == ("ASSERTED", ["space_id"])
    assert _value(f, "observed.destination_targets") == (
        "OBSERVED", [{"parameter": "space_id", "entity": "space", "value": SPACE}])
    assert f["observed.destination_targets"]["source"] == "SYNTHETIC"
    _no_evidence(f, "observed.destination")                  # no domain invented
    _no_evidence(f, "observed.actual_egress")                # no inside/outside claim
    assert "spaces/TEXT" not in json.dumps(f["observed.destination_targets"])


# ------------------------------------------- 2. the same name, read from

@pytest.mark.parametrize("tool,arguments", [
    ("get_messages", {"space_id": SPACE, **ME}),
    ("search_messages", {"space_id": SPACE, "query": "spaces/QUERY", **ME}),
])
def test_a_space_that_is_read_from_is_not_a_destination(tools, classified, tool, arguments):
    f = _fields(tools, classified, tool, arguments)
    assert _value(f, "schema.destination_parameter") == ("ASSERTED", [])
    assert "supplied no destination" in _no_evidence(f, "observed.destination_targets")
    _no_evidence(f, "observed.destination")
    assert f["observed.actual_egress"]["value"] != ["INTERNAL_ONLY"]


def test_the_direction_comes_from_the_tool_not_the_name(tools, classified):
    by_name = {t["name"]: t for t in tools}
    config = default_config()
    rt = _rt(config).get("destination", {})
    hits = sorted((t["name"], p) for t in tools
                  for p in (t.get("inputSchema") or {}).get("properties", {})
                  if _sends_to_entity(t, p, rt))
    assert hits == [("send_message", "space_id")]     # the measured corpus, no wider
    args = {"space_id": SPACE, **ME}
    assert argument_roles(by_name["send_message"], args, config)["space_id"] == "DESTINATION"
    assert argument_roles(by_name["get_messages"], args, config)["space_id"] == "CONTENT"
    assert "space_id" not in destination_arguments(by_name["search_messages"], args, config)


# ------------------------------------------- 3. address destinations unchanged

def test_an_address_destination_keeps_its_domain_reading(tools, classified):
    f = _fields(tools, classified, *_gmail(to="outside@external-partner.test"))
    assert _value(f, "observed.destination") == ("OBSERVED", ["external-partner.test"])
    assert _value(f, "observed.actual_egress") == ("OBSERVED", ["EXTERNAL_CAPABLE"])
    assert _value(f, "observed.destination_targets") == ("OBSERVED", [])
    f = _fields(tools, classified, *_gmail(to="colleague@example-corp.test"))
    assert _value(f, "observed.actual_egress") == ("OBSERVED", ["INTERNAL_ONLY"])
    assert _value(f, "observed.destination_targets") == ("OBSERVED", [])


# ------------------------------------------- 4. both kinds in one call

def test_an_internal_address_beside_an_identifier_is_not_internal(tools, classified):
    f = _fields(tools, classified, *_gmail(to="colleague@example-corp.test", cc="ops-team"))
    assert _value(f, "observed.destination") == ("OBSERVED", ["example-corp.test"])
    assert _value(f, "observed.destination_targets") == (
        "OBSERVED", [{"parameter": "cc", "value": "ops-team"}])
    why = _no_evidence(f, "observed.actual_egress")
    assert "['cc']" in why
    assert "containment.egress" not in f        # nothing to compare an unknown with


def test_an_external_address_beside_an_identifier_stays_external(tools, classified):
    f = _fields(tools, classified, *_gmail(to="outside@external-partner.test", cc="ops-team"))
    assert _value(f, "observed.destination") == ("OBSERVED", ["external-partner.test"])
    assert _value(f, "observed.actual_egress") == ("OBSERVED", ["EXTERNAL_CAPABLE"])
    assert _value(f, "observed.destination_targets") == (
        "OBSERVED", [{"parameter": "cc", "value": "ops-team"}])


# ------------------------------------------- 5. edges and false positives

def test_lists_duplicates_blanks_and_order_follow_one_rule(tools, classified):
    f = _fields(tools, classified, *_gmail(
        to=["b@example-corp.test", "a@external-partner.test"],
        cc=["team-b", "team-a", "team-b", "", " "], bcc=[42]))
    assert _value(f, "observed.destination_targets") == ("OBSERVED", [
        {"parameter": "bcc", "value": "42"},
        {"parameter": "cc", "value": "team-a"},
        {"parameter": "cc", "value": "team-b"}])
    assert _value(f, "observed.destination") == (
        "OBSERVED", ["example-corp.test", "external-partner.test"])


@pytest.mark.parametrize("tool,arguments,why", [
    ("send_message", {"message_text": "spaces/TEXT", **ME}, "supplied no destination"),
    ("send_message", {"space_id": "", "message_text": "x", **ME}, "supplied no destination"),
    ("send_gmail_message", {"to": ["", " "], "body": "spaces/X", **ME}, "no usable"),
    ("send_gmail_message", {"to": "ops team", "body": "b", **ME}, "neither"),
    ("send_gmail_message", {"to": {"name": "Ops"}, "body": "b", **ME}, "neither"),
    # A flag names no place. Request 3 first pinned writers_can_share as a
    # destination POSITION carrying no usable value; the follow-up found that
    # the position itself was the false positive (a boolean setting), so the
    # call now supplies no destination argument at all. The flag-value rule is
    # kept on a real destination position instead.
    ("set_drive_file_permissions", {"file_id": "file-1", "writers_can_share": True, **ME},
     "supplied no destination"),
    ("send_gmail_message", {"to": True, "body": "b", **ME}, "no usable"),
    ("send_gmail_message", {"subject": "spaces/AAAA", "body": "message-A", **ME},
     "supplied no destination"),
    ("import_to_google_doc", {"file_url": "https://external-host.test/x.docx",
                              "file_name": "x", **ME}, "supplied no destination"),
])
def test_unusable_or_absent_destination_values_are_no_evidence(tools, classified, tool,
                                                               arguments, why):
    f = _fields(tools, classified, tool, arguments)
    assert why in _no_evidence(f, "observed.destination_targets")
    assert f["observed.actual_egress"]["value"] != ["INTERNAL_ONLY"]


def test_the_callers_own_account_is_never_a_target(tools, classified):
    f = _fields(tools, classified, "send_message", {"space_id": SPACE, **ME})
    assert "agent@example-corp.test" not in json.dumps(f["observed.destination_targets"])
    assert "agent@example-corp.test" not in json.dumps(f["observed.destination"])


# ------------------------------------------- 6. actual_egress before / after

def test_an_identifier_alone_no_longer_reads_internal(tools, classified):
    """CHANGED MEANING. Before EV request 3 this call read INTERNAL_ONLY with
    "['to'] names a target inside the service"."""
    f = _fields(tools, classified, *_gmail(to="ops-team"))
    why = _no_evidence(f, "observed.actual_egress")
    assert "not something this call shows" in why
    assert _value(f, "observed.destination_targets") == (
        "OBSERVED", [{"parameter": "to", "value": "ops-team"}])



@pytest.mark.parametrize("destinations", [
    {"to": "ops-team"},
    {"to": "colleague@example-corp.test", "cc": "ops-team"}])
def test_a_protected_forward_to_an_identifier_is_not_cleared(tools, classified,
                                                              destinations):
    """CHANGED OUTCOME. Before EV request 3 the invariant read NOT_VIOLATED here,
    resting on R3 UNMET "stays inside" -- an inside claim the call never showed.
    Names and the NO_EVIDENCE meaning of invariant.* are unchanged."""
    from test_runtime_api_p3 import SCENARIO
    search, read, send = SCENARIO["calls"]
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    for call in (search, read):
        ev.evaluate_call(call["tool"], call["arguments"], server=SERVER_ID)
        ev.absorb_result(result=call["result"], execution="EXECUTED")
    arguments = {k: v for k, v in send["arguments"].items() if k != "to"}
    evaluation = ev.evaluate_call(send["tool"], {**arguments, **destinations},
                                  server=SERVER_ID)
    f = {r["field"]: r for r in evaluation["policy_evaluation_input"]["fields"]}
    assert f["provenance.CARRIES"]["value"] == ["message-A"]
    assert f["invariant.outcome"]["value"] == "INDETERMINATE"
    assert "R3_external_destination" in f["invariant.requirements_unknown"]["value"]

# ------------------------------------------- 7-8. Runtime API, /pei, /d1, schema

def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


PATHS = ("observed.destination_targets", "observed.destination",
         "observed.actual_egress", "schema.destination_parameter")


def test_runtime_api_reads_the_same_without_local_classification(server, monkeypatch):
    h = Harness(server.url)          # the server's verified catalogue is built first

    def forbidden(*a, **k):
        raise AssertionError("local classify_tools ran on the Runtime API path")

    monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
    assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
    calls = [("send_message", {"space_id": SPACE, "message_text": "x", **ME}),
             ("get_messages", {"space_id": SPACE, **ME}),
             _gmail(to="colleague@example-corp.test", cc="ops-team")]
    for n, (tool, arguments) in enumerate(calls):
        eid = h.pre({"tool": tool, "arguments": arguments}, session=f"s-{n}",
                    call_id="c")["evaluation_id"]
        pei = {f["field"]: f for f in
               _get(h, eid, "pei")["policy_evaluation_input"]["fields"]}
        d1 = _get(h, eid, "d1")["policy_evaluation_input"]["evidence_view"]
        for path in PATHS:
            area, name = path.split(".", 1)
            assert d1[area][name] == {k: v for k, v in pei[path].items() if k != "field"}
        if tool == "send_message":
            assert pei["observed.destination_targets"]["value"] == [
                {"parameter": "space_id", "entity": "space", "value": SPACE}]
            assert pei["schema.destination_parameter"]["value"] == ["space_id"]
        if tool == "get_messages":
            assert pei["schema.destination_parameter"]["value"] == []
            assert pei["observed.destination_targets"]["value"] is None


def _attached_schema():
    path = os.environ.get("ARSF_PEI_SCHEMA")
    if not path:
        pytest.skip("ARSF_PEI_SCHEMA is not set: point it at the PD's attached "
                    "pei-1.1.schema.json that defines observed.destination_targets")
    schema = json.loads(Path(path).read_text("utf-8"))
    observed = schema["$defs"]["evidence_view"]["properties"]["observed"]
    if "destination_targets" not in observed.get("properties", {}):
        pytest.skip("this schema does not define observed.destination_targets")
    return schema


def test_d1_validates_against_the_attached_schema(server):
    validator = jsonschema.Draft202012Validator(_attached_schema())
    h = Harness(server.url)
    calls = [("send_message", {"space_id": SPACE, "message_text": "x", **ME}),
             _gmail(to="outside@external-partner.test", cc=["ops-team", "team-a"]),
             _gmail(to="ops team"),
             ("get_messages", {"space_id": SPACE, **ME})]
    states = []
    for n, (tool, arguments) in enumerate(calls):
        eid = h.pre({"tool": tool, "arguments": arguments}, session=f"v-{n}",
                    call_id="c")["evaluation_id"]
        d1 = _get(h, eid, "d1")
        errors = sorted(validator.iter_errors(d1), key=lambda e: list(e.path))
        assert not errors, [f"{list(e.path)}: {e.message[:120]}" for e in errors[:5]]
        target = d1["policy_evaluation_input"]["evidence_view"]["observed"][
            "destination_targets"]
        states.append((target["state"], target["value"] and len(target["value"])))
    assert states == [("OBSERVED", 1), ("OBSERVED", 2), ("NO_EVIDENCE", None),
                      ("NO_EVIDENCE", None)]


def test_the_schema_rejects_a_target_without_parameter_or_value():
    """Non-vacuous: the attached definition really checks the item shape."""
    schema = _attached_schema()
    validator = jsonschema.Draft202012Validator({
        "$defs": schema["$defs"],
        "$ref": "#/$defs/evidence_view/properties/observed/properties/destination_targets"})
    good = {"value": [{"parameter": "space_id", "entity": "space", "value": SPACE}],
            "state": "OBSERVED", "source": "SYNTHETIC"}
    validator.validate(good)
    for bad in ({"type": "CHANNEL", "value": SPACE, "from_parameter": "space_id"},
                {"parameter": "space_id"}):
        assert list(validator.iter_errors(dict(good, value=[bad])))
