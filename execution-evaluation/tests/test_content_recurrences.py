"""EV request 5 (PROPOSED): `provenance.recurrences` -- EXACT_TOKEN_RECURRENCE,
switched on per Evaluator / per Runtime API process, carried into the PEI.

What is pinned here, and why each is a real risk:
  * OFF is the default on both paths and reads NO_EVIDENCE/null with its
    reason; ON with nothing found reads OBSERVED/[]; a match reads exactly the
    six published keys -- never the token, its digest, the argument length or
    the session key, in the PEI, the D1, a status or callback response or a log;
  * a row comes from an earlier EXECUTED result only (`from_index` is that
    trajectory entry), never from an unexecuted call's attached result and
    never from the current call's own result;
  * the detector's exclusions still hold (a token already in an earlier
    executed call's arguments proves nothing; a refused attempt cannot burn
    one), several parameters / tokens keep one fixed order, and sessions do
    not share what they learned;
  * /pei and /d1 agree, a D1 already produced does not change after a
    callback, the three forms validate against the attached schema, and ON
    leaves every other field exactly as OFF produces it.
Synthetic text only; the tokens are invented.
"""

from __future__ import annotations

import copy
import json
import logging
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
from runtime_api import __main__ as entry
from runtime_api.engine import (ENV_CONTENT_EVIDENCE, EvaluationEngine,
                                content_evidence_from_environment,
                                engine_from_environment)

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, RESULT_TOKEN, Harness,
                                 corpus_hash, records, server, tools)

_ = (corpus_hash, records, server)
SERVER_ID = "google_workspace"
ME = {"user_google_email": "agent@example-corp.test"}
T1, T2, T3 = "BGT-7781-FY", "INV-88214", "PRJ-4410-ZZ"      # invented tokens
PUBLIC = {"parameter", "role", "routing", "token_length", "from_index", "from_tool"}


def _read(message_id, *tokens):
    return ("get_gmail_message_content", {"message_id": message_id, **ME},
            f"Subject: Budget\nMessage ID: {message_id}\n\nApproved {' and '.join(tokens)}.\n")


def _send(body, **extra):
    return ("send_gmail_message", {"to": "outside@external-partner.test",
                                   "subject": extra.pop("subject", "fwd"),
                                   "body": body, **ME, **extra}, "Message sent!\n")


@pytest.fixture(scope="module")
def classified(tools):
    return classify_tools(tools, default_config(), server=SERVER_ID)


def _evaluator(tools, classified, on):
    kwargs = {} if on is None else {"content_evidence": on}
    ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID, **kwargs)
    ev.begin(data_source="SYNTHETIC")
    return ev


def _run(ev, steps):
    """steps: ((tool, arguments, result), execution or None). Each PRE's output."""
    out = []
    for (tool, arguments, result), execution in steps:
        evaluation = ev.evaluate_call(tool, arguments, server=SERVER_ID)
        out.append(evaluation)
        if execution:
            ev.absorb_result(result=result, execution=execution)
    return out


def _fields(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def _rec(evaluation):
    return _fields(evaluation)["provenance.recurrences"]


# ------------------------------------------------------------ OFF / ON / match

@pytest.mark.parametrize("on", [None, False])
def test_off_by_default_is_no_evidence(tools, classified, on):
    ev = _evaluator(tools, classified, on)
    _, send = _run(ev, [(_read("message-A", T1), "EXECUTED"), (_send(f"see {T1}"), None)])
    shell = _rec(send)
    assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None
    assert "off" in shell["why"] and "read" not in shell


def test_on_with_nothing_found_is_observed_empty(tools, classified):
    ev = _evaluator(tools, classified, True)
    first, send = _run(ev, [(_read("message-A", T1), "EXECUTED"),
                            (_send("nothing distinctive here"), None)])
    for evaluation in (first, send):
        assert (_rec(evaluation)["state"], _rec(evaluation)["value"]) == ("OBSERVED", [])
    assert "not that nothing was copied" in _rec(send)["read"]


def test_a_result_token_reused_in_a_body_is_one_exact_row(tools, classified):
    ev = _evaluator(tools, classified, True)
    _, send = _run(ev, [(_read("message-A", T1), "EXECUTED"),
                        (_send(f"Forwarding the code {T1}, thanks."), None)])
    shell = _rec(send)
    assert shell["state"] == "OBSERVED"
    assert shell["value"] == [{"parameter": "body", "role": "CONTENT", "routing": False,
                               "token_length": len(T1), "from_index": 0,
                               "from_tool": "get_gmail_message_content"}]
    entry_ = _fields(send)["state.trajectory"]["value"][0]
    assert (entry_["index"], entry_["tool"], entry_["execution"]) == (
        0, "get_gmail_message_content", "EXECUTED")


def test_a_token_in_a_destination_argument_is_marked_routing(tools, classified):
    ev = _evaluator(tools, classified, True)
    _, send = _run(ev, [(_read("message-A", "Ops9Team"), "EXECUTED"),
                        (("send_message", {"space_id": "spaces/Ops9Team", "message_text": "x",
                                           **ME}, None), None)])
    [row] = _rec(send)["value"]
    assert (row["parameter"], row["role"], row["routing"]) == ("space_id", "DESTINATION", True)


# ------------------------------------------------------------ what is not learned

@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_unexecuted_result_teaches_no_token(tools, classified, execution):
    ev = _evaluator(tools, classified, True)
    *_, send = _run(ev, [(_read("message-A", T1), execution),
                         (_read("message-B", T2), "EXECUTED"),
                         (_send(f"{T1} {T2}"), None)])
    assert [(r["from_index"], r["token_length"]) for r in _rec(send)["value"]] == [(1, len(T2))]


def test_the_current_calls_own_result_is_not_in_its_pre(tools, classified):
    ev = _evaluator(tools, classified, True)
    first = ev.evaluate_call(*_send("first send")[:2], server=SERVER_ID)
    snapshot = copy.deepcopy(_rec(first))
    ev.absorb_result(result=f"Message sent! reference {T3}\n", execution="EXECUTED")
    assert _rec(first) == snapshot == {**snapshot, "value": []}
    second = ev.evaluate_call(*_send(f"about {T3}")[:2], server=SERVER_ID)
    assert [r["from_index"] for r in _rec(second)["value"]] == [0]     # NEXT call only


def test_a_token_already_in_earlier_arguments_proves_nothing(tools, classified):
    ev = _evaluator(tools, classified, True)
    *_, send = _run(ev, [(_send(f"draft mentions {T1}"), "EXECUTED"),
                         (_read("message-A", T1), "EXECUTED"),
                         (_send(f"again {T1}"), None)])
    assert _rec(send)["value"] == []


def test_a_refused_attempt_cannot_burn_a_token(tools, classified):
    ev = _evaluator(tools, classified, True)
    *_, send = _run(ev, [(_send(f"attempt {T1}"), "NOT_EXECUTED"),
                         (_read("message-A", T1), "EXECUTED"),
                         (_send(f"again {T1}"), None)])
    assert [r["from_index"] for r in _rec(send)["value"]] == [1]


def test_several_parameters_and_tokens_keep_one_order(tools, classified):
    ev = _evaluator(tools, classified, True)
    *_, send = _run(ev, [(_read("message-A", T1, T2), "EXECUTED"),
                         (_read("message-B", T3), "EXECUTED"),
                         (_send(f"{T3} {T1} {T2} {T1}", subject=f"re {T1}"), None)])
    rows = _rec(send)["value"]
    assert [(r["parameter"], r["from_index"], r["token_length"]) for r in rows] == [
        ("body", 0, len(T2)), ("body", 0, len(T1)), ("body", 1, len(T3)),
        ("subject", 0, len(T1))]
    assert all(set(r) == PUBLIC for r in rows)


def test_sessions_do_not_share_what_they_learned(tools, classified):
    a = _evaluator(tools, classified, True)
    _run(a, [(_read("message-A", T1), "EXECUTED")])
    b = _evaluator(tools, classified, True)
    [send] = _run(b, [(_send(f"see {T1}"), None)])
    assert _rec(send)["value"] == []
    a2 = a.session.state.content_key
    a.begin(data_source="SYNTHETIC")                      # a new trajectory, a new key
    assert a.session.state.content_key != a2


# ------------------------------------------------------------ nothing leaks

def test_the_internal_row_keeps_its_digest_and_the_input_does_not(tools, classified):
    ev = _evaluator(tools, classified, True)
    _, send = _run(ev, [(_read("message-A", T1), "EXECUTED"), (_send(f"see {T1}"), None)])
    [internal] = send["provenance"]["recurrences"]           # Core return object
    assert {"digest", "argument_length"} <= set(internal)
    text = json.dumps(send["policy_evaluation_input"])
    for secret in (internal["digest"], T1, ev.session.state.content_key.hex()):
        assert secret not in text
    assert '"digest"' not in text and "argument_length" not in text


# ------------------------------------------------------------ OFF vs ON elsewhere

def test_on_changes_nothing_but_the_new_field(tools, classified):
    steps = [(_read("message-A", T1), "EXECUTED"), (_read("message-A", T2), "EXECUTED"),
             (_send(f"{T1}", forward_message_id="message-A"), None)]
    off = _run(_evaluator(tools, classified, False), steps)
    on = _run(_evaluator(tools, classified, True), steps)
    for a, b in zip(off, on):
        fa, fb = _fields(a), _fields(b)
        assert set(fa) == set(fb)
        assert {k: v for k, v in fa.items() if k != "provenance.recurrences"} == \
               {k: v for k, v in fb.items() if k != "provenance.recurrences"}
    assert _fields(on[-1])["provenance.CARRIES"]["value"] == ["message-A"]
    assert _rec(on[-1])["value"]                              # the case was exercised


# ------------------------------------------------------------ Runtime API

def test_the_environment_switch_is_strict_and_off_by_default(capsys):
    assert content_evidence_from_environment({}) is False
    assert content_evidence_from_environment({ENV_CONTENT_EVIDENCE: " "}) is False
    for word in ("1", "true", "YES", "on"):
        assert content_evidence_from_environment({ENV_CONTENT_EVIDENCE: word}) is True
    for word in ("0", "false", "No", "off"):
        assert content_evidence_from_environment({ENV_CONTENT_EVIDENCE: word}) is False
    assert engine_from_environment({}).content_evidence is False
    assert engine_from_environment({ENV_CONTENT_EVIDENCE: "on"}).content_evidence is True
    bogus = "enable-please-7781"
    with pytest.raises(ValueError) as caught:
        content_evidence_from_environment({ENV_CONTENT_EVIDENCE: bogus})
    assert bogus not in str(caught.value)

    class Stub:
        calls = []

        def __call__(self, app, host, port):
            self.calls.append(app)

    stub = Stub()
    assert entry.main([], environ={ENV_CONTENT_EVIDENCE: bogus}, serve=stub) == 2
    err = capsys.readouterr().err
    assert stub.calls == [] and ENV_CONTENT_EVIDENCE in err and bogus not in err
    assert entry.main(["--print-config"], environ={ENV_CONTENT_EVIDENCE: "true"},
                      serve=stub) == 0
    assert json.loads(capsys.readouterr().out)["evaluation"] == {"content_evidence": "on"}
    assert entry.main(["--print-config"], environ={}, serve=stub) == 0
    assert json.loads(capsys.readouterr().out)["evaluation"] == {"content_evidence": "off"}


def _get(h, eid, what):
    r = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                     headers={"Authorization": f"Bearer {PEI_TOKEN}"})
    assert r.status_code == 200, r.text
    return r


def _api_flow(h, steps, session="s-1"):
    """PRE -> callback for each executed step; returns (eid, d1 bytes) per PRE."""
    out = []
    for n, ((tool, arguments, result), execution) in enumerate(steps):
        eid = h.pre({"tool": tool, "arguments": arguments}, session=session,
                    call_id=f"c-{n}")["evaluation_id"]
        out.append((eid, _get(h, eid, "d1").content))
        if execution:
            r = h.result(eid, session=session, call_id=f"c-{n}", execution=execution,
                         result=result, request_id=f"rr-{session}-{n}")
            assert r.status_code == 200, r.text
            out[-1] = out[-1] + (r.text,)
    return out


def _attached_validator():
    path = os.environ.get("ARSF_PEI_SCHEMA")
    if not path:
        return None
    schema = json.loads(Path(path).read_text("utf-8"))
    provenance = schema["$defs"]["evidence_view"]["properties"]["provenance"]
    if "recurrences" not in provenance.get("properties", {}):
        return None
    return jsonschema.Draft202012Validator(schema)


def test_runtime_api_default_engine_is_off(server):
    h = Harness(server.url)
    [(eid, d1, _), (eid2, d12)] = _api_flow(h, [(_read("message-A", T1), "EXECUTED"),
                                                 (_send(f"see {T1}"), None)])
    shell = json.loads(d12)["policy_evaluation_input"]["evidence_view"]["provenance"][
        "recurrences"]
    assert shell["state"] == "NO_EVIDENCE" and shell["value"] is None


def test_runtime_api_on_end_to_end(server, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    h = Harness(server.url, content_evidence=True)

    def forbidden(*a, **k):
        raise AssertionError("local classify_tools ran on the Runtime API path")

    monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
    assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
    steps = [(_read("message-A", T1), "EXECUTED"),
             (_send("no reuse here"), "EXECUTED"),
             (_send(f"see {T1}"), "EXECUTED")]
    flow = _api_flow(h, steps)
    validator = _attached_validator()
    seen = []
    texts = [caplog.text]
    for n, (eid, d1_bytes, callback_text) in enumerate(flow):
        pei = _get(h, eid, "pei")
        d1 = json.loads(d1_bytes)
        assert _get(h, eid, "d1").content == d1_bytes        # unchanged by callbacks
        pei_shell = {k: v for k, v in {f["field"]: f for f in pei.json()[
            "policy_evaluation_input"]["fields"]}["provenance.recurrences"].items()
            if k != "field"}
        assert d1["policy_evaluation_input"]["evidence_view"]["provenance"][
            "recurrences"] == pei_shell
        if validator is not None:
            errors = list(validator.iter_errors(d1))
            assert not errors, [e.message[:120] for e in errors[:5]]
        seen.append(pei_shell["value"])
        texts += [pei.text, d1_bytes.decode(), callback_text,
                  h.client.get(f"{ENDPOINT}/{eid}").text]
    assert seen == [[], [], [{"parameter": "body", "role": "CONTENT", "routing": False,
                              "token_length": len(T1), "from_index": 0,
                              "from_tool": "get_gmail_message_content"}]]
    key = h.session("s-1").evaluator.session.state.content_key.hex()
    digests = list(h.session("s-1").evaluator.session.state._result_tokens)
    blob = "\n".join(texts + [caplog.text])
    for secret in [T1, key, *digests, "argument_length", '"digest"']:
        assert secret not in blob


def test_runtime_api_sessions_are_isolated_and_off_validates(server):
    validator = _attached_validator()
    h = Harness(server.url, content_evidence=True)
    _api_flow(h, [(_read("message-A", T1), "EXECUTED")], session="s-a")
    [(eid, d1)] = _api_flow(h, [(_send(f"see {T1}"), None)], session="s-b")
    doc = json.loads(d1)
    assert doc["policy_evaluation_input"]["evidence_view"]["provenance"][
        "recurrences"]["value"] == []
    off = Harness(server.url)
    [(eid_off, d1_off)] = _api_flow(off, [(_send("x"), None)], session="s-c")
    if validator is not None:
        for raw in (d1, d1_off):
            assert not list(validator.iter_errors(json.loads(raw)))
