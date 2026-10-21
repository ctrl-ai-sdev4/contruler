"""ARSF D1 -> Decision HTTP submission client (core/decision_submit).

ARSF side is the REAL Runtime API (in-process TestClient, mock Static Profile
Server, synthetic Gmail scenario). The Decision side here is a MOCK
(httpx.MockTransport, plus tiny local sockets for timeouts and refused
connections); the real Decision HTTP server is exercised by the separate
live check, not by these tests. A 202 ACK is a receipt: nothing here reads,
expects or produces a Decision.
"""

from __future__ import annotations

import hashlib
import json
import logging
import socket
import threading

import httpx
import pytest

from decision_submit import client as dc
from decision_submit.__main__ import main, run

from test_runtime_api_p3 import (ENDPOINT, PEI_TOKEN, RESULT_TOKEN, SCENARIO,
                                 SEARCH, Harness, corpus_hash, records, server,
                                 tools)

_ = (corpus_hash, records, server, tools)   # fixtures re-exported for pytest
SEND = SCENARIO["calls"][2]
DECISION_TOKEN = "decision-service-token-for-tests"
DECISION_URL = "http://127.0.0.1:8002"
ARSF_URL = "http://testserver"
SECRET_ARG = "counsel@example-corp.test"     # appears in the scenario's data


class FakeDecision:
    """A MOCK Decision HTTP server: records exactly what it received and
    answers with whatever the test sets."""

    def __init__(self, status=202, body=None, raw=None, exc=None):
        self.status, self.body, self.raw, self.exc = status, body, raw, exc
        self.requests: list[httpx.Request] = []

    def ack_for(self, d1: dict, **override) -> dict:
        p = d1["policy_evaluation_input"]
        ack = {"request_id": d1["request_id"], "evaluation_id": p["evaluation_id"],
               "session_id": p["session_id"], "call_id": p["call_id"],
               "status": "ACCEPTED"}
        ack.update(override)
        return ack

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        if self.raw is not None:
            return httpx.Response(self.status, content=self.raw)
        body = self.body(json.loads(request.content)) if callable(self.body) \
            else self.body
        return httpx.Response(self.status, json=body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def _error(code, ids=None, retryable=False):
    return {**(ids or dict.fromkeys(dc.CORRELATION_KEYS)),
            "error": {"code": code, "message": f"server text quoting "
                      f"{SECRET_ARG}", "retryable": retryable}}


@pytest.fixture()
def arsf(server):
    """A real ARSF Runtime API with one PEI_READY evaluation (send step)."""
    h = Harness(server.url)
    eid = h.pre(SEARCH, call_id="call-0")["evaluation_id"]
    assert h.result(eid, call_id="call-0", execution="EXECUTED",
                    result=SEARCH["result"]).status_code == 200
    eid = h.pre(SEND, call_id="call-1")["evaluation_id"]
    raw = h.client.get(f"{ENDPOINT}/{eid}/d1",
                       headers={"Authorization": f"Bearer {PEI_TOKEN}"}).content
    return h, eid, raw


def _run(h, eid, fake, **kw):
    return run(eid, arsf_url=ARSF_URL, arsf_token=PEI_TOKEN,
               decision_url=DECISION_URL, decision_token=DECISION_TOKEN,
               arsf_client=h.client, decision_client=fake.client(), **kw)


# ------------------------------------------------- the D1 travels unchanged

def test_d1_bytes_are_sent_exactly_and_ack_is_checked(arsf):
    h, eid, raw = arsf
    d1 = json.loads(raw)
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    code, summary = _run(h, eid, fake)
    assert code == 0
    sent = fake.requests[0]
    assert sent.method == "POST" and sent.url.path == "/v1/decisions/evaluate"
    assert sent.content == raw                    # byte for byte, not re-dumped
    assert sent.content != json.dumps(d1).encode()   # (re-dumping would differ)
    assert sent.headers["content-type"] == "application/json"
    assert sent.headers["authorization"] == f"Bearer {DECISION_TOKEN}"
    out = summary["decision_submission"]
    assert out["outcome"] == "ACCEPTED" and out["http_status"] == 202
    assert out["body_sha256"] == hashlib.sha256(raw).hexdigest()
    assert out["body_sha256"] == summary["arsf_d1"]["sha256"]
    assert out["correlation"] == {
        "request_id": d1["request_id"],
        **{k: d1["policy_evaluation_input"][k]
           for k in ("evaluation_id", "session_id", "call_id")}}
    assert "Not" in summary["note"] or "not" in summary["note"]
    # nothing Decision-like anywhere in what the client reports
    assert not {"decision", "verdict", "directive"} & set(json.dumps(summary)
                                                         .lower().split('"'))


def test_nothing_is_added_to_the_d1(arsf):
    h, eid, raw = arsf
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    _run(h, eid, fake)
    sent = json.loads(fake.requests[0].content)
    assert set(sent) == {"request_id", "policy_evaluation_input"}
    assert "subject" not in sent["policy_evaluation_input"]
    assert sent == json.loads(raw)


def test_the_original_pre_request_id_is_kept(arsf):
    h, eid, _ = arsf
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    _, summary = _run(h, eid, fake)
    assert summary["decision_submission"]["correlation"]["request_id"] == \
        "req-sess-1-call-1"                       # the PRE's own request_id


def test_arsf_state_is_untouched_by_a_submission(arsf):
    h, eid, raw = arsf
    before = h.status(eid)
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    _run(h, eid, fake)
    assert h.status(eid) == before and before["status"] == "PEI_READY"
    assert h.client.get(f"{ENDPOINT}/{eid}/d1", headers={
        "Authorization": f"Bearer {PEI_TOKEN}"}).content == raw


def test_a_resend_is_the_same_bytes(arsf):
    h, eid, raw = arsf
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    _run(h, eid, fake)
    _run(h, eid, fake)
    assert [r.content for r in fake.requests] == [raw, raw]


# ------------------------------------------------------------ the ACK

@pytest.mark.parametrize("override, problem", [
    ({"request_id": "req-other"}, "ids differ: request_id"),
    ({"evaluation_id": "eval-other"}, "ids differ: evaluation_id"),
    ({"session_id": "sess-other"}, "ids differ: session_id"),
    ({"call_id": "call-other"}, "ids differ: call_id"),
])
def test_an_ack_for_another_request_is_not_success(arsf, override, problem):
    h, eid, _ = arsf
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1, **override))
    code, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert code == 1
    assert out["outcome"] == "CORRELATION_MISMATCH" and out["problem"] == problem
    assert "other" not in json.dumps(summary)     # names only, never values


@pytest.mark.parametrize("status, body, raw, problem", [
    (202, None, b"not json", "ACK is not a JSON object"),
    (202, None, b"[1, 2]", "ACK is not a JSON object"),
    (202, "missing-status", None, "status is not ACCEPTED"),
    (202, "status-ALLOW", None, "status is not ACCEPTED"),
    (202, "with-decision", None, "ACK carries decision fields"),
    (200, "plain-ack", None, "2xx other than 202"),
    (202, None, b"{" + b" " * (dc.MAX_ACK_BYTES + 1) + b"}", "reply too large"),
])
def test_a_malformed_ack_is_not_success(arsf, status, body, raw, problem):
    h, eid, _ = arsf

    def make(d1):
        ack = FakeDecision().ack_for(d1)
        if body == "missing-status":
            ack.pop("status")
        elif body == "status-ALLOW":
            ack["status"] = "ALLOW"
        elif body == "with-decision":
            ack["decision"] = "ALLOW"
        return ack
    fake = FakeDecision(status, body=None if raw else make, raw=raw)
    code, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert code == 1
    assert out["outcome"] == "INVALID_ACK" and out["problem"] == problem
    assert "ALLOW" not in json.dumps(out)       # the ACK's value is not carried


# ------------------------------------------------------------ refusals

@pytest.mark.parametrize("status, code, outcome, retryable", [
    (401, "UNAUTHENTICATED", "AUTH_REJECTED", False),
    (400, "INVALID_EVALUATION_INPUT", "INPUT_REJECTED", False),
    (409, "EVALUATION_DIGEST_MISMATCH", "CONFLICT", False),
    (409, "EVALUATION_VERSION_MISMATCH", "CONFLICT", False),
    (413, "REQUEST_TOO_LARGE", "TOO_LARGE", False),
    (503, "DECISION_SERVICE_UNAVAILABLE", "SERVICE_UNAVAILABLE", True),
    (504, "DECISION_TIMEOUT", "DECISION_TIMEOUT", True),
])
def test_refusals_are_told_apart(arsf, status, code, outcome, retryable):
    h, eid, _ = arsf
    fake = FakeDecision(status, body=_error(code, retryable=retryable))
    exit_code, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert exit_code == 1
    assert (out["outcome"], out["http_status"], out["error_code"],
            out["retryable"]) == (outcome, status, code, retryable)
    assert len(fake.requests) == 1                # no automatic retry
    assert SECRET_ARG not in json.dumps(summary)  # server message not copied


def test_an_unknown_code_or_status_is_not_trusted(arsf):
    h, eid, _ = arsf
    fake = FakeDecision(503, body=_error("SOMETHING_ELSE", retryable=True))
    _, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert out["outcome"] == "SERVICE_UNAVAILABLE" and out["error_code"] is None
    assert out["problem"] == "error body not in contract form"
    fake = FakeDecision(502, raw=b"<html>bad gateway</html>")
    _, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert out["outcome"] == "SERVICE_UNAVAILABLE" and out["http_status"] == 502
    fake = FakeDecision(302, raw=b"")
    _, summary = _run(h, eid, fake)
    assert summary["decision_submission"]["outcome"] == "SERVICE_UNAVAILABLE"


# ------------------------------------------------------------ transport

@pytest.mark.parametrize("exc, outcome", [
    (httpx.ConnectError("refused"), "CONNECTION_FAILED"),
    (httpx.ConnectTimeout("slow"), "CONNECTION_FAILED"),
    (httpx.ReadTimeout("slow"), "TRANSPORT_TIMEOUT"),
    (httpx.WriteTimeout("slow"), "TRANSPORT_TIMEOUT"),
    (httpx.RemoteProtocolError("cut"), "CONNECTION_FAILED"),
])
def test_transport_failures_are_reported_not_retried(arsf, exc, outcome):
    h, eid, _ = arsf
    fake = FakeDecision(exc=exc)
    code, summary = _run(h, eid, fake)
    out = summary["decision_submission"]
    assert code == 1 and out["outcome"] == outcome
    assert out["http_status"] is None and out["retryable"] is True
    assert len(fake.requests) == 1


def test_a_real_refused_connection(arsf):
    h, eid, _ = arsf
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]                  # closed when the block ends
    with httpx.Client() as client:
        code, summary = run(eid, arsf_url=ARSF_URL, arsf_token=PEI_TOKEN,
                            decision_url=f"http://127.0.0.1:{port}",
                            decision_token=DECISION_TOKEN,
                            arsf_client=h.client, decision_client=client)
    assert code == 1
    assert summary["decision_submission"]["outcome"] == "CONNECTION_FAILED"


def test_a_real_read_timeout(arsf):
    """A server that accepts and never answers: the read limit holds."""
    h, eid, _ = arsf
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    held = []
    stop = threading.Event()

    def accept():
        conn, _ = listener.accept()
        held.append(conn)
        stop.wait(5)
    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        with httpx.Client() as client:
            code, summary = run(
                eid, arsf_url=ARSF_URL, arsf_token=PEI_TOKEN,
                decision_url=f"http://127.0.0.1:{listener.getsockname()[1]}",
                decision_token=DECISION_TOKEN, arsf_client=h.client,
                decision_client=client,
                timeouts=dc.Timeouts(connect=1.0, read=0.3, write=0.3))
    finally:
        stop.set()
        for conn in held:
            conn.close()
        listener.close()
    assert code == 1
    assert summary["decision_submission"]["outcome"] == "TRANSPORT_TIMEOUT"


# --------------------------------------------------------- the ARSF side

@pytest.mark.parametrize("token, eid_kind, status, code", [
    ("wrong-token", "real", 401, "UNAUTHORIZED"),
    (RESULT_TOKEN, "real", 401, "UNAUTHORIZED"),
    (PEI_TOKEN, "missing", 404, "EVALUATION_NOT_FOUND"),
])
def test_nothing_is_submitted_when_the_d1_cannot_be_read(arsf, token, eid_kind,
                                                         status, code):
    h, eid, _ = arsf
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    exit_code, summary = run(
        eid if eid_kind == "real" else "eval-missing", arsf_url=ARSF_URL,
        arsf_token=token, decision_url=DECISION_URL,
        decision_token=DECISION_TOKEN, arsf_client=h.client,
        decision_client=fake.client())
    assert exit_code == 2 and fake.requests == []
    assert summary["arsf_d1"]["http_status"] == status
    assert summary["arsf_d1"]["error_code"] == code
    assert summary["decision_submission"] is None


def test_a_pre_still_in_flight_is_not_submitted(server):
    h = Harness(server.url, enable_evaluation=False)
    eid = h.pre(SEARCH)["evaluation_id"]
    fake = FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1))
    code, summary = _run(h, eid, fake)
    assert code == 2 and fake.requests == []
    assert summary["arsf_d1"]["error_code"] == "PEI_NOT_READY"


def test_bytes_that_are_not_a_d1_are_never_sent():
    fake = FakeDecision(202, body={})
    with fake.client() as client:
        for raw in (b"not json", b"[]", b'{"request_id": "r"}',
                    json.dumps({"request_id": "", "policy_evaluation_input": {
                        "evaluation_id": "e", "session_id": "s",
                        "call_id": "c"}}).encode()):
            result = dc.submit_d1(client, DECISION_URL, raw,
                                  token=DECISION_TOKEN)
            assert result.outcome == "LOCAL_INPUT_INVALID"
        with pytest.raises(TypeError):
            dc.submit_d1(client, DECISION_URL, {"request_id": "r"},
                         token=DECISION_TOKEN)
    assert fake.requests == []


# ------------------------------------------------------------ config

def test_tokens_are_required_and_must_differ(arsf):
    h, eid, _ = arsf
    fake = FakeDecision(202, body={})
    for a, d in (("", DECISION_TOKEN), (PEI_TOKEN, ""), (PEI_TOKEN, PEI_TOKEN)):
        with pytest.raises(ValueError):
            run(eid, arsf_url=ARSF_URL, arsf_token=a, decision_url=DECISION_URL,
                decision_token=d, arsf_client=h.client,
                decision_client=fake.client())
    assert fake.requests == []


@pytest.mark.parametrize("url, ok", [
    ("http://127.0.0.1:8002", True), ("http://localhost:8002/", True),
    ("http://[::1]:8002", True), ("https://decision.example.test", True),
    ("http://decision.example.test", False), ("http://10.0.0.5:8002", False),
    ("ftp://127.0.0.1", False), ("http://user:pw@127.0.0.1", False),
    ("http://127.0.0.1:8002/?x=1", False),
])
def test_tokens_only_go_over_tls_or_loopback(url, ok):
    if ok:
        assert dc.check_base_url(url)
    else:
        with pytest.raises(ValueError):
            dc.check_base_url(url)
    if url == "http://decision.example.test":
        assert dc.check_base_url(url, allow_insecure_http=True)


def test_cli_reports_configuration_errors_without_secrets(monkeypatch, capsys):
    monkeypatch.setenv("ARSF_PEI_AUTH_TOKEN", "same-secret-value")
    monkeypatch.setenv("ARSF_DECISION_API_TOKEN", "same-secret-value")
    assert main(["--evaluation-id", "eval-x"]) == 64
    err = capsys.readouterr()
    assert "same-secret-value" not in err.out + err.err
    assert main(["--evaluation-id", "eval-x", "--decision-url",
                 "http://10.0.0.5:8002"]) == 64
    assert main(["--evaluation-id", "eval-x", "--read-timeout", "0"]) == 64


# ------------------------------------------------------------ no leaks

def test_no_secret_reaches_logs_or_the_summary(arsf, caplog):
    h, eid, raw = arsf
    d1_text = raw.decode("utf-8")
    evidence_sample = json.dumps(json.loads(raw)["policy_evaluation_input"]
                                 ["evidence_view"])[:200]
    outcomes = []
    with caplog.at_level(logging.DEBUG):
        for fake in (FakeDecision(202, body=lambda d1: FakeDecision().ack_for(d1)),
                     FakeDecision(400, body=_error("INVALID_EVALUATION_INPUT")),
                     FakeDecision(401, body=_error("UNAUTHENTICATED")),
                     FakeDecision(exc=httpx.ReadTimeout("slow"))):
            outcomes.append(_run(h, eid, fake)[1])
    text = caplog.text + json.dumps(outcomes, ensure_ascii=False)
    for secret in (PEI_TOKEN, DECISION_TOKEN, SECRET_ARG, evidence_sample,
                   d1_text[:300]):
        assert secret not in text
    for value in SEND["arguments"].values():
        if isinstance(value, str) and len(value) > 3:
            assert value not in text
    assert "decision submit: evaluation" in caplog.text   # it did log, safely
