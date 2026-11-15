"""Stage P1: reception -> real HTTP profile supply -> PROFILE_READY / FAILED.

The mock Profile Server here serves CONTRACT-SHAPED records built with the
repository's own hash recipes (the same builder test_capability_supply uses),
so the full verification path runs for real; only the HTTP peer is a stand-in.
Live verification against the real Static Capability Server is a separate,
reported step -- not a test in this suite.

PROFILE_READY in these tests means exactly: the complete verified catalogue
is held in the record's internal state. Nothing here is an execution
permission and no PEI exists at this stage.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from capability_supply import hashing
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api import EvaluationStore, ProfileSupplier, create_app

import test_capability_supply as cs
from test_runtime_api import BUILT_IN_REQUEST, MCP_REQUEST, post

ROOT = Path(__file__).resolve().parents[1]
SERVER_ID = "google_workspace"


# --------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def corpus_hash(tools):
    return hashing.metadata_hash(tools)


@pytest.fixture(scope="module")
def records(tools, corpus_hash):
    """Contract-shaped records for every snapshot tool. The test HARNESS
    classifies once to build them; the served path under test never does."""
    classified = classify_tools(tools, default_config(), server=SERVER_ID)
    by_name = {t["name"]: t for t in tools}
    return {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus_hash)
            for c in classified}


class _CountingProfileServer:
    """Serves prepared records and counts resolve calls; can fail or omit."""

    def __init__(self, records, *, missing=(), status=None, delay=0.0):
        outer = self
        self.records = records
        self.resolves = 0
        self._count_lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                with outer._count_lock:
                    outer.resolves += 1
                if delay:
                    time.sleep(delay)
                body = json.loads(self.rfile.read(
                    int(self.headers.get("Content-Length", "0"))))
                name = body["tool"]["tool_name"]
                if status is not None:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                if name in missing or name not in outer.records:
                    payload, code = {"error": {"code": "TOOL_NOT_FOUND"}}, 404
                else:
                    payload = cs.response_for(outer.records[name],
                                              body["request_id"])
                    code = 200
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()


def _client(url=None, *, timeout=5.0, synchronous=True, **supplier_kwargs):
    store = EvaluationStore()
    supplier = ProfileSupplier(url, timeout=timeout, synchronous=synchronous,
                               **supplier_kwargs)
    # These tests exercise the SUPPLY layer: PROFILE_READY is their terminal
    # observation, so the P2 evaluation hand-off is disabled here. The full
    # PROFILE_READY -> PEI_READY pipeline is covered in test_runtime_api_p2.py.
    return TestClient(create_app(store, supplier=supplier,
                                 enable_evaluation=False),
                      raise_server_exceptions=True), store


# ------------------------------------------------- the success path, whole

def test_a_new_mcp_evaluation_reaches_profile_ready(records, tools, corpus_hash):
    with _CountingProfileServer(records) as server:
        client, store = _client(server.url)
        response = post(client, MCP_REQUEST)
        assert response.status_code == 202, "202 stays a RECEIPT"
        body = response.json()
        assert body["status"] == "PROFILE_READY"
        for forbidden in ("decision", "directive", "verdict", "allow"):
            assert forbidden not in body

        status = client.get(body["status_url"]).json()
        assert status["status"] == "PROFILE_READY"
        assert status["profile_supply"]["catalogue_size"] == len(tools)
        assert status["profile_supply"]["metadata_hash"] == corpus_hash
        # Safe diagnostics only: no arguments, no profile payloads.
        text = client.get(body["status_url"]).text
        for leaked in ("arguments", "example-corp.test", "capability",
                       "core_result", "profile_digest"):
            assert leaked not in text, leaked

        record = store.get(body["evaluation_id"])
        assert record.catalogue is not None and len(record.catalogue) == len(tools)
        names = {e["tool"] if isinstance(e["tool"], str) else e["tool"]["name"]
                 for e in record.catalogue}
        assert names == {t["name"] for t in tools}, "complete, no gaps"
        assert server.resolves == len(tools), "one resolve per snapshot tool"


def test_a_replay_is_the_same_evaluation_and_fetches_nothing_more(records, tools):
    with _CountingProfileServer(records) as server:
        client, store = _client(server.url)
        first = post(client, MCP_REQUEST).json()
        assert server.resolves == len(tools)
        replay = post(client, MCP_REQUEST).json()
        assert replay["evaluation_id"] == first["evaluation_id"]
        assert replay["status"] == "PROFILE_READY"
        assert server.resolves == len(tools), "a replay starts no second job"
        assert len(store) == 1


def test_concurrent_identical_requests_start_one_supply_job(records, tools):
    with _CountingProfileServer(records) as server:
        client, store = _client(server.url)
        ids = []
        lock = threading.Lock()

        def fire():
            body = post(client, MCP_REQUEST).json()
            with lock:
                ids.append(body["evaluation_id"])

        threads = [threading.Thread(target=fire) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(set(ids)) == 1
        assert len(store) == 1
        assert server.resolves == len(tools), "six receipts, one catalogue fetch"


def test_the_threaded_supplier_reports_progress_then_ready(records, tools):
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url, synchronous=False)
        body = post(client, MCP_REQUEST).json()
        assert body["status"] in ("RECEIVED", "RESOLVING_PROFILE")
        deadline = time.time() + 30
        while time.time() < deadline:
            status = client.get(body["status_url"]).json()["status"]
            if status == "PROFILE_READY":
                break
            assert status in ("RECEIVED", "RESOLVING_PROFILE")
            time.sleep(0.1)
        assert status == "PROFILE_READY"


# ------------------------------------------- failures, each with its code

def _failed_view(client, request=MCP_REQUEST):
    body = post(client, request).json()
    assert body["status"] == "FAILED"
    view = client.get(body["status_url"]).json()
    assert view["status"] == "FAILED"
    return view


def test_a_server_error_fails_loudly_and_retryably(records):
    with _CountingProfileServer(records, status=500) as server:
        client, store = _client(server.url)
        view = _failed_view(client)
        assert view["failure"] == {"code": "PROFILE_SERVER_UNAVAILABLE",
                                   "retryable": True}
        assert store.get(view["evaluation_id"]).catalogue is None


def test_a_dead_server_fails_loudly(records):
    client, _ = _client("http://127.0.0.1:9", timeout=1.0)
    view = _failed_view(client)
    assert view["failure"]["code"] == "PROFILE_SERVER_UNAVAILABLE"
    assert view["failure"]["retryable"] is True


def test_a_missing_tool_fails_the_whole_catalogue(records, tools):
    with _CountingProfileServer(records,
                                missing=("send_gmail_message",)) as server:
        client, store = _client(server.url)
        view = _failed_view(client)
        assert view["failure"]["code"] == "PROFILE_RESPONSE_INVALID"
        assert store.get(view["evaluation_id"]).catalogue is None, (
            "a partial catalogue is never stored as success")


def test_a_corpus_hash_mismatch_is_a_binding_failure(records):
    import copy
    stale = {}
    for name, record in records.items():
        tampered = copy.deepcopy(record)
        tampered["profile"]["metadata_hash"] = "sha256:" + "f" * 64
        stale[name] = tampered
    with _CountingProfileServer(stale) as server:
        client, _ = _client(server.url)
        view = _failed_view(client)
        assert view["failure"]["code"] == "PROFILE_BINDING_MISMATCH"


def test_an_expired_profile_fails_as_expired(records, tools, corpus_hash):
    classified_first = records[tools[0]["name"]]["profile"]["core_result"]
    expired_first = cs.build_record(classified_first, tools[0], corpus_hash,
                                    expires_at="2020-01-01T00:00:00Z")
    served = dict(records)
    served[tools[0]["name"]] = expired_first
    with _CountingProfileServer(served) as server:
        client, _ = _client(server.url)
        view = _failed_view(client)
        assert view["failure"]["code"] == "PROFILE_EXPIRED"


def test_a_snapshot_repeating_a_tool_fails_as_incomplete_without_any_resolve(
        records, tools, tmp_path):
    """PROFILE_CATALOGUE_INCOMPLETE is the one supply failure code no server
    answer can produce (every served entry is identity-bound first), so it is
    pinned here at the API: a held snapshot that names one tool twice is
    refused before any Profile Server call, and nothing is evaluated."""
    snapshot = tmp_path / "duplicated_tools.json"
    snapshot.write_text(json.dumps([*tools, tools[0]]), encoding="utf-8")
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url,
                            metadata_snapshots={SERVER_ID: snapshot})
        view = _failed_view(client)
        assert view["failure"] == {"code": "PROFILE_CATALOGUE_INCOMPLETE",
                                   "retryable": False}
        assert server.resolves == 0
        assert "profile_supply" not in view


# --------------------------------- honest states for what P1 cannot serve

def test_built_in_fails_honestly_not_eternally_received(records):
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url)
        view = _failed_view(client, BUILT_IN_REQUEST)
        assert view["failure"] == {"code": "UNSUPPORTED_TOOL_ORIGIN",
                                   "retryable": False}
        assert server.resolves == 0, "no catalogue fetch for built_in"


def test_an_mcp_without_held_metadata_fails_honestly(records):
    unknown = {**MCP_REQUEST, "request_id": "req-TEST-U",
               "session_id": "sess-U", "call_id": "call-U",
               "tool": {"origin": "mcp", "mcp_server_id": "some_other_mcp",
                        "tool_name": "whatever"}}
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url)
        view = _failed_view(client, unknown)
        assert view["failure"]["code"] == "METADATA_UNAVAILABLE"
        assert server.resolves == 0, "no metadata is guessed for unknown MCPs"


def test_an_unconfigured_supplier_is_honest_and_readyz_says_so(records):
    client, _ = _client(None)
    assert client.get("/readyz").json()["dependencies"]["profile_supply"] == "UNCONFIGURED"
    assert client.get("/readyz").status_code == 200, (
        "reception stays available; readyz keeps meaning 'can receive'")
    view = _failed_view(client)
    assert view["failure"]["code"] == "PROFILE_SUPPLY_UNCONFIGURED"
    with _CountingProfileServer(records) as server:
        configured, _ = _client(server.url)
        assert configured.get("/readyz").json()["dependencies"]["profile_supply"] == "CONFIGURED"


# ------------------------------------------------ no local classification

def test_the_p1_path_never_classifies_locally(records, tools, monkeypatch):
    calls = {"n": 0}

    def forbidden(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("local classify_tools() ran on the P1 path")

    import profiler.classifier
    import runtime.gateway
    monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
    assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url)
        assert post(client, MCP_REQUEST).json()["status"] == "PROFILE_READY"
    # and failures do not fall back to it either
    client, _ = _client("http://127.0.0.1:9", timeout=1.0)
    assert post(client, MCP_REQUEST).json()["status"] == "FAILED"
    assert calls["n"] == 0


# ----------------------------------------------------------- log hygiene

def test_supply_logs_carry_only_server_made_values(records, caplog):
    hostile = {**MCP_REQUEST, "request_id": "req-hostile-p1",
               "session_id": "sess-hostile-p1", "call_id": "call-hostile-p1",
               "tool": {"origin": "mcp",
                        "mcp_server_id": "evil\r\nFAKE-p1-injected",
                        "tool_name": "tool-SECRET-p1"}}
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url)
        with caplog.at_level(logging.DEBUG):
            post(client, MCP_REQUEST)      # success path logging
            post(client, hostile)          # failure path logging
    joined = "\n".join(r.getMessage() for r in caplog.records)
    for leaked in ("SECRET-p1", "FAKE-p1", "evil", "send_gmail_message",
                   "example-corp.test", "google_workspace"):
        assert leaked not in joined, leaked


# =============================== P1 fixes: tool existence, resource bounds


def test_an_unknown_tool_fails_before_any_server_call(records):
    """The requested (mcp_server_id, tool_name) must exist in the held
    snapshot; 123 OTHER profiles would say nothing about this call."""
    bad = {**MCP_REQUEST, "request_id": "req-NIM", "session_id": "sess-NIM",
           "call_id": "call-NIM",
           "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                    "tool_name": "tool_not_in_snapshot"}}
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url)
        view = _failed_view(client, bad)
        assert view["failure"] == {"code": "TOOL_NOT_IN_METADATA",
                                   "retryable": False}
        assert server.resolves == 0, "no Profile Server call for an unknown tool"


def test_an_unknown_tool_is_refused_even_unconfigured(records):
    bad = {**MCP_REQUEST, "request_id": "req-NIM2", "session_id": "sess-NIM2",
           "call_id": "call-NIM2",
           "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                    "tool_name": "tool_not_in_snapshot"}}
    client, _ = _client(None)
    assert _failed_view(client, bad)["failure"]["code"] == "TOOL_NOT_IN_METADATA"


def test_a_verified_catalogue_is_shared_not_refetched(records, tools):
    with _CountingProfileServer(records) as server:
        client, store = _client(server.url)
        first = post(client, MCP_REQUEST).json()
        assert first["status"] == "PROFILE_READY"
        assert server.resolves == len(tools)
        other = {**MCP_REQUEST, "request_id": "req-SHARE",
                 "session_id": "sess-SHARE", "call_id": "call-SHARE",
                 "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                          "tool_name": "search_gmail_messages"}}
        second = post(client, other).json()
        assert second["status"] == "PROFILE_READY"
        assert server.resolves == len(tools), "second evaluation reused the cache"
        a = store.get(first["evaluation_id"]).catalogue
        b = store.get(second["evaluation_id"]).catalogue
        assert a is b, "one shared tuple, not a copy per record"
        view = client.get(second["status_url"]).json()
        assert view["profile_supply"].get("reused") is True


def test_zero_ttl_disables_reuse(records, tools):
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url, catalogue_ttl=0)
        post(client, MCP_REQUEST)
        other = {**MCP_REQUEST, "request_id": "req-TTL0",
                 "session_id": "sess-TTL0", "call_id": "call-TTL0"}
        post(client, other)
        assert server.resolves == 2 * len(tools), (
            "catalogue_ttl=0 keeps nothing and refetches each evaluation")


def test_an_expired_cache_entry_is_refetched_not_served(records, tools):
    with _CountingProfileServer(records) as server:
        client, _ = _client(server.url, catalogue_ttl=0.2)
        post(client, MCP_REQUEST)
        assert server.resolves == len(tools)
        time.sleep(0.3)
        other = {**MCP_REQUEST, "request_id": "req-TTLX",
                 "session_id": "sess-TTLX", "call_id": "call-TTLX"}
        assert post(client, other).json()["status"] == "PROFILE_READY"
        assert server.resolves == 2 * len(tools), "stale entry was not served"


def test_profile_expiry_caps_cache_validity(records, tools, corpus_hash):
    """A near-future `expires_at` must bound reuse below the TTL, and the
    refetch must then refuse the now-expired profile instead of reusing
    the old list."""
    from datetime import datetime, timedelta, timezone
    soon = (datetime.now(timezone.utc) + timedelta(seconds=2)) \
        .isoformat().replace("+00:00", "Z")
    first_tool = tools[0]
    served = dict(records)
    served[first_tool["name"]] = cs.build_record(
        records[first_tool["name"]]["profile"]["core_result"],
        first_tool, corpus_hash, expires_at=soon)
    with _CountingProfileServer(served) as server:
        client, _ = _client(server.url, catalogue_ttl=300.0)
        assert post(client, MCP_REQUEST).json()["status"] == "PROFILE_READY"
        baseline = server.resolves
        time.sleep(2.2)
        other = {**MCP_REQUEST, "request_id": "req-EXPC",
                 "session_id": "sess-EXPC", "call_id": "call-EXPC"}
        view = _failed_view(client, other)
        assert view["failure"]["code"] == "PROFILE_EXPIRED"
        assert server.resolves > baseline, (
            "the entry died with the profile; a refetch happened")


def test_the_cache_key_binds_url_server_and_snapshot(records):
    supplier = ProfileSupplier("http://127.0.0.1:1", synchronous=True)
    key = supplier._cache_key(SERVER_ID, "sha256:deadbeef")
    assert key == ("http://127.0.0.1:1", SERVER_ID, "sha256:deadbeef"), (
        "reuse is bound to server address, MCP id AND metadata hash")


@pytest.fixture(scope="module")
def small_snapshot(tools, tmp_path_factory):
    """A 2-tool snapshot with its own verified records, for timing tests
    that cannot afford 123 resolves."""
    subset = [dict(t) for t in tools[:2]]
    path = tmp_path_factory.mktemp("snapshot") / "small_tools.json"
    path.write_text(json.dumps({"tools": subset}), encoding="utf-8")
    classified = classify_tools(subset, default_config(), server=SERVER_ID)
    corpus = hashing.metadata_hash(subset)
    by_name = {t["name"]: t for t in subset}
    recs = {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus)
            for c in classified}
    return path, subset, recs


def _small_request(i, tool_name):
    return {"request_id": f"req-ov-{i}", "session_id": f"sess-ov-{i}",
            "call_id": f"call-ov-{i}",
            "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                     "tool_name": tool_name},
            "arguments": {"q": "SYNTHETIC"},
            "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}}}


def test_overload_fails_fast_and_every_record_terminates(small_snapshot):
    path, subset, recs = small_snapshot
    name = subset[0]["name"]
    with _CountingProfileServer(recs, delay=0.4) as server:
        store = EvaluationStore()
        supplier = ProfileSupplier(
            server.url, timeout=10.0, synchronous=False,
            max_concurrent_jobs=1, catalogue_ttl=0,
            metadata_snapshots={SERVER_ID: path})
        client = TestClient(create_app(store, supplier,
                                       enable_evaluation=False),
                            raise_server_exceptions=True)
        first = post(client, _small_request(1, name)).json()
        assert first["status"] in ("RECEIVED", "RESOLVING_PROFILE")
        # The single job slot is busy (the mock server stalls): the next
        # NEW evaluation must fail fast and retryably -- no unbounded queue.
        second = post(client, _small_request(2, name)).json()
        assert second["status"] == "FAILED"
        view = client.get(second["status_url"]).json()
        assert view["failure"] == {"code": "SUPPLY_OVERLOADED",
                                   "retryable": True}
        # The in-flight job still completes; nothing rests mid-state.
        deadline = time.time() + 30
        status_1 = None
        while time.time() < deadline:
            status_1 = client.get(first["status_url"]).json()["status"]
            if status_1 in ("PROFILE_READY", "FAILED"):
                break
            time.sleep(0.05)
        assert status_1 == "PROFILE_READY"
        # Slot released: a NEW request is served again.
        third = post(client, _small_request(3, name)).json()
        deadline = time.time() + 30
        status_3 = third["status"]
        while time.time() < deadline and status_3 not in ("PROFILE_READY",
                                                          "FAILED"):
            status_3 = client.get(third["status_url"]).json()["status"]
            time.sleep(0.05)
        assert status_3 == "PROFILE_READY"
        for eid in (first["evaluation_id"], second["evaluation_id"],
                    third["evaluation_id"]):
            assert store.get(eid).status in ("PROFILE_READY", "FAILED"), (
                "after the burst, every record is terminal")


def test_the_request_byte_budget_refuses_new_but_keeps_replays():
    from runtime_api.store import canonical_body
    from test_runtime_api import _ReceptionOnlySupplier
    budget = len(canonical_body(MCP_REQUEST)) + 16
    store = EvaluationStore(max_request_bytes=budget)
    client = TestClient(create_app(store, supplier=_ReceptionOnlySupplier()),
                        raise_server_exceptions=True)
    first = post(client, MCP_REQUEST)
    assert first.status_code == 202
    over = {**MCP_REQUEST, "request_id": "req-BYTES",
            "session_id": "sess-BYTES", "call_id": "call-BYTES"}
    refused = post(client, over)
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "STATE_STORE_UNAVAILABLE"
    assert len(store) == 1, "nothing was evicted for the byte budget"
    replay = post(client, MCP_REQUEST)
    assert replay.status_code == 202
    assert replay.json()["evaluation_id"] == first.json()["evaluation_id"]
