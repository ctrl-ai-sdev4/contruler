"""The served-profile path: verified supply, no local classification, no drift.

What is pinned here:

  * a contract-shaped resolve response passes verification and hands back the
    exact classify_tools entry (deep-copied);
  * every tampering the server contract lets us detect -- identity, schema
    binding, snapshot binding, version, digest, expiry, envelope -- is
    REFUSED, loudly, with the right error class;
  * on the served path `classify_tools()` is never called, and a silent
    fallback to local classification cannot happen;
  * the whole evaluation -- observation, containment, relationships, reach,
    PEI, PRE/POST state transitions -- is identical between the local path
    and the served path for the same metadata and the same Gmail scenario.

The record builder below assembles records from the server's PUBLISHED hash
recipes (docs/API_CONTRACT.md), reimplemented in capability_supply.hashing.
It deliberately does not import the server package.
"""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from capability_supply import (BindingMismatch, ExpiredProfile,
                               IncompleteCatalogue, IntegrityMismatch,
                               InvalidResponse, ServerUnavailable,
                               fetch_catalogue, resolve_profile,
                               validated_core_result)
from capability_supply import hashing
from evaluation import Evaluator, load_metadata, load_scenario
from profiler.classifier import classify_tools
from runtime.supplied import LOCAL_DEV, SPS_RESOLVE_1_0, CatalogueRequired, supplied_catalogue
from evaluation_dev import local_evaluator
from profiler.loader import default_config

ROOT = Path(__file__).resolve().parents[1]
SERVER_ID = "google_workspace"

CLASSIFIER_INFO = {"name": "test-classifier", "version": "sha256:" + "0" * 64}


# --------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def classified(tools):
    """One local classification, used to BUILD served records and to compare
    against. The production served path never runs this; the test harness may."""
    return classify_tools(tools, default_config(), server=SERVER_ID)


@pytest.fixture(scope="module")
def corpus_hash(tools):
    return hashing.metadata_hash(tools)


def build_record(core, metadata_tool, corpus_hash, *, expires_at=None):
    """A record exactly as the contract defines it, from OUR hash recipes."""
    tool = {"mcp_server_id": core["server"], "tool_name": core["tool"],
            "tool_schema_hash": hashing.tool_schema_hash(metadata_tool)}
    profile = {
        "profile_schema_version": "1.0",
        "profile_id": hashing.profile_id(core["server"], core["tool"]),
        "tool": tool,
        "capability": {axis: {**copy.deepcopy(detail),
                              "state": detail["fill_state"],
                              "source": "metadata.classifier"}
                       for axis, detail in core["detail"].items()},
        "classifier": dict(CLASSIFIER_INFO),
        "metadata_hash": corpus_hash,
        "issued_at": "2026-10-19T00:00:00Z",
        "expires_at": expires_at,
        "core_result": copy.deepcopy(core),
    }
    profile["profile_version"] = hashing.profile_version(profile)
    return {"profile": profile,
            "integrity": {"digest_algorithm": "SHA-256",
                          "profile_digest": hashing.profile_digest(profile),
                          "signature_status": "NOT_CONFIGURED"}}


@pytest.fixture(scope="module")
def records(classified, tools, corpus_hash):
    by_name = {t["name"]: t for t in tools}
    return {c["tool"]: build_record(c, by_name[c["tool"]], corpus_hash)
            for c in classified}


def response_for(record, request_id, source="repository"):
    return {"request_id": request_id, "status": "PROFILE_FOUND",
            "source": source, **copy.deepcopy(record)}


def validate(response, *, tools, corpus_hash, tool_name,
             request_id="req-1", **overrides):
    by_name = {t["name"]: t for t in tools}
    kwargs = dict(request_id=request_id, server_id=SERVER_ID,
                  tool_name=tool_name, metadata_tool=by_name[tool_name],
                  corpus_metadata_hash=corpus_hash)
    kwargs.update(overrides)
    return validated_core_result(response, **kwargs)


# ------------------------------------------------------------- happy path

def test_a_contract_shaped_record_verifies_and_returns_the_core_entry(
        records, classified, tools, corpus_hash):
    name = "send_gmail_message"
    core = validate(response_for(records[name], "req-1"),
                    tools=tools, corpus_hash=corpus_hash, tool_name=name)
    original = next(c for c in classified if c["tool"] == name)
    assert core == original
    # A DEEP COPY: mutating what came back must not touch the response.
    core["fill_state"]["action"] = "TAMPERED"
    assert records[name]["profile"]["core_result"]["fill_state"]["action"] != "TAMPERED"


# ---------------------------------------------------- refusals, one by one

def test_an_echo_for_another_request_is_refused(records, tools, corpus_hash):
    with pytest.raises(InvalidResponse, match="request_id"):
        validate(response_for(records["send_gmail_message"], "someone-elses"),
                 tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


def test_a_profile_for_another_tool_is_refused(records, tools, corpus_hash):
    with pytest.raises(BindingMismatch, match="answers for"):
        validate(response_for(records["search_gmail_messages"], "req-1"),
                 tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


def test_a_tampered_core_result_fails_version_and_digest(records, tools, corpus_hash):
    response = response_for(records["send_gmail_message"], "req-1")
    response["profile"]["core_result"]["static_profile"]["egress"] = ["NONE"]
    with pytest.raises(IntegrityMismatch, match="profile_version"):
        validate(response, tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


def test_a_reforged_version_still_fails_the_digest(records, tools, corpus_hash):
    """An attacker recomputing profile_version must still trip profile_digest."""
    response = response_for(records["send_gmail_message"], "req-1")
    response["profile"]["core_result"]["static_profile"]["egress"] = ["NONE"]
    response["profile"]["profile_version"] = hashing.profile_version(response["profile"])
    with pytest.raises(IntegrityMismatch, match="profile_digest"):
        validate(response, tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


def test_a_different_tool_schema_is_a_binding_mismatch(records, tools, corpus_hash):
    name = "send_gmail_message"
    other = {**next(t for t in tools if t["name"] == name),
             "inputSchema": {"type": "object", "properties": {}}}
    with pytest.raises(BindingMismatch, match="tool_schema_hash"):
        validate(response_for(records[name], "req-1"), tools=tools,
                 corpus_hash=corpus_hash, tool_name=name, metadata_tool=other)


def test_a_different_snapshot_is_a_binding_mismatch(records, tools):
    name = "send_gmail_message"
    with pytest.raises(BindingMismatch, match="metadata_hash"):
        validate(response_for(records[name], "req-1"), tools=tools,
                 corpus_hash=hashing.metadata_hash(list(tools)[:-1]),
                 tool_name=name)


def test_an_expired_profile_is_not_a_current_profile(classified, tools, corpus_hash):
    name = "send_gmail_message"
    by_name = {t["name"]: t for t in tools}
    core = next(c for c in classified if c["tool"] == name)
    record = build_record(core, by_name[name], corpus_hash,
                          expires_at="2026-10-18T00:00:00Z")
    with pytest.raises(ExpiredProfile):
        validate(response_for(record, "req-1"), tools=tools,
                 corpus_hash=corpus_hash, tool_name=name,
                 now=datetime(2026, 10, 19, tzinfo=timezone.utc))
    # And the same record is fine while it is still current.
    validate(response_for(record, "req-1"), tools=tools,
             corpus_hash=corpus_hash, tool_name=name,
             now=datetime(2026, 10, 17, tzinfo=timezone.utc))


def test_an_unsupported_schema_version_is_refused(records, tools, corpus_hash):
    response = response_for(records["send_gmail_message"], "req-1")
    response["profile"]["profile_schema_version"] = "2.0"
    with pytest.raises(InvalidResponse, match="schema version"):
        validate(response, tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


def test_a_core_result_missing_an_axis_is_refused(records, tools, corpus_hash):
    response = response_for(records["send_gmail_message"], "req-1")
    del response["profile"]["core_result"]["detail"]["egress"]
    with pytest.raises((InvalidResponse, IntegrityMismatch)):
        validate(response, tools=tools, corpus_hash=corpus_hash,
                 tool_name="send_gmail_message")


# ------------------------------------------- the served path, end to end

class _MockProfileServer:
    """A contract-shaped HTTP stand-in. Serves prepared records; can be told
    to fail, stall, or omit a tool. HTTP is exercised here; the semantic
    refusals above need no socket."""

    def __init__(self, records, *, missing=(), status=None, delay=0.0):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if delay:
                    import time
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
                    payload = {"error": {"code": "TOOL_NOT_FOUND"}}
                    code = 404
                else:
                    payload = response_for(outer.records[name], body["request_id"])
                    code = 200
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.records = records
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()


def test_a_subset_snapshot_fails_the_corpus_binding(records, classified, tools):
    subset_tools = list(tools)[:4]
    with _MockProfileServer(records) as server:
        with pytest.raises(BindingMismatch, match="metadata_hash"):
            fetch_catalogue(subset_tools, base_url=server.url,
                            server_id=SERVER_ID)


def test_fetch_catalogue_over_the_full_snapshot(records, classified, tools):
    with _MockProfileServer(records) as server:
        entries = fetch_catalogue(tools, base_url=server.url,
                                  server_id=SERVER_ID, timeout=30.0)
    assert entries == classified
    assert len(entries) == len(tools)


def test_a_missing_tool_fails_the_catalogue_not_quietly(records, tools):
    with _MockProfileServer(records, missing=("send_gmail_message",)) as server:
        with pytest.raises(InvalidResponse, match="refused"):
            fetch_catalogue(tools, base_url=server.url, server_id=SERVER_ID)


def test_a_server_error_is_unavailability_not_a_profile(records, tools):
    with _MockProfileServer(records, status=500) as server:
        with pytest.raises(ServerUnavailable):
            resolve_profile(server.url, SERVER_ID, "send_gmail_message")


def test_a_timeout_is_unavailability_not_a_profile(records):
    with _MockProfileServer(records, delay=3.0) as server:
        with pytest.raises(ServerUnavailable):
            resolve_profile(server.url, SERVER_ID, "send_gmail_message",
                            timeout=0.5)


def test_a_duplicated_snapshot_tool_is_refused(records, tools):
    doubled = list(tools) + [tools[0]]
    with _MockProfileServer(records) as server:
        with pytest.raises(IncompleteCatalogue, match="repeats"):
            fetch_catalogue(doubled, base_url=server.url, server_id=SERVER_ID)


# ---------------------------------- no local classification, no divergence

def test_the_served_path_never_classifies_locally(classified, tools, monkeypatch):
    """With a supplied catalogue, classify_tools must not run; without one,
    the Evaluator must REFUSE rather than classify locally."""
    import runtime.gateway as gateway_module
    import profiler.classifier as classifier_module

    def forbidden(*args, **kwargs):
        raise AssertionError("classify_tools() ran on the served-profile path")

    assert not hasattr(gateway_module, "classify_tools"), \
        "runtime.gateway must not import the static classifier"
    monkeypatch.setattr(classifier_module, "classify_tools", forbidden)
    ev = Evaluator(supplied_catalogue(copy.deepcopy(classified), copy.deepcopy(tools),
                                      source=SPS_RESOLVE_1_0, server=SERVER_ID),
                   server=SERVER_ID)
    assert ev.gateway.classification_source == SPS_RESOLVE_1_0
    ev.begin()
    evaluation = ev.evaluate_call("search_gmail_messages", {"query": "audit"})
    assert evaluation["stage"] == "PRE_EXECUTION"
    # The control: WITHOUT a supplied catalogue there is no local path any
    # more -- the constructor refuses, and the forbidden classifier is never
    # reached. A bare metadata list (the pre-2026-10-29 call style) and a bare
    # profile list (the pre-2026-10-30 `profiles=` style) are both refused.
    with pytest.raises(CatalogueRequired):
        Evaluator(tools, server=SERVER_ID)
    with pytest.raises(CatalogueRequired):
        Evaluator(None, server=SERVER_ID)
    with pytest.raises(CatalogueRequired):
        Evaluator(copy.deepcopy(classified), server=SERVER_ID)   # bare profile list
    with pytest.raises(CatalogueRequired):
        supplied_catalogue([], tools, source=SPS_RESOLVE_1_0, server=SERVER_ID)
    with pytest.raises(CatalogueRequired):
        supplied_catalogue(copy.deepcopy(classified), [], source=SPS_RESOLVE_1_0, server=SERVER_ID)
    with pytest.raises(CatalogueRequired, match="cover each other"):
        supplied_catalogue(copy.deepcopy(classified)[:-1], tools, source=SPS_RESOLVE_1_0, server=SERVER_ID)


def test_local_and_served_paths_evaluate_identically(classified, tools):
    """Same metadata, same Gmail scenario: static profile, observation,
    containment, relationships, reach, PEI and the PRE/POST transitions must
    not differ. The ONLY intended difference is gateway.classification_source."""
    scenario = load_scenario(ROOT / "examples" / "scenarios" /
                             "gmail_protected_egress_direct.json")

    def run(catalogue=None):
        if catalogue is not None:
            ev = Evaluator(catalogue, server=scenario["server"])
        else:
            ev = local_evaluator(tools, server=scenario["server"])
        ev.begin(data_source="SYNTHETIC")
        out = {"static": ev.static_profile("send_gmail_message"), "steps": []}
        for call in scenario["calls"][:-1]:
            evaluation = ev.evaluate_call(call["tool"], call["arguments"])
            ev.absorb_result(result=call["result"],
                             execution=call["simulated_execution"])
            out["steps"].append({"evaluation": evaluation, "after": ev._state()})
        last = scenario["calls"][-1]
        out["final"] = ev.evaluate_call(last["tool"], last["arguments"])
        out["source_flag"] = ev.gateway.classification_source
        return out

    local = run()
    served = run(supplied_catalogue(copy.deepcopy(classified), copy.deepcopy(tools),
                                    source=SPS_RESOLVE_1_0, server=scenario["server"]))
    assert local["source_flag"] == LOCAL_DEV
    assert served["source_flag"] == SPS_RESOLVE_1_0
    for key in ("static", "steps", "final"):
        assert json.loads(json.dumps(local[key], default=str)) == \
               json.loads(json.dumps(served[key], default=str)), key
