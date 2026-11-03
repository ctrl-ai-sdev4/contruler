"""Catalogue / Profile Schema 1.1 consumer: ACCEPTANCE and the client.

TRUST MODEL (2026-10-30). The Static Profile Server owns static processing;
ARSF trusts the configured server's catalogue and recomputes none of its
hashes, versions or digests. What this consumer still checks is the minimum
a computation needs: transport, format/types, correspondence (the answer is
for the catalogue, origin and server asked; every profile names this
catalogue/snapshot and its own tool), completeness and currency. The tests
below therefore come in two kinds: what is still REFUSED, and what is now
CARRIED AS SERVED where it used to be recomputed and refused.

Inputs are SYNTHETIC responses built in the server's actual P9/P8 shape
(catalogue_v11_synthetic.py). The server-issued Golden Fixture is read in
place by test_catalogue_v11_golden.py.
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
from capability_supply.catalogue_v11 import (CATALOGUE_BINDING_KEYS, accept_active,
                                             accept_catalogue, get_active,
                                             get_catalogue)
from capability_supply.errors import (BindingMismatch, CatalogueMismatch,
                                      CatalogueUnavailable, ExpiredProfile,
                                      IncompleteCatalogue, InvalidResponse,
                                      ServerUnavailable)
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
def no_local_classification_and_no_recomputation(monkeypatch, cores):
    """The consumer must neither classify nor recompute any contract hash:
    both the static classifier and every hashing_v11 recipe are poisoned for
    the whole module, and acceptance must still succeed."""
    def forbidden(*a, **k):
        raise AssertionError("local classification on the 1.1 consumer path")

    def recomputed(*a, **k):
        raise AssertionError("a contract hash was recomputed on the 1.1 consumer path")
    monkeypatch.setattr(classifier_module, "classify_tools", forbidden)
    monkeypatch.setattr(classifier_module, "classify_tool", forbidden)
    for name in ("snapshot_metadata_hash", "profile_version", "profile_digest",
                 "snapshot_id", "catalogue_version", "catalogue_id", "tool_schema_hash",
                 "profile_id"):
        if hasattr(hashing_v11, name):
            monkeypatch.setattr(hashing_v11, name, recomputed)


def accept(b, **kw):
    active = accept_active(b["active"], mcp_server_id=SERVER)
    return accept_catalogue(active, b["p8"], mcp_server_id=SERVER, **kw)


def entry(b, name):
    return next(e for e in b["p8"]["profiles"] if e["profile"]["tool"]["tool_name"] == name)


# ------------------------------------------------------------- the good path

def test_a_consistent_catalogue_is_accepted_whole(bodies, tools, cores):
    v = accept(bodies)
    head = bodies["p8"]["catalogue"]
    assert (v.catalogue_id, v.snapshot_id, v.profile_schema_version) == (
        head["catalogue_id"], head["snapshot_id"], "1.1")
    assert v.catalogue_id.startswith("cat-") and v.snapshot_id.startswith("snap-")
    assert v.metadata_hash == bodies["active"]["metadata_hash"]      # carried as served
    assert v.classifier == syn.CLASSIFIER
    assert list(v.tools) == tools                      # the snapshot, untouched
    assert [e["tool"] for e in v.entries] == [t["name"] for t in tools]
    assert v.entries[0] == cores[tools[0]["name"]]     # core_result verbatim
    ref = v.refs["search_drive_files"]
    assert ref["catalogue_id"] == head["catalogue_id"] and ref["profile_schema_version"] == "1.1"
    assert ref["profile_digest"] == entry(bodies, "search_drive_files")["integrity"]["profile_digest"]
    assert ref["signature_status"] == "NOT_CONFIGURED"
    assert v.binding() == {k: head[k] for k in CATALOGUE_BINDING_KEYS}
    assert set(CATALOGUE_BINDING_KEYS) == {"catalogue_id", "snapshot_id", "source",
                                           "profile_schema_version", "tool_count", "profile_count"}


def test_the_synthetic_builder_still_follows_the_server_recipes(bodies, monkeypatch):
    """Test-support check: the SYNTHETIC fixtures are built with the server's
    recipes (so that a real server answer and a synthetic one have the same
    shape). This exercises hashing_v11 as a fixture/diagnostic tool, which is
    the only role it keeps; the consumer under test never calls it."""
    monkeypatch.undo()
    snap, head = bodies["p8"]["snapshot"], bodies["p8"]["catalogue"]
    assert hashing_v11.snapshot_metadata_hash(snap) == snap["metadata_hash"]
    assert hashing_v11.snapshot_id(snap["metadata_hash"], snap["normalizer_version"]) == snap["snapshot_id"]
    version = hashing_v11.catalogue_version(head["source"], head["metadata_hash"], head["classifier_name"],
                                            head["classifier_version"], head["normalizer_version"], "1.1")
    assert (version, hashing_v11.catalogue_id(version)) == (head["catalogue_version"], head["catalogue_id"])
    p = entry(bodies, "search_drive_files")["profile"]
    assert hashing_v11.profile_version(p) == p["profile_version"]
    assert hashing_v11.profile_digest(p) == entry(bodies, "search_drive_files")["integrity"]["profile_digest"]


def test_profiles_are_matched_by_identity_not_position(bodies):
    bodies["p8"]["profiles"].reverse()
    assert len(accept(bodies).entries) == len(bodies["p8"]["snapshot"]["tools"])


# --------------------------------------------------- the server's response shapes

def test_p9_is_flat_and_the_nested_pre_server_shape_is_refused(bodies):
    nested = {"catalogue": copy.deepcopy(bodies["p8"]["catalogue"])}
    with pytest.raises(InvalidResponse):
        accept_active(nested, mcp_server_id=SERVER)


def test_a_header_without_classifier_name_and_version_is_refused(bodies):
    """The classifier fields are provenance the contract requires; their
    absence is a shape problem (their VALUE is not compared, see below)."""
    head = bodies["p8"]["catalogue"]
    head["classifier"] = {"name": head.pop("classifier_name"), "version": head.pop("classifier_version")}
    with pytest.raises(InvalidResponse, match="classifier_name"):
        accept(bodies)


@pytest.mark.parametrize("field,value", [
    ("classifier_name", "another-classifier"), ("classifier_version", "SYNTHETIC-2")])
def test_a_classifier_disagreement_is_carried_not_judged(bodies, field, value):
    """CHANGED (2026-10-30). Header and profile classifier fields are the
    server's provenance. They used to be compared and refused; ARSF no longer
    judges classifier versions, so the catalogue is accepted and the header's
    values are carried as served."""
    for head in (bodies["p8"]["catalogue"], bodies["active"]):
        head[field] = value
    v = accept(bodies)
    assert v.classifier[field.split("_")[1]] == value


def test_p9_must_say_active_for_mcp(bodies):
    for key, value in (("status", "INACTIVE"), ("active", False)):
        b = copy.deepcopy(bodies)
        b["active"][key] = value
        with pytest.raises(InvalidResponse, match="ACTIVE"):
            accept(b)
    bodies["active"]["tool_origin"] = "HERMES_BUILTIN"
    with pytest.raises(BindingMismatch, match="tool_origin"):
        accept(bodies)


def test_p8_must_say_catalogue_found(bodies):
    bodies["p8"]["status"] = "PROFILE_FOUND"
    with pytest.raises(InvalidResponse, match="CATALOGUE_FOUND"):
        accept(bodies)


def test_p8_status_is_not_a_binding_inactive_pins_are_still_accepted(bodies):
    bodies["p8"]["catalogue"]["status"] = "INACTIVE"      # ACTIVE moved on meanwhile
    accept(bodies)


# ------------------------------------------------- snapshot / catalogue level

def test_a_snapshot_hash_is_carried_not_recomputed(bodies):
    """CHANGED. metadata_hash used to be recomputed from snapshot.tools and a
    disagreement refused. The SPS owns normalisation and hashing; the value
    is carried as provenance."""
    bodies["p8"]["snapshot"]["metadata_hash"] = "sha256:" + "0" * 64
    bodies["p8"]["catalogue"]["metadata_hash"] = "sha256:" + "0" * 64
    bodies["active"]["metadata_hash"] = "sha256:" + "0" * 64
    assert accept(bodies).metadata_hash == "sha256:" + "0" * 64


def test_an_edited_tool_is_taken_as_served(bodies):
    """CHANGED. The served snapshot is what the dynamic stage observes
    against; ARSF does not re-hash it against the header."""
    bodies["p8"]["snapshot"]["tools"][0]["description"] = "SYNTHETIC edit"
    v = accept(bodies)
    assert v.tools[0]["description"] == "SYNTHETIC edit"


def test_a_rehashed_snapshot_still_disagrees_with_p9_by_identifier(bodies):
    """A P8 whose identifiers were re-derived names a DIFFERENT catalogue
    than the one P9 pinned: refused by correspondence, not by recomputation."""
    bodies["p8"]["snapshot"]["tools"][0]["description"] = "SYNTHETIC edit"
    syn.rehash_snapshot(bodies["p8"])          # P9 keeps the old catalogue
    with pytest.raises(CatalogueMismatch, match="disagrees with the ACTIVE"):
        accept(bodies)


def test_p8_for_another_catalogue_is_refused(tools, cores, bodies):
    other = syn.build(tools, cores, classifier={"name": "ctrlai-static-classifier", "version": "SYNTHETIC-2"})
    bodies["p8"] = other["p8"]
    with pytest.raises(CatalogueMismatch, match="catalogue_id"):
        accept(bodies)


@pytest.mark.parametrize("key,value", [
    ("tool_count", 7), ("profile_count", 7), ("activated_at", "2099-01-01T00:00:00Z")])
def test_p9_and_p8_must_agree_on_counts(bodies, key, value):
    bodies["p8"]["catalogue"][key] = value
    if key == "activated_at":
        accept(bodies)                         # not a binding: no failure
        return
    with pytest.raises((CatalogueMismatch, IncompleteCatalogue), match=key):
        accept(bodies)


@pytest.mark.parametrize("key,outcome", [
    ("catalogue_version", "carried"),            # provenance: not recomputed
    ("snapshot_id", CatalogueMismatch),          # the snapshot no longer corresponds
    ("catalogue_id", BindingMismatch),           # the profiles no longer correspond
])
def test_identifiers_are_correspondence_not_recomputation(bodies, key, outcome):
    """CHANGED. Identifiers that 'do not recompute' used to be refused as
    such. Now an identifier is only compared with the other places that must
    name the same thing: a consistently changed catalogue_version is simply
    carried; a changed snapshot_id/catalogue_id on both headers is refused
    because the snapshot / the profiles still name the old one."""
    for head in (bodies["p8"]["catalogue"], bodies["active"]):
        head[key] = (head[key][:5] if key != "catalogue_version" else "sha256:") + "9" * 64
    if outcome == "carried":
        accept(bodies)
        return
    with pytest.raises(outcome, match=key):
        accept(bodies)


def test_snapshot_identity_and_source_must_match_the_header(bodies):
    b = copy.deepcopy(bodies)
    b["p8"]["snapshot"]["snapshot_id"] = "snap-" + "1" * 64
    with pytest.raises(CatalogueMismatch, match="snapshot_id"):
        accept(b)
    b = copy.deepcopy(bodies)
    b["p8"]["snapshot"]["normalizer_version"] = "9.9"      # provenance, carried
    accept(b)
    bodies["p8"]["snapshot"]["source"]["mcp_server_version"] = "0.0.1"
    with pytest.raises(CatalogueMismatch, match="source"):
        accept(bodies)


def test_snapshot_tools_must_be_unique_and_their_order_is_the_servers(bodies):
    b = copy.deepcopy(bodies)
    tools = b["p8"]["snapshot"]["tools"]
    tools[0], tools[1] = tools[1], tools[0]
    syn.rehash_snapshot(b["p8"], b["active"])
    v = accept(b)                                   # order is not checked
    assert [t["name"] for t in v.tools] == [t["name"] for t in tools]
    tools = bodies["p8"]["snapshot"]["tools"]
    tools[1] = copy.deepcopy(tools[0])
    syn.rehash_snapshot(bodies["p8"], bodies["active"])
    with pytest.raises(IncompleteCatalogue, match="repeats"):
        accept(bodies)


def test_a_snapshot_source_lacking_a_field_is_refused_not_completed(bodies):
    del bodies["p8"]["snapshot"]["source"]["mcp_server_version"]
    with pytest.raises(InvalidResponse):
        accept(bodies)


def test_a_tool_whose_input_schema_is_not_an_object_is_refused(bodies):
    bodies["p8"]["snapshot"]["tools"][0]["inputSchema"] = "not a schema"
    with pytest.raises(InvalidResponse, match="inputSchema"):
        accept(bodies)


# -------------------------------------------------------- profile coverage

def test_a_missing_profile_fails_the_whole_catalogue(bodies):
    bodies["p8"]["profiles"].pop(3)
    with pytest.raises(IncompleteCatalogue):
        accept(bodies)


def test_a_duplicated_profile_fails_the_whole_catalogue(bodies):
    bodies["p8"]["profiles"][3] = copy.deepcopy(bodies["p8"]["profiles"][2])
    with pytest.raises(IncompleteCatalogue, match="repeats"):
        accept(bodies)


def test_an_extra_profile_fails_the_whole_catalogue(bodies):
    extra = copy.deepcopy(bodies["p8"]["profiles"][0])
    extra["profile"]["tool"]["tool_name"] = "not_in_the_snapshot_SYN"
    bodies["p8"]["profiles"].append(extra)
    with pytest.raises(IncompleteCatalogue):
        accept(bodies)


def test_profile_count_must_match_the_profiles_array(bodies):
    """P9 and P8 agree with each other, every tool has its profile, but the
    server's own profile_count does not describe the array it sent."""
    for head in (bodies["p8"]["catalogue"], bodies["active"]):
        head["profile_count"] += 1
    with pytest.raises(IncompleteCatalogue, match="profile_count"):
        accept(bodies)


# -------------------------------------------- server-issued values: carried

def test_profile_version_and_digest_are_carried_not_recomputed(bodies):
    """CHANGED. profile_version / profile_digest / profile_id used to be
    recomputed and a disagreement refused (PROFILE_INTEGRITY_MISMATCH). They
    are the server's identifiers: carried into refs exactly as served."""
    e = entry(bodies, "search_drive_files")
    e["profile"]["profile_version"] = "sha256:" + "3" * 64
    e["profile"]["profile_id"] = "cap-" + "5" * 64
    e["integrity"]["profile_digest"] = "sha256:" + "2" * 64
    e["integrity"]["digest_algorithm"] = "SHA-512"
    ref = accept(bodies).refs["search_drive_files"]
    assert ref["profile_version"] == "sha256:" + "3" * 64
    assert ref["profile_id"] == "cap-" + "5" * 64
    assert ref["profile_digest"] == "sha256:" + "2" * 64


def test_a_signed_profile_is_carried_with_its_signature_status_not_verified(bodies):
    """CHANGED. A signed profile used to be refused because this consumer
    cannot verify signatures. Under the trust model nothing is verified here
    either way: the profile is accepted and signature_status is carried as
    provenance -- it is never reported as checked."""
    e = entry(bodies, "search_drive_files")
    e["integrity"].update(signature_status="VERIFIED", key_id="k-SYN", signature="sig")
    assert accept(bodies).refs["search_drive_files"]["signature_status"] == "VERIFIED"


def test_a_profile_without_a_digest_is_refused_not_invented(bodies):
    """PEI/D1 publish the server's profile_digest; when the server sends
    none, ARSF does not generate one."""
    e = entry(bodies, "search_drive_files")
    del e["integrity"]["profile_digest"]
    with pytest.raises(InvalidResponse, match="profile_digest"):
        accept(bodies)


@pytest.mark.parametrize("key,value,outcome", [
    ("catalogue_id", "cat-" + "8" * 64, BindingMismatch),      # correspondence: kept
    ("snapshot_id", "snap-" + "8" * 64, BindingMismatch),      # correspondence: kept
    ("metadata_hash", "sha256:" + "4" * 64, "carried"),        # provenance: not compared
    ("classifier", {"name": "other", "version": "x"}, "carried"),
    ("profile_id", "cap-" + "5" * 64, "carried"),
])
def test_profile_correspondence_is_checked_provenance_is_carried(bodies, key, value, outcome):
    e = entry(bodies, "search_drive_files")
    e["profile"][key] = value
    syn.reseal(e)
    if outcome == "carried":
        accept(bodies)
        return
    with pytest.raises(outcome, match=key):
        accept(bodies)


def test_extra_profile_keys_are_carried_and_missing_ones_are_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["unexpected_SYN"] = 1
    syn.reseal(e)
    accept(bodies)                                   # a server extra is not a problem
    del e["profile"]["core_result"]
    with pytest.raises(InvalidResponse, match="core_result"):
        accept(bodies)


def test_a_core_result_that_names_another_tool_is_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["core_result"]["tool"] = "get_drive_file_content"
    with pytest.raises(BindingMismatch, match="identity"):
        accept(bodies)


def test_a_core_result_with_a_non_finite_belief_is_refused(bodies):
    e = entry(bodies, "search_drive_files")
    axis = next(iter(e["profile"]["core_result"]["detail"]))
    e["profile"]["core_result"]["detail"][axis]["ignorance"] = float("nan")
    with pytest.raises(InvalidResponse, match="non-finite"):
        accept(bodies)


# ------------------------------------------------- schema missing / null

def test_missing_and_null_schemas_stay_absent_or_null(tools, cores):
    names = [t["name"] for t in tools]
    raw = copy.deepcopy(tools)
    a, b = raw[names.index("search_drive_files")], raw[names.index("get_drive_file_content")]
    a.pop("inputSchema", None); a.pop("outputSchema", None)     # keys absent
    b["inputSchema"] = None; b.pop("outputSchema", None)        # explicit null
    v = accept(syn.build(raw, cores))
    got = {t["name"]: t for t in v.tools}
    assert "inputSchema" not in got["search_drive_files"]       # no fake schema added
    assert got["get_drive_file_content"]["inputSchema"] is None


def test_tool_schema_hash_is_carried_not_recomputed(tools, cores):
    """CHANGED. tool_schema_hash used to be recomputed from the snapshot's
    inputSchema/outputSchema and a disagreement refused."""
    raw = copy.deepcopy(tools)
    target = next(t for t in raw if t["name"] == "search_drive_files")
    target.pop("inputSchema", None); target.pop("outputSchema", None)
    b = syn.build(raw, cores)
    e = entry(b, "search_drive_files")
    e["profile"]["tool"]["tool_schema_hash"] = syn.cdigest({"inputSchema": {}, "outputSchema": {}})
    syn.reseal(e)
    accept(b)


# ---------------------------------------------------------------- currency

def test_an_expired_profile_fails_the_catalogue(tools, cores):
    with pytest.raises(ExpiredProfile):
        accept(syn.build(tools, cores, expires_at="2026-01-01T00:00:00Z"))


def test_a_future_expiry_is_carried_as_the_earliest_expiry(tools, cores):
    b = syn.build(tools, cores, expires_at="2099-01-01T00:00:00Z")
    v = accept(b, now=datetime(2026, 10, 27, tzinfo=timezone.utc))
    assert v.earliest_expiry == datetime(2099, 1, 1, tzinfo=timezone.utc).timestamp()


# ------------------------------------------------------------------ origin

def test_a_non_mcp_profile_origin_is_refused(bodies):
    e = entry(bodies, "search_drive_files")
    e["profile"]["tool"]["tool_origin"] = "HERMES_BUILTIN"
    syn.reseal(e)
    with pytest.raises(BindingMismatch, match="tool_origin"):
        accept(bodies)


def test_p9_for_another_server_is_refused(bodies):
    with pytest.raises(BindingMismatch, match="mcp_server_id"):
        accept_active(bodies["active"], mcp_server_id="another_server_SYN")


def test_p9_must_be_profile_schema_1_1(bodies):
    bodies["active"]["profile_schema_version"] = "1.0"
    with pytest.raises(InvalidResponse, match="profile_schema_version"):
        accept(bodies)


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
    srv = _Server(lambda path: (200, {}))
    try:
        get_active(srv.url, mcp_server_id=SERVER)
        get_catalogue(srv.url, "cat/SYN A")
    finally:
        srv.close()
    assert srv.seen == ["/v1/capability-profiles/catalogues/active?tool_origin=MCP&mcp_server_id=google_workspace",
                        "/v1/capability-profiles/catalogues/cat%2FSYN%20A"]


def _err(code):
    return {"request_id": None, "status": code, "error": {"code": code, "message": "x", "retryable": False}}


@pytest.mark.parametrize("code,body,error", [
    (428, _err("METADATA_REQUIRED"), CatalogueUnavailable),       # no ACTIVE 1.1 catalogue
    (404, _err("CATALOGUE_NOT_FOUND"), CatalogueUnavailable),
    (410, _err("CATALOGUE_REVOKED"), CatalogueUnavailable),
    (409, _err("CATALOGUE_NOT_READY"), CatalogueUnavailable),
    (409, _err("SNAPSHOT_MISMATCH"), InvalidResponse),
    (422, _err("VALIDATION_ERROR"), InvalidResponse),
    (400, {"error": "bad"}, InvalidResponse),
    (503, _err("PROFILE_STORE_UNAVAILABLE"), ServerUnavailable),
    (500, b"not json", ServerUnavailable),
    (200, b'{"catalogue_id": 1, "catalogue_id": 2}', InvalidResponse),
    (200, b'{"x": NaN}', InvalidResponse),
    (200, b'[1, 2]', InvalidResponse),
])
def test_the_client_maps_server_outcomes(code, body, error):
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
