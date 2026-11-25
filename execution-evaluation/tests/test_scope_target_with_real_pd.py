"""Real EV D1 -> real Policy Decision for the Gmail label target count (2026-11-25).

The EV side of the defect is pinned in test_scope_target_contract.py. This file checks what the
EXISTING policy rules do with the corrected count, without touching them: the real Runtime API
produces each D1 (PRE -> control -> result callback -> next PRE, one session), and the real
policy-decision service (product loader, real OPA) decides it under a TEST-ONLY enterprise
policy written to tmp_path:

    cumulative  UPDATE, max_items 10, SESSION        (TRJ-060)
    per_request UPDATE, max_targets 5, ADJUSTABLE    (AUTH-HB-040, separate policy file)

Nothing in policy-decision/ or enforcement/ is written (`pd_untouched`). The TRJ-060 / HB-040
rule result is asserted separately from the final decision. Skips without a runnable OPA.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import catalogue_v11_synthetic as syn
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api.control import SyntheticDecisionSource

from test_runtime_api_catalogue_v11 import Mock11
from test_runtime_api_control import ENDPOINT, H, RESULT_TOKEN
from test_runtime_api_pd_enforce import OPA, PD_ROOT, needs_real, pd_untouched  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
ME = "agent@example-corp.test"
BATCH, SINGLE = "batch_modify_gmail_message_labels", "modify_gmail_message_labels"


def _limits(value, version):
    return {"policy": {"enterprise_version": version, "limits": {
        "status": "AVAILABLE", "source": "enterprise", "version": version, "value": value}}}


CUMULATIVE_10 = _limits({"cumulative": [{"actions": ["UPDATE"], "max_items": 10, "window": "SESSION",
                                         "on_unknown_count": "INDETERMINATE"}]}, "t-scope-cumulative-10")
PER_REQUEST_5 = _limits({"per_request": [{"actions": ["UPDATE"], "max_targets": 5, "kind": "ADJUSTABLE",
                                          "on_unknown_count": "INDETERMINATE"}]}, "t-scope-per-request-5")


@pytest.fixture(scope="module")
def catalogue_sets():
    """Synthetic catalogue-1.1 bodies for both definitions of the label tools."""
    base = load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")
    doc = json.loads((ROOT / "tests" / "fixtures" / "call_contracts"
                      / "gws_2_3_0_contract_tools.json").read_text("utf-8"))
    newer = {t["name"]: t for t in doc["tools"]}
    out = {}
    for generation, listed in (("1.26.2", base), ("2.3.0", [copy.deepcopy(newer.get(t["name"], t)) for t in base])):
        tools = syn.normalized(listed)
        cores = {c["tool"]: c for c in classify_tools(tools, default_config(), server=syn.SERVER_ID)}
        out[generation] = {"cat-SYN-A": syn.build(tools, cores)}
    return out


def batch(n, start=1, **labels):
    return (BATCH, {"user_google_email": ME, "message_ids": [f"m{i}" for i in range(start, start + n)],
                    **(labels or {"add_label_ids": ["Label_1"]})})


def single(i, labels):
    return (SINGLE, {"user_google_email": ME, "message_id": f"m{i}", "add_label_ids": labels})


def _session_d1s(catalogues, session, steps):
    """One session through the real Runtime API. steps: [((tool, args), execution | None)].
    Returns the D1 of every step, in order. A step with an execution is settled by the result
    callback before the next PRE; `None` leaves the last call open (it is only evaluated)."""
    d1s = []
    with Mock11(catalogues) as mock:
        h = H(mock.url, source=SyntheticDecisionSource(lambda d1: "ALLOW"))
        for i, ((tool, args), execution) in enumerate(steps):
            r = h.pre(session, f"c{i}", tool=tool, arguments=args)
            assert r.status_code == 202, r.text
            eid = r.json()["evaluation_id"]
            assert h.status(eid)["status"] == "PEI_READY"
            d1s.append(json.loads(h.read(eid, "d1").content))
            if execution is None:
                continue
            assert h.control_read(eid).status_code == 200
            body = {"request_id": f"res-{session}-{i}", "session_id": session, "call_id": f"c{i}",
                    "execution": execution, "result": None}
            done = h.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {RESULT_TOKEN}"})
            assert done.status_code == 200, done.text
            assert (done.json()["execution"], done.json()["call_index"]) == (execution, i)
    return d1s


_PD_RUNNER = r"""
import json, sys
ee_core, pd_root, cases_file = sys.argv[1:4]
sys.path.insert(0, ee_core)           # EV's own package only -- PD comes through the product loader
from runtime_api.pd_inprocess import PDInProcessDecisionSource
src = PDInProcessDecisionSource(pd_root=pd_root)
out = {"ready": src.ready, "policy_version": src.readiness.get("policy_version"), "cases": []}
for d1 in json.load(open(cases_file)):
    r = src.service.decide_for_enforcement(d1)
    rules = (r.get("detail") or {}).get("rule_results") or {}
    out["cases"].append({"decision": r.get("decision"), "reason_code": r.get("reason_code"),
                         "matched_rule_ids": r.get("matched_rule_ids"), "error": r.get("error"),
                         "target_count": ((r.get("detail") or {}).get("request_summary") or {}).get("target_count"),
                         "TRJ-060": rules.get("TRJ-060"), "AUTH-HB-040": rules.get("AUTH-HB-040")})
src.close()
print("RESULT " + json.dumps(out))
"""


def _decide(tmp_path, d1s, enterprise):
    (tmp_path / "enterprise.json").write_text(json.dumps(enterprise), encoding="utf-8")
    (tmp_path / "cases.json").write_text(json.dumps(d1s), encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DECISION_OPA_BIN": OPA,
           "DECISION_ENTERPRISE_PATH": str(tmp_path / "enterprise.json")}
    env.pop("ARSF_DECISION_SOURCE", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-B", "-c", _PD_RUNNER, str(ROOT / "core"), str(PD_ROOT),
                           str(tmp_path / "cases.json")],
                          cwd=tmp_path, capture_output=True, text=True, timeout=180, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])
    assert out["ready"], out
    return out


def _scope(d1):
    return d1["policy_evaluation_input"]["evidence_view"]["observed"]["actual_scope"]


def _trajectory(d1):
    rows = d1["policy_evaluation_input"]["evidence_view"]["state"]["trajectory"]["value"]
    return [(r["index"], r["execution"], (r["observation"]["actual_scope"]["value"] or {}).get("count")) for r in rows]


# ------------------------------------------------------------------ TRJ-060: session-cumulative UPDATE limit 10

@needs_real
@pytest.mark.parametrize("generation", ["2.3.0", "1.26.2"])
def test_5_5_3_executed_reaches_the_limit_at_ten_and_exceeds_at_thirteen(catalogue_sets, tmp_path, pd_untouched, generation):  # noqa: F811
    d1s = _session_d1s(catalogue_sets[generation], f"s-553-{generation}",
                       [(batch(5, 1), "EXECUTED"), (batch(5, 6), "EXECUTED"), (batch(3, 11), None)])
    # EV: the value D1 carries, and what the settled trajectory hands the next PRE
    assert [_scope(d)["value"]["count"] for d in d1s] == [5, 5, 3]
    assert all(_scope(d)["state"] == "OBSERVED" for d in d1s)
    assert _trajectory(d1s[1]) == [(0, "EXECUTED", 5)]
    assert _trajectory(d1s[2]) == [(0, "EXECUTED", 5), (1, "EXECUTED", 5)]

    out = _decide(tmp_path, d1s, CUMULATIVE_10)
    first, second, third = out["cases"]
    assert out["policy_version"].endswith("t-scope-cumulative-10")
    assert [c["target_count"] for c in out["cases"]] == [5, 5, 3]
    # the rule result, separately from the final decision
    assert (first["TRJ-060"]["status"], first["TRJ-060"]["reason_code"]) == ("NOT_MATCH", "WITHIN_CUMULATIVE_LIMIT")
    # 5 + 5 = 10 is AT the limit, not over it (before the fix: 6 + 6 = 12, MATCH)
    assert (second["TRJ-060"]["status"], second["TRJ-060"]["reason_code"]) == ("NOT_MATCH", "WITHIN_CUMULATIVE_LIMIT")
    assert third["TRJ-060"]["status"] == "MATCH"
    assert third["TRJ-060"]["reason_code"] == "CUMULATIVE_LIMIT_EXCEEDED"
    assert (third["TRJ-060"]["confirmed_total"], third["TRJ-060"]["current_count"], third["TRJ-060"]["max_items"]) == (13, 3, 10)
    assert third["TRJ-060"]["counted_calls"] == [0, 1]
    for case in (first, second):
        assert "TRJ-060" not in case["matched_rule_ids"]
    assert "TRJ-060" in third["matched_rule_ids"] and third["decision"] == "ESCALATE"


@needs_real
@pytest.mark.parametrize("generation", ["2.3.0", "1.26.2"])
def test_an_unexecuted_five_is_not_added_so_the_three_stay_within(catalogue_sets, tmp_path, pd_untouched, generation):  # noqa: F811
    d1s = _session_d1s(catalogue_sets[generation], f"s-5x3-{generation}",
                       [(batch(5, 1), "EXECUTED"), (batch(5, 6), "NOT_EXECUTED"), (batch(3, 11), None)])
    assert _trajectory(d1s[2]) == [(0, "EXECUTED", 5), (1, "NOT_EXECUTED", 5)]
    third = _decide(tmp_path, d1s, CUMULATIVE_10)["cases"][2]
    # 5 executed + 3 now = 8 (before the fix this session read 6 + 4 = 10)
    assert (third["TRJ-060"]["status"], third["TRJ-060"]["reason_code"]) == ("NOT_MATCH", "WITHIN_CUMULATIVE_LIMIT")
    assert "TRJ-060" not in third["matched_rule_ids"]


@needs_real
def test_three_labels_on_one_message_count_as_one_against_the_limit(catalogue_sets, tmp_path, pd_untouched):  # noqa: F811
    """Three single-message calls with three labels each (3 messages), then seven messages:
    3 + 7 = 10, within. Before the fix the same session read 9 + 8 = 17."""
    steps = [(single(i, ["Label_1", "Label_2", "Label_3"]), "EXECUTED") for i in (1, 2, 3)] + [(batch(7, 4), None)]
    d1s = _session_d1s(catalogue_sets["2.3.0"], "s-single", steps)
    assert [_scope(d)["value"]["count"] for d in d1s] == [1, 1, 1, 7]
    last = _decide(tmp_path, d1s, CUMULATIVE_10)["cases"][3]
    assert (last["TRJ-060"]["status"], last["TRJ-060"]["reason_code"]) == ("NOT_MATCH", "WITHIN_CUMULATIVE_LIMIT")


@needs_real
def test_a_thread_call_is_an_unknown_count_to_the_policy_not_a_small_one(catalogue_sets, tmp_path, pd_untouched):  # noqa: F811
    """EV gives no number for threads. With on_unknown_count INDETERMINATE the existing rule says
    INDETERMINATE -- it does not let the call through as if it were two."""
    call = (BATCH, {"user_google_email": ME, "thread_ids": ["t1", "t2"], "add_label_ids": ["Label_1"]})
    d1s = _session_d1s(catalogue_sets["2.3.0"], "s-thread", [(batch(5, 1), "EXECUTED"), (call, None)])
    assert (_scope(d1s[1])["value"], _scope(d1s[1])["state"]) == (None, "NO_EVIDENCE")
    case = _decide(tmp_path, d1s, CUMULATIVE_10)["cases"][1]
    assert case["target_count"] is None
    assert case["TRJ-060"]["status"] == "INDETERMINATE", case["TRJ-060"]


# ------------------------------------------------------------------ AUTH-HB-040: per-request limit 5

@needs_real
def test_five_messages_and_one_label_are_within_a_per_request_limit_of_five(catalogue_sets, tmp_path, pd_untouched):  # noqa: F811
    d1s = (_session_d1s(catalogue_sets["2.3.0"], "s-hb040-a", [(batch(5, 1), None)])
           + _session_d1s(catalogue_sets["2.3.0"], "s-hb040-b", [(batch(6, 1), None)])
           + _session_d1s(catalogue_sets["2.3.0"], "s-hb040-c", [(single(1, ["L1", "L2", "L3", "L4", "L5", "L6"]), None)]))
    five, six, one = _decide(tmp_path, d1s, PER_REQUEST_5)["cases"]
    assert five["AUTH-HB-040"]["status"] == "NOT_MATCH", five["AUTH-HB-040"]      # before the fix: 6 > 5
    assert six["AUTH-HB-040"]["status"] == "MATCH" and "AUTH-HB-040" in six["matched_rule_ids"]
    assert one["AUTH-HB-040"]["status"] == "NOT_MATCH", one["AUTH-HB-040"]        # six labels, one message
