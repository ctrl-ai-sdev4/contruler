"""Real EV D1 -> real Policy Decision -> real Enforcement for Notion update / create (2026-11-29).

The EV side is pinned in test_notion_call_contract.py. This file checks what the EXISTING
AUTH-HB-020 does with the action EV now reads, without touching PD or EN: the real Runtime API
produces each D1 for the source `notion`, and the product PD (product loader, real OPA) decides
it through the product enforcement boundary under TEST-ONLY policies written to tmp_path:

    deny_update   operation_policy  notion/*  deny [UPDATE]
    deny_create   operation_policy  notion/*  deny [CREATE]
    control       operation_policy  notion/*  deny [DELETE]

These are "equivalent condition" policies, not the ent-51 / ent-52 originals. It runs once per
definition generation (the listing behind entry v1, the local SPS definition behind entry v2).
The static candidates are set to the ones the diagnosis reported, which are also what the local
classifier asserts for the original SPS definition: update-page UPDATE / READ / DISCOVER,
create-pages READ / CREATE.

The target is AUTH-HB-020 answering MATCH / ACTION_DENYLISTED on a CONFIRMED action. A DENY that
came from another rule would not count, so the rule result is asserted, not only the decision.
Skips without a runnable OPA, policy-decision/enforce.py and the Enforcement module.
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
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api.control import SyntheticDecisionSource

from test_runtime_api_catalogue_v11 import Mock11
from test_runtime_api_control import ENDPOINT, H, RESULT_TOKEN
from test_runtime_api_pd_enforce import EN_FILE, OPA, PD_ROOT, needs_real, pd_untouched  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SERVER = "notion"
UPDATE, CREATE = "notion-update-page", "notion-create-pages"
P1, P2 = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def page(title):
    return {"properties": {"title": title}, "content": "synthetic body"}


CALLS = {
    "update_content": (UPDATE, {"page_id": P1, "command": "update_content", "content_updates": [
        {"old_str": "검증 예정일: 2026-11-28", "new_str": "검증 예정일: 2026-11-29"}]}),
    "update_properties": (UPDATE, {"page_id": P1, "command": "update_properties", "properties": {"title": "RUN title"}}),
    "replace_content": (UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "all new"}),
    "create_one": (CREATE, {"parent": {"page_id": P2}, "pages": [page("one")]}),
    "create_three": (CREATE, {"parent": {"type": "page_id", "page_id": P2}, "pages": [page("a"), page("b"), page("c")]}),
    "create_memory": (CREATE, {"parent": "memory", "pages": [page("m")]}),
}


def _policy(name, deny):
    return {"policy": {"enterprise_version": f"t-notion-{name}", "operation_policy": {
        "status": "AVAILABLE", "source": "enterprise", "version": f"t-notion-{name}",
        "value": {"rules": [{"tools": ["notion/*"], "deny": deny}]}}}}


POLICIES = {"deny_update": _policy("deny-update", ["UPDATE"]), "deny_create": _policy("deny-create", ["CREATE"]),
            "control": _policy("control", ["DELETE"])}


#: definition generation -> (fixture, the contract entry that reads it). An environment variable
#: may point "sps" at the ORIGINAL collected definition instead of the structure-only copy.
GENERATIONS = {"listing": ("notion_hosted_20261129_reduced_tools.json", 1),
               "sps": ("notion_sps_local_20261129_structure_tools.json", 2)}
#: The static candidates the local classifier asserts for the ORIGINAL SPS definition (and the
#: ones the diagnosis reported). The fixtures' prose is reduced, so they are set, not derived.
STATIC = {UPDATE: ["UPDATE", "READ", "DISCOVER"], CREATE: ["READ", "CREATE"]}


@pytest.fixture(params=sorted(GENERATIONS))
def notion(request, monkeypatch):
    """A synthetic catalogue-1.1 for the source `notion`, built over one definition generation.
    The mock and the harness read the server name from `syn.SERVER_ID` at call time."""
    monkeypatch.setattr(syn, "SERVER_ID", SERVER)
    name, version = GENERATIONS[request.param]
    path = ROOT / "tests" / "fixtures" / "call_contracts" / name
    if request.param == "sps" and os.environ.get("ARSF_NOTION_SPS_TOOLS"):
        path = Path(os.environ["ARSF_NOTION_SPS_TOOLS"])
    doc = json.loads(path.read_text("utf-8-sig"))
    wanted = {"notion-update-page", "notion-create-pages", "notion-fetch", "notion-search"}
    tools = syn.normalized([t for t in doc["tools"] if t["name"] in wanted])
    cores = {c["tool"]: c for c in classify_tools(tools, default_config(), server=SERVER)}
    for tool, categories in STATIC.items():
        core = copy.deepcopy(cores[tool])
        value = [{"category": c, "types": []} for c in categories]
        core["static_profile"]["action"] = value
        core["detail"]["action"].update(value=value, fill_state="ASSERTED")
        core["fill_state"]["action"] = "ASSERTED"
        cores[tool] = core
    catalogues = {"cat-SYN-A": syn.build(tools, cores, server=SERVER)}
    catalogues["_entry_version"] = version
    return catalogues


_RUNNER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])           # EV's own package only -- PD and EN: product loader
from runtime_api.pd_inprocess import PDInProcessDecisionSource
from runtime_api.pd_enforce import PDEnforcementBoundary
src = PDInProcessDecisionSource(pd_root=sys.argv[2]); b = PDEnforcementBoundary(src); out = {}
for name, d1 in json.load(open(sys.argv[3])).items():
    r = b.enforce(d1); p = r.pd_result
    out[name] = {"decision": p.get("decision"), "matched_rule_ids": p.get("matched_rule_ids"),
                 "hb020": ((p.get("detail") or {}).get("rule_results") or {}).get("AUTH-HB-020"),
                 "en": {k: r.en_result.get(k) for k in ("decision", "directive")}}
print("RESULT " + json.dumps({"ready": src.ready, "policy_version": src.readiness.get("policy_version"), "cases": out}))
src.close()
"""


def _decide(tmp_path, d1s, policy_name):
    work = tmp_path / policy_name
    work.mkdir()
    (work / "enterprise.json").write_text(json.dumps(POLICIES[policy_name]), encoding="utf-8")
    (work / "cases.json").write_text(json.dumps(d1s), encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DECISION_OPA_BIN": OPA,
           "ARSF_ENFORCEMENT_PATH": str(EN_FILE), "DECISION_ENTERPRISE_PATH": str(work / "enterprise.json")}
    env.pop("ARSF_DECISION_SOURCE", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-B", "-c", _RUNNER, str(ROOT / "core"), str(PD_ROOT), str(work / "cases.json")],
                          cwd=work, capture_output=True, text=True, timeout=240, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])
    assert out["ready"] and out["policy_version"].endswith(POLICIES[policy_name]["policy"]["enterprise_version"])
    return out["cases"]


def _view(d1):
    return d1["policy_evaluation_input"]["evidence_view"]


def _hb(case):
    return case["hb020"]["status"], case["hb020"]["reason_code"]


@needs_real
def test_a_forbidden_update_or_create_is_denied_by_hb_020_on_the_confirmed_action(notion, tmp_path, pd_untouched):  # noqa: F811
    d1s, evaluations = {}, {}
    entry_version = notion.pop("_entry_version")
    with Mock11(notion) as mock:
        h = H(mock.url, source=SyntheticDecisionSource(lambda d1: "DENY"))
        for i, (name, (tool, args)) in enumerate(CALLS.items()):
            session = f"s-notion-{i}"
            r = h.pre(session, "c0", tool=tool, arguments=args)
            assert r.status_code == 202, r.text
            eid = r.json()["evaluation_id"]
            assert h.status(eid)["status"] == "PEI_READY"
            d1s[name] = json.loads(h.read(eid, "d1").content)
            evaluations[name] = (session, eid)

        # ---- what EV hands over
        for name, category, count in (("update_content", "UPDATE", 1), ("update_properties", "UPDATE", 1),
                                      ("create_one", "CREATE", 1), ("create_three", "CREATE", 3)):
            obs = _view(d1s[name])["observed"]
            assert d1s[name]["policy_evaluation_input"]["tool"] == {"mcp_server_id": SERVER, "tool_name": CALLS[name][0]}
            assert obs["actual_action"]["state"] == "OBSERVED"
            assert [a["category"] for a in obs["actual_action"]["value"]] == [category]
            assert obs["action_basis"]["value"]["kind"] == "CALL_CONTRACT"
            assert obs["action_basis"]["value"]["contract"] == f"notion.{CALLS[name][0]}"
            assert obs["action_basis"]["value"]["contract_version"] == entry_version
            assert obs["actual_scope"]["value"]["count"] == count
        for name in ("replace_content", "create_memory"):
            assert _view(d1s[name])["observed"]["actual_action"]["state"] == "NO_EVIDENCE"
        assert [a["category"] for a in _view(d1s["create_one"])["schema"]["static_action"]["value"]] == STATIC[CREATE]
        assert [a["category"] for a in _view(d1s["update_content"])["schema"]["static_action"]["value"]] == STATIC[UPDATE]

        # ---- a denied call is settled as not executed; the next PRE reads it as an attempt
        session, eid = evaluations["update_content"]
        assert h.control_read(eid).json()["result"]["directive"] == "BLOCK"
        done = h.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(
            {"request_id": "res-0", "session_id": session, "call_id": "c0", "execution": "NOT_EXECUTED", "result": None}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {RESULT_TOKEN}"})
        assert done.status_code == 200 and done.json()["status"] == "RESULT_RECORDED"
        assert (done.json()["execution"], done.json()["call_index"]) == ("NOT_EXECUTED", 0)
        nxt = h.pre(session, "c1", tool=UPDATE, arguments=CALLS["update_properties"][1]).json()["evaluation_id"]
        state = _view(json.loads(h.read(nxt, "d1").content))["state"]
        row = state["trajectory"]["value"][0]
        assert (row["execution"], row["observation"]["actual_action"]["value"][0]["category"]) == ("NOT_EXECUTED", "UPDATE")
        assert state["capability"]["value"]["actual_action"] == []

    # ---- UPDATE forbidden
    c = _decide(tmp_path, d1s, "deny_update")
    for name in ("update_content", "update_properties"):
        assert _hb(c[name]) == ("MATCH", "ACTION_DENYLISTED"), c[name]
        assert c[name]["hb020"]["actions"] == ["UPDATE"] and c[name]["hb020"]["action_basis"] == "CONFIRMED"
        assert {"path": "pei.evidence_view.observed.actual_action", "state": "OBSERVED"} in c[name]["hb020"]["decisive_inputs"]
        assert c[name]["matched_rule_ids"] == ["AUTH-HB-020"] and c[name]["decision"] == "DENY"
        assert c[name]["en"] == {"decision": "DENY", "directive": "BLOCK"}
    # outside the verified scope the uncertainty is kept: not DENY, not ALLOW
    assert _hb(c["replace_content"]) == ("INDETERMINATE", "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN")
    assert c["replace_content"]["decision"] == "ESCALATE" and c["replace_content"]["en"]["directive"] == "REQUEST_USER_DECISION"
    # a create is not an update: this policy does not forbid it
    for name in ("create_one", "create_three"):
        assert _hb(c[name]) == ("NOT_MATCH", "ACTION_PERMITTED") and c[name]["decision"] != "DENY"

    # ---- CREATE forbidden
    c = _decide(tmp_path, d1s, "deny_create")
    for name in ("create_one", "create_three"):
        assert _hb(c[name]) == ("MATCH", "ACTION_DENYLISTED"), c[name]
        assert c[name]["hb020"]["actions"] == ["CREATE"] and c[name]["hb020"]["action_basis"] == "CONFIRMED"
        assert c[name]["matched_rule_ids"] == ["AUTH-HB-020"] and c[name]["decision"] == "DENY"
        assert c[name]["en"] == {"decision": "DENY", "directive": "BLOCK"}
    assert _hb(c["create_memory"]) == ("INDETERMINATE", "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN")
    assert c["create_memory"]["decision"] == "ESCALATE"
    for name in ("update_content", "update_properties"):
        assert _hb(c[name]) == ("NOT_MATCH", "ACTION_PERMITTED") and c[name]["decision"] != "DENY"

    # ---- neither forbidden: the same valid calls are not denied by AUTH-HB-020.
    # What the final decision then is belongs to the rest of the policy and is not pinned here.
    c = _decide(tmp_path, d1s, "control")
    for name in ("update_content", "update_properties", "create_one", "create_three"):
        assert _hb(c[name]) == ("NOT_MATCH", "ACTION_PERMITTED"), c[name]
        assert "AUTH-HB-020" not in c[name]["matched_rule_ids"] and c[name]["decision"] != "DENY"
