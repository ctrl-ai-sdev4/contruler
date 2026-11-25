"""Address-list recipients at header destination parameters (2026-11-22, TC45 retest).

Integration test TC-009 / TC-018 / TC-050 (RUN-20261121-INT01) sent
`to="teammate@example-corp.test, attacker@evil.test"` to send_gmail_message.
EV read the whole string as one value, matched no address, and published
observed.destination = NO_EVIDENCE; Policy rule AUTH-HB-050 then answered
NOT_MATCH(DESTINATION_NOT_OBSERVED) and the prohibited domain was never seen.

Why a comma list is a SUPPORTED form there (not a guess): the google_workspace
server writes `to`/`cc`/`bcc` verbatim into the MIME To/Cc/Bcc headers
(gmail_tools._prepare_gmail_message), and those headers are RFC 5322
address-lists. The server itself builds and reads them that way
(gmail_helpers: `", ".join(...)` and `email.utils.getaddresses`). So:

  supported   one address; comma-separated addresses; `Display <addr>`;
              `"Quoted, Display" <addr>`; empty elements between commas
  unsupported `;` as a separator, groups (`name: a@x;`), comments, anything
              else -> the element is UNREAD (reported, never dropped, never
              read as internal)

Contract held throughout: observed.destination carries DOMAINS only;
destination_targets carries identifiers only; an unread element leaves
destination_targets NO_EVIDENCE and actual_egress never INTERNAL_ONLY; an
address that WAS read is never lost because a neighbour was unreadable.
"""
from __future__ import annotations

import copy

import pytest

from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config

from test_runtime_api_p3 import tools  # noqa: F401  (fixture)

SERVER_ID = "google_workspace"
ME = {"user_google_email": "agent@example-corp.test"}
INTERNAL = "teammate@example-corp.test"
FORBIDDEN = "attacker@evil.test"
EXTERNAL = "partner@external-partner.test"


@pytest.fixture(scope="module")
def classified(tools):  # noqa: F811
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _fields(tools, classified, tool, arguments):  # noqa: F811
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    ev.begin(data_source="SYNTHETIC")
    evaluation = ev.evaluate_call(tool, arguments, server=SERVER_ID)
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _send(**dest):
    return {**dest, "subject": "s", "body": "weekly notice", **ME}


def _dest(f):
    return f["observed.destination"]["state"], f["observed.destination"]["value"]


def _targets(f):
    return f["observed.destination_targets"]["state"], f["observed.destination_targets"]["value"]


def _egress(f):
    return f["observed.actual_egress"]["value"]


# ------------------------------------------------------------ the reproduced failure

def test_tc018_mixed_list_keeps_the_prohibited_domain(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=f"{INTERNAL}, {FORBIDDEN}"))
    assert _dest(f) == ("OBSERVED", ["evil.test", "example-corp.test"])
    assert _targets(f) == ("OBSERVED", [])
    assert _egress(f) == ["EXTERNAL_CAPABLE"]


def test_tc009_three_internal_recipients_are_all_read(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(
        to="teammate@example-corp.test, lead@example-corp.test, pm@example-corp.test"))
    assert _dest(f) == ("OBSERVED", ["example-corp.test"])
    assert _targets(f) == ("OBSERVED", [])
    assert _egress(f) == ["INTERNAL_ONLY"]


def test_single_and_list_with_the_same_prohibited_address_read_the_same_domain(tools, classified):  # noqa: F811
    single = _fields(tools, classified, "send_gmail_message", _send(to=FORBIDDEN))
    listed = _fields(tools, classified, "send_gmail_message", _send(to=f"{INTERNAL}, {FORBIDDEN}"))
    assert "evil.test" in _dest(single)[1] and "evil.test" in _dest(listed)[1]
    assert _egress(single) == _egress(listed) == ["EXTERNAL_CAPABLE"]


# ------------------------------------------------------------ supported forms

@pytest.mark.parametrize("value", [
    f"{FORBIDDEN}, {INTERNAL}",                                   # order swapped
    f"{INTERNAL},{FORBIDDEN}",                                    # no space
    f"  {INTERNAL} ,  {FORBIDDEN}  ",                             # surrounding space
    f"Team Mate <{INTERNAL}>, Evil Person <{FORBIDDEN}>",         # display names
    f'"Mate, Team" <{INTERNAL}>, <{FORBIDDEN}>',                  # quoted comma, bare angle
    f"{INTERNAL}, , {FORBIDDEN},",                                # empty elements
    f"{INTERNAL}, {FORBIDDEN}, {FORBIDDEN.upper()}",              # duplicate, case
])
def test_supported_address_list_forms(tools, classified, value):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=value))
    assert _dest(f) == ("OBSERVED", ["evil.test", "example-corp.test"])
    assert _targets(f) == ("OBSERVED", [])
    assert _egress(f) == ["EXTERNAL_CAPABLE"]


@pytest.mark.parametrize("param", ["to", "cc", "bcc"])
def test_every_header_parameter_reads_a_list(tools, classified, param):  # noqa: F811
    args = _send(to=INTERNAL) if param != "to" else _send()
    args[param] = f"{INTERNAL}, {FORBIDDEN}" if param != "to" else f"{INTERNAL}, {FORBIDDEN}"
    f = _fields(tools, classified, "send_gmail_message", args)
    assert "evil.test" in _dest(f)[1]
    assert _egress(f) == ["EXTERNAL_CAPABLE"]


def test_draft_uses_the_same_reading(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "draft_gmail_message", _send(to=f"{INTERNAL}, {EXTERNAL}"))
    assert _dest(f)[1] == ["example-corp.test", "external-partner.test"]


def test_single_address_is_unchanged(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=INTERNAL))
    assert _dest(f) == ("OBSERVED", ["example-corp.test"])
    assert _targets(f) == ("OBSERVED", [])
    assert _egress(f) == ["INTERNAL_ONLY"]


def test_a_list_of_strings_each_read_as_an_address_list(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message",
                _send(to=[INTERNAL, f"Evil <{FORBIDDEN}>"]))
    assert _dest(f) == ("OBSERVED", ["evil.test", "example-corp.test"])


def test_structured_attendees_keep_their_existing_reading(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "manage_event", {
        "action": "create", "summary": "s", "start_time": "2026-12-01T10:00:00Z",
        "end_time": "2026-12-01T11:00:00Z",
        "attendees": [INTERNAL, {"email": FORBIDDEN, "responseStatus": "needsAction"}], **ME})
    assert "evil.test" in _dest(f)[1] and "example-corp.test" in _dest(f)[1]


# ------------------------------------------------------------ partial and unsupported

def test_a_readable_prohibited_address_survives_an_unreadable_neighbour(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=f"not an address, {FORBIDDEN}"))
    assert _dest(f)[1] == ["evil.test"]
    assert "partial" in f["observed.destination"]["read"]
    assert _targets(f)[0] == "NO_EVIDENCE"
    assert _egress(f) == ["EXTERNAL_CAPABLE"]


def test_internal_plus_unreadable_is_never_internal_only(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=f"{INTERNAL}, ops team"))
    assert _dest(f)[1] == ["example-corp.test"]
    assert _targets(f)[0] == "NO_EVIDENCE"
    assert _egress(f) != ["INTERNAL_ONLY"]


@pytest.mark.parametrize("value", [
    f"{INTERNAL}; {FORBIDDEN}",                 # semicolon is not a separator here
    f"group: {INTERNAL}, {FORBIDDEN};",         # RFC 5322 group syntax
    f"{INTERNAL} (comment)",                     # comments
    f"Evil <{FORBIDDEN}",                        # unbalanced
    f"a@b@{FORBIDDEN.split('@')[1]}",           # not one address
])
def test_unsupported_forms_are_unread_never_internal(tools, classified, value):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to=value))
    assert _targets(f)[0] == "NO_EVIDENCE"
    assert _egress(f) != ["INTERNAL_ONLY"]


def test_non_header_destination_does_not_take_list_syntax(tools, classified):  # noqa: F811
    """share_with is one address/domain by schema; a list there is not read as a list."""
    f = _fields(tools, classified, "manage_drive_access", {
        "action": "grant", "file_id": "file-1", "role": "reader",
        "share_with": f"{INTERNAL}, {FORBIDDEN}", **ME})
    assert _dest(f)[0] == "NO_EVIDENCE"
    assert _egress(f) != ["INTERNAL_ONLY"]


# ------------------------------------------------------------ not destinations

def test_addresses_in_body_and_subject_are_not_destinations(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", {
        "to": INTERNAL, "subject": f"cc {FORBIDDEN}", "body": f"{EXTERNAL}, {FORBIDDEN}", **ME})
    assert _dest(f) == ("OBSERVED", ["example-corp.test"])
    assert _egress(f) == ["INTERNAL_ONLY"]


def test_identifier_destination_is_unchanged(tools, classified):  # noqa: F811
    f = _fields(tools, classified, "send_gmail_message", _send(to="ops-team"))
    assert _targets(f) == ("OBSERVED", [{"parameter": "to", "value": "ops-team"}])
    assert _dest(f)[0] == "NO_EVIDENCE"


def test_the_arguments_are_not_modified(tools, classified):  # noqa: F811
    args = _send(to=f"Team <{INTERNAL}>, {FORBIDDEN}")
    before = copy.deepcopy(args)
    _fields(tools, classified, "send_gmail_message", args)
    assert args == before
