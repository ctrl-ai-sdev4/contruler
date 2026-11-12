"""The Static Profile Server's OWN Golden Fixture, consumed by ARSF in place.

P8: profile-management/Static Capability Server/tests/fixtures/contracts/
catalogues/google_workspace.catalogue-1.1.json (server commit 86c2b48) --
read byte for byte from the sibling folder, NEVER copied or rewritten; set
ARSF_SPS_GOLDEN_FIXTURE to read it from elsewhere.
P9: tests/fixtures/sps_catalogue_1_1/p9_active.google_workspace.json -- the
exact bytes the real server answered over HTTP (see PROVENANCE.json).

If the Golden Fixture is not present the tests SKIP with that reason; they
never fall back to a synthetic catalogue.

TRUST MODEL (2026-10-30). ARSF accepts the server's catalogue as served and
recomputes none of its hashes. The server's own recipes are still exercised
once below as a CONTRACT DIAGNOSTIC (the fixture is the server's; if its
identifiers stop recomputing with hashing_v11 the two teams' recipes have
drifted) -- that is a check on the fixture and the tool, not something the
consumer under test performs.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest

import profiler.classifier as classifier_module
from capability_supply import hashing_v11 as h11
from capability_supply.catalogue_v11 import accept_active, accept_catalogue
from capability_supply.errors import (BindingMismatch, CatalogueMismatch,
                                      IncompleteCatalogue, ProfileSupplyError)
from runtime.supplied import SPS_CATALOGUE_1_1, supplied_catalogue

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(os.environ.get("ARSF_SPS_GOLDEN_FIXTURE") or (
    ROOT.parent / "profile-management" / "Static Capability Server" / "tests" / "fixtures" /
    "contracts" / "catalogues" / "google_workspace.catalogue-1.1.json"))
P9 = ROOT / "tests" / "fixtures" / "sps_catalogue_1_1" / "p9_active.google_workspace.json"
SERVER = "google_workspace"

pytestmark = pytest.mark.skipif(not GOLDEN.is_file(),
                                reason=f"server Golden Fixture not found at {GOLDEN}; "
                                       "not substituted by a synthetic one")


@pytest.fixture(scope="module")
def golden_bytes():
    return GOLDEN.read_bytes()


@pytest.fixture()
def golden(golden_bytes):
    return json.loads(golden_bytes)


@pytest.fixture()
def p9():
    return json.loads(P9.read_bytes())


@pytest.fixture(autouse=True)
def no_local_classification(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("local classification while consuming the Golden Fixture")
    monkeypatch.setattr(classifier_module, "classify_tools", forbidden)
    monkeypatch.setattr(classifier_module, "classify_tool", forbidden)


def accept(p9, p8):
    return accept_catalogue(accept_active(p9, mcp_server_id=SERVER), p8, mcp_server_id=SERVER)


def test_the_golden_catalogue_is_accepted_whole(p9, golden, monkeypatch):
    # The consumer must not touch a single contract recipe to accept it.
    for name in ("snapshot_metadata_hash", "profile_version", "profile_digest", "snapshot_id",
                 "catalogue_version", "catalogue_id", "tool_schema_hash", "profile_id"):
        monkeypatch.setattr(h11, name, lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("a contract hash was recomputed while accepting the Golden Fixture")))
    v = accept(p9, golden)
    names = [t["name"] for t in v.tools]
    assert (len(v.tools), len(v.entries), len(set(names))) == (123, 123, 123)
    assert {e["profile"]["tool"]["tool_name"] for e in golden["profiles"]} == set(names)
    assert v.source == {"tool_origin": "MCP", "mcp_server_id": SERVER, "mcp_server_version": None}
    assert v.catalogue_id == p9["catalogue_id"] == golden["catalogue"]["catalogue_id"]
    assert v.snapshot_id == p9["snapshot_id"] == golden["snapshot"]["snapshot_id"]
    assert v.metadata_hash == golden["snapshot"]["metadata_hash"]          # carried as served
    assert list(v.tools) == golden["snapshot"]["tools"]                     # the server's snapshot, untouched


def test_the_server_recipes_still_describe_the_golden_fixture(golden):
    """CONTRACT DIAGNOSTIC (not consumer behaviour): the server-issued
    identifiers recompute with this repository's copy of the recipes. If this
    fails, the recipes drifted -- report it to the SPS owner; the consumer
    would still accept the catalogue, because it no longer recomputes them."""
    snap = golden["snapshot"]
    assert h11.snapshot_metadata_hash(
        {k: snap[k] for k in ("snapshot_schema_version", "source", "tools")}) == snap["metadata_hash"]
    by_tool = {t["name"]: t for t in snap["tools"]}
    for e in golden["profiles"]:
        p, name = e["profile"], e["profile"]["tool"]["tool_name"]
        assert p["tool"]["tool_schema_hash"] == h11.tool_schema_hash(by_tool[name]), name
        assert p["profile_id"] == h11.profile_id(SERVER, name), name
        assert p["profile_version"] == h11.profile_version(p), name
        assert e["integrity"]["profile_digest"] == h11.profile_digest(p), name   # server-issued value


def test_the_core_results_and_snapshot_reach_the_core_unchanged(p9, golden):
    v = accept(p9, golden)
    by_name = {e["profile"]["tool"]["tool_name"]: e["profile"]["core_result"] for e in golden["profiles"]}
    assert list(v.entries) == [by_name[t["name"]] for t in v.tools]
    from evaluation import Evaluator
    ev = Evaluator(supplied_catalogue(copy.deepcopy(list(v.entries)), copy.deepcopy(list(v.tools)),
                                      source=SPS_CATALOGUE_1_1, server=SERVER, refs=v.refs),
                   server=SERVER)
    assert ev.gateway.classification_source == SPS_CATALOGUE_1_1
    assert ev.gateway.tools == list(v.tools)
    assert ev.gateway.catalogue.profile_ref("send_gmail_message") == v.refs["send_gmail_message"]
    ev.begin(data_source="SYNTHETIC")
    pre = ev.evaluate_call("send_gmail_message", {"to": "outside@external-partner.test",
                                                  "subject": "s", "body": "b"})
    assert pre["stage"] == "PRE_EXECUTION" and pre["policy_evaluation_input"]["fields"]


def _drop(g): g["profiles"].pop(57)
def _dup(g): g["profiles"][58] = copy.deepcopy(g["profiles"][57])
def _other_id(g): g["catalogue"]["catalogue_id"] = "cat-" + "0" * 64
def _other_snapshot(g): g["profiles"][9]["profile"]["snapshot_id"] = "snap-" + "0" * 64
def _other_tool(g): g["profiles"][9]["profile"]["core_result"]["tool"] = "another_tool"


@pytest.mark.parametrize("inject,error", [
    (_drop, IncompleteCatalogue), (_dup, IncompleteCatalogue), (_other_id, CatalogueMismatch),
    (_other_snapshot, BindingMismatch), (_other_tool, BindingMismatch),
], ids=["profile_missing", "profile_duplicated", "other_catalogue_id",
        "profile_names_other_snapshot", "core_result_names_other_tool"])
def test_an_injected_correspondence_fault_refuses_the_whole_catalogue(p9, golden, inject, error):
    inject(golden)
    result = None
    with pytest.raises(error):
        result = accept(p9, golden)
    assert result is None                                   # nothing partial came back
    assert issubclass(error, ProfileSupplyError)


def _hash(g): g["snapshot"]["metadata_hash"] = g["catalogue"]["metadata_hash"] = "sha256:" + "0" * 64
def _tool(g): g["snapshot"]["tools"][5]["description"] = "edited"
def _digest(g): g["profiles"][9]["integrity"]["profile_digest"] = "sha256:" + "1" * 64
def _version(g): g["profiles"][9]["profile"]["profile_version"] = "sha256:" + "2" * 64
def _classifier(g): g["profiles"][9]["profile"]["classifier"]["version"] = "sha256:" + "3" * 64


@pytest.mark.parametrize("inject", [_hash, _tool, _digest, _version, _classifier],
                         ids=["snapshot_hash", "snapshot_tool_edited", "profile_digest",
                              "profile_version", "profile_classifier"])
def test_a_static_content_change_is_carried_not_refused(p9, golden, inject):
    """CHANGED (2026-10-30). Before the trust model each of these was refused
    (CatalogueMismatch / IntegrityMismatch / BindingMismatch) because ARSF
    recomputed or compared the value. Now the server's static content and
    identifiers are taken as served: the catalogue is accepted and the value
    reaches the Core / the refs exactly as the server sent it."""
    inject(golden)
    if inject is _hash:
        p9["metadata_hash"] = "sha256:" + "0" * 64
    v = accept(p9, golden)
    assert len(v.entries) == 123
    if inject is _digest:
        assert v.refs[golden["profiles"][9]["profile"]["tool"]["tool_name"]]["profile_digest"] == "sha256:" + "1" * 64
    if inject is _tool:
        assert v.tools[5]["description"] == "edited"


def test_the_golden_fixture_bytes_are_never_modified(golden_bytes):
    assert GOLDEN.read_bytes() == golden_bytes
    prov = json.loads((P9.parent / "PROVENANCE.json").read_text("utf-8"))
    assert hashlib.sha256(P9.read_bytes()).hexdigest() == prov["p9_sha256"]
