"""Built-in tool supply and a mixed MCP + built-in session (overlay E3, 2026-11-11).

A synthetic HERMES_BUILTIN catalogue in the SPS 1.1 shape (source {tool_origin, agent_id, agent_version}, profile.tool
with agent_id and mcp_server_id null, core_result server = agent_id as the SPS classifier builds it), served next to a
synthetic MCP catalogue by a mock SPS that answers P9 per (tool_origin, source id).
"""
from __future__ import annotations

import copy
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api import EvaluationEngine, EvaluationStore, create_app
from runtime_api.catalogue_supply import CatalogueSupplier

import catalogue_v11_synthetic as syn

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/v1/runtime/evaluations"
PEI_TOKEN, RESULT_TOKEN = "e3-pei-token", "e3-result-token"
AGENT, AGENT_VERSION = "hermes-local-agent", "0.22.2"
SCENARIO = json.loads((ROOT / "examples" / "scenarios" / "gmail_protected_egress_direct.json").read_text("utf-8"))
SEARCH = SCENARIO["calls"][0]
BUILTIN_TOOLS = [
    {"name": "read_file", "description": "Read a text file from the local filesystem.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "File path"}},
                     "required": ["path"]}},
    {"name": "terminal", "description": "Run a shell command and return its output.",
     "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
]


def builtin_catalogue():
    cores = {c["tool"]: c for c in classify_tools(BUILTIN_TOOLS, default_config(), server=AGENT)}
    cat = syn.build(BUILTIN_TOOLS, cores, server=AGENT)
    source = {"tool_origin": "HERMES_BUILTIN", "agent_id": AGENT, "agent_version": AGENT_VERSION}
    cat["p8"]["snapshot"]["source"] = copy.deepcopy(source)
    for entry in cat["p8"]["profiles"]:
        t = entry["profile"]["tool"]
        entry["profile"]["tool"] = {"tool_origin": "HERMES_BUILTIN", "agent_id": AGENT, "agent_version": AGENT_VERSION,
                                    "mcp_server_id": None, "tool_name": t["tool_name"],
                                    "tool_schema_hash": t["tool_schema_hash"]}
    syn.rehash_snapshot(cat["p8"], cat["active"])
    cat["active"]["tool_origin"] = "HERMES_BUILTIN"
    return cat


def mcp_catalogue():
    tools = [t for t in load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")
             if t["name"] in ("search_gmail_messages", "get_gmail_message_content")]
    cores = {c["tool"]: c for c in classify_tools(tools, default_config(), server=syn.SERVER_ID)}
    return syn.build(tools, cores)


class MockSPS:
    def __init__(self, cats):
        self.cats = cats          # {(origin, source_id): {"active", "p8"}}
        self.asked = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path.startswith("/v1/capability-profiles/catalogues/active?"):
                    q = {k: v[0] for k, v in urllib.parse.parse_qs(self.path.split("?", 1)[1]).items()}
                    outer.asked.append(q)
                    key = (q.get("tool_origin"), q.get("mcp_server_id") or q.get("agent_id"))
                    if key in outer.cats:
                        return self._send(200, outer.cats[key]["active"])
                    return self._send(428, {"error": {"code": "METADATA_REQUIRED", "message": "x", "retryable": False}})
                cid = urllib.parse.unquote(self.path.rsplit("/", 1)[1])
                for c in outer.cats.values():
                    if c["p8"]["catalogue"]["catalogue_id"] == cid:
                        return self._send(200, c["p8"])
                self._send(404, {"error": {"code": "CATALOGUE_NOT_FOUND", "message": "x", "retryable": False}})

            def log_message(self, *a):
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class H:
    def __init__(self, url, *, agent=AGENT, multi_source=True):
        self.store = EvaluationStore()
        self.engine = EvaluationEngine(multi_source=multi_source)
        self.client = TestClient(create_app(
            self.store, supplier=CatalogueSupplier(url, timeout=10.0, synchronous=True, builtin_agent_id=agent),
            engine=self.engine, pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN), raise_server_exceptions=True)
        self.epochs = {}

    def pre(self, session, call_id, tool, arguments):
        cont = {"state_epoch": self.epochs[session]} if session in self.epochs else {"session_start": True}
        body = {"request_id": f"r-{session}-{call_id}", "session_id": session, "call_id": call_id, "tool": tool,
                "arguments": arguments, "context": {"data_source": "SYNTHETIC", "continuity": cont}}
        r = self.client.post(ENDPOINT, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        if r.status_code == 202 and session not in self.epochs and r.json().get("status") != "FAILED":
            self.epochs[session] = r.json().get("state_epoch")
        return r

    def status(self, eid):
        return self.client.get(f"{ENDPOINT}/{eid}").json()

    def read(self, eid, what):
        return self.client.get(f"{ENDPOINT}/{eid}/{what}", headers={"Authorization": f"Bearer {PEI_TOKEN}"})

    def result(self, eid, session, call_id, execution, result):
        body = {"request_id": f"res-{session}-{call_id}", "session_id": session, "call_id": call_id,
                "execution": execution, "result": result}
        return self.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(body).encode(),
                                headers={"Content-Type": "application/json", "Authorization": f"Bearer {RESULT_TOKEN}"})


def fields(pei):
    return {f["field"]: f for f in pei["policy_evaluation_input"]["fields"]}


@pytest.fixture(scope="module")
def cats():
    return {("HERMES_BUILTIN", AGENT): builtin_catalogue(), ("MCP", syn.SERVER_ID): mcp_catalogue()}


BI = {"origin": "built_in", "tool_name": "read_file", "agent_id": AGENT}
MCP = {"origin": "mcp", "tool_name": "search_gmail_messages", "mcp_server_id": syn.SERVER_ID}


def test_a_built_in_call_is_supplied_from_its_own_catalogue(cats):
    with MockSPS(cats) as sps:
        h = H(sps.url)
        r = h.pre("s1", "c1", BI, {"path": "notes/plan.txt"}).json()
        st = h.status(r["evaluation_id"])
        assert st["status"] == "PEI_READY", st
        assert sps.asked == [{"tool_origin": "HERMES_BUILTIN", "agent_id": AGENT}]
        assert st["profile_supply"]["catalogue_id"] == cats[("HERMES_BUILTIN", AGENT)]["active"]["catalogue_id"]
        d1 = h.read(r["evaluation_id"], "d1").json()
        assert d1["policy_evaluation_input"]["tool"] == {"origin": "built_in", "mcp_server_id": None,
                                                         "tool_name": "read_file"}


@pytest.mark.parametrize("tool,agent", [({"origin": "built_in", "tool_name": "read_file"}, AGENT),
                                        ({**BI, "agent_id": "someone-else"}, AGENT),
                                        (BI, None)])
def test_a_built_in_call_without_the_configured_agent_is_refused(cats, tool, agent):
    with MockSPS(cats) as sps:
        h = H(sps.url, agent=agent)
        import os
        if agent is None:
            os.environ.pop("ARSF_BUILTIN_AGENT_ID", None)
        r = h.pre("s1", "c1", tool, {"path": "x"}).json()
        assert h.status(r["evaluation_id"])["failure"]["code"] == "UNSUPPORTED_TOOL_ORIGIN"
        assert sps.asked == []


def test_a_built_in_profile_that_names_an_mcp_server_is_not_accepted(cats):
    bad = copy.deepcopy(cats)
    entry = bad[("HERMES_BUILTIN", AGENT)]["p8"]["profiles"][0]
    entry["profile"]["tool"]["mcp_server_id"] = "evil"
    syn.reseal(entry)
    with MockSPS(bad) as sps:
        h = H(sps.url)
        r = h.pre("s1", "c1", BI, {"path": "x"}).json()
        st = h.status(r["evaluation_id"])
        assert st["status"] == "FAILED" and st["failure"]["code"] != "UNSUPPORTED_TOOL_ORIGIN"


def test_one_state_across_an_mcp_and_a_built_in_source(cats):
    with MockSPS(cats) as sps:
        h = H(sps.url)
        a = h.pre("s1", "c1", MCP, SEARCH["arguments"]).json()
        assert h.status(a["evaluation_id"])["status"] == "PEI_READY"
        assert h.result(a["evaluation_id"], "s1", "c1", "EXECUTED", SEARCH["result"]).status_code == 200
        b = h.pre("s1", "c2", BI, {"path": "message-A"}).json()
        st = h.status(b["evaluation_id"])
        assert st["status"] == "PEI_READY", st
        f = fields(h.read(b["evaluation_id"], "pei").json())
        assert "message-A" in f["state.held_identities"]["value"]
        assert [(e["server"], e["tool"], e["execution"]) for e in f["state.trajectory"]["value"]] == [
            (syn.SERVER_ID, "search_gmail_messages", "EXECUTED")]
        assert set(h.engine._get_session("s1").pins) == {syn.SERVER_ID, AGENT}


def test_without_multi_source_a_built_in_call_cannot_join_an_mcp_session(cats):
    with MockSPS(cats) as sps:
        h = H(sps.url, multi_source=False)
        a = h.pre("s1", "c1", MCP, SEARCH["arguments"]).json()
        h.result(a["evaluation_id"], "s1", "c1", "EXECUTED", SEARCH["result"])
        b = h.pre("s1", "c2", BI, {"path": "message-A"}).json()
        assert h.status(b["evaluation_id"])["failure"]["code"] == "SESSION_CONTEXT_MISMATCH"
