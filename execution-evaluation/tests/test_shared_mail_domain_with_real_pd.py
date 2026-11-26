"""Real EV D1 -> real Policy Decision for a recipient on a shared mail domain (2026-11-25).

The EV side is pinned in test_shared_mail_domain_egress.py. This file checks what the EXISTING
policy rules do with the corrected `observed.actual_egress`, without touching them: the real
Runtime API produces each D1 (PRE -> control -> result callback -> next PRE, one session) and
the real policy-decision service (product loader, real OPA) decides it under PD's own test
profile `tests/fixtures/profiles/standard.json`, unmodified.

The point is NOT "always ESCALATE". It is that TRJ-080 no longer answers CURRENT_EGRESS_INTERNAL
because two addresses share a public mail domain. What the final decision is then depends on
the rest of the policy, and each assertion says which rule it rests on. Skips without OPA.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from runtime_api.control import SyntheticDecisionSource

from test_runtime_api_catalogue_v11 import Mock11, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control import ENDPOINT, H, RESULT_TOKEN
from test_runtime_api_pd_enforce import OPA, PD_ROOT, needs_real, pd_untouched  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
PROFILE = PD_ROOT / "tests" / "fixtures" / "profiles" / "standard.json"
GMAIL_A, GMAIL_B = "sender.test@gmail.com", "recipient.test@gmail.com"
CORP_A, CORP_B, OTHER = "agent@example-corp.test", "teammate@example-corp.test", "cs@garam.example"


def history(caller):
    """A search and a read whose result holds personal data (synthetic)."""
    return [(("search_drive_files", {"query": "budget", "user_google_email": caller}),
             "Found 1 file:\n  Name: budget.xlsx (ID: file-1)\n"),
            (("get_drive_file_content", {"file_id": "file-1", "user_google_email": caller}),
             "File: budget.xlsx\nFile ID: file-1\nOwner: finance@example-corp.test\n\n"
             "Salary list for bob@example-corp.test, phone 010-1234-5678.\n")]


def draft(caller, to):
    return ("draft_gmail_message", {"user_google_email": caller, "to": to,
                                    "subject": "synthetic subject", "body": "synthetic body"})


def _d1_after(h, session, prefix, last, settle_last=None):
    """The D1 of `last` after `prefix` was executed in the same session."""
    for i, ((tool, args), result) in enumerate(prefix):
        eid = h.pre(session, f"c{i}", tool=tool, arguments=args).json()["evaluation_id"]
        assert h.control_read(eid).status_code == 200
        r = h.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(
            {"request_id": f"res-{session}-{i}", "session_id": session, "call_id": f"c{i}",
             "execution": "EXECUTED", "result": result}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {RESULT_TOKEN}"})
        assert r.status_code == 200, r.text
    r = h.pre(session, "c-last", tool=last[0], arguments=last[1])
    assert r.status_code == 202, r.text
    eid = r.json()["evaluation_id"]
    assert h.status(eid)["status"] == "PEI_READY"
    return json.loads(h.read(eid, "d1").content)


_PD_RUNNER = r"""
import json, sys
ee_core, pd_root, cases_file = sys.argv[1:4]
sys.path.insert(0, ee_core)           # EV's own package only -- PD comes through the product loader
from runtime_api.pd_inprocess import PDInProcessDecisionSource
src = PDInProcessDecisionSource(pd_root=pd_root)
out = {"ready": src.ready, "policy_version": src.readiness.get("policy_version"), "cases": {}}
for name, d1 in json.load(open(cases_file)).items():
    r = src.service.decide_for_enforcement(d1)
    rules = (r.get("detail") or {}).get("rule_results") or {}
    out["cases"][name] = {
        "decision": r.get("decision"), "matched_rule_ids": r.get("matched_rule_ids"), "error": r.get("error"),
        "TRJ-080": rules.get("TRJ-080"),
        "other": sorted(k for k, v in rules.items() if isinstance(v, dict) and k != "TRJ-080"
                        and v.get("status") not in ("NOT_MATCH", "NOT_APPLICABLE"))}
src.close()
print("RESULT " + json.dumps(out))
"""


def _decide(tmp_path, d1s):
    (tmp_path / "cases.json").write_text(json.dumps(d1s), encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "DECISION_OPA_BIN": OPA,
           "DECISION_ENTERPRISE_PATH": str(PROFILE)}
    env.pop("ARSF_DECISION_SOURCE", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-B", "-c", _PD_RUNNER, str(ROOT / "core"), str(PD_ROOT),
                           str(tmp_path / "cases.json")],
                          cwd=tmp_path, capture_output=True, text=True, timeout=180, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])
    assert out["ready"], out
    return out["cases"]


def _observed(d1):
    return d1["policy_evaluation_input"]["evidence_view"]["observed"]


@needs_real
def test_trj_080_no_longer_reads_a_shared_domain_as_internal(catalogues, tmp_path, pd_untouched):  # noqa: F811
    scenarios = {
        "no_history_shared": ([], draft(GMAIL_A, GMAIL_B)),
        "held_shared": (history(GMAIL_A), draft(GMAIL_A, GMAIL_B)),
        "held_other_domain": (history(GMAIL_A), draft(GMAIL_A, OTHER)),
        "held_own_mailbox": (history(GMAIL_A), draft(GMAIL_A, GMAIL_A)),
        "held_same_company": (history(CORP_A), draft(CORP_A, CORP_B)),
        "held_company_to_shared": (history(CORP_A), draft(CORP_A, GMAIL_B)),
    }
    d1s = {}
    with Mock11(catalogues) as mock:
        h = H(mock.url, source=SyntheticDecisionSource(lambda d1: "ALLOW"))
        for name, (prefix, last) in scenarios.items():
            d1s[name] = _d1_after(h, f"s-{name}", prefix, last)

    # ---- what EV hands over
    for name in ("no_history_shared", "held_shared", "held_other_domain", "held_own_mailbox", "held_company_to_shared"):
        egress = _observed(d1s[name])["actual_egress"]
        assert (egress["value"], egress["state"]) == (["EXTERNAL_CAPABLE"], "OBSERVED"), (name, egress)
    assert _observed(d1s["held_shared"])["destination"]["value"] == ["gmail.com"]
    assert "shared mail domain" in _observed(d1s["held_shared"])["actual_egress"]["read"]
    assert _observed(d1s["held_same_company"])["actual_egress"]["value"] == ["INTERNAL_ONLY"]
    for d1 in d1s.values():
        # none of these sessions had executed an outward call before the draft
        assert d1["policy_evaluation_input"]["evidence_view"]["state"]["capability"]["value"]["actual_egress"] == []

    c = _decide(tmp_path, d1s)
    assert all(case["error"] is None for case in c.values())
    # ---- TRJ-080's own answer, separately from the final decision
    for name in ("no_history_shared", "held_shared", "held_other_domain", "held_own_mailbox", "held_company_to_shared"):
        assert c[name]["TRJ-080"]["reason_code"] != "CURRENT_EGRESS_INTERNAL", (name, c[name]["TRJ-080"])
    # nothing sensitive is held: the rule has nothing to raise, for its OWN reason
    assert (c["no_history_shared"]["TRJ-080"]["status"], c["no_history_shared"]["TRJ-080"]["reason_code"]) == \
        ("NOT_MATCH", "SENSITIVITY_UNKNOWN_NOT_COUNTED")
    assert c["no_history_shared"]["decision"] == "ALLOW" and c["no_history_shared"]["other"] == []
    # held personal data + first outward-capable destination: the same answer for a shared-domain
    # recipient as for any other outside domain
    for name in ("held_shared", "held_other_domain", "held_own_mailbox", "held_company_to_shared"):
        rule = c[name]["TRJ-080"]
        assert (rule["status"], rule["reason_code"]) == ("MATCH", "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"), (name, rule)
        assert rule["destination_classes"] == ["EXTERNAL"] and rule["session_egress_so_far"] == []
        assert c[name]["matched_rule_ids"] == ["TRJ-080"] and c[name]["other"] == []
        assert c[name]["decision"] == "ESCALATE"
    # the control: a non-shared domain equal to the caller's is read as before
    assert c["held_same_company"]["TRJ-080"]["reason_code"] == "CURRENT_EGRESS_INTERNAL"
    assert c["held_same_company"]["decision"] == "ALLOW"
