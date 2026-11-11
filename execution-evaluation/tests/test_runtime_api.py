"""Stage-P0 reception boundary: receipt, idempotency, refusal, and no leaks.

Everything here talks to the FastAPI app through its HTTP surface
(TestClient); nothing reaches into the store except to count records. There
is deliberately no test for PEI, profiles or decisions -- this stage has
none, and a test pretending otherwise would be the lie the stage is scoped
to avoid.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from runtime_api import EvaluationStore, ProfileSupplier, create_app
from runtime_api.validation import MAX_BODY_BYTES


class _ReceptionOnlySupplier(ProfileSupplier):
    """P0 harness: keeps records at RECEIVED so RECEPTION semantics are
    tested in isolation. The P1 supply lifecycle (RESOLVING_PROFILE,
    PROFILE_READY, FAILED + codes) is tested in test_runtime_api_p1.py."""

    def dispatch(self, store, record):  # noqa: ARG002 - deliberate no-op
        return

MCP_REQUEST = {
    "request_id": "req-TEST-1",
    "session_id": "sess-TEST-1",
    "call_id": "call-TEST-1",
    "tool": {"origin": "mcp", "mcp_server_id": "google_workspace",
             "tool_name": "send_gmail_message"},
    "arguments": {"to": "someone@example-corp.test", "subject": "s", "body": "b"},
    "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}},
}

BUILT_IN_REQUEST = {
    "request_id": "req-TEST-2",
    "session_id": "sess-TEST-2",
    "call_id": "call-TEST-2",
    "tool": {"origin": "built_in", "tool_name": "terminal"},
    "arguments": {"command": "pwd"},
    "context": {"data_source": "LIVE", "continuity": {"session_start": True}},
}


@pytest.fixture()
def store():
    return EvaluationStore()


@pytest.fixture()
def client(store):
    return TestClient(create_app(store, supplier=_ReceptionOnlySupplier()),
                      raise_server_exceptions=True)


def post(client, body, **kwargs):
    return client.post("/v1/runtime/evaluations",
                       content=json.dumps(body).encode("utf-8"),
                       headers={"Content-Type": "application/json"}, **kwargs)


# ---------------------------------------------------------------- receipt

def test_a_valid_mcp_request_is_received(client, store):
    response = post(client, MCP_REQUEST)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "RECEIVED"
    assert body["request_id"] == "req-TEST-1"
    assert body["session_id"] == "sess-TEST-1"
    assert body["call_id"] == "call-TEST-1"
    assert body["evaluation_id"].startswith("eval-")
    assert body["status_url"].endswith(body["evaluation_id"])
    # A receipt, not a verdict: nothing that reads as permission.
    for forbidden in ("decision", "directive", "verdict", "allow"):
        assert forbidden not in body
    assert len(store) == 1


def test_a_valid_built_in_request_is_received(client):
    response = post(client, BUILT_IN_REQUEST)
    assert response.status_code == 202
    assert response.json()["status"] == "RECEIVED"


def test_live_data_source_is_accepted_but_not_echoed_as_fact(client):
    response = post(client, BUILT_IN_REQUEST)
    assert response.status_code == 202
    assert "LIVE" not in response.text


def test_status_lookup_returns_correlation_only(client):
    evaluation_id = post(client, MCP_REQUEST).json()["evaluation_id"]
    response = client.get(f"/v1/runtime/evaluations/{evaluation_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "RECEIVED"
    assert body["evaluation_id"] == evaluation_id
    # No tool arguments, no tool identity payload, no request body.
    assert "arguments" not in body
    assert "example-corp.test" not in response.text
    assert "subject" not in response.text


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"status": "UP"}
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "READY"


# ------------------------------------------------------------ idempotency

def test_a_replay_is_the_same_evaluation(client, store):
    first = post(client, MCP_REQUEST).json()
    second = post(client, MCP_REQUEST).json()
    assert second["evaluation_id"] == first["evaluation_id"]
    assert len(store) == 1


def test_a_different_body_for_the_same_call_is_a_conflict(client):
    post(client, MCP_REQUEST)
    changed = {**MCP_REQUEST,
               "arguments": {**MCP_REQUEST["arguments"], "subject": "other"}}
    response = post(client, changed)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


# ---------------------------------------------------------------- refusals

def refused(client, body=None, *, raw=None, content_type="application/json"):
    content = raw if raw is not None else json.dumps(body).encode("utf-8")
    return client.post("/v1/runtime/evaluations", content=content,
                       headers={"Content-Type": content_type})


@pytest.mark.parametrize("mutate, note", [
    (lambda r: {k: v for k, v in r.items() if k != "context"}, "missing field"),
    (lambda r: {**r, "extra": 1}, "extra field"),
    (lambda r: {**r, "request_id": "   "}, "whitespace id"),
    (lambda r: {**r, "tool": {**r["tool"], "origin": "plugin"}}, "bad origin"),
    (lambda r: {**r, "tool": {"origin": "mcp", "tool_name": "t"}},
     "mcp without server id"),
    (lambda r: {**r, "tool": {**r["tool"], "note": "x"}}, "extra tool field"),
    (lambda r: {**r, "arguments": ["not", "an", "object"]}, "arguments list"),
    (lambda r: {**r, "context": {"data_source": "REPLAY", "continuity": {"session_start": True}}},
     "bad data_source"),
    (lambda r: {**r, "context": {"data_source": "LIVE"}}, "context without continuity (old Adapter)"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {}}}, "empty continuity"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"session_start": 1}}},
     "session_start not true"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"session_start": False}}},
     "session_start false"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"state_epoch": ""}}},
     "empty state_epoch"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"state_epoch": "a b"}}},
     "state_epoch with whitespace"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"state_epoch": "x" * 129}}},
     "state_epoch too long"),
    (lambda r: {**r, "context": {"data_source": "LIVE",
                                 "continuity": {"session_start": True, "state_epoch": "x"}}},
     "both continuity forms"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"generation": "x"}}},
     "unknown continuity key"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": "start"}},
     "continuity not an object"),
    (lambda r: {**r, "context": {"data_source": "LIVE", "continuity": {"session_start": True}, "x": 1}},
     "extra context field"),
])
def test_malformed_requests_are_refused(client, store, mutate, note):
    response = refused(client, mutate(dict(MCP_REQUEST)))
    assert response.status_code == 400, note
    assert response.json()["error"]["code"] == "INVALID_REQUEST", note
    assert len(store) == 0


def test_broken_json_is_refused(client):
    response = refused(client, raw=b'{"request_id": ')
    assert response.status_code == 400


def test_duplicate_json_keys_are_refused(client):
    raw = (b'{"request_id": "r", "request_id": "r2", "session_id": "s",'
           b' "call_id": "c", "tool": {"origin": "built_in", "tool_name": "t"},'
           b' "arguments": {}, "context": {"data_source": "SYNTHETIC",'
           b' "continuity": {"session_start": true}}}')
    response = refused(client, raw=raw)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_REQUEST"


def test_non_standard_numbers_are_refused(client):
    raw = json.dumps(MCP_REQUEST)[:-1] + ', "x": 1}'  # keep shape wrong anyway
    bad = dict(MCP_REQUEST)
    raw = (json.dumps(bad)
           .replace('"b"', 'NaN'))  # arguments.body becomes NaN literal
    response = refused(client, raw=raw.encode("utf-8"))
    assert response.status_code == 400


def test_wrong_content_type_is_refused(client):
    response = refused(client, MCP_REQUEST, content_type="text/plain")
    assert response.status_code == 400
    assert "application_json" in response.json()["error"]["message"]


def test_oversized_bodies_are_refused(client):
    big = {**MCP_REQUEST,
           "arguments": {"padding": "x" * (MAX_BODY_BYTES + 1)}}
    response = refused(client, big)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_an_unknown_evaluation_id_is_not_found(client):
    response = client.get("/v1/runtime/evaluations/eval-does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EVALUATION_NOT_FOUND"


# ------------------------------------------------------------------ leaks

def test_responses_and_logs_never_carry_argument_values(client, caplog):
    secrets = ("example-corp.test", "someone@", "subject", "pwd")
    with caplog.at_level(logging.DEBUG):
        accepted = post(client, MCP_REQUEST)
        conflict = post(client, {**MCP_REQUEST,
                                 "arguments": {"to": "someone@example-corp.test"}})
        lookup = client.get(
            f"/v1/runtime/evaluations/{accepted.json()['evaluation_id']}")
        invalid = refused(client, {**MCP_REQUEST, "extra": "pwd"})
    for response in (accepted, conflict, lookup, invalid):
        for secret in secrets:
            assert secret not in response.text, (secret, response.text[:200])
    joined = "\n".join(record.getMessage() for record in caplog.records)
    for secret in secrets:
        assert secret not in joined, secret


# -------------------------------------------- static-review regressions

def _m03(request_id=b'"r"', tool_name=b'"t"', server=b'"google_workspace"',
         arg_key=b'"to"', arg_value=b'"x"') -> bytes:
    """Raw M-0.3 JSON so escaped lone surrogates survive into the body."""
    return (b'{"request_id": ' + request_id + b', "session_id": "s",'
            b' "call_id": "c", "tool": {"origin": "mcp", "mcp_server_id": '
            + server + b', "tool_name": ' + tool_name + b'},'
            b' "arguments": {' + arg_key + b': ' + arg_value + b'},'
            b' "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": true}}}')


@pytest.mark.parametrize("raw, note", [
    (_m03(request_id=b'"\\ud800"'), "lone surrogate in request_id"),
    (_m03(tool_name=b'"a\\ud800b"'), "lone surrogate in tool_name"),
    (_m03(server=b'"g\\udfffw"'), "lone surrogate in mcp_server_id"),
    (_m03(arg_key=b'"k\\ud800"'), "lone surrogate in an argument key"),
    (_m03(arg_value=b'"v\\ud800"'), "lone surrogate in an argument value"),
])
def test_lone_surrogates_are_a_400_never_a_500(client, store, caplog, raw, note):
    with caplog.at_level(logging.DEBUG):
        response = refused(client, raw=raw)
    assert response.status_code == 400, note
    assert response.json()["error"]["code"] == "INVALID_REQUEST", note
    assert len(store) == 0
    # The offending input never appears in the response or the log.
    assert "ud800" not in response.text and "udfff" not in response.text
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "ud800" not in joined and "udfff" not in joined


def test_ordinary_non_ascii_unicode_is_still_accepted(client):
    request = {**MCP_REQUEST, "request_id": "req-한글-1",
               "arguments": {"subject": "회의록 ✉️", "본문키": "값"}}
    assert post(client, request).status_code == 202


# -- body reading enforces the bound on received bytes, not on the header --

class _StubRequest:
    def __init__(self, chunks, headers=None):
        self._chunks = list(chunks)
        self.headers = headers or {}
        self.stream_started = False

    async def stream(self):
        self.stream_started = True
        for chunk in self._chunks:
            yield chunk


def _read(stub, limit):
    import asyncio
    from runtime_api.app import read_body_limited
    return asyncio.run(read_body_limited(stub, limit))


def test_received_bytes_are_bounded_without_any_content_length():
    from runtime_api.validation import RequestRejected
    stub = _StubRequest([b"x" * 400] * 3)  # 1200 bytes, no header at all
    with pytest.raises(RequestRejected) as excinfo:
        _read(stub, limit=1000)
    assert excinfo.value.http_status == 413


def test_a_lying_small_content_length_does_not_bypass_the_bound():
    from runtime_api.validation import RequestRejected
    stub = _StubRequest([b"x" * 2000], headers={"content-length": "10"})
    with pytest.raises(RequestRejected) as excinfo:
        _read(stub, limit=1000)
    assert excinfo.value.http_status == 413


def test_an_oversized_declared_length_is_refused_before_reading():
    from runtime_api.validation import RequestRejected
    stub = _StubRequest([b"x"], headers={"content-length": "999999999"})
    with pytest.raises(RequestRejected) as excinfo:
        _read(stub, limit=1000)
    assert excinfo.value.http_status == 413
    assert stub.stream_started is False, "the body must not have been read"


def test_a_bounded_body_is_returned_whole():
    stub = _StubRequest([b"ab", b"cd"], headers={"content-length": "4"})
    assert _read(stub, limit=1000) == b"abcd"


# ----------------------- store capacity: loud refusal, replay still works

def test_a_full_store_refuses_new_but_still_replays(caplog):
    from runtime_api import EvaluationStore, create_app
    small = EvaluationStore(max_evaluations=2)
    tiny_client = TestClient(create_app(small, supplier=_ReceptionOnlySupplier()))
    first = {**MCP_REQUEST}
    second = {**MCP_REQUEST, "request_id": "req-TEST-B",
              "session_id": "sess-B", "call_id": "call-B"}
    third = {**MCP_REQUEST, "request_id": "req-TEST-C",
             "session_id": "sess-C", "call_id": "call-C"}
    first_id = post(tiny_client, first).json()["evaluation_id"]
    assert post(tiny_client, second).status_code == 202
    full = post(tiny_client, third)
    assert full.status_code == 503
    assert full.json()["error"]["code"] == "STATE_STORE_UNAVAILABLE"
    assert len(small) == 2, "nothing was evicted"
    # Idempotent replay of an already-stored request still answers.
    replay = post(tiny_client, first)
    assert replay.status_code == 202
    assert replay.json()["evaluation_id"] == first_id


# --------------------------- caller-supplied strings stay out of the log

def test_hostile_tool_identity_never_reaches_the_log(client, caplog):
    hostile = {**MCP_REQUEST,
               "request_id": "req-hostile", "session_id": "sess-hostile",
               "call_id": "call-hostile",
               "tool": {"origin": "mcp",
                        "mcp_server_id": "evil\r\n2026-01-01 FAKE injected line",
                        "tool_name": "tool-SECRET-token-abc\nANOTHER FAKE"}}
    with caplog.at_level(logging.DEBUG):
        response = post(client, hostile)
    assert response.status_code == 202
    for leaked in ("SECRET-token", "FAKE", "evil"):
        assert leaked not in response.text
        joined = "\n".join(r.getMessage() for r in caplog.records)
        assert leaked not in joined, leaked


# ------------- body bound: the crossing chunk never enters the buffer


class _SpyChunk:
    """len() like bytes; records whether anything ever consumed its bytes.

    bytearray.extend() iterates its argument, so `consumed` flips to True
    the moment the chunk enters the accumulation buffer -- and stays False
    when the pre-append check refuses the chunk first.
    """

    def __init__(self, size):
        self.size = size
        self.consumed = False

    def __len__(self):
        return self.size

    def __iter__(self):
        self.consumed = True
        return iter(b"x" * self.size)


def test_one_chunk_over_the_limit_never_enters_the_buffer():
    from runtime_api.validation import RequestRejected
    oversized = _SpyChunk(1001)
    stub = _StubRequest([oversized])
    with pytest.raises(RequestRejected) as excinfo:
        _read(stub, limit=1000)
    assert excinfo.value.http_status == 413
    assert excinfo.value.code == "PAYLOAD_TOO_LARGE"
    assert oversized.consumed is False, (
        "an over-limit chunk must be refused BEFORE it is appended")


def test_the_chunk_that_crosses_the_limit_never_enters_the_buffer():
    from runtime_api.validation import RequestRejected
    crossing = _SpyChunk(600)  # 600 already buffered; 600 more crosses 1000
    stub = _StubRequest([b"x" * 600, crossing])
    with pytest.raises(RequestRejected) as excinfo:
        _read(stub, limit=1000)
    assert excinfo.value.http_status == 413
    assert excinfo.value.code == "PAYLOAD_TOO_LARGE"
    assert crossing.consumed is False, (
        "the chunk that crosses the bound must be refused BEFORE append")


def test_a_body_exactly_at_the_limit_is_still_accepted():
    stub = _StubRequest([b"a" * 500, b"b" * 500])
    assert len(_read(stub, limit=1000)) == 1000


# ---------------- /readyz means: a NEW evaluation can be received now


def test_readyz_reports_saturation_and_replay_keeps_its_original_id():
    small = EvaluationStore(max_evaluations=1)
    tiny_client = TestClient(create_app(small, supplier=_ReceptionOnlySupplier()))
    assert tiny_client.get("/readyz").status_code == 200

    first = post(tiny_client, MCP_REQUEST)
    assert first.status_code == 202
    original_id = first.json()["evaluation_id"]

    # Saturated: /readyz stops claiming READY.
    ready = tiny_client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json() == {"status": "NOT_READY",
                            "dependencies": {"evaluation_store": "SATURATED",
                                             "profile_supply": "UNCONFIGURED",
                                             "decision_source": "UNCONFIGURED",
                                             "session_registry": "DISABLED"}}

    # A NEW evaluation is indeed refused while /readyz says NOT_READY...
    new_request = {**MCP_REQUEST, "request_id": "req-TEST-D",
                   "session_id": "sess-D", "call_id": "call-D"}
    refusal = post(tiny_client, new_request)
    assert refusal.status_code == 503
    assert refusal.json()["error"]["code"] == "STATE_STORE_UNAVAILABLE"

    # ...and a replay of a stored request still returns the ORIGINAL id.
    replay = post(tiny_client, MCP_REQUEST)
    assert replay.status_code == 202
    assert replay.json()["evaluation_id"] == original_id
    assert tiny_client.get("/readyz").status_code == 503, (
        "a replay stores nothing new and must not change saturation")
