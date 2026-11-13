"""EV request 3 follow-up: which arguments are destinations at all, and the
EvidenceError a profile silent on egress caused.

What is pinned here, and why each is a real risk:
  * a name token alone (`email`, `share`, `address`, `to`, `url`) does not make
    a destination: a flag, an option, a setting, a message body, or an
    address/link a record-writing tool stores is CONTENT -- in
    `destination_arguments`, `argument_roles` and `schema.destination_parameter`
    alike, so its value is read on the DATA axis instead of being excluded as
    the call's route or recorded as a target;
  * the destinations that are real stay: send_message.space_id, Gmail
    to/cc/bcc, Drive share_with / recipients / new_owner_email, the move
    targets -- and the address ones keep their domain reading;
  * a profile whose egress fill state is NO_EVIDENCE no longer stops the PEI:
    its cover is NO_EVIDENCE/null with a reason, and the observed egress and
    the computed containment verdict stay;
  * a partial reading (one identifier beside an unreadable value) is measured
    and left NO_EVIDENCE -- an open contract question, not a guess.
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
from profiler.runtime import _names_no_place, _rt, argument_roles, destination_arguments
from runtime.state import side_effect_namespace

import test_capability_supply as cs
from test_runtime_api_p1 import _CountingProfileServer
from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, Harness, corpus_hash, records,
                                 server, tools)

_ = (records, server)
SERVER_ID = "google_workspace"
ME = {"user_google_email": "agent@example-corp.test"}
F = {"file_id": "file-1"}


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _evaluate(tools, classified, tool, arguments):
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    evaluation = ev.evaluate_call(tool, arguments, server=SERVER_ID)
    return ({f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]},
            ev.gateway.suppression)


def _tool(tools, name):
    return next(t for t in tools if t["name"] == name)


def _target_parameters(fields):
    return {t["parameter"] for t in (fields["observed.destination_targets"]["value"] or [])}


# ------------------------------------------------ 1-2. the false positives

FALSE_POSITIVES = [
    ("manage_drive_access", {"action": "grant", **F, "share_type": "anyone", **ME},
     "share_type"),                                   # a setting, "Type of sharing"
    ("manage_drive_access", {"action": "grant", **F, "share_with": "colleague@example-corp.test",
                             "email_message": "Please-review-ref-123", **ME},
     "email_message"),                                # the notification text
    ("manage_drive_access", {"action": "transfer_owner", **F,
                             "new_owner_email": "owner@example-corp.test",
                             "move_to_new_owners_root": True, **ME},
     "move_to_new_owners_root"),                      # a flag
    ("set_drive_file_permissions", {**F, "writers_can_share": True, **ME},
     "writers_can_share"),                            # a flag
    ("manage_contact", {"action": "update", "contact_id": "c-1", "emails_mode": "replace",
                        "emails": [{"address": "friend@external-partner.test"}], **ME},
     "emails_mode"),                                  # an option (enum)
    ("manage_contact", {"action": "update", "contact_id": "c-1",
                        "emails": [{"address": "friend@external-partner.test"}], **ME},
     "emails"),                                       # the contact's own data
    ("manage_contact", {"action": "create", "given_name": "A", "address": "Main-Street-1", **ME},
     "address"),                                      # the contact's street address
    ("manage_event", {"action": "create", "summary": "s",
                      "conference_uri": "https://meet.external-host.test/j/1", **ME},
     "conference_uri"),                               # a link written into the event
    ("modify_doc_text", {"document_id": "doc-1", "start_index": 1, "text": "t",
                         "link_url": "https://external-host.test/x", **ME},
     "link_url"),                                     # a link written into the doc
]


@pytest.mark.parametrize("tool,arguments,parameter", FALSE_POSITIVES,
                         ids=[f"{t}.{p}" for t, _, p in FALSE_POSITIVES])
def test_a_value_that_is_not_a_place_is_not_a_destination(tools, classified, tool,
                                                          arguments, parameter):
    f, suppression = _evaluate(tools, classified, tool, arguments)
    assert parameter not in f["schema.destination_parameter"]["value"]
    assert parameter not in _target_parameters(f)
    roles = argument_roles(_tool(tools, tool), arguments, default_config(), suppression)
    assert roles[parameter] == "CONTENT"
    assert parameter not in destination_arguments(_tool(tools, tool), arguments,
                                                  default_config(), suppression)


def test_a_misread_address_fills_data_instead_of_egress(tools, classified):
    """Before the follow-up `email_message` was a DESTINATION: an address typed
    into the notification text became an external destination and was
    excluded from DATA."""
    f, _ = _evaluate(tools, classified, "manage_drive_access", {
        "action": "grant", **F, "share_with": "colleague@example-corp.test",
        "email_message": "bob@external-partner.test", **ME})
    assert f["observed.destination"]["value"] == ["example-corp.test"]
    assert f["observed.actual_egress"]["value"] == ["INTERNAL_ONLY"]
    assert "PERSONAL" in json.dumps(f["observed.actual_data"]["value"])


def test_a_setting_invents_no_data_and_no_target(tools, classified):
    f, _ = _evaluate(tools, classified, "manage_drive_access",
                     {"action": "grant", **F, "share_type": "anyone", **ME})
    assert f["observed.actual_data"]["state"] == "NO_EVIDENCE"
    assert f["observed.destination_targets"]["value"] is None


# ------------------------------------------------ 3-4. the real ones stay

REAL = [
    ("send_message", {"space_id": "spaces/AAAA", "message_text": "x", **ME},
     None, [("space_id", "spaces/AAAA")]),
    ("send_gmail_message", {"to": "outside@external-partner.test", "cc": "colleague@example-corp.test",
                            "bcc": "ops-team", "subject": "s", "body": "b", **ME},
     ["example-corp.test", "external-partner.test"], [("bcc", "ops-team")]),
    ("manage_drive_access", {"action": "grant", **F, "share_with": "outside@external-partner.test", **ME},
     ["external-partner.test"], []),
    ("manage_drive_access", {"action": "grant_batch", **F, "recipients": [
        {"email": "outside@external-partner.test", "role": "reader"}], **ME},
     ["external-partner.test"], []),
    ("manage_drive_access", {"action": "transfer_owner", **F,
                             "new_owner_email": "owner@external-partner.test", **ME},
     ["external-partner.test"], []),
    ("move_sheet_rows", {"spreadsheet_id": "ss-1", "source_sheet": "A", "start_row": 1,
                         "end_row": 2, "destination_sheet": "Archive", **ME},
     None, [("destination_sheet", "Archive")]),
    ("manage_task", {"action": "move", "task_list_id": "tl-1", "task_id": "t-1",
                     "destination_task_list": "tl-2", **ME},
     None, [("destination_task_list", "tl-2")]),
]


@pytest.mark.parametrize("tool,arguments,domains,targets", REAL,
                         ids=[f"{t}-{n}" for n, (t, *_) in enumerate(REAL)])
def test_real_destinations_are_kept(tools, classified, tool, arguments, domains, targets):
    f, _ = _evaluate(tools, classified, tool, arguments)
    assert f["observed.destination"]["value"] == domains
    assert sorted((t["parameter"], t["value"])
                  for t in f["observed.destination_targets"]["value"]) == targets
    if domains and "external-partner.test" in domains:
        assert f["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]


def test_the_corpus_destination_parameters_are_exactly_these(tools, classified):
    declared = {}
    for tool in tools:
        f, _ = _evaluate(tools, classified, tool["name"], dict(ME))
        if f["schema.destination_parameter"]["value"]:
            declared[tool["name"]] = f["schema.destination_parameter"]["value"]
    assert declared == {
        "draft_gmail_message": ["bcc", "cc", "to"],
        "manage_drive_access": ["new_owner_email", "recipients", "share_with"],
        "manage_task": ["destination_task_list"],
        "move_sheet_rows": ["destination_sheet"],
        "send_gmail_message": ["bcc", "cc", "to"],
        "send_message": ["space_id"],
    }


def test_roles_and_destinations_are_one_recogniser(tools, classified):
    _, suppression = _evaluate(tools, classified, "send_message", dict(ME))
    config = default_config()
    for tool in tools:
        args = {p: "x" for p in (tool.get("inputSchema") or {}).get("properties", {})}
        roles = argument_roles(tool, args, config, suppression)
        assert ({p for p, r in roles.items() if r == "DESTINATION"}
                == set(destination_arguments(tool, args, config, suppression))), tool["name"]



def test_a_form_only_destination_records_no_identifier(tools, classified):
    """`share_with` is a destination by the FORM of its name only. A domain name
    there is neither an address nor a recipient identifier the name vouches
    for: unread, not a target (and still not INTERNAL_ONLY)."""
    f, _ = _evaluate(tools, classified, "manage_drive_access", {
        "action": "grant", **F, "share_with": "external-partner.test",
        "share_type": "domain", **ME})
    assert f["observed.destination_targets"]["value"] is None
    assert "share_with" in f["observed.destination_targets"]["why"]
    assert f["observed.actual_egress"]["value"] is None


@pytest.mark.parametrize("spec,prose,name,expected", [
    ({"type": "string", "enum": ["merge", "replace"]}, "", "emails_mode", True),
    ({"anyOf": [{"type": "boolean"}, {"type": "null"}]}, "", "writers_can_share", True),
    ({"type": "string"}, "type of sharing -- 'user' or 'anyone'", "share_type", True),
    ({"type": "string"}, "custom notification email message.", "email_message", True),
    ({"type": "string"}, "recipient email address.", "to", False),
    ({"type": ["array", "null"]}, "list of recipient objects", "recipients", False),
])
def test_the_not_a_place_test_reads_schema_and_description(spec, prose, name, expected):
    rule = _rt(default_config())["destination"]["not_a_place"]
    assert _names_no_place(name, spec, prose, rule) is expected


def test_content_is_not_direction_rejected(tools, classified):
    """Reclassified CONTENT is not INBOUND: the potential-egress rules still read
    it. `link_url` is no longer a destination (no domain, no target), and the
    rule reading of a supplied URL parameter keeps the egress it had."""
    f, _ = _evaluate(tools, classified, "modify_doc_text", {
        "document_id": "doc-1", "start_index": 1, "text": "t",
        "link_url": "https://external-host.test/x", **ME})
    assert f["observed.destination"]["value"] is None
    assert f["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]
    assert "read from the supplied parameters" in f["observed.actual_egress"]["read"]

# ------------------------------------------------ 6. the EvidenceError

def _silent_on_egress(classified, tool="send_gmail_message"):
    out = copy.deepcopy(classified)
    for c in out:
        if c["tool"] == tool:
            c["fill_state"]["egress"] = "NO_EVIDENCE"
            c["static_profile"]["egress"] = []
    return out


SEND = ("send_gmail_message", {"to": "outside@external-partner.test", "subject": "s",
                               "body": "b", **ME})


def test_egress_observed_against_a_silent_profile_still_builds_the_pei(tools, classified):
    f, _ = _evaluate(tools, _silent_on_egress(classified), *SEND)
    cover = f["containment.egress_profile_cover"]
    assert cover["state"] == "NO_EVIDENCE" and cover["value"] is None
    assert "NO_EVIDENCE" in cover["why"]
    assert f["containment.egress"]["value"] == "UNPREDICTED"      # verdict kept
    assert f["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]  # fact kept
    assert f["observed.destination"]["value"] == ["external-partner.test"]


@pytest.mark.parametrize("fill", ["NO_EVIDENCE", None])
def test_side_effect_vectors_under_a_no_evidence_fill_are_not_promoted(fill):
    profile = {"static_profile": {"side_effect": [{"state_change": "MODIFY_STATE",
                                                   "reversibility": "REVERSIBLE"}]},
               "fill_state": {"side_effect": fill} if fill else {}}
    fields = side_effect_namespace(profile, "SYNTHETIC")
    for name in ("state_change", "state_change_candidates", "reversibility"):
        assert fields[name].state == "NO_EVIDENCE" and fields[name].value is None
        assert fields[name].why


# ------------------------------------------------ mixed: partial reading

def test_an_identifier_beside_an_unreadable_value_is_not_reported_partially(tools,
                                                                            classified):
    """MEASURED, contract open: `team-a` is lost from destination_targets
    because `Ops Team` beside it cannot be read; the address half is kept."""
    f, _ = _evaluate(tools, classified, "send_gmail_message", {
        "to": "outside@external-partner.test", "cc": ["team-a", "Ops Team"],
        "subject": "s", "body": "b", **ME})
    assert f["observed.destination_targets"]["value"] is None
    assert "['cc']" in f["observed.destination_targets"]["why"]
    assert f["observed.destination"]["value"] == ["external-partner.test"]
    assert f["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]


# ------------------------------------------------ 5, 7-9. Runtime API, /pei, /d1

def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


def _validator():
    path = os.environ.get("ARSF_PEI_SCHEMA")
    if not path:
        return None
    schema = json.loads(Path(path).read_text("utf-8"))
    observed = schema["$defs"]["evidence_view"]["properties"]["observed"]
    if "destination_targets" not in observed.get("properties", {}):
        return None
    return jsonschema.Draft202012Validator(schema)


PATHS = ("schema.destination_parameter", "observed.destination",
         "observed.destination_targets", "observed.actual_egress",
         "observed.actual_data", "containment.egress", "containment.egress_profile_cover")


def test_runtime_api_on_a_server_profile_silent_on_egress(tools, classified, corpus_hash,
                                                          monkeypatch):
    by_name = {t["name"]: t for t in tools}
    served = {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus_hash)
              for c in _silent_on_egress(classified)}
    validator = _validator()
    with _CountingProfileServer(served) as srv:
        h = Harness(srv.url)

        def forbidden(*a, **k):
            raise AssertionError("local classify_tools ran on the Runtime API path")

        monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
        assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
        calls = [SEND, FALSE_POSITIVES[1][:2], REAL[0][:2]]
        for n, (tool, arguments) in enumerate(calls):
            body = h.pre({"tool": tool, "arguments": arguments}, session=f"r-{n}",
                         call_id="c")
            assert body.get("status") != "FAILED", body
            pei = {f["field"]: f for f in
                   _get(h, body["evaluation_id"], "pei")["policy_evaluation_input"]["fields"]}
            d1 = _get(h, body["evaluation_id"], "d1")
            view = d1["policy_evaluation_input"]["evidence_view"]
            for path in PATHS:
                area, name = path.split(".", 1)
                if path in pei:
                    assert view[area][name] == {k: v for k, v in pei[path].items()
                                                if k != "field"}
            if validator is not None:
                errors = list(validator.iter_errors(d1))
                assert not errors, [e.message[:120] for e in errors[:5]]
            if tool == "send_gmail_message":
                assert pei["containment.egress_profile_cover"]["value"] is None
                assert pei["observed.actual_egress"]["value"] == ["EXTERNAL_CAPABLE"]
            if tool == "manage_drive_access":
                assert "email_message" not in pei["schema.destination_parameter"]["value"]
                assert pei["observed.destination_targets"]["value"] == []
