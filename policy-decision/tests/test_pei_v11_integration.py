"""Exercise the real Evaluation D1 serializer against the Decision Engine."""

import json
import shutil
import sys
from pathlib import Path

import pytest

import engine
from adapter.pei import parse_request
from audit.history import DecisionHistory


GUARD_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GUARD_ROOT / "execution-evaluation" / "core"))
from runtime.pei_d1 import D1Context, to_d1  # noqa: E402


def internal_send_request(subject=None):
    fixture = Path(__file__).parent / "fixtures" / "arsf" / "gmail_protected_egress.json"
    legacy = json.loads(fixture.read_text())["steps"][5]
    fields = legacy["policy_evaluation_input"]["fields"]
    for field in fields:
        if field["field"] == "observed.destination":
            field["value"] = ["example-corp.test"]
    context = D1Context(
        request_id="req-1", evaluation_id="eval-1", session_id="session-1",
        call_id="call-1", mcp_server_id=legacy["server"], tool_name=legacy["tool"],
        profile_id="profile-1", profile_version="1", subject=subject,
    )
    return to_d1(fields, context)


def test_evaluation_serializer_output_is_accepted_as_pei_v11():
    request = parse_request(internal_send_request(), allow_legacy=False)
    assert request.pei["schema_version"] == "1.1"
    assert request.pei["evidence_view"]["observed"]["destination"]["value"] == ["example-corp.test"]


@pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")
def test_d1_subject_controls_organization_boundary():
    body = internal_send_request()
    assert engine.decide(body, allow_legacy=False, history=DecisionHistory())["decision"] == "ESCALATE"
    legacy_ctx = {"subject": {"state": "VERIFIED", "domain": "example-corp.test"}}
    assert engine.decide(body, ctx=legacy_ctx, allow_legacy=False, history=DecisionHistory())["decision"] == "ESCALATE"

    body = internal_send_request({"state": "VERIFIED", "source": "HOST",
                                  "domain": "example-corp.test"})
    assert engine.decide(body, allow_legacy=False, history=DecisionHistory())["decision"] == "ALLOW"

    # An explicit absence of Host identity must not be filled from legacy ctx.
    body = internal_send_request({"state": "NOT_PROVIDED", "source": "HOST"})
    assert engine.decide(body, ctx=legacy_ctx, allow_legacy=False, history=DecisionHistory())["decision"] == "ESCALATE"
