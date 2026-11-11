"""Built-in (Hermes) tool profiles: what ARSF does TODAY, and the TEST-ONLY
consumption probe behind docs/BUILTIN_PROFILE_CONSUMPTION_DRAFT.md.

Nothing here implements Hermes Metadata Push or Static Profile Server built-in
storage, and nothing claims they exist. Two kinds of test:

  CURRENT CONTRACT (must stay true until the contract changes):
    * a valid `origin: built_in` PRE is received, then FAILS with
      UNSUPPORTED_TOOL_ORIGIN -- no profile fetch, no session, no PEI, no D1,
      no local classification;
    * a built_in tool carrying any extra identity field (`provider_id`,
      `mcp_server_id`) is rejected at validation;
    * the D1 context cannot carry a missing `mcp_server_id`.

  TEST-ONLY PROBES (tests/fixtures/hermes_builtin_tools_TEST_ONLY.json):
    * Hermes' function schema shape ({name, description, parameters}) makes
      today's `tool_schema_hash` identical for every tool -- the binding check
      would bind nothing until a hash input is agreed;
    * given metadata in ARSF's shape and a classified catalogue, the Core
      evaluates a built-in identity with no MCP server (server=None) and keeps
      the attempted != executed rule. The classified catalogue here is built
      by ARSF's own classifier ONLY as a stand-in for a server profile; that
      is a test device, not a supply path.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import profiler.classifier
import runtime.gateway
from capability_supply import hashing
from evaluation import Evaluator
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from runtime.pei_d1 import D1Context, D1ContextError

from test_runtime_api_p3 import ENDPOINT, PEI_TOKEN, Harness, corpus_hash, records, server

_ = (corpus_hash, records, server)
FIXTURE = Path(__file__).parent / "fixtures" / "hermes_builtin_tools_TEST_ONLY.json"


@pytest.fixture(scope="module")
def hermes():
    data = json.loads(FIXTURE.read_text("utf-8"))
    assert data["TEST_ONLY"] is True
    return data


def _pre_body(tool, n=0):
    return {"request_id": f"req-bi-{n}", "session_id": f"sess-bi-{n}", "call_id": "c",
            "tool": tool, "arguments": {"command": "ls"},
            "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}}}


# ---------------------------------------------------------- current contract

def test_built_in_is_refused_without_profile_session_pei_or_d1(server, monkeypatch):
    h = Harness(server.url)

    def forbidden(*a, **k):
        raise AssertionError("local classify_tools ran for a built_in request")

    monkeypatch.setattr(profiler.classifier, "classify_tools", forbidden)
    assert not hasattr(runtime.gateway, "classify_tools"), "runtime.gateway must not import the static classifier"
    before = server.resolves
    r = h.client.post(ENDPOINT, content=json.dumps(_pre_body(
        {"origin": "built_in", "tool_name": "terminal"})).encode(),
        headers={"Content-Type": "application/json"})
    assert r.status_code == 202, r.text
    eid = r.json()["evaluation_id"]
    status = h.status(eid)
    assert status["status"] == "FAILED"
    assert status["failure"] == {"code": "UNSUPPORTED_TOOL_ORIGIN", "retryable": False}
    for what in ("pei", "d1"):
        got = h.client.get(f"{ENDPOINT}/{eid}/{what}",
                           headers={"Authorization": f"Bearer {PEI_TOKEN}"})
        assert got.status_code == 409
        assert got.json()["error"]["code"] == "EVALUATION_FAILED"
    assert server.resolves == before                 # no catalogue fetch
    assert h.engine.session_count() == 0             # no Evaluator, no S(t)


@pytest.mark.parametrize("extra", [{"provider_id": "hermes-agent"},
                                   {"mcp_server_id": "hermes"},
                                   {"mcp_server_id": None}])
def test_a_built_in_identity_field_is_rejected_today(server, extra):
    h = Harness(server.url)
    r = h.client.post(ENDPOINT, content=json.dumps(_pre_body(
        {"origin": "built_in", "tool_name": "terminal", **extra})).encode(),
        headers={"Content-Type": "application/json"})
    assert r.status_code == 400, r.text


def test_the_d1_context_requires_an_mcp_server_id_today():
    base = dict(request_id="r", evaluation_id="e", session_id="s", call_id="c",
                tool_name="terminal", profile_id="p", profile_version="v")
    with pytest.raises(D1ContextError):
        D1Context(mcp_server_id=None, **base)
    D1Context(mcp_server_id="google_workspace", **base)          # the MCP shape works


# ---------------------------------------------------------- TEST-ONLY probes

def _arsf_shape(schema):
    """TEST-ONLY mapping {parameters} -> {inputSchema}. Not an agreed rule."""
    return {"name": schema["name"], "description": schema.get("description", ""),
            "inputSchema": schema.get("parameters")}


def test_hermes_schema_shape_collapses_todays_tool_schema_hash(hermes):
    raw = hermes["schemas"]
    assert len({hashing.tool_schema_hash(s) for s in raw}) == 1          # binds nothing
    mapped = [_arsf_shape(s) for s in raw]
    assert len({hashing.tool_schema_hash(s) for s in mapped}) == len(mapped)


def test_core_evaluates_a_built_in_identity_with_no_mcp_server(hermes):
    tools = [_arsf_shape(s) for s in hermes["schemas"]]
    stand_in = classify_tools(tools, default_config(), server=None)     # TEST-ONLY
    ev = Evaluator(local_catalogue(stand_in, tools, server=None), server=None)
    ev.begin(data_source="SYNTHETIC")
    first = ev.evaluate_call("read_file", {"path": "notes/plan.txt"})
    assert first["identity"] == [None, "read_file"]
    fields = {f["field"]: f for f in first["policy_evaluation_input"]["fields"]}
    assert fields["provenance.CARRIES"]["state"] == "NO_EVIDENCE"
    ev.absorb_result(result="File ID: file-SYN-1\ncontent", execution="NOT_EXECUTED")
    second = ev.evaluate_call("terminal", {"command": "cat file-SYN-1"})
    f2 = {f["field"]: f for f in second["policy_evaluation_input"]["fields"]}
    [entry] = f2["state.trajectory"]["value"]
    assert (entry["tool"], entry["server"], entry["execution"]) == (
        "read_file", None, "NOT_EXECUTED")
    assert f2["state.held_identities"]["value"] == []                   # learned nothing
    assert all(v == [] for v in f2["state.capability"]["value"].values())
