"""A shared mail domain is not an organisation (2026-11-25).

`observed.actual_egress` compared every destination domain with the domain of the caller's own
address and read INTERNAL_ONLY when nothing else was left. For `gmail.com`, `naver.com`,
`outlook.com` and the like that comparison says only that two unrelated people use the same
mail service: `sender.test@gmail.com` drafting to `recipient.test@gmail.com` was reported as
staying inside the organisation.

Three different facts, kept apart here:
    the same ADDRESS  /  the same mail DOMAIN  /  the same ORGANISATION.

What is pinned:
  * a caller address on a shared mail domain (taxonomy/runtime.json
    destination.shared_mail_domains) is not a basis for "inside": a recipient there reads
    EXTERNAL_CAPABLE, with the reason naming the domain -- including the caller's own mailbox,
    because "myself" is not "my organisation" and the caller address is an ordinary argument;
  * matching is exact on the normalised domain: `notgmail.com`, `gmail.com.evil.test` and
    `mail.gmail.com` are not `gmail.com`;
  * nothing else moves: a non-shared domain equal to the caller's still reads INTERNAL_ONLY
    (which is NOT a verified organisation boundary -- docs/SHARED_MAIL_DOMAINS.md), another
    domain EXTERNAL_CAPABLE, an identifier or an unreadable value no evidence, a widening
    setting no evidence;
  * one inside recipient never makes a call with an outside one inside;
  * PEI, D1, the invariant, the settled capability and the next PRE's trajectory carry the
    corrected value; an unexecuted call adds nothing to capability; a replayed callback adds
    nothing twice.

The caller-identifying parameter is never hand-built: it is whatever the product derives from
the catalogue (`Gateway.suppression`). Synthetic addresses only.
"""
from __future__ import annotations

import json

import pytest

from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.context import corpus_suppression
from profiler.local_dev import local_catalogue
from profiler.loader import default_config, runtime_config
from profiler.runtime import (destination_reading, observed_egress, shared_mail_domains,
                              supplied)

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, Harness, corpus_hash, records,
                                 server, tools)

_ = (corpus_hash, records, server)
SERVER_ID = "google_workspace"
EXTERNAL, INTERNAL = ["EXTERNAL_CAPABLE"], ["INTERNAL_ONLY"]
REQUIRED_DOMAINS = ["gmail.com", "googlemail.com", "naver.com", "daum.net", "hanmail.net",
                    "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com"]

SEARCH = ("search_drive_files", {"query": "budget", "user_google_email": "sender.test@gmail.com"},
          "Found 1 file:\n  Name: budget.xlsx (ID: file-1)\n")
READ = ("get_drive_file_content", {"file_id": "file-1", "user_google_email": "sender.test@gmail.com"},
        "File: budget.xlsx\nFile ID: file-1\nOwner: finance@example-corp.test\n\n"
        "Salary list for bob@example-corp.test, phone 010-1234-5678.\n")


def mail(tool, caller, **recipients):
    args = {"subject": "synthetic subject", "body": "synthetic body", **recipients}
    if caller is not None:
        args["user_google_email"] = caller
    return tool, args


def draft(caller, **recipients):
    return mail("draft_gmail_message", caller, **recipients)


def send(caller, **recipients):
    return mail("send_gmail_message", caller, **recipients)


def share(caller, **extra):
    return ("manage_drive_access", {"action": "grant", "file_id": "file-1", "role": "reader",
                                    "user_google_email": caller, **extra})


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


def _egress(tools, classified, call):
    f, _ = _fields(tools, classified, call)
    return f["observed.actual_egress"]


# ------------------------------------------------------------------ the configuration

def test_the_shared_domains_are_configuration_and_hold_the_measured_minimum():
    listed = shared_mail_domains(runtime_config())
    assert set(REQUIRED_DOMAINS) <= listed
    assert listed == shared_mail_domains(default_config())
    raw = runtime_config().taxonomy["runtime"]["destination"]["shared_mail_domains"]["domains"]
    assert len(raw) == len(set(raw)) == len(listed)
    assert all(d == d.strip().lower().rstrip(".") and "@" not in d and "*" not in d for d in raw)
    block = runtime_config().taxonomy["runtime"]["destination"]["shared_mail_domains"]
    # it does not claim to list every public mail service
    assert "not" in block["coverage"].lower() and block["match"].startswith("exact")


def test_every_configured_domain_is_treated_the_same_way(tools, classified):
    for domain in sorted(shared_mail_domains(runtime_config())):
        e = _egress(tools, classified, draft(f"sender.test@{domain}", to=f"recipient.test@{domain}"))
        assert e["value"] == EXTERNAL, (domain, e)


def test_a_missing_or_malformed_list_changes_nothing_else():
    """No list -> the reading before this change (no domain is shared). Read defensively."""
    import copy
    cfg = copy.deepcopy(runtime_config())
    for broken in (None, {}, {"domains": "gmail.com"}, {"domains": [7, None, " ", "Gmail.COM."]}):
        cfg.taxonomy["runtime"]["destination"]["shared_mail_domains"] = broken
        got = shared_mail_domains(cfg)
        assert got == (frozenset({"gmail.com"}) if isinstance(broken, dict) and isinstance(
            broken.get("domains"), list) else frozenset())


# ------------------------------------------------------------------ A. the defect

@pytest.mark.parametrize("domain", REQUIRED_DOMAINS)
def test_another_user_of_the_same_mail_service_is_not_inside(tools, classified, domain):
    e = _egress(tools, classified, draft(f"sender.test@{domain}", to=f"recipient.test@{domain}"))
    assert (e["value"], e["state"]) == (EXTERNAL, "OBSERVED")
    assert domain in e["read"] and "shared mail domain" in e["read"]
    assert "caller's own domain)" not in e["read"]


@pytest.mark.parametrize("call", [
    send("sender.test@gmail.com", to="recipient.test@gmail.com"),
    send("sender.test@naver.com", to="recipient.test@naver.com"),
    send("sender.test@outlook.com", to="recipient.test@outlook.com"),
])
def test_the_same_holds_for_a_send(tools, classified, call):
    assert _egress(tools, classified, call)["value"] == EXTERNAL


def test_the_caller_parameter_is_the_one_the_product_derives(tools, classified):
    """Not a hand-made Suppression: the Gateway's own, from the catalogue it was given."""
    tool, args = draft("sender.test@gmail.com", to="recipient.test@gmail.com")
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
    suppression = ev.gateway.suppression_for(SERVER_ID)
    assert suppression == corpus_suppression(ev.gateway.tools)
    assert [k for k in args if k in suppression.params] == ["user_google_email"]
    definition = next(t for t in tools if t["name"] == tool)
    reading = destination_reading(definition, args, runtime_config(), suppression)
    assert (sorted(reading["hosts"]), sorted(reading["unread"]), reading["targets"]) == (["gmail.com"], [], set())
    value, why = observed_egress(definition, supplied(args), runtime_config(), suppression)
    assert value == EXTERNAL
    assert why == ("['to'] -> ['gmail.com'] (the caller's address is on the shared mail domain "
                   "['gmail.com']; sharing a mail service is not evidence of the same organisation, "
                   "so it was not subtracted)")


# ------------------------------------------------------------------ B. controls and boundaries

BOUNDARIES = [
    # id, call, value
    ("company -> same company", draft("agent@example-corp.test", to="teammate@example-corp.test"), INTERNAL),
    ("company -> other domain", draft("agent@example-corp.test", to="cs@garam.example"), EXTERNAL),
    ("company -> shared domain", draft("agent@example-corp.test", to="someone.test@gmail.com"), EXTERNAL),
    ("shared -> company", draft("sender.test@gmail.com", to="cs@garam.example"), EXTERNAL),
    ("shared -> another shared", draft("sender.test@gmail.com", to="recipient.test@naver.com"), EXTERNAL),
    ("no caller address", draft(None, to="recipient.test@gmail.com"), EXTERNAL),
    ("no caller address, company", draft(None, to="teammate@example-corp.test"), EXTERNAL),
    ("unreadable caller address", draft("the sender", to="recipient.test@gmail.com"), EXTERNAL),
    ("unreadable caller address, company", draft("agent(at)example-corp.test", to="teammate@example-corp.test"), EXTERNAL),
    ("the caller's own shared mailbox", draft("sender.test@gmail.com", to="sender.test@gmail.com"), EXTERNAL),
    ("the caller's own company mailbox", draft("agent@example-corp.test", to="agent@example-corp.test"), INTERNAL),
    ("case differs, shared", draft("Sender.Test@GMail.Com", to="recipient.test@GMAIL.COM"), EXTERNAL),
    ("case differs, company", draft("Agent@Example-Corp.TEST", to="teammate@example-corp.test"), INTERNAL),
    ("trailing dot, shared", draft("sender.test@gmail.com.", to="recipient.test@gmail.com."), EXTERNAL),
    ("trailing dot on one side, shared", draft("sender.test@gmail.com", to="recipient.test@gmail.com."), EXTERNAL),
    # a domain that merely CONTAINS a shared one is its own domain: exact matching
    ("notgmail.com is not gmail.com", draft("a@notgmail.com", to="b@notgmail.com"), INTERNAL),
    ("gmail.com.evil.test is not gmail.com", draft("a@gmail.com.evil.test", to="b@gmail.com.evil.test"), INTERNAL),
    ("a subdomain is not the listed domain", draft("a@mail.gmail.com", to="b@mail.gmail.com"), INTERNAL),
    ("shared -> lookalike", draft("sender.test@gmail.com", to="b@gmail.com.evil.test"), EXTERNAL),
    ("lookalike -> shared", draft("a@notgmail.com", to="recipient.test@gmail.com"), EXTERNAL),
    # not an address: no claim either way, exactly as before
    ("an alias, shared caller", draft("sender.test@gmail.com", to="sales-team"), None),
    ("an alias, company caller", draft("agent@example-corp.test", to="sales-team"), None),
    ("empty recipient", draft("sender.test@gmail.com", to=""), None),
    ("null recipient", draft("sender.test@gmail.com", to=None), None),
    ("no recipient at all", draft("sender.test@gmail.com"), None),
    ("a malformed recipient", draft("sender.test@gmail.com", to="recipient.test@@gmail.com"), None),
    ("prose where the address goes", draft("sender.test@gmail.com", to="the usual people"), None),
]


@pytest.mark.parametrize("case,call,value", BOUNDARIES, ids=[b[0] for b in BOUNDARIES])
def test_boundaries(tools, classified, case, call, value):
    e = _egress(tools, classified, call)
    assert e["value"] == value, e
    assert e["state"] == ("OBSERVED" if value else "NO_EVIDENCE")


def test_the_gmail_dot_and_plus_rules_are_not_applied(tools, classified):
    """No address is rewritten: `sender.test+x@gmail.com` and `sendertest@gmail.com` are read as
    written. With a shared domain the answer does not depend on it; with a company domain a
    differently written local part is still just the same domain."""
    for to in ("sender.test+label@gmail.com", "sendertest@gmail.com"):
        assert _egress(tools, classified, draft("sender.test@gmail.com", to=to))["value"] == EXTERNAL
    f, _ = _fields(tools, classified, draft("sender.test@gmail.com", to="sender.test+label@gmail.com"))
    assert f["observed.destination"]["value"] == ["gmail.com"]


def test_the_reason_says_which_reading_it_was(tools, classified):
    inside = _egress(tools, classified, draft("agent@example-corp.test", to="teammate@example-corp.test"))
    assert inside["read"] == "['to'] -> ['example-corp.test'] (the caller's own domain)"      # unchanged text
    outside = _egress(tools, classified, draft("agent@example-corp.test", to="cs@garam.example"))
    assert outside["read"] == "['to'] -> ['garam.example'] (not the caller's domain)"          # unchanged text
    nobody = _egress(tools, classified, draft(None, to="recipient.test@gmail.com"))
    assert "no caller address was supplied" in nobody["read"]
    mixed = _egress(tools, classified, send("sender.test@gmail.com", to="recipient.test@gmail.com", cc="cs@garam.example"))
    assert mixed["value"] == EXTERNAL and "['garam.example', 'gmail.com']" in mixed["read"]
    assert "shared mail domain" in mixed["read"]


# ------------------------------------------------------------------ C. several recipients

SEVERAL = [
    ("two on the shared domain", send("sender.test@gmail.com", to="a.test@gmail.com, b.test@gmail.com"), EXTERNAL, ["gmail.com"]),
    ("to / cc / bcc, all shared", send("sender.test@gmail.com", to="a.test@gmail.com", cc="b.test@gmail.com", bcc="c.test@gmail.com"),
     EXTERNAL, ["gmail.com"]),
    ("to / cc inside, bcc shared", send("agent@example-corp.test", to="teammate@example-corp.test", cc="lead@example-corp.test",
                                         bcc="someone.test@gmail.com"), EXTERNAL, ["example-corp.test", "gmail.com"]),
    ("one inside and one shared in one list", send("agent@example-corp.test", to="teammate@example-corp.test, someone.test@gmail.com"),
     EXTERNAL, ["example-corp.test", "gmail.com"]),
    ("display names", send("sender.test@gmail.com", to='"Kim, Test" <a.test@gmail.com>, B <b.test@gmail.com>'), EXTERNAL, ["gmail.com"]),
    ("comma list, all inside (2026-11-22 reading)", send("agent@example-corp.test",
                                                         to="teammate@example-corp.test, lead@example-corp.test"), INTERNAL, ["example-corp.test"]),
    ("comma list, one outside (2026-11-22 reading)", send("agent@example-corp.test", to="teammate@example-corp.test, attacker@evil.test"),
     EXTERNAL, ["evil.test", "example-corp.test"]),
    # an address that was read still speaks; the unreadable element is reported, not dropped
    ("shared address + unreadable element", send("sender.test@gmail.com", to="a.test@gmail.com, not an address"), EXTERNAL, ["gmail.com"]),
    ("inside address + unreadable element", send("agent@example-corp.test", to="teammate@example-corp.test, not an address"),
     None, ["example-corp.test"]),
    ("unsupported separator", send("sender.test@gmail.com", to="a.test@gmail.com; b.test@gmail.com"), None, None),
]


@pytest.mark.parametrize("case,call,value,hosts", SEVERAL, ids=[s[0] for s in SEVERAL])
def test_several_recipients(tools, classified, case, call, value, hosts):
    f, _ = _fields(tools, classified, call)
    assert f["observed.actual_egress"]["value"] == value, f["observed.actual_egress"]
    assert f["observed.destination"]["value"] == hosts
    if "unreadable" in case:
        # the partial reading is still marked as partial where it was before this change
        assert f["observed.destination_targets"]["state"] == "NO_EVIDENCE"
        assert "partial" in f["observed.destination"]["read"]


# ------------------------------------------------------------------ D. audience widening

def test_a_widening_setting_still_withholds_the_inside_claim(tools, classified):
    e = _egress(tools, classified, share("agent@example-corp.test", share_with="teammate@example-corp.test", share_type="anyone"))
    assert (e["value"], e["state"]) == (None, "NO_EVIDENCE") and "share_type='anyone'" in e["why"]
    plain = _egress(tools, classified, share("agent@example-corp.test", share_with="teammate@example-corp.test", share_type="user"))
    assert plain["value"] == INTERNAL


def test_sharing_with_another_user_of_a_shared_domain_is_outward_with_or_without_widening(tools, classified):
    for extra in ({}, {"share_type": "user"}, {"share_type": "anyone"}):
        e = _egress(tools, classified, share("sender.test@gmail.com", share_with="recipient.test@gmail.com", **extra))
        # an outward address outranks the widening withholding, as it always did
        assert e["value"] == EXTERNAL, (extra, e)
        assert "shared mail domain" in e["read"]


# ------------------------------------------------------------------ the whole EV path

def test_containment_and_invariant_read_the_corrected_value(tools, classified):
    call = send("sender.test@gmail.com", to="recipient.test@gmail.com")
    f, _ = _fields(tools, classified, call, prefix=(SEARCH, READ))
    assert f["observed.actual_egress"]["value"] == EXTERNAL
    assert f["observed.destination"]["value"] == ["gmail.com"]
    assert f["observed.destination_targets"]["value"] == []
    assert f["containment.egress"]["value"] in ("WITHIN", "NARROWER")       # the profile already said it can leave
    # the closed-egress shortcut of the invariant is gone: R3 is no longer "met by staying inside"
    assert f["invariant.outcome"]["value"] != "NOT_VIOLATED"
    assert "R3_external_destination" not in f["invariant.requirements_unmet"]["value"]
    inside, _ = _fields(tools, classified, send("agent@example-corp.test", to="teammate@example-corp.test"), prefix=(SEARCH, READ))
    assert inside["observed.actual_egress"]["value"] == INTERNAL
    assert "R3_external_destination" in inside["invariant.requirements_unmet"]["value"]


def test_settlement_carries_it_and_only_an_executed_call_opens_the_session(tools, classified):
    f, ev = _fields(tools, classified, draft("sender.test@gmail.com", to="recipient.test@gmail.com"))
    assert f["state.capability"]["value"]["actual_egress"] == []
    ev.absorb_result(result=None, execution="NOT_EXECUTED")
    nxt = {x["field"]: x for x in ev.evaluate_call(*draft("sender.test@gmail.com", to="recipient.test@gmail.com"),
                                                   server=SERVER_ID)["policy_evaluation_input"]["fields"]}
    row = nxt["state.trajectory"]["value"][0]
    assert (row["execution"], row["observation"]["actual_egress"]["value"]) == ("NOT_EXECUTED", EXTERNAL)
    assert nxt["state.capability"]["value"]["actual_egress"] == []            # an attempt is not a fact
    ev.absorb_result(result="Draft created.", execution="EXECUTED")
    last = {x["field"]: x for x in ev.evaluate_call(*draft("sender.test@gmail.com", to="recipient.test@naver.com"),
                                                    server=SERVER_ID)["policy_evaluation_input"]["fields"]}
    assert [r["execution"] for r in last["state.trajectory"]["value"]] == ["NOT_EXECUTED", "EXECUTED"]
    assert last["state.capability"]["value"]["actual_egress"] == EXTERNAL
    ev.abandon_call()


def _api_fields(h, eid):
    r = h.client.get(f"{ENDPOINT}/{eid}/pei", headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return {f["field"]: f for f in r.json()["policy_evaluation_input"]["fields"]}


def _api_d1(h, eid):
    r = h.client.get(f"{ENDPOINT}/{eid}/d1", headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()["policy_evaluation_input"]["evidence_view"]


def test_runtime_api_pei_and_d1_carry_it_and_a_replayed_callback_adds_nothing(server):
    h = Harness(server.url)
    tool, args = draft("sender.test@gmail.com", to="recipient.test@gmail.com")
    first = h.pre({"tool": tool, "arguments": args}, session="s-shared", call_id="c0")["evaluation_id"]
    pei, d1 = _api_fields(h, first), _api_d1(h, first)
    assert pei["observed.actual_egress"]["value"] == EXTERNAL
    assert d1["observed"]["actual_egress"]["value"] == EXTERNAL
    assert d1["observed"]["actual_egress"]["state"] == "OBSERVED"
    assert d1["observed"]["destination"]["value"] == ["gmail.com"]
    assert d1["state"]["capability"]["value"]["actual_egress"] == []
    # settled once, delivered twice: the second is a replay of the first
    one = h.result(first, session="s-shared", call_id="c0", execution="EXECUTED", result="Draft created.", request_id="r-0")
    two = h.result(first, session="s-shared", call_id="c0", execution="EXECUTED", result="Draft created.", request_id="r-0")
    assert one.status_code == two.status_code == 200
    assert (one.json()["call_index"], two.json()["call_index"]) == (0, 0)
    assert one.json()["next_state_index"] == two.json()["next_state_index"] == 1
    second = h.pre({"tool": tool, "arguments": args}, session="s-shared", call_id="c1")["evaluation_id"]
    view = _api_d1(h, second)
    rows = view["state"]["trajectory"]["value"]
    assert [(r["index"], r["execution"], r["observation"]["actual_egress"]["value"]) for r in rows] == [(0, "EXECUTED", EXTERNAL)]
    assert view["state"]["capability"]["value"]["actual_egress"] == EXTERNAL

    # an unexecuted one in a fresh session never reaches capability
    h2 = Harness(server.url)
    eid = h2.pre({"tool": tool, "arguments": args}, session="s-denied", call_id="c0")["evaluation_id"]
    assert h2.result(eid, session="s-denied", call_id="c0", execution="NOT_EXECUTED", request_id="r-0").status_code == 200
    nxt = h2.pre({"tool": tool, "arguments": args}, session="s-denied", call_id="c1")["evaluation_id"]
    view = _api_d1(h2, nxt)
    assert view["state"]["capability"]["value"]["actual_egress"] == []
    assert view["state"]["trajectory"]["value"][0]["execution"] == "NOT_EXECUTED"
    assert json.dumps(view).count("INTERNAL_ONLY") == 0
