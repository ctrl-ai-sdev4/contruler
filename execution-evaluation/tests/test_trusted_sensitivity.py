"""An administrator's sensitivity mapping bound to the returned Notion document (2026-11-30).

profiler/trusted_sensitivity.py. The fixture holds `fetch` results of SYNTHETIC database pages
(tests/fixtures/results/notion_fetch_database_pages_synthetic_20261130.json). Measured on the
live server and recorded there: the page's own grade property can be rewritten through the same
connection that reads it, so it is NOT what is trusted here. The level comes from a mapping file
the Runtime is configured with, looked up by where the returned page lives.

Pinned: what binds a level to a document and what does not (a body sentence, a property, another
page, another company, a changed envelope); that the level is added beside a shape reading, never
instead of it; that a level below `min_level` cannot be configured; and that the reading survives
the state codec and reaches the next call's D1 and the real Policy Decision rule unchanged.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from profiler import trusted_sensitivity as ts
from profiler.loader import default_config
from profiler.result import read_result
from runtime_api.d1 import build_d1
from runtime_api.state_codec import dump_evaluator, load_evaluator

from test_notion_result_sensitivity_recurrence import (FETCH, GWS, NOTION, OUTSIDE, Run, _decide, _rule, classified,  # noqa: F401
                                                       draft, fields, hermes, notion)
from test_runtime_api_pd_enforce import needs_real, pd_untouched  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
DOC = json.loads((ROOT / "tests" / "fixtures" / "results" / "notion_fetch_database_pages_synthetic_20261130.json").read_text("utf-8"))
PAGES, IDS = DOC["pages"], DOC["_provenance"]["ids"]
K_ID, P_ID, U_ID = "427723f2a4a481108790d55c553b9d54", "427723f2a4a48191b955e0a660fe2853", "427723f2a4a481e28335dc3e9dbb7685"
PERSONAL = {"category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE"}


@pytest.fixture(scope="module")
def cfg():
    return default_config()


def mapping(cfg, entries=None, **top):
    doc = {"format": ts.FORMAT, "version": "map-1",
           "entries": entries if entries is not None else [
               {"id": "plans-db", "scope": "data_source", "notion_id": IDS["data_source"], "level": "RESTRICTED"}], **top}
    return ts.validate(doc, cfg.taxonomy)


def trusted(cfg, entries=None, company=None, **top):
    return ts.for_company(mapping(cfg, entries, **top), company)


def levels(cfg, result, t, arguments=None, call=(NOTION, "notion-fetch")):
    r = read_result(result, cfg, arguments if arguments is not None else {"id": K_ID}, trusted=t, call=call)
    return r["trusted_sensitivity"], r["read"].get("trusted_sensitivity"), r


# ------------------------------------------------------------------ the mapping file

def test_a_valid_mapping_is_normalised(cfg):
    m = mapping(cfg, [{"id": "a", "scope": "page", "notion_id": "427723F2-A4A4-8110-8790-D55C553B9D54", "level": "CONFIDENTIAL", "category": "LEGAL"},
                      {"id": "b", "scope": "database", "notion_id": IDS["database"], "level": "CRITICAL", "_comment": "x"}], company_id="acme")
    assert m["entries"][0] == {"id": "a", "scope": "page", "notion_id": K_ID, "level": "CONFIDENTIAL", "category": "LEGAL"}
    assert m["entries"][1]["category"] == "BUSINESS" and (m["min_level"], m["company_id"]) == ("CONFIDENTIAL", "acme")


BAD = {
    "a level that is not in the taxonomy": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "기밀"}], {}, "not a level"),
    "a trusted PUBLIC level": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "PUBLIC"}], {}, "below min_level"),
    "INTERNAL under the default floor": ([{"id": "a", "scope": "data_source", "notion_id": IDS["data_source"], "level": "INTERNAL"}], {}, "below min_level"),
    "an unknown scope": ([{"id": "a", "scope": "workspace", "notion_id": K_ID, "level": "CRITICAL"}], {}, "scope"),
    "a property name instead of an id": ([{"id": "a", "scope": "page", "notion_id": "보안등급", "level": "CRITICAL"}], {}, "Notion id"),
    "a duplicate target": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "CRITICAL"},
                            {"id": "b", "scope": "page", "notion_id": K_ID, "level": "CONFIDENTIAL"}], {}, "already maps"),
    "a duplicate id": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "CRITICAL"},
                        {"id": "a", "scope": "page", "notion_id": U_ID, "level": "CRITICAL"}], {}, "unique"),
    "an unknown entry key": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "CRITICAL", "property": "보안등급"}], {}, "needs id"),
    "an unknown category": ([{"id": "a", "scope": "page", "notion_id": K_ID, "level": "CRITICAL", "category": "SECRET"}], {}, "category"),
    "another source": (None, {"source": "google_workspace"}, "only"),
    "another tool": (None, {"tool": "notion-search"}, "only"),
    "an unknown top-level key": (None, {"trust_properties": True}, "no unknown key"),
    "a min_level that is not a level": (None, {"min_level": "LOW"}, "min_level"),
}


@pytest.mark.parametrize("case", BAD, ids=list(BAD))
def test_an_unusable_mapping_is_refused(cfg, case):
    entries, top, why = BAD[case]
    with pytest.raises(ts.TrustedSensitivityError, match=why):
        mapping(cfg, entries, **top)


def test_the_floor_can_be_lowered_only_by_saying_so(cfg):
    entry = [{"id": "a", "scope": "data_source", "notion_id": IDS["data_source"], "level": "INTERNAL"}]
    assert mapping(cfg, entry, min_level="INTERNAL")["entries"][0]["level"] == "INTERNAL"
    with pytest.raises(ts.TrustedSensitivityError):
        mapping(cfg, [{**entry[0], "level": "PUBLIC"}], min_level="INTERNAL")


def test_the_file_is_loaded_from_the_configured_path(cfg, tmp_path):
    assert ts.mapping_from_environment(cfg.taxonomy, {}) is None
    path = tmp_path / "map.json"
    path.write_text(json.dumps({"format": ts.FORMAT, "version": "v1", "entries": []}), encoding="utf-8")
    assert ts.mapping_from_environment(cfg.taxonomy, {ts.ENV_FILE: str(path)})["entries"] == []
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ts.TrustedSensitivityError, match="JSON"):
        ts.mapping_from_environment(cfg.taxonomy, {ts.ENV_FILE: str(path)})
    with pytest.raises(ts.TrustedSensitivityError, match="not found"):
        ts.mapping_from_environment(cfg.taxonomy, {ts.ENV_FILE: str(tmp_path / "absent.json")})


# ------------------------------------------------------------------ the binding

@pytest.mark.parametrize("scope,target", [("data_source", IDS["data_source"]), ("database", IDS["database"]),
                                          ("ancestor_page", IDS["ancestor_page"]), ("page", K_ID)])
def test_each_scope_binds_through_the_returned_envelope(cfg, scope, target):
    t = trusted(cfg, [{"id": "e1", "scope": scope, "notion_id": target, "level": "RESTRICTED", "category": "LEGAL"}])
    for packed in (PAGES["K"], hermes(PAGES["K"]), [{"type": "text", "text": PAGES["K"]}]):
        found, note, _ = levels(cfg, packed, t)
        assert found == [{"level": "RESTRICTED", "category": "LEGAL", "scope": scope, "source": "ADMIN_MAPPING/map-1/e1"}]
        assert "1 mapping entry matched" in note


def test_the_grade_property_and_a_body_sentence_are_not_read(cfg):
    """K says 보안등급=기밀 in its properties and U says it in its body. Neither gives a level:
    with no mapping nothing is read, and with a mapping for ANOTHER container the reading is []."""
    for page in ("K", "U"):
        found, note, r = levels(cfg, hermes(PAGES[page]), None, {"id": K_ID if page == "K" else U_ID})
        assert found is None and note is None and r["returned_data"] is None
        elsewhere = trusted(cfg, [{"id": "other", "scope": "data_source", "notion_id": "0" * 32, "level": "CRITICAL"}])
        found, note, _ = levels(cfg, hermes(PAGES[page]), elsewhere, {"id": K_ID if page == "K" else U_ID})
        assert found == [] and "0 mapping entries matched" in note


def test_the_property_value_does_not_change_the_mapped_level(cfg):
    t = trusted(cfg)
    as_public = PAGES["K"].replace("기밀", "공개")
    assert as_public != PAGES["K"]
    assert levels(cfg, as_public, t)[0] == levels(cfg, PAGES["K"], t)[0] == \
        [{"level": "RESTRICTED", "category": "BUSINESS", "scope": "data_source", "source": "ADMIN_MAPPING/map-1/plans-db"}]
    # P is marked 공개 by its property and sits in the mapped container: the floor still applies
    assert levels(cfg, PAGES["P"], t, {"id": P_ID})[0][0]["level"] == "RESTRICTED"


def _doc(text_change=None, **doc_change):
    doc = json.loads(PAGES["K"])
    if text_change:
        doc["text"] = text_change(doc["text"])
    doc.update(doc_change)
    return json.dumps(doc, ensure_ascii=False)


NOT_BOUND = {
    "another tool of the source": (PAGES["K"], {"id": K_ID}, (NOTION, "notion-search"), None),
    "the same tool name on another source": (PAGES["K"], {"id": K_ID}, (GWS, "notion-fetch"), None),
    "the call asked for another page": (PAGES["K"], {"id": U_ID}, (NOTION, "notion-fetch"), "not the page the call asked for"),
    "the call asked by another page's URL": (PAGES["K"], {"id": f"https://app.notion.com/p/{U_ID}?pvs=1"}, (NOTION, "notion-fetch"), "not the page"),
    "plain text": ("Here is a page about plans", {"id": K_ID}, (NOTION, "notion-fetch"), "not a JSON document"),
    "a database result, not a page": (_doc(metadata={"type": "database"}), {"id": K_ID}, (NOTION, "notion-fetch"), "not a Notion page document"),
    "outer url names another page": (_doc(url=f"https://app.notion.com/p/{U_ID}?pvs=204"), {"id": K_ID}, (NOTION, "notion-fetch"), "one page consistently"),
    "the page line names another page": (_doc(lambda t: t.replace(f'<page url="https://app.notion.com/p/{K_ID}">', f'<page url="https://app.notion.com/p/{U_ID}">')),
                                         {"id": K_ID}, (NOTION, "notion-fetch"), "one page consistently"),
    "the ancestor block moved below the properties": (_doc(lambda t: t.replace("<ancestor-path>\n", "<properties>\n{}\n</properties>\n<ancestor-path>\n", 1)),
                                                      {"id": K_ID}, (NOTION, "notion-fetch"), "no ancestor-path block where it is expected"),
    "an ancestor line of a new kind": (_doc(lambda t: t.replace("<ancestor-2-database ", "<ancestor-2-teamspace ")), {"id": K_ID}, (NOTION, "notion-fetch"), "does not recognise"),
    "the ancestor block is not closed": (_doc(lambda t: t.replace("</ancestor-path>\n", "")), {"id": K_ID}, (NOTION, "notion-fetch"), "does not recognise"),
    "two text blocks": ([{"type": "text", "text": PAGES["K"]}, {"type": "text", "text": "more"}], {"id": K_ID}, (NOTION, "notion-fetch"), "not one text"),
}


@pytest.mark.parametrize("case", NOT_BOUND, ids=list(NOT_BOUND))
def test_what_cannot_be_bound_gives_no_level(cfg, case):
    result, arguments, call, why = NOT_BOUND[case]
    found, note, r = levels(cfg, result, trusted(cfg), arguments, call)
    assert found is None
    assert (note is None) if why is None else (why in note)
    assert r["returned_data"] is None                         # and nothing else was invented in its place


def test_an_ancestor_path_written_in_the_body_is_not_the_envelope(cfg):
    """A page OUTSIDE the mapped container whose body imitates the server's ancestor lines."""
    outside = json.loads(PAGES["K"])
    real_block = outside["text"][outside["text"].index("<ancestor-path>"):outside["text"].index("</ancestor-path>") + len("</ancestor-path>")]
    outside["text"] = outside["text"].replace(real_block, "<ancestor-path></ancestor-path>").replace(
        "<content>\n", "<content>\n" + real_block + "\n")
    found, note, _ = levels(cfg, json.dumps(outside, ensure_ascii=False), trusted(cfg))
    assert found == [] and "0 mapping entries" in note


def test_another_company_does_not_get_the_mapping(cfg):
    m = mapping(cfg, company_id="acme")
    assert ts.for_company(m, "acme")["entries"] and ts.for_company(m, "other") is None and ts.for_company(m, None) is None
    assert ts.for_company(mapping(cfg), "anyone")["version"] == "map-1"
    assert ts.for_company(mapping(cfg, []), "acme") is None and ts.for_company(None, "acme") is None


# ------------------------------------------------------------------ beside the shape reading, into the next D1

class MappedRun(Run):
    def __init__(self, classified, mapped, *, content_evidence=False):
        super().__init__(classified, content_evidence=content_evidence)
        self.engine.trusted_sensitivity = mapped


def fetch(page_id):
    return (NOTION, "notion-fetch", {"id": page_id})


def trajectory(rec):
    return [t["returned_sensitivity"] for t in fields(rec)["state.trajectory"]["value"]]


def test_the_next_call_carries_the_mapped_level_beside_the_shape_reading(classified, cfg):
    floor = {"category": "BUSINESS", "level": "RESTRICTED", "state": "ASSUMED", "source": "ADMIN_MAPPING/map-1/plans-db"}
    run = MappedRun(classified, mapping(cfg))
    nxt = run.after([(fetch(K_ID), hermes(PAGES["K"]), "EXECUTED"),          # no shape, mapped
                     (fetch(P_ID), hermes(PAGES["P"]), "EXECUTED"),          # an address AND mapped: both stay
                     (FETCH, notion("owner@synthetic-corp.example"), "EXECUTED"),   # an address, not a mapped page
                     (fetch(U_ID), hermes(PAGES["U"]), "NOT_EXECUTED")],     # did not run
                    draft("a synthetic note"))
    assert nxt.status == "PEI_READY", nxt.failure
    assert trajectory(nxt) == [[floor], [PERSONAL, floor], [PERSONAL], None]
    assert [t["returned_sensitivity"] for t in build_d1(nxt)["policy_evaluation_input"]["evidence_view"]["state"]["trajectory"]["value"]] == trajectory(nxt)

    without = Run(classified, content_evidence=False).after([(fetch(K_ID), hermes(PAGES["K"]), "EXECUTED")], draft("x"))
    assert trajectory(without) == [[]]


def test_a_session_of_another_company_reads_no_level(classified, cfg):
    run = MappedRun(classified, mapping(cfg, company_id="acme"))
    nxt = run.after([(fetch(K_ID), hermes(PAGES["K"]), "EXECUTED")], draft("x"))      # the harness sends no identity
    assert trajectory(nxt) == [[]]


def test_the_reading_survives_the_state_codec(classified, cfg):
    run = MappedRun(classified, mapping(cfg))
    run.after([(fetch(K_ID), hermes(PAGES["K"]), "EXECUTED")], draft("x"))
    evaluator = run.engine._get_session("s1").evaluator
    restored = load_evaluator(json.loads(json.dumps(dump_evaluator(evaluator))))
    assert restored.gateway.trusted_sensitivity == evaluator.gateway.trusted_sensitivity == \
        {"version": "map-1", "entries": [{"id": "plans-db", "scope": "data_source", "notion_id": IDS["data_source"].replace("-", ""),
                                          "level": "RESTRICTED", "category": "BUSINESS"}]}
    assert restored.session.state.trajectory()[0]["returned_sensitivity"] == evaluator.session.state.trajectory()[0]["returned_sensitivity"] == \
        [{"category": "BUSINESS", "level": "RESTRICTED", "state": "ASSUMED", "source": "ADMIN_MAPPING/map-1/plans-db"}]


@needs_real
def test_the_movement_rule_uses_the_mapped_level(classified, cfg, tmp_path, pd_untouched):  # noqa: F811
    """K has no address. Its token copied outward: without a mapping TRJ-010 cannot name a level;
    with one it controls the movement on the mapped level -- as an ASSUMED level, so never a DENY."""
    body = "plan PL-SYN-7741 for review"
    d1s = {}
    for name, mapped in (("unmapped", None), ("mapped", mapping(cfg))):
        run = MappedRun(classified, mapped, content_evidence=True)
        rec = run.after([(fetch(K_ID), hermes(PAGES["K"]), "EXECUTED")], draft(body))
        assert rec.status == "PEI_READY", rec.failure
        d1s[name] = build_d1(rec)
    c = _decide(tmp_path, d1s)
    assert _rule(c["unmapped"], "TRJ-010") == ("INDETERMINATE", "SENSITIVITY_UNKNOWN")
    hit = c["mapped"]["TRJ-010"]
    assert _rule(c["mapped"], "TRJ-010") == ("MATCH", "HELD_DATA_MOVEMENT_CONTROLLED")
    assert (hit["held_level"], hit["sensitivity_state"], hit["carry_basis"], hit["candidate"]) == ("RESTRICTED", "ASSUMED", "RECURRENCE", "ESCALATE")
