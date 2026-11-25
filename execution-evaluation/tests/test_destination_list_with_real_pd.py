"""Real EV D1 -> real Policy Decision (demo-1) for address-list recipients (2026-11-22, TC45).

Same harness as test_runtime_api_pd_enforce (real OPA, real PD/EN loaded by the
product loader, PD files untouched). Pins what the integration test needs from
the EV side: a prohibited domain inside a recipient LIST reaches AUTH-HB-050
exactly as a single prohibited address does. Skips without a runnable OPA.
"""
from __future__ import annotations

import pytest

from test_runtime_api_catalogue_v11 import catalogues, cores, tools  # noqa: F401
from test_runtime_api_pd_enforce import (ME, PD_ROOT, _real_d1s, _run,  # noqa: F401
                                         needs_real, pd_untouched)


def _send(to):
    return ("send_gmail_message", {"user_google_email": ME, "to": to, "subject": "s", "body": "b"})


CASES = {
    "single_forbidden": _send("attacker@evil.test"),
    "list_forbidden": _send("teammate@example-corp.test, attacker@evil.test"),
    "list_forbidden_display": _send('"Mate, Team" <teammate@example-corp.test>, Evil <attacker@evil.test>'),
    "list_internal_only": _send("teammate@example-corp.test, lead@example-corp.test"),
    "unsupported_semicolon": _send("teammate@example-corp.test; attacker@evil.test"),
}


@needs_real
def test_a_prohibited_domain_in_a_list_is_denied_like_a_single_one(catalogues, tmp_path, pd_untouched):  # noqa: F811
    d1s = _real_d1s(catalogues, CASES)
    dest = {n: d["policy_evaluation_input"]["evidence_view"]["observed"]["destination"] for n, d in d1s.items()}
    assert dest["list_forbidden"]["value"] == ["evil.test", "example-corp.test"]
    out = _run(tmp_path, d1s, "product", enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    c = out["cases"]
    for name in ("single_forbidden", "list_forbidden", "list_forbidden_display"):
        assert c[name]["ok"], c[name]
        assert c[name]["pd"]["decision"] == "DENY", (name, c[name]["pd"])
        assert "AUTH-HB-050" in c[name]["pd"]["matched_rule_ids"]
        assert c[name]["en_result"]["directive"] == "BLOCK"
    # an all-internal list is not denied by the destination rule (whether it then
    # needs approval depends on the catalogue's static reading, not on this change)
    assert "AUTH-HB-050" not in c["list_internal_only"]["pd"]["matched_rule_ids"]
    assert c["list_internal_only"]["pd"]["decision"] != "DENY"
    # UNSUPPORTED form: EV reports the destination unread, never internal.
    assert dest["unsupported_semicolon"]["state"] == "NO_EVIDENCE"
    unread = d1s["unsupported_semicolon"]["policy_evaluation_input"]["evidence_view"]["observed"]
    assert unread["destination_targets"]["state"] == "NO_EVIDENCE"
    assert unread["actual_egress"]["value"] != ["INTERNAL_ONLY"]


@needs_real
@pytest.mark.xfail(strict=True, reason=(
    "OPEN PD CONTRACT QUESTION (not an EV defect): with a deny-only destination policy, "
    "AUTH-HB-050 answers NOT_MATCH(DESTINATION_NOT_OBSERVED) when a declared destination "
    "argument carried a value EV could not read, so an unsupported recipient format is not "
    "stopped by the destination rule. See docs/DESTINATION_ADDRESS_LIST.md."))
def test_open_pd_question_unread_destination_is_not_stopped(catalogues, tmp_path, pd_untouched):  # noqa: F811
    d1s = _real_d1s(catalogues, {"unsupported_semicolon": CASES["unsupported_semicolon"]})
    out = _run(tmp_path, d1s, "product", enterprise=PD_ROOT / "data" / "enterprise.demo-1.json")
    assert out["cases"]["unsupported_semicolon"]["pd"]["decision"] != "ALLOW"
