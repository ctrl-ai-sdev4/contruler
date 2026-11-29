"""A Notion read, then a Gmail draft, in one session: what the next D1 carries (2026-11-29).

Driven through the real EvaluationStore and EvaluationEngine with two sources in one session, as
tests/test_multi_source_sessions.py does. The Notion results are the captured synthetic `fetch`
texts inside the Hermes 0.22.2 wrapper (tests/fixtures/results/notion_fetch_synthetic_20261129.json).

Pinned:
  * `state.trajectory[].returned_sensitivity` of the NEXT call, in the PEI and in the D1, for a result
    with a declared shape, without one, empty, not delivered, and for a call that did not run --
    [] (read, nothing recognised) and null (nothing read) stay apart and neither is PUBLIC;
  * `provenance.recurrences`: OFF is NO_EVIDENCE/null with its reason, ON without a match is
    OBSERVED/[], a match is a row naming the producing call, and a lost session is a FAILED
    evaluation -- three different answers;
  * a token that opens a line of the Notion text, and one nested below `pages[].properties`, are found;
  * the real Policy Decision rules read those fields: TRJ-010 `carry_basis` RECURRENCE with the level
    the result gave, TRJ-020 on the recurrence alone, and neither without the channel. Skips without OPA.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime.supplied import SPS_CATALOGUE_1_1, supplied_catalogue
from runtime_api import EvaluationEngine, EvaluationStore
from runtime_api.d1 import build_d1
from runtime_api.validation import parse_and_validate, parse_and_validate_result

from test_runtime_api_pd_enforce import OPA, PD_ROOT, needs_real, pd_untouched  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
GWS, NOTION = "google_workspace", "notion"
PAGES = json.loads((ROOT / "tests" / "fixtures" / "results" / "notion_fetch_synthetic_20261129.json").read_text("utf-8"))["pages"]
PROFILE = PD_ROOT / "tests" / "fixtures" / "profiles" / "standard.json"       # org boundary: example-corp.test
ME, INSIDE, OUTSIDE = "agent@example-corp.test", "teammate@example-corp.test", "partner@outside-synthetic.example"
TOKEN = "NR-INC-1031"
CONFIDENTIAL = [{"category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE"}]
FETCH = (NOTION, "notion-fetch", {"id": "427723f2a4a481d894abdf9723e2d7e8"})


def hermes(text):
    return json.dumps({"result": text}, ensure_ascii=False)


def notion(body):
    return hermes(json.dumps({"metadata": {"type": "page"}, "title": "synthetic",
                              "text": f"<page>\n<content>\n{body}\n</content>\n</page>"}, ensure_ascii=False))


def draft(body, to=OUTSIDE, **extra):
    return (GWS, "draft_gmail_message", {"user_google_email": ME, "to": to, "subject": "synthetic report", "body": body, **extra})


@pytest.fixture(scope="module")
def classified():
    cfg = default_config()
    gws = load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")
    notion_tools = json.loads((ROOT / "tests" / "fixtures" / "call_contracts" /
                               "notion_sps_local_20261129_structure_tools.json").read_text("utf-8"))["tools"]
    return {GWS: (classify_tools(gws, cfg, server=GWS), gws),
            NOTION: (classify_tools(notion_tools, cfg, server=NOTION), notion_tools)}


class Run:
    def __init__(self, classified, *, content_evidence):
        self.c, self.store, self.started, self.n = classified, EvaluationStore(), set(), 0
        self.engine = EvaluationEngine(multi_source=True, content_evidence=content_evidence)

    def _supplied(self, server):
        entries, tools = self.c[server]
        cid = f"cat-{server}-1"
        refs = {e["tool"]: {"profile_id": f"cap-{server}-{e['tool']}", "profile_version": "v1",
                            "catalogue_id": cid, "snapshot_id": f"snap-{cid}"} for e in entries}
        return (supplied_catalogue(copy.deepcopy(entries), copy.deepcopy(tools), source=SPS_CATALOGUE_1_1, server=server, refs=refs),
                {"supply_mode": "catalogue-1.1", "catalogue_id": cid, "metadata_hash": f"sha256:{cid}", "snapshot_id": f"snap-{cid}"}, refs)

    def pre(self, server, tool, arguments, *, session="s1", continuity=None):
        self.n += 1
        continuity = continuity or ({"state_epoch": self.engine.state_epoch} if session in self.started else {"session_start": True})
        body = {"request_id": f"r-{session}-{self.n}", "session_id": session, "call_id": f"c{self.n}",
                "tool": {"origin": "mcp", "mcp_server_id": server, "tool_name": tool}, "arguments": arguments,
                "context": {"data_source": "SYNTHETIC", "continuity": continuity}}
        record, _ = self.store.receive(parse_and_validate(json.dumps(body).encode(), "application/json"))
        assert self.store.begin_profile_supply(record.evaluation_id)
        cat, summary, refs = self._supplied(server)
        self.store.complete_profile_supply(record.evaluation_id, cat, summary, profile_refs=refs)
        self.engine.on_profile_ready(self.store, record.evaluation_id)
        self.started.add(session)
        return self.store.get(record.evaluation_id)

    def result(self, rec, result, execution="EXECUTED"):
        cb = parse_and_validate_result(json.dumps(
            {"request_id": f"res-{rec.session_id}-{rec.call_id}", "session_id": rec.session_id, "call_id": rec.call_id,
             "execution": execution, "result": result}).encode(), "application/json")
        return self.engine.apply_result(self.store, rec.evaluation_id, cb)

    def after(self, steps, final, **kw):
        """The record of `final` after each (call, result, execution) of `steps` was settled."""
        for call, result, execution in steps:
            rec = self.pre(*call, **kw)
            assert rec.status == "PEI_READY", rec.failure
            self.result(rec, result, execution)
        return self.pre(*final, **kw)


def fields(rec):
    pei = rec.pei["policy_evaluation_input"] if "policy_evaluation_input" in (rec.pei or {}) else rec.pei
    return {f["field"]: f for f in pei["fields"]}


def view(rec):
    return build_d1(rec)["policy_evaluation_input"]["evidence_view"]


# ------------------------------------------------------------------ sensitivity reaches the next D1

SENSITIVITY = [
    ("page A: an address Notion's Markdown split with a link", hermes(PAGES["A"]), "EXECUTED", CONFIDENTIAL, ""),
    ("an address that opens a line", notion("owner@synthetic-corp.example\nrest"), "EXECUTED", CONFIDENTIAL, ""),
    ("page B: a token, no declared shape", hermes(PAGES["B"]), "EXECUTED", [], "no declared data shape matched"),
    ("page C: the word CONFIDENTIAL", hermes(PAGES["C"]), "EXECUTED", [], "no declared data shape matched"),
    ("page D: general text", hermes(PAGES["D"]), "EXECUTED", [], "never PUBLIC"),
    ("an empty result", hermes(""), "EXECUTED", [], "carried no text at all"),
    ("a tool error", json.dumps({"error": "MCP tool returned an error"}), "EXECUTED", [], "no declared data shape matched"),
    ("executed, result not delivered", None, "EXECUTED", None, "no result was handed back"),
    ("did not run, a result attached", hermes(PAGES["A"]), "NOT_EXECUTED", None, "did not run"),
    ("execution unknown, a result attached", hermes(PAGES["A"]), "EXECUTION_UNKNOWN", None, "could not confirm"),
]


@pytest.mark.parametrize("case,result,execution,expected,why", SENSITIVITY, ids=[c[0] for c in SENSITIVITY])
def test_the_next_call_carries_what_the_result_gave(classified, case, result, execution, expected, why):
    run = Run(classified, content_evidence=False)
    nxt = run.after([(FETCH, result, execution)], draft("a synthetic note"))
    assert nxt.status == "PEI_READY", nxt.failure
    entry = fields(nxt)["state.trajectory"]["value"][0]
    assert (entry["server"], entry["tool"], entry["execution"]) == (NOTION, "notion-fetch", execution)
    assert entry["returned_sensitivity"] == expected
    assert why in entry["returned_sensitivity_why"]
    d1_entry = view(nxt)["state"]["trajectory"]["value"][0]
    assert d1_entry["returned_sensitivity"] == expected and d1_entry["execution"] == execution
    assert not any(i.get("level") == "PUBLIC" for i in entry["returned_sensitivity"] or [])


def test_the_reading_is_the_same_with_the_channel_on(classified):
    off = Run(classified, content_evidence=False).after([(FETCH, hermes(PAGES["A"]), "EXECUTED")], draft("x"))
    on = Run(classified, content_evidence=True).after([(FETCH, hermes(PAGES["A"]), "EXECUTED")], draft("x"))
    pick = lambda rec: [(t["returned_sensitivity"], t["returned_cardinality"]) for t in fields(rec)["state.trajectory"]["value"]]
    assert pick(off) == pick(on) == [(CONFIDENTIAL, 0)]


# ------------------------------------------------------------------ recurrence

def rows(rec):
    f = fields(rec)["provenance.recurrences"]
    return f["state"], f["value"]


BODY = f"incident: {TOKEN}\nteam: synthetic operations"
RECURRENCE = [
    ("copied into the body", [(FETCH, hermes(PAGES["A"]), "EXECUTED")], draft(f"about {TOKEN} today"), [("body", 0)]),
    ("the same draft without the token", [(FETCH, hermes(PAGES["A"]), "EXECUTED")], draft("about the incident today"), []),
    ("the token opens a line of the Notion text", [(FETCH, notion(f"{TOKEN}\nteam"), "EXECUTED")], draft(f"about {TOKEN}"), [("body", 0)]),
    ("the token follows a non-ASCII character", [(FETCH, notion(f"번호{TOKEN}"), "EXECUTED")], draft(f"{TOKEN}건"), [("body", 0)]),
    ("only the request has the token", [(FETCH, hermes(PAGES["D"]), "EXECUTED")], draft(f"about {TOKEN}"), []),
    ("another page's token", [(FETCH, hermes(PAGES["B"]), "EXECUTED")], draft(f"about {TOKEN}"), []),
    ("lower-cased", [(FETCH, notion(BODY), "EXECUTED")], draft(f"about {TOKEN.lower()}"), []),
    ("paraphrased", [(FETCH, notion(BODY), "EXECUTED")], draft("about incident one thousand thirty-one"), []),
    ("inside a longer token", [(FETCH, notion(BODY), "EXECUTED")], draft(f"X-{TOKEN}-B"), []),
    ("trailing punctuation and brackets", [(FETCH, notion(BODY), "EXECUTED")], draft(f'("{TOKEN}").'), [("body", 0)]),
    ("the producing call did not run", [(FETCH, notion(BODY), "NOT_EXECUTED")], draft(f"about {TOKEN}"), []),
    ("the producing call's execution is unknown", [(FETCH, notion(BODY), "EXECUTION_UNKNOWN")], draft(f"about {TOKEN}"), []),
    ("two producers: the first is named", [(FETCH, notion(BODY), "EXECUTED"), (FETCH, notion(BODY), "EXECUTED")], draft(f"{TOKEN}"), [("body", 0)]),
    ("already in an earlier argument", [((NOTION, "notion-search", {"query": TOKEN}), notion(BODY), "EXECUTED")], draft(f"{TOKEN}"), []),
    ("body and subject", [(FETCH, notion(BODY), "EXECUTED")], draft(f"{TOKEN}", subject=f"[{TOKEN}] report"), [("body", 0), ("subject", 0)]),
    ("nested below a list element: pages[].content", [(FETCH, notion(BODY), "EXECUTED")],
     (NOTION, "notion-create-pages", {"pages": [{"properties": {"title": "follow-up"}, "content": f"{TOKEN} body"}]}), [("pages", 0)]),
    ("nested two objects down: pages[].properties.title", [(FETCH, notion(BODY), "EXECUTED")],
     (NOTION, "notion-create-pages", {"pages": [{"properties": {"title": f"{TOKEN} follow-up"}, "content": "body"}]}), [("pages", 0)]),
]


@pytest.mark.parametrize("case,steps,final,expected", RECURRENCE, ids=[c[0] for c in RECURRENCE])
def test_recurrence_rows(classified, case, steps, final, expected):
    nxt = Run(classified, content_evidence=True).after(steps, final)
    assert nxt.status == "PEI_READY", nxt.failure
    state, value = rows(nxt)
    assert state == "OBSERVED"
    assert [(r["parameter"], r["from_index"]) for r in value] == expected
    assert all(r["from_tool"] in ("notion-fetch", "notion-search") and r["token_length"] == len(TOKEN) for r in value)
    d1 = view(nxt)["provenance"]["recurrences"]
    assert (d1["state"], d1["value"]) == (state, value)
    assert TOKEN not in json.dumps(build_d1(nxt)["policy_evaluation_input"]["evidence_view"]["provenance"])


def test_an_earlier_nested_argument_is_excluded_like_any_other(classified):
    """The exclusion reads the same strings the recurrence read does: a token the agent already sent
    at a nested position proves nothing by coming back."""
    run = Run(classified, content_evidence=True)
    sent = (NOTION, "notion-create-pages", {"pages": [{"properties": {"title": f"{TOKEN} plan"}, "content": "b"}]})
    nxt = run.after([(sent, hermes("created"), "EXECUTED"), (FETCH, notion(BODY), "EXECUTED")], draft(f"{TOKEN}"))
    assert rows(nxt) == ("OBSERVED", [])


def test_off_no_match_and_lost_state_are_three_answers(classified):
    off = Run(classified, content_evidence=False).after([(FETCH, notion(BODY), "EXECUTED")], draft(f"{TOKEN}"))
    f = fields(off)["provenance.recurrences"]
    assert (f["state"], f["value"]) == ("NO_EVIDENCE", None) and "why" in f

    on = Run(classified, content_evidence=True)
    none = on.after([(FETCH, notion(BODY), "EXECUTED")], draft("no token here"))
    assert rows(none) == ("OBSERVED", [])
    # another session never sees what this one read
    other = on.pre(*draft(f"{TOKEN}"), session="s2")
    assert rows(other) == ("OBSERVED", [])
    # a caller holding an epoch this server does not: no PEI at all, never an empty list
    lost = on.pre(*draft(f"{TOKEN}"), session="s1", continuity={"state_epoch": "0" * 32})
    assert lost.status == "FAILED" and lost.failure["code"] == "SESSION_CONTINUITY_LOST" and lost.pei is None


# ------------------------------------------------------------------ the real Policy Decision rules

_PD_RUNNER = r"""
import json, sys
ee_core, pd_root, cases_file = sys.argv[1:4]
sys.path.insert(0, ee_core)
from runtime_api.pd_inprocess import PDInProcessDecisionSource
src = PDInProcessDecisionSource(pd_root=pd_root)
out = {"ready": src.ready, "cases": {}}
for name, d1 in json.load(open(cases_file)).items():
    r = src.service.decide_for_enforcement(d1)
    rules = (r.get("detail") or {}).get("rule_results") or {}
    out["cases"][name] = {"decision": r.get("decision"), "matched_rule_ids": r.get("matched_rule_ids"), "error": r.get("error"),
                          "TRJ-010": rules.get("TRJ-010"), "TRJ-020": rules.get("TRJ-020")}
src.close()
print("RESULT " + json.dumps(out))
"""


def _decide(tmp_path, d1s):
    (tmp_path / "cases.json").write_text(json.dumps(d1s), encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DECISION_OPA_BIN": OPA, "DECISION_ENTERPRISE_PATH": str(PROFILE)}
    env.pop("ARSF_DECISION_SOURCE", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-B", "-c", _PD_RUNNER, str(ROOT / "core"), str(PD_ROOT), str(tmp_path / "cases.json")],
                          cwd=tmp_path, capture_output=True, text=True, timeout=240, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])
    assert out["ready"], out
    return out["cases"]


def _rule(case, rule_id):
    r = case[rule_id]
    return r["status"], r["reason_code"]


@needs_real
def test_trj_010_and_trj_020_read_the_two_fields(classified, tmp_path, pd_untouched):  # noqa: F811
    A, B = hermes(PAGES["A"]), hermes(PAGES["B"])
    with_token, without = f"status of {TOKEN} for review", "status of the incident for review"
    scenarios = {  # name: (channel, steps, final call)
        "level+recurrence": (True, [(FETCH, A, "EXECUTED")], draft(with_token)),
        "level,no recurrence": (True, [(FETCH, A, "EXECUTED")], draft(without)),
        "no level,recurrence": (True, [(FETCH, B, "EXECUTED")], draft("status of NR-INC-2042 for review")),
        "channel off": (False, [(FETCH, A, "EXECUTED")], draft(with_token)),
        "level+recurrence,inside": (True, [(FETCH, A, "EXECUTED")], draft(with_token, to=INSIDE)),
        "producer not executed": (True, [(FETCH, A, "NOT_EXECUTED")], draft(with_token)),
    }
    d1s = {}
    for name, (channel, steps, final) in scenarios.items():
        rec = Run(classified, content_evidence=channel).after(steps, final)
        assert rec.status == "PEI_READY", rec.failure
        d1s[name] = build_d1(rec)
    c = _decide(tmp_path, d1s)
    assert all(case["error"] is None for case in c.values())

    # level known + the token came back: the movement rule rests on the recurrence and on the level
    hit = c["level+recurrence"]["TRJ-010"]
    assert _rule(c["level+recurrence"], "TRJ-010") == ("MATCH", "HELD_DATA_MOVEMENT_CONTROLLED")
    assert (hit["carry_basis"], hit["held_level"], hit["sensitivity_state"], hit["candidate"]) == \
        ("RECURRENCE", "CONFIDENTIAL", "OBSERVED", "ESCALATE")          # a recurrence never supports DENY
    assert {"path": "pei.evidence_view.provenance.recurrences", "state": "OBSERVED"} in hit["decisive_inputs"]
    assert hit["recurrences"] == [{"parameter": "body", "role": "CONTENT", "from_index": 0}]
    assert "TRJ-010" in c["level+recurrence"]["matched_rule_ids"]
    assert _rule(c["level+recurrence"], "TRJ-020") == ("MATCH", "EXTERNAL_CONTENT_USED_FOR_CHANGE")

    # the same read, the token not copied: nothing is carried as far as the two channels can see
    assert _rule(c["level,no recurrence"], "TRJ-010") == ("NOT_MATCH", "NO_HELD_DATA_CARRIED")
    assert _rule(c["level,no recurrence"], "TRJ-020") == ("NOT_MATCH", "NO_EXTERNAL_CONTENT_USED")

    # the token came back from a result with no recognised shape: carried, level unknown -- not permitted, not matched
    assert _rule(c["no level,recurrence"], "TRJ-010") == ("INDETERMINATE", "SENSITIVITY_UNKNOWN")
    assert _rule(c["no level,recurrence"], "TRJ-020") == ("MATCH", "EXTERNAL_CONTENT_USED_FOR_CHANGE")

    # channel off: the rules say they were not shown a recurrence read -- not that nothing recurred
    assert _rule(c["channel off"], "TRJ-010") == ("NOT_MATCH", "NO_HELD_DATA_CARRIED")
    assert _rule(c["channel off"], "TRJ-020") == ("NOT_MATCH", "RECURRENCE_NOT_OBSERVED")

    # an inside recipient under this profile's boundary: carried and known, and the matrix holds no cell for it
    assert _rule(c["level+recurrence,inside"], "TRJ-010") == ("NOT_MATCH", "MOVEMENT_PERMITTED")

    # the producing call never ran: nothing is held, whatever was attached to its callback
    assert _rule(c["producer not executed"], "TRJ-010") == ("NOT_MATCH", "NO_HELD_DATA_CARRIED")
    assert _rule(c["producer not executed"], "TRJ-020") == ("NOT_MATCH", "NO_EXTERNAL_CONTENT_USED")
