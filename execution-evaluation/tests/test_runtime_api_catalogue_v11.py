"""Runtime API in Catalogue / Profile Schema 1.1 mode (opt-in), end to end
through the real app, store, supplier and engine against an in-process MOCK
1.1 Profile Server serving SYNTHETIC catalogues (catalogue_v11_synthetic.py).

Not the Golden Fixture and not the real server (that path is verified separately: test_catalogue_v11_golden.py and the live joint verification of 2026-10-28).
"""

from __future__ import annotations

import copy
import json
import re
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

import profiler.classifier as classifier_module
import runtime_api.engine as engine_module
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api import EvaluationEngine, EvaluationStore, ProfileSupplier, create_app
from runtime_api import __main__ as entry
from runtime_api.catalogue_supply import (ENV_SUPPLY_MODE, CatalogueSupplier,
                                          supplier_from_environment,
                                          supply_mode_from_environment)

import catalogue_v11_synthetic as syn

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/v1/runtime/evaluations"
PEI_TOKEN, RESULT_TOKEN = "v11-pei-read-token", "v11-result-write-token"
ME = "agent@example-corp.test"
ACTIVE_PATH = "/v1/capability-profiles/catalogues/active"
CATALOGUE_PREFIX = "/v1/capability-profiles/catalogues/"
SEARCH_RESULT = "Found 1 file:\n  Name: budget.xlsx (ID: file-SYN-1)\n"


@pytest.fixture(scope="module")
def tools():
    return syn.normalized(load_metadata(ROOT / "examples" / "metadata" /
                                        "google_workspace_tools.json"))


@pytest.fixture(scope="module")
def cores(tools):
    return {c["tool"]: c for c in classify_tools(tools, default_config(), server=syn.SERVER_ID)}


@pytest.fixture(scope="module")
def catalogues(tools, cores):
    # Two catalogues of the SAME snapshot (same Source and metadata_hash) that
    # differ only in the classifier -- so their catalogue_ids differ. Keys are
    # test aliases; the real ids are derived (cid/sid below).
    return {"cat-SYN-A": syn.build(tools, cores),
            "cat-SYN-B": syn.build(tools, cores,
                                   classifier={"name": "ctrlai-static-classifier",
                                               "version": "SYNTHETIC-2"})}


@pytest.fixture(scope="module")
def extra_corpus(tools):
    """A SYNTHETIC tool that exists only in the server's snapshot. Classified
    here by the test HARNESS (building the server's answer), before the
    autouse guard forbids classification for the path under test."""
    extra = {"name": "zz_synthetic_only_tool_SYN", "description": "Read a SYNTHETIC record.",
             "inputSchema": {"type": "object", "properties": {"record_id": {"type": "string"}}}}
    corpus = syn.normalized([*tools, extra])
    found = {c["tool"]: c for c in classify_tools(corpus, default_config(), server=syn.SERVER_ID)}
    return corpus, found, extra


@pytest.fixture(autouse=True)
def no_local_classification(monkeypatch, cores, extra_corpus):
    calls = []

    def forbidden(*a, **k):
        calls.append(1)
        raise AssertionError("local classification on the 1.1 Runtime path")
    monkeypatch.setattr(classifier_module, "classify_tools", forbidden)
    monkeypatch.setattr(classifier_module, "classify_tool", forbidden)
    import runtime.gateway as gateway_module
    assert not hasattr(gateway_module, "classify_tools"), "runtime.gateway must not import the static classifier"
    yield calls
    assert calls == [], "local classify_tools was reached"


def cid(cats, alias):
    return cats[alias]["p8"]["catalogue"]["catalogue_id"]


def sid(cats, alias):
    return cats[alias]["p8"]["catalogue"]["snapshot_id"]


class Mock11:
    """ACTIVE + P8 by id; counts every request; POST (1.0 resolve) is
    counted and refused, so any 1.0 fallback would show up."""

    def __init__(self, catalogues, active_id="cat-SYN-A"):
        self.catalogues = copy.deepcopy(catalogues)
        self.active_id = active_id
        self.active_override = None      # (code, body) instead of ACTIVE
        self.after_active = None         # called after ACTIVE was answered
        self.p8_override = None          # f(catalogue_id) -> (code, body)
        self.counts = {"active": 0, "p8": {}, "resolve": 0}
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
                if self.path.startswith(ACTIVE_PATH + "?"):
                    outer.counts["active"] += 1
                    q = urllib.parse.parse_qs(self.path.split("?", 1)[1])
                    assert q == {"tool_origin": ["MCP"], "mcp_server_id": [syn.SERVER_ID]}, q
                    if outer.active_override:
                        self._send(*outer.active_override)
                    else:
                        self._send(200, outer.catalogues[outer.active_id]["active"])
                    if outer.after_active:
                        outer.after_active(outer)
                    return
                real = urllib.parse.unquote(self.path[len(CATALOGUE_PREFIX):])
                alias = next((a for a, c in outer.catalogues.items()
                              if c["p8"]["catalogue"]["catalogue_id"] == real), real)
                outer.counts["p8"][alias] = outer.counts["p8"].get(alias, 0) + 1
                if outer.p8_override:
                    return self._send(*outer.p8_override(alias))
                if alias in outer.catalogues:
                    return self._send(200, outer.catalogues[alias]["p8"])
                self._send(404, {"request_id": None, "status": "CATALOGUE_NOT_FOUND",
                                 "error": {"code": "CATALOGUE_NOT_FOUND", "message": "x",
                                           "retryable": False}})

            def do_POST(self):
                outer.counts["resolve"] += 1
                self._send(500, {"error": "1.0 resolve must not be called in 1.1 mode"})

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


class H11:
    def __init__(self, url, *, catalogue_ttl=300.0):
        self.store, self.engine = EvaluationStore(), EvaluationEngine()
        self.supplier = CatalogueSupplier(url, timeout=10.0, synchronous=True,
                                          catalogue_ttl=catalogue_ttl)
        self.client = TestClient(create_app(self.store, supplier=self.supplier,
                                            engine=self.engine,
                                            pei_auth_token=PEI_TOKEN,
                                            result_auth_token=RESULT_TOKEN),
                                 raise_server_exceptions=True)

    # Session continuity (2026-11-05): what a correct Adapter does -- the first
    # PRE of a session declares a start, later PREs carry the epoch from that
    # start's receipt, and a replay keeps the bytes it first sent.
    def _continuity(self, session, call_id):
        # Lazily created: subclasses may build their own __init__.
        continuities = self.__dict__.setdefault("_continuities", {})
        epochs = self.__dict__.setdefault("_epochs", {})
        key = (session, call_id)
        if key not in continuities:
            epoch = epochs.get(session)
            continuities[key] = ({"state_epoch": epoch} if epoch is not None
                                 else {"session_start": True})
        return continuities[key]

    def _bind(self, session, receipt):
        epochs = self.__dict__.setdefault("_epochs", {})
        if (receipt.get("status") != "FAILED" and session not in epochs
                and isinstance(receipt.get("state_epoch"), str)):
            epochs[session] = receipt["state_epoch"]

    def pre(self, session, call_id, tool, arguments, *, origin="mcp", request_id=None, continuity=None):
        t = {"origin": origin, "tool_name": tool}
        if origin == "mcp":
            t["mcp_server_id"] = syn.SERVER_ID
        body = {"request_id": request_id or f"req-{session}-{call_id}",
                "session_id": session, "call_id": call_id, "tool": t,
                "arguments": arguments,
                "context": {"data_source": "SYNTHETIC",
                            "continuity": continuity or self._continuity(session, call_id)}}
        r = self.client.post(ENDPOINT, content=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"})
        if r.status_code == 202:
            self._bind(session, r.json())
        return r

    def status(self, eid):
        return self.client.get(f"{ENDPOINT}/{eid}").json()

    def read(self, eid, what):
        return self.client.get(f"{ENDPOINT}/{eid}/{what}",
                               headers={"Authorization": f"Bearer {PEI_TOKEN}"})

    def result(self, eid, session, call_id, execution, result):
        body = {"request_id": f"res-{session}-{call_id}", "session_id": session,
                "call_id": call_id, "execution": execution, "result": result}
        return self.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(body).encode(),
                                headers={"Content-Type": "application/json",
                                         "Authorization": f"Bearer {RESULT_TOKEN}"})


def search(h, session, call_id="c1"):
    return h.pre(session, call_id, "search_drive_files", {"query": "budget", "user_google_email": ME})


def _schemas():
    paths = [ROOT.parent / "policy-decision" / "docs" / "contract" / "pei-1.1.schema.json"]
    if os.environ.get("ARSF_PEI_SCHEMA"):
        paths.append(Path(os.environ["ARSF_PEI_SCHEMA"]))
    return [jsonschema.Draft202012Validator(json.loads(p.read_text("utf-8")))
            for p in paths if p.is_file()]


# ----------------------------------------------------------- the 1.1 path

def test_a_1_1_pre_uses_only_the_verified_snapshot_and_profiles(catalogues, cores, monkeypatch):
    seen = []
    real = engine_module.Evaluator

    class Spy(real):
        def __init__(self, catalogue, *a, **k):
            seen.append((copy.deepcopy(list(catalogue.tools)), copy.deepcopy(list(catalogue.entries))))
            super().__init__(catalogue, *a, **k)
    monkeypatch.setattr(engine_module, "Evaluator", Spy)
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        r = search(h, "s1")
        assert r.status_code == 202
        body = r.json()
        assert body["status"] == "PEI_READY"
        for forbidden in ("decision", "directive", "verdict", "allow"):
            assert forbidden not in body
        view = h.status(body["evaluation_id"])
        supply = view["profile_supply"]
        assert {k: supply[k] for k in ("supply_mode", "profile_schema_version",
                                       "catalogue_id", "snapshot_id", "metadata_hash",
                                       "catalogue_size")} == {
            "supply_mode": "catalogue-1.1", "profile_schema_version": "1.1",
            "catalogue_id": cid(catalogues, "cat-SYN-A"), "snapshot_id": sid(catalogues, "cat-SYN-A"),
            "metadata_hash": catalogues["cat-SYN-A"]["p8"]["snapshot"]["metadata_hash"],
            "catalogue_size": len(cores)}
        # accepted_at: when this evaluation's supply accepted the served
        # catalogue; verified_at is the same instant under its older name and
        # does not claim an independent static verification (2026-10-30).
        assert supply["accepted_at"] == supply["verified_at"]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", supply["accepted_at"])
        pei = h.read(body["evaluation_id"], "pei").json()
        assert pei["stage"] == "PRE_EXECUTION"
        served = next(e for e in catalogues["cat-SYN-A"]["p8"]["profiles"]
                      if e["profile"]["tool"]["tool_name"] == "search_drive_files")
        assert pei["profile_ref"] == {
            "profile_id": served["profile"]["profile_id"],
            "profile_version": served["profile"]["profile_version"],
            "profile_digest": served["integrity"]["profile_digest"],
            "profile_schema_version": "1.1", "catalogue_id": cid(catalogues, "cat-SYN-A"),
            "snapshot_id": sid(catalogues, "cat-SYN-A")}
        d1 = h.read(body["evaluation_id"], "d1").json()
        ref = d1["policy_evaluation_input"]["static_profile_ref"]
        assert ref == {k: pei["profile_ref"][k] for k in ("profile_id", "profile_version", "profile_digest")}
        assert d1["policy_evaluation_input"]["tool"] == {"mcp_server_id": syn.SERVER_ID,
                                                         "tool_name": "search_drive_files"}
        fields = {f["field"]: {k: v for k, v in f.items() if k != "field"}
                  for f in pei["policy_evaluation_input"]["fields"]}
        evv = d1["policy_evaluation_input"]["evidence_view"]
        assert all(evv[p.split(".", 1)[0]][p.split(".", 1)[1]] == s for p, s in fields.items())
        for schema in _schemas():
            assert not list(schema.iter_errors(d1))
        # the documented Runtime API shapes (OpenAPI) still describe 1.1 answers
        from runtime_api import openapi_docs as docs
        for shape, value in ((docs.STATUS_SCHEMA, view), (docs.PEI_SCHEMA, pei)):
            assert not list(jsonschema.Draft202012Validator(shape).iter_errors(value))
        assert srv.counts == {"active": 1, "p8": {"cat-SYN-A": 1}, "resolve": 0}
    (tools_in, classified_in), = seen
    assert tools_in == catalogues["cat-SYN-A"]["p8"]["snapshot"]["tools"]
    assert classified_in == [cores[t["name"]] for t in tools_in]


def test_the_server_snapshot_not_a_local_file_is_the_source_of_truth(extra_corpus):
    corpus, extra_cores, extra = extra_corpus
    cats = {"cat-SYN-A": syn.build(corpus, extra_cores)}
    with Mock11(cats) as srv:
        h = H11(srv.url)
        r = h.pre("s-extra", "c1", extra["name"], {"record_id": "rec-SYN-1"})
        assert r.json()["status"] == "PEI_READY"
        # the same request in the default 1.0 mode is judged against the
        # repository's local snapshot, which does not hold that tool
        h10 = TestClient(create_app(EvaluationStore(), supplier=ProfileSupplier(
            srv.url, synchronous=True), engine=EvaluationEngine()))
        body = {"request_id": "r10", "session_id": "s10", "call_id": "c1",
                "tool": {"origin": "mcp", "mcp_server_id": syn.SERVER_ID,
                         "tool_name": extra["name"]},
                "arguments": {"record_id": "rec-SYN-1"},
                "context": {"data_source": "SYNTHETIC", "continuity": {"session_start": True}}}
        r10 = h10.post(ENDPOINT, content=json.dumps(body).encode(),
                       headers={"Content-Type": "application/json"}).json()
        assert h10.get(r10["status_url"]).json()["failure"]["code"] == "TOOL_NOT_IN_METADATA"
        assert srv.counts["resolve"] == 0


# ------------------------------------------------------------- failures

def _tamper_digest(cats):
    cats["cat-SYN-A"]["p8"]["profiles"][5]["integrity"]["profile_digest"] = "sha256:" + "2" * 64


def _other_snapshot_ref(cats):
    # a profile that names another snapshot than the catalogue it is served in
    cats["cat-SYN-A"]["p8"]["profiles"][5]["profile"]["snapshot_id"] = "snap-" + "3" * 64


def _drop_profile(cats):
    cats["cat-SYN-A"]["p8"]["profiles"].pop(5)


def test_a_digest_that_does_not_recompute_is_carried_not_checked(catalogues):
    """TRUST MODEL (2026-10-30): the Static Profile Server owns the static
    content and its digests. ARSF no longer recomputes profile_digest (nor
    profile_id/version, tool_schema_hash, metadata_hash): a served digest that
    would not recompute is NOT a failure here -- the catalogue is accepted and
    the digest is carried into profile_ref exactly as served, as provenance.
    (Before 2026-10-30 this case was PROFILE_INTEGRITY_MISMATCH.)"""
    cats = copy.deepcopy(catalogues)
    _tamper_digest(cats)
    tampered = cats["cat-SYN-A"]["p8"]["profiles"][5]
    with Mock11(cats) as srv:
        h = H11(srv.url)
        body = h.pre("s-trust", "c1", tampered["profile"]["tool"]["tool_name"],
                     {"query": "x", "user_google_email": ME}).json()
        assert body["status"] == "PEI_READY"
        pei = h.read(body["evaluation_id"], "pei").json()
        assert pei["profile_ref"]["profile_digest"] == "sha256:" + "2" * 64
        assert srv.counts["resolve"] == 0


@pytest.mark.parametrize("prepare,tool,expected", [
    (_other_snapshot_ref, "search_drive_files", ("PROFILE_BINDING_MISMATCH", False)),
    (_drop_profile, "search_drive_files", ("PROFILE_CATALOGUE_INCOMPLETE", False)),
    (lambda s: setattr(s, "active_override", (404, {"error": "none"})), "search_drive_files",
     ("CATALOGUE_UNAVAILABLE", False)),
    (lambda s: setattr(s, "p8_override", lambda cid: (200, s.catalogues["cat-SYN-B"]["p8"])),
     "search_drive_files", ("CATALOGUE_BINDING_MISMATCH", False)),
    (lambda s: setattr(s, "active_override", (503, {"error": "busy"})), "search_drive_files",
     ("PROFILE_SERVER_UNAVAILABLE", True)),
    (None, "not_in_the_snapshot_SYN", ("TOOL_NOT_IN_METADATA", False)),
], ids=["other_snapshot_ref", "missing_profile", "no_active", "p8_other_catalogue", "server_503", "tool_absent"])
def test_every_1_1_failure_is_loud_makes_no_pei_and_never_falls_back(catalogues, prepare, tool, expected):
    cats = copy.deepcopy(catalogues)
    if prepare in (_other_snapshot_ref, _drop_profile):
        prepare(cats)
    with Mock11(cats) as srv:
        if prepare not in (None, _other_snapshot_ref, _drop_profile):
            prepare(srv)
        h = H11(srv.url)
        body = h.pre("s-fail", "c1", tool, {"query": "x", "user_google_email": ME}).json()
        assert body["status"] == "FAILED"
        view = h.status(body["evaluation_id"])
        assert view["failure"] == {"code": expected[0], "retryable": expected[1]}
        from runtime_api import openapi_docs as docs
        assert expected[0] in docs.FAILURE_CODES
        assert "profile_supply" not in view
        for what in ("pei", "d1"):
            r = h.read(body["evaluation_id"], what)
            assert r.status_code == 409 and r.json()["error"]["code"] == "EVALUATION_FAILED"
        assert srv.counts["resolve"] == 0, "no 1.0 fallback"
        assert h.engine.session_count() == 0


def test_an_unreachable_server_is_retryable_and_not_a_fallback():
    h = H11("http://127.0.0.1:9")
    body = search(h, "s-down").json()
    assert h.status(body["evaluation_id"])["failure"] == {
        "code": "PROFILE_SERVER_UNAVAILABLE", "retryable": True}


def test_built_in_stays_unsupported_without_any_server_call(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        body = h.pre("s-bi", "c1", "read_file", {"path": "/tmp/x"}, origin="built_in").json()
        assert h.status(body["evaluation_id"])["failure"] == {
            "code": "UNSUPPORTED_TOOL_ORIGIN", "retryable": False}
        assert srv.counts == {"active": 0, "p8": {}, "resolve": 0}


# --------------------------------------------- pinning, sessions and cache

def test_active_switching_during_the_lookup_does_not_move_the_pin(catalogues):
    with Mock11(catalogues) as srv:
        srv.after_active = lambda s: setattr(s, "active_id", "cat-SYN-B")
        h = H11(srv.url)
        body = search(h, "s-pin").json()
        assert body["status"] == "PEI_READY"
        assert h.status(body["evaluation_id"])["profile_supply"]["catalogue_id"] == cid(catalogues, "cat-SYN-A")
        assert h.read(body["evaluation_id"], "pei").json()["profile_ref"]["catalogue_id"] == cid(catalogues, "cat-SYN-A")
        assert srv.counts["p8"] == {"cat-SYN-A": 1}         # never fetched B
        assert srv.active_id == "cat-SYN-B"


def test_a_session_whose_catalogue_was_superseded_fails_explicitly(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        first = search(h, "s-old").json()
        assert first["status"] == "PEI_READY"
        assert h.result(first["evaluation_id"], "s-old", "c1", "EXECUTED", SEARCH_RESULT).status_code == 200
        index_before = h.engine._get_session("s-old").evaluator.session.index
        srv.active_id = "cat-SYN-B"
        for call in ("c2", "c3"):
            body = h.pre("s-old", call, "get_drive_file_content",
                         {"file_id": "file-SYN-1", "user_google_email": ME}).json()
            assert h.status(body["evaluation_id"])["failure"] == {
                "code": "SESSION_CATALOGUE_CHANGED", "retryable": False}
            from runtime_api import openapi_docs as docs
            assert "SESSION_CATALOGUE_CHANGED" in docs.FAILURE_CODES
        state = h.engine._get_session("s-old")
        assert state.evaluator.session.index == index_before          # S(t) untouched
        assert state.catalogue_key[3] == cid(catalogues, "cat-SYN-A")   # not rebuilt, not mixed
        fresh = search(h, "s-new").json()
        assert fresh["status"] == "PEI_READY"
        assert h.status(fresh["evaluation_id"])["profile_supply"]["catalogue_id"] == cid(catalogues, "cat-SYN-B")


def test_the_accepted_catalogue_is_cached_by_catalogue_id(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        a1, a2 = search(h, "s-c1").json(), search(h, "s-c2").json()
        assert srv.counts["active"] == 2 and srv.counts["p8"] == {"cat-SYN-A": 1}
        s1, s2 = h.status(a1["evaluation_id"])["profile_supply"], h.status(a2["evaluation_id"])["profile_supply"]
        assert s2.get("reused") is True and "reused" not in s1
        # A cache hit still stamps ITS OWN accepted_at (the moment this
        # evaluation's supply accepted the catalogue), not the first fetch's.
        assert "accepted_at" in s1 and "accepted_at" in s2
        assert s2["accepted_at"] >= s1["accepted_at"]
        assert s2["verified_at"] == s2["accepted_at"]
        # same Source and metadata_hash, other catalogue and classifier: a new fetch
        assert (catalogues["cat-SYN-A"]["active"]["metadata_hash"]
                == catalogues["cat-SYN-B"]["active"]["metadata_hash"])
        assert cid(catalogues, "cat-SYN-A") != cid(catalogues, "cat-SYN-B")
        srv.active_id = "cat-SYN-B"
        b1 = search(h, "s-c3").json()
        assert srv.counts["p8"] == {"cat-SYN-A": 1, "cat-SYN-B": 1}
        assert h.status(b1["evaluation_id"])["profile_supply"]["catalogue_id"] == cid(catalogues, "cat-SYN-B")


def test_one_catalogue_id_with_changed_content_is_a_binding_failure(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        assert search(h, "s-x1").json()["status"] == "PEI_READY"
        # Same catalogue_id, a binding that no identifier recipe covers: only
        # the cache-binding comparison can notice it.
        srv.catalogues["cat-SYN-A"]["active"]["tool_count"] += 1
        body = search(h, "s-x2").json()
        assert h.status(body["evaluation_id"])["failure"]["code"] == "CATALOGUE_BINDING_MISMATCH"


def test_ttl_zero_fetches_the_catalogue_every_time(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url, catalogue_ttl=0)
        search(h, "s-t1"); search(h, "s-t2")
        assert srv.counts["p8"] == {"cat-SYN-A": 2}


# ------------------------------- receipts, idempotency and result callback

def test_idempotency_and_callbacks_behave_as_in_1_0(catalogues):
    with Mock11(catalogues) as srv:
        h = H11(srv.url)
        first = search(h, "s-i").json()
        replay = search(h, "s-i").json()
        assert replay["evaluation_id"] == first["evaluation_id"]
        assert srv.counts["active"] == 1                      # no new supply job
        conflict = h.pre("s-i", "c1", "search_drive_files", {"query": "other", "user_google_email": ME})
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        pei_before = h.read(first["evaluation_id"], "pei").json()["policy_evaluation_input"]
        cb = h.result(first["evaluation_id"], "s-i", "c1", "EXECUTED", SEARCH_RESULT)
        assert cb.status_code == 200 and cb.json()["result_summary"]["newly_held_count"] == 1
        again = h.result(first["evaluation_id"], "s-i", "c1", "EXECUTED", SEARCH_RESULT)
        assert again.json() == cb.json()
        other = h.result(first["evaluation_id"], "s-i", "c1", "NOT_EXECUTED", SEARCH_RESULT)
        assert other.status_code == 409 and other.json()["error"]["code"] == "STATE_CONFLICT"
        assert h.read(first["evaluation_id"], "pei").json()["policy_evaluation_input"] == pei_before
        nxt = h.pre("s-i", "c2", "get_drive_file_content", {"file_id": "file-SYN-1", "user_google_email": ME}).json()
        assert nxt["status"] == "PEI_READY"
        fields = {f["field"]: f for f in h.read(nxt["evaluation_id"], "pei").json()["policy_evaluation_input"]["fields"]}
        assert fields["provenance.CARRIES"]["value"] == ["file-SYN-1"]
        assert fields["state.held_identities"]["value"] == ["file-SYN-1"]


# ------------------------------------------------------- mode selection

def test_the_default_mode_is_catalogue_1_1_and_1_0_is_explicit_legacy(caplog):
    """COMPATIBILITY CHANGE (2026-10-30): unset = catalogue-1.1. The legacy
    1.0 supplier is still selectable, only by name, and announces itself."""
    assert supply_mode_from_environment({}) == "catalogue-1.1"
    assert supply_mode_from_environment({ENV_SUPPLY_MODE: ""}) == "catalogue-1.1"
    s = supplier_from_environment({"ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:8000"})
    assert type(s) is CatalogueSupplier and s.base_url == "http://127.0.0.1:8000"
    s = supplier_from_environment({ENV_SUPPLY_MODE: "Catalogue-1.1",
                                   "ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:8000"})
    assert type(s) is CatalogueSupplier and s.base_url == "http://127.0.0.1:8000"
    import logging
    with caplog.at_level(logging.WARNING, logger="arsf.runtime_api"):
        assert type(supplier_from_environment({ENV_SUPPLY_MODE: "resolve-1.0"})) is ProfileSupplier
    assert any("LEGACY" in r.getMessage() for r in caplog.records)
    # The CLI builds its supplier itself (build_supplier); the announcement
    # must reach a real server start too, not only the environment helper.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="arsf.runtime_api"):
        served = {}
        assert entry.main([], environ={ENV_SUPPLY_MODE: "resolve-1.0",
                                       "ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:8000"},
                          serve=lambda app, host, port: served.update(host=host, port=port)) == 0
    assert served and any("LEGACY" in r.getMessage() for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="arsf.runtime_api"):
        assert entry.main([], environ={"ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:8000"},
                          serve=lambda *a: None) == 0
    assert not any("LEGACY" in r.getMessage() for r in caplog.records)


def test_an_unknown_mode_stops_start_up_without_echoing_it(capsys):
    with pytest.raises(ValueError) as exc:
        supply_mode_from_environment({ENV_SUPPLY_MODE: "secret-looking-value"})
    assert "secret-looking-value" not in str(exc.value)
    code = entry.main(["--print-config"], environ={ENV_SUPPLY_MODE: "secret-looking-value"},
                      serve=lambda *a: None)
    err = capsys.readouterr().err
    assert code == 2 and ENV_SUPPLY_MODE in err and "secret-looking-value" not in err


def test_print_config_shows_the_supply_mode(capsys):
    assert entry.main(["--print-config"], environ={}, serve=lambda *a: None) == 0
    assert json.loads(capsys.readouterr().out)["profile_supply"] == {"mode": "catalogue-1.1"}
    assert entry.main(["--print-config"], environ={ENV_SUPPLY_MODE: "resolve-1.0"},
                      serve=lambda *a: None) == 0
    assert json.loads(capsys.readouterr().out)["profile_supply"] == {"mode": "resolve-1.0"}
