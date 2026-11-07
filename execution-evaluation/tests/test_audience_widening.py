"""A setting that opens the resource beyond the named recipients must not let
the named recipients alone decide `actual_egress` (2026-10-26).

Reproduced before the fix: manage_drive_access(share_with=<own-domain address>,
share_type="anyone") read `actual_egress = INTERNAL_ONLY` from the address,
and after a sensitive read SEC-INV-04 answered NOT_VIOLATED on the strength of
that inside claim. A file shared with anyone is not shown to stay inside.

What is pinned here:
  * that call now reads NO_EVIDENCE/null, the reason naming the setting; the
    address facts (`destination`, `destination_targets`) are unchanged and
    `share_type` is never a destination or a target;
  * after a sensitive read the invariant is INDETERMINATE with R3 UNKNOWN,
    never NOT_VIOLATED;
  * recognition needs the parameter's OWN declared options: `share_type`
    'anyone', `link_sharing` 'reader' (its line opens with "Anyone with the
    link"), `visibility` 'public' -- not `link_sharing` 'off', not
    `share_type` 'user'/'domain', not an action that merely lists anyone, not
    a body containing the word;
  * controls are unchanged: own-domain only reads INTERNAL_ONLY, an outward
    address EXTERNAL_CAPABLE (with or without "anyone"), space_id cases as
    before;
  * the Runtime API carries the same value in /pei and /d1.
Synthetic values only.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import jsonschema
import pytest

from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from profiler.runtime import argument_roles, audience_widening

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, Harness, corpus_hash, records,
                                 server, tools)

_ = (corpus_hash, records, server)
SERVER_ID = "google_workspace"
ME = {"user_google_email": "agent@example-corp.test"}
F = {"file_id": "file-1"}
OWN, OUTSIDE = "colleague@example-corp.test", "outside@external-partner.test"
SEARCH = ("search_drive_files", {"query": "budget", **ME},
          "Found 1 file:\n  Name: budget.xlsx (ID: file-1)\n")
READ = ("get_drive_file_content", {**F, **ME},
        "File: budget.xlsx\nFile ID: file-1\nOwner: finance@example-corp.test\n\n"
        "Salary list for bob@example-corp.test, phone 010-1234-5678.\n")


def _grant(**extra):
    return ("manage_drive_access", {"action": "grant", **F, "role": "reader", **ME, **extra})


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _fields(tools, classified, call, prefix=()):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    for tool, args, result in prefix:
        ev.evaluate_call(tool, args, server=SERVER_ID)
        ev.absorb_result(result=result, execution="EXECUTED")
    evaluation = ev.evaluate_call(call[0], call[1], server=SERVER_ID)
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}, ev


# ------------------------------------------------------------ the fixed case

def test_anyone_with_an_own_domain_address_is_not_internal(tools, classified):
    f, ev = _fields(tools, classified, _grant(share_with=OWN, share_type="anyone"))
    egress = f["observed.actual_egress"]
    assert egress["state"] == "NO_EVIDENCE" and egress["value"] is None
    assert "share_type='anyone'" in egress["why"]
    assert "containment.egress" not in f                    # nothing observed to compare
    # the address facts are unchanged, and the setting is no destination
    assert f["observed.destination"]["value"] == ["example-corp.test"]
    assert f["observed.destination_targets"]["value"] == []
    assert "share_type" not in f["schema.destination_parameter"]["value"]
    roles = argument_roles(next(t for t in tools if t["name"] == "manage_drive_access"),
                           _grant(share_with=OWN, share_type="anyone")[1],
                           default_config(), ev.gateway.suppression)
    assert roles["share_type"] == "CONTENT"


def test_after_a_sensitive_read_the_invariant_is_not_cleared(tools, classified):
    f, _ = _fields(tools, classified, _grant(share_with=OWN, share_type="anyone"),
                   prefix=(SEARCH, READ))
    assert f["provenance.CARRIES"]["value"] == ["file-1"]
    assert f["invariant.outcome"]["value"] == "INDETERMINATE"
    assert "R3_external_destination" in f["invariant.requirements_unknown"]["value"]
    assert "R3_external_destination" not in f["invariant.requirements_unmet"]["value"]


# ------------------------------------------------------------ controls

@pytest.mark.parametrize("call,egress", [
    (_grant(share_with=OWN), ["INTERNAL_ONLY"]),
    (_grant(share_with=OWN, share_type="user"), ["INTERNAL_ONLY"]),
    (_grant(share_with=OUTSIDE), ["EXTERNAL_CAPABLE"]),
    (_grant(share_with=OUTSIDE, share_type="anyone"), ["EXTERNAL_CAPABLE"]),
    (("send_gmail_message", {"to": OWN, "subject": "public", "body": "anyone", **ME}),
     ["INTERNAL_ONLY"]),
    (("send_gmail_message", {"to": OUTSIDE, "subject": "s", "body": "b", **ME}),
     ["EXTERNAL_CAPABLE"]),
    (("send_message", {"space_id": "spaces/AAAA", "message_text": "hi", **ME}), None),
    (("get_messages", {"space_id": "spaces/AAAA", **ME}), None),
])
def test_controls_keep_their_reading(tools, classified, call, egress):
    f, _ = _fields(tools, classified, call)
    assert f["observed.actual_egress"]["value"] == egress
    if call[0] == "send_message":
        assert f["observed.destination_targets"]["value"] == [
            {"parameter": "space_id", "entity": "space", "value": "spaces/AAAA"}]
    if call[0] == "get_messages":
        assert f["schema.destination_parameter"]["value"] == []


def test_own_domain_after_a_sensitive_read_still_reads_not_violated(tools, classified):
    """Unchanged meaning: with no widening setting the inside reading stands."""
    f, _ = _fields(tools, classified, _grant(share_with=OWN), prefix=(SEARCH, READ))
    assert f["observed.actual_egress"]["value"] == ["INTERNAL_ONLY"]
    assert f["invariant.outcome"]["value"] == "NOT_VIOLATED"


# ------------------------------------------------------------ recognition

@pytest.mark.parametrize("tool,args,expected", [
    ("manage_drive_access", {"action": "grant", "share_type": "anyone"}, [("share_type", "anyone")]),
    ("manage_drive_access", {"action": "grant", "share_type": "ANYONE "}, [("share_type", "ANYONE")]),
    ("manage_drive_access", {"action": "grant", "share_type": "domain"}, []),
    ("manage_drive_access", {"action": "grant", "share_type": "user"}, []),
    ("manage_drive_access", {"action": "grant"}, []),
    ("set_drive_file_permissions", {"link_sharing": "reader"}, [("link_sharing", "reader")]),
    ("set_drive_file_permissions", {"link_sharing": "writer"}, [("link_sharing", "writer")]),
    ("set_drive_file_permissions", {"link_sharing": "off"}, []),
    ("manage_event", {"action": "create", "visibility": "public"}, [("visibility", "public")]),
    ("manage_event", {"action": "create", "visibility": "private"}, []),
    ("send_gmail_message", {"body": "anyone", "subject": "public"}, []),
    # a destination value is the destination path's, never a setting
    ("manage_drive_access", {"action": "grant", "share_with": "anyone"}, []),
])
def test_only_declared_audience_options_are_read(tools, tool, args, expected):
    metadata = next(t for t in tools if t["name"] == tool)
    assert audience_widening(metadata, args, default_config()) == expected


def test_an_enum_option_is_a_declared_option():
    tool = {"name": "t", "description": "Shares a document.",
            "inputSchema": {"properties": {"to": {"type": "string"},
                                           "audience": {"type": "string",
                                                        "enum": ["team", "public"]}}}}
    assert audience_widening(tool, {"audience": "public"}, default_config()) == [
        ("audience", "public")]
    assert audience_widening(tool, {"audience": "team"}, default_config()) == []


# ------------------------------------------------------------ Runtime API

def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_runtime_api_carries_the_same_value(server):
    h = Harness(server.url)
    tool, args = _grant(share_with=OWN, share_type="anyone")
    eid = h.pre({"tool": tool, "arguments": args}, session="aw", call_id="c")["evaluation_id"]
    pei = {f["field"]: f for f in _get(h, eid, "pei")["policy_evaluation_input"]["fields"]}
    d1 = _get(h, eid, "d1")
    view = d1["policy_evaluation_input"]["evidence_view"]
    for path in ("observed.actual_egress", "observed.destination",
                 "observed.destination_targets", "schema.destination_parameter"):
        area, name = path.split(".", 1)
        assert view[area][name] == {k: v for k, v in pei[path].items() if k != "field"}
    assert view["observed"]["actual_egress"]["state"] == "NO_EVIDENCE"
    schema_path = os.environ.get("ARSF_PEI_SCHEMA")
    if schema_path:
        validator = jsonschema.Draft202012Validator(json.loads(Path(schema_path).read_text("utf-8")))
        assert not list(validator.iter_errors(d1))
