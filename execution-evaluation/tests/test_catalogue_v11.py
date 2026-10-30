"""Catalogue / Profile Schema 1.1 consumer: the verifier and the client.

Inputs are SYNTHETIC responses built from the agreed contract text
(catalogue_v11_synthetic.py) -- NOT a Golden Fixture from the Static Profile
Server, which has not implemented P8/P9 yet. Live 1.1 HTTP integration with
that server is NOT exercised here (nothing to call).
"""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import profiler.classifier as classifier_module
from capability_supply import hashing_v11
from capability_supply.catalogue_v11 import (get_active, get_catalogue,
                                             verify_active, verify_catalogue)
from capability_supply.errors import (BindingMismatch, CatalogueMismatch,
                                      CatalogueUnavailable, ExpiredProfile,
                                      IncompleteCatalogue, IntegrityMismatch,
                                      InvalidResponse, ServerUnavailable)
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config

import catalogue_v11_synthetic as syn

ROOT = Path(__file__).resolve().parents[1]
SERVER = syn.SERVER_ID


@pytest.fixture(scope="module")
def tools():
    return syn.normalized(load_metadata(ROOT / "examples" / "metadata" /
                                        "google_workspace_tools.json"))


@pytest.fixture(scope="module")
def cores(tools):
    # Test HARNESS only: the path under test never classifies.
    return {c["tool"]: c for c in classify_tools(tools, default_config(), server=SERVER)}


@pytest.fixture()
def bodies(tools, cores):
    return syn.build(tools, cores)


@pytest.fixture(autouse=True)
def no_local_classification(monkeypatch, cores):
    def forbidden(*a, **k):
        raise AssertionError("local classification on the 1.1 consumer path")
    monkeypatch.setattr(classifier_module, "classify_tools", forbidden)
    monkeypatch.setattr(classifier_module, "classify_tool", forbidden)


def verify(b, **kw):
    active = verify_active(b["active"], mcp_server_id=SERVER)
    return verify_catalogue(active, b["p8"], mcp_server_id=SERVER, **kw)


def entry(b, name):
    return next(e for e in b["p8"]["profiles"] if e["profile"]["tool"]["tool_name"] == name)


# ------------------------------------------------------------- the good path

def test_a_consistent_catalogue_verifies_whole(bodies, tools, cores):
    v = verify(bodies)
    assert (v.catalogue_id, v.snapshot_id, v.profile_schema_version) == (
        "cat-SYN-A", "snap-SYN-A", "1.1")
    assert v.metadata_hash == bodies["active"]["catalogue"]["metadata_hash"]
    assert [t["name"] for t in v.tools] == [t["name"] for t in tools]
    assert list(v.tools) == tools                      # the snapshot, untouched
    assert [e["tool"] for e in v.entries] == [t["name"] for t in tools]
    assert v.entries[0] == cores[tools[0]["name"]]     # core_result verbatim
    ref = v.refs["search_drive_files"]
    assert ref["catalogue_id"] == "cat-SYN-A" and ref["profile_schema_version"] == "1.1"
    assert ref["profile_digest"] == entry(bodies, "search_drive_files")["integrity"]["profile_digest"]
    assert v.earliest_expiry is None


def test_the_recipes_agree_with_an_independent_implementation(bodies):
    snap = bodies["p8"]["snapshot"]
    assert hashing_v11.snapshot_metadata_hash(snap) == snap["metadata_hash"]
    p = entry(bodies, "search_drive_files")["profile"]
    assert hashing_v11.profile_version(p) == p["profile_version"]
    assert hashing_v11.profile_digest(p) == entry(bodies, "search_drive_files")["integrity"]["profile_digest"]


def test_profiles_are_matched_by_identity_not_position(bodies):
    bodies["p8"]["profiles"].reverse()
    assert len(verify(bodies).entries) == len(bodies["p8"]["snapshot"]["tools"])


def test_fields_outside_the_hash_input_do_not_move_the_hash(bodies):
    bodies["p8"]["snapshot"]["normalizer_version"] = "norm-SYN-9"
    verify(bodies)


# ------------------------------------------------- snapshot / catalogue level

def test_a_tampered_snapshot_hash_is_refused(bodies):
    bodies["p8"]["snapshot"]["metadata_hash"] = "sha256:" + "0" * 64
    with pytest.raises(CatalogueMismatch, match="recomputed"):
        verify(bodies)


def test_an_edited_tool_without_a_new_hash_is_refused(bodies):
    bodies["p8"]["snapshot"]["tools"][0]["description"] = "SYNTHETIC edit"
    with pytest.raises(CatalogueMismatch, match="recomputed"):
        verify(bodies)


def test_a_consistently_rehashed_snapshot_still_disagrees_with_active(bodies):
    bodies["p8"]["snapshot"]["tools"][0]["description"] = "SYNTHETIC edit"
    syn.rehash_snapshot(bodies["p8"])          # ACTIVE keeps the old hash
    with pytest.raises(CatalogueMismatch, match="metadata_hash"):
        verify(bodies)


def test_p8_for_another_catalogue_id_is_refused(bodies):
    bodies["p8"]["catalogue"]["catalogue_id"] = "cat-SYN-B"
    with pytest.raises(CatalogueMismatch, match="catalogue_id"):
        verify(bodies)


@pytest.mark.parametrize("key,value", [
    ("snapshot_id", "snap-SYN-B"), ("tool_count", 7),
    ("classifier", {"name": "other", "version": "x"}),
    ("source", {"tool_origin": "MCP", "mcp_server_id": SERVER, "mcp_server_version": "9.9"}),
])
def test_active_and_p8_must_agree(bodies, key, value):
    bodies["p8"]["catalogue"][key] = value
    with pytest.raises(CatalogueMismatch, match=key):
        verify(bodies)


def test_snapshot_id_and_source_must_match_the_catalogue(bodies):
    b = copy.deepcopy(bodies)
    b["p8"]["snapshot"]["snapshot_id"] = "snap-SYN-B"
    with pytest.raises(CatalogueMismatch, match="snapshot_id"):
        verify(b)
    bodies["p8"]["snapshot"]["source"]["mcp_server_version"] = "0.0.1"
    syn.rehash_snapshot(bodies["p8"], bodies["active"])
    with pytest.raises(CatalogueMismatch, match="source"):
        verify(bodies)


def test_snapshot_tools_must_be_sorted_and_unique(bodies):
    b = copy.deepcopy(bodies)
    tools = b["p8"]["snapshot"]["tools"]
    tools[0], tools[1] = tools[1], tools[0]
    syn.rehash_snapshot(b["p8"], b["active"])
    with pytest.raises(InvalidResponse, match="order"):
        verify(b)
    tools = bodies["p8"]["snapshot"]["tools"]
    tools[1] = copy.deepcopy(tools[0])
    syn.rehash_snapshot(bodies["p8"], bodies["active"])
    with pytest.raises(IncompleteCatalogue, match="repeats"):
        verify(bodies)


def test_a_snapshot_lacking_a_hash_input_is_refused_not_completed(bodies):
    del bodies["p8"]["snapshot"]["source"]["mcp_server_version"]
    with pytest.raises(InvalidResponse):
        verify(bodies)


# -------------------------------------------------------- profile coverage

def test_a_missing_profile_fails_the_whole_catalogue(bodies):
    bodies["p8"]["profiles"].pop(3)
    with pytest.raises(IncompleteCatalogue, match="missing"):
        verify(bodies)


def test_a_duplicated_profile_fails_the_whole_catalogue(bodies):
    bodies["p8"]["profiles"][3] = copy.deepcopy(bodies["p8"]["profiles"][2])
    with pytest.raises(IncompleteCatalogue, match="repeats"):
        verify(bodies)


def test_an_extra_profile_fails_the_whole_catalogue(bodies):
    extra = copy.deepcopy(bodies["p8"]["profiles"][0])
    extra["profile"]["tool"]["tool_name"] = "not_in_the_snapshot_SYN"
    bodies["p8"]["profiles"].append(extra)
    with pytest.raises(IncompleteCatalogue, match="extra"):
        verify(bodies)


# ------------------------------------------------------- profile integrity

def test_a_wrong_profile_version_is_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["profile_version"] = "sha256:" + "3" * 64
    e["integrity"]["profile_digest"] = syn.cdigest(e["profile"])   # digest stays consistent
    with pytest.raises(IntegrityMismatch, match="profile_version"):
        verify(bodies)


def test_a_digest_mismatch_is_refused(bodies):
    entry(bodies, "search_drive_files")["integrity"]["profile_digest"] = "sha256:" + "2" * 64
    with pytest.raises(IntegrityMismatch, match="profile_digest"):
        verify(bodies)


def test_integrity_is_not_part_of_the_digest_input(bodies):
    entry(bodies, "search_drive_files")["integrity"]["digest_algorithm"] = "SHA-512"
    with pytest.raises(IntegrityMismatch, match="algorithm"):
        verify(bodies)


def test_a_signed_profile_is_refused_not_trusted(bodies):
    e = entry(bodies, "search_drive_files")
    e["integrity"].update(signature_status="VERIFIED", key_id="k-SYN", signature="sig")
    with pytest.raises(InvalidResponse, match="signed"):
        verify(bodies)


@pytest.mark.parametrize("key,value,error", [
    ("catalogue_id", "cat-SYN-B", BindingMismatch),
    ("snapshot_id", "snap-SYN-B", BindingMismatch),
    ("metadata_hash", "sha256:" + "4" * 64, BindingMismatch),
    ("classifier", {"name": "other", "version": "x"}, BindingMismatch),
    ("profile_id", "cap-" + "5" * 64, IntegrityMismatch),
])
def test_profile_bindings_are_checked_even_when_resealed(bodies, key, value, error):
    e = entry(bodies, "search_drive_files")
    e["profile"][key] = value
    syn.reseal(e)
    with pytest.raises(error, match=key):
        verify(bodies)


def test_extra_or_missing_profile_keys_are_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["unexpected_SYN"] = 1
    syn.reseal(e)
    with pytest.raises(InvalidResponse, match="unexpected"):
        verify(bodies)


# ------------------------------------------------- schema missing / null

def test_missing_and_null_schemas_hash_as_null_and_stay_absent(tools, cores):
    names = [t["name"] for t in tools]
    raw = copy.deepcopy(tools)
    a, b = raw[names.index("search_drive_files")], raw[names.index("get_drive_file_content")]
    a.pop("inputSchema", None); a.pop("outputSchema", None)     # keys absent
    b["inputSchema"] = None; b.pop("outputSchema", None)        # explicit null
    v = verify(syn.build(raw, cores))
    got = {t["name"]: t for t in v.tools}
    assert "inputSchema" not in got["search_drive_files"]       # no fake schema added
    assert got["get_drive_file_content"]["inputSchema"] is None
    null_hash = syn.cdigest({"inputSchema": None, "outputSchema": None})
    assert entry(syn.build(raw, cores), "search_drive_files")["profile"]["tool"]["tool_schema_hash"] == null_hash


def test_a_profile_hashed_over_a_fake_empty_schema_is_refused(tools, cores):
    raw = copy.deepcopy(tools)
    target = next(t for t in raw if t["name"] == "search_drive_files")
    target.pop("inputSchema", None); target.pop("outputSchema", None)
    b = syn.build(raw, cores)
    e = entry(b, "search_drive_files")
    e["profile"]["tool"]["tool_schema_hash"] = syn.cdigest({"inputSchema": {}, "outputSchema": {}})
    syn.reseal(e)
    with pytest.raises(BindingMismatch, match="tool_schema_hash"):
        verify(b)


# ---------------------------------------------------------------- currency

def test_an_expired_profile_fails_the_catalogue(tools, cores):
    b = syn.build(tools, cores, expires_at="2026-01-01T00:00:00Z")
    with pytest.raises(ExpiredProfile):
        verify(b)


def test_a_future_expiry_is_carried_as_the_earliest_expiry(tools, cores):
    b = syn.build(tools, cores, expires_at="2099-01-01T00:00:00Z")
    v = verify(b, now=datetime(2026, 10, 27, tzinfo=timezone.utc))
    assert v.earliest_expiry == datetime(2099, 1, 1, tzinfo=timezone.utc).timestamp()


# ------------------------------------------------------------------ origin

def test_a_non_mcp_profile_origin_is_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["tool"]["tool_origin"] = "HERMES_BUILTIN"
    syn.reseal(e)
    with pytest.raises(BindingMismatch, match="tool_origin"):
        verify(bodies)


def test_active_for_another_origin_or_server_is_refused(bodies):
    b = copy.deepcopy(bodies)
    b["active"]["catalogue"]["source"]["tool_origin"] = "HERMES_BUILTIN"
    with pytest.raises(BindingMismatch, match="tool_origin"):
        verify(b)
    with pytest.raises(BindingMismatch, match="mcp_server_id"):
        verify_active(bodies["active"], mcp_server_id="another_server_SYN")


def test_active_must_be_active_and_1_1(bodies):
    b = copy.deepcopy(bodies)
    b["active"]["catalogue"]["status"] = "SUPERSEDED"
    with pytest.raises(InvalidResponse, match="ACTIVE"):
        verify(b)
    bodies["active"]["catalogue"]["profile_schema_version"] = "1.0"
    with pytest.raises(InvalidResponse, match="profile_schema_version"):
        verify(bodies)


# ------------------------------------------------------------------ client

class _Server:
    def __init__(self, routes):
        seen = self.seen = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                code, body = routes(self.path)
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()


def test_the_client_asks_for_the_mcp_source_and_the_pinned_id():
    srv = _Server(lambda path: (200, {"catalogue": {}}))
    try:
        get_active(srv.url, mcp_server_id=SERVER)
        get_catalogue(srv.url, "cat/SYN A")
    finally:
        srv.close()
    assert srv.seen == ["/v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=google_workspace",
                        "/v1/capability-profiles/catalogues/cat%2FSYN%20A"]


@pytest.mark.parametrize("code,body,error", [
    (404, {"error": "none"}, CatalogueUnavailable),
    (400, {"error": "bad"}, InvalidResponse),
    (503, {"error": "busy"}, ServerUnavailable),
    (200, b'{"catalogue": 1, "catalogue": 2}', InvalidResponse),
    (200, b'{"x": NaN}', InvalidResponse),
    (200, b'[1, 2]', InvalidResponse),
])
def test_the_client_maps_transport_outcomes(code, body, error):
    srv = _Server(lambda path: (code, body))
    try:
        with pytest.raises(error):
            get_active(srv.url, mcp_server_id=SERVER)
    finally:
        srv.close()


def test_an_unreachable_server_is_server_unavailable():
    srv = _Server(lambda path: (200, {}))
    url = srv.url
    srv.close()
    with pytest.raises(ServerUnavailable):
        get_active(url, mcp_server_id=SERVER, timeout=2)
