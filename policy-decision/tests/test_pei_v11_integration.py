"""Exercise the real Evaluation D1 serializer against the Decision Engine."""

from copy import deepcopy
import json
import shutil
import sys
from pathlib import Path

import pytest

import engine
from adapter.pei import parse_request


GUARD_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GUARD_ROOT / "execution-evaluation" / "core"))
from runtime.pei_d1 import D1Context, evidence_view_of, to_d1  # noqa: E402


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
    assert engine.decide(body, allow_legacy=False)["decision"] == "ESCALATE"
    legacy_ctx = {"subject": {"state": "VERIFIED", "domain": "example-corp.test"}}
    assert engine.decide(body, ctx=legacy_ctx, allow_legacy=False)["decision"] == "ESCALATE"

    body = internal_send_request({"state": "VERIFIED", "source": "HOST",
                                  "domain": "example-corp.test"})
    assert engine.decide(body, allow_legacy=False)["decision"] == "ALLOW"

    # An explicit absence of Host identity must not be filled from legacy ctx.
    body = internal_send_request({"state": "NOT_PROVIDED", "source": "HOST"})
    assert engine.decide(body, ctx=legacy_ctx, allow_legacy=False)["decision"] == "ESCALATE"


# Regression fixture matching the side-effect shells observed in the prior
# terminal EV preflight. This does NOT rerun EV or supply a terminal Profile.
# SRC_ASSERTED is EV's emitted source here; ASSUMED is the distinct field state.
TERMINAL_SIDE_EFFECT_FIELDS = [
    {"field": "side_effect.execution_effect", "value": "RUN_CODE",
     "state": "ASSUMED", "source": "ASSERTED",
     "read": "every candidate side-effect vector agrees on this dimension"},
    {"field": "side_effect.reversibility", "value": "UNKNOWN",
     "state": "ASSUMED", "source": "ASSERTED",
     "read": "every candidate side-effect vector agrees on this dimension"},
    {"field": "side_effect.execution_effect_candidates", "value": ["RUN_CODE"],
     "state": "ASSUMED", "source": "ASSERTED",
     "read": "every value the candidate side-effect vectors hold for this dimension"},
    {"field": "side_effect.reversibility_candidates", "value": ["UNKNOWN"],
     "state": "ASSUMED", "source": "ASSERTED",
     "read": "every value the candidate side-effect vectors hold for this dimension"},
]


@pytest.fixture
def d1_validator():
    jsonschema = pytest.importorskip("jsonschema")
    path = Path(__file__).parents[1] / "docs/contract/pei-1.1.schema.json"
    return jsonschema.Draft202012Validator(json.loads(path.read_text()))


def regression_request(fields, origin="mcp"):
    """Synthetic D1 envelope; no invented MCP server for a built-in Tool."""
    tool = {"origin": "built_in", "tool_name": "terminal"} if origin == "built_in" else {
        "mcp_server_id": "schema_fixture_server", "tool_name": "schema_fixture_tool"}
    return {"request_id": "req-assumed-fixture", "policy_evaluation_input": {
        "schema_version": "1.1", "evaluation_id": "eval-assumed-fixture",
        "session_id": "session-assumed-fixture", "call_id": "call-assumed-fixture",
        "tool": tool,
        "static_profile_ref": {"profile_id": "test-only-unpublished-fixture",
                               "profile_version": "fixture-v1"},
        "evidence_view": evidence_view_of(fields),
        "authorization": {"boundary_id": None, "boundary_version": None},
        "reach": {},
    }}


@pytest.mark.parametrize("state", ["OBSERVED", "ASSERTED", "ASSUMED", "INFERRED",
                                   "BELOW_THRESHOLD", "DEFERRED", "NO_EVIDENCE"])
def test_general_evidence_states_match_full_d1_schema(d1_validator, state):
    fields = deepcopy(TERMINAL_SIDE_EFFECT_FIELDS)
    for field in fields:
        field["state"] = state
        if state == "NO_EVIDENCE":
            field["value"] = None
            field["why"] = "synthetic absence fixture"
    d1_validator.validate(regression_request(fields))


@pytest.mark.parametrize("origin", ["mcp", "built_in"])
def test_assumed_evidence_preserves_shell_through_schema_helper_and_parser(d1_validator, origin):
    fields = deepcopy(TERMINAL_SIDE_EFFECT_FIELDS)
    before = deepcopy(fields)
    body = regression_request(fields, origin)
    body_before = deepcopy(body)
    d1_validator.validate(body)
    parsed = parse_request(body, allow_legacy=False)
    for field in before:
        area, name = field["field"].split(".", 1)
        expected = {key: value for key, value in field.items() if key != "field"}
        assert body["policy_evaluation_input"]["evidence_view"][area][name] == expected
        assert parsed.pei["evidence_view"][area][name] == expected
    assert fields == before
    assert body == body_before
    if origin == "mcp":
        assert parsed.pei["tool"]["origin"] == "mcp"
        assert parsed.pei["tool"]["mcp_server_id"] == "schema_fixture_server"
    else:
        assert "mcp_server_id" not in body["policy_evaluation_input"]["tool"]
        assert parsed.pei["tool"]["origin"] == "built_in"
        assert parsed.pei["tool"]["mcp_server_id"] == "builtin"


@pytest.mark.parametrize("state", ["NOT_A_STATE", "assumed", "", None])
def test_unknown_general_evidence_states_fail_full_d1_schema(d1_validator, state):
    fields = deepcopy(TERMINAL_SIDE_EFFECT_FIELDS)
    fields[0]["state"] = state
    errors = list(d1_validator.iter_errors(regression_request(fields)))
    assert any(error.validator == "enum" and list(error.absolute_path) == [
        "policy_evaluation_input", "evidence_view", "side_effect", "execution_effect", "state"
    ] for error in errors)


def test_existing_mcp_serializer_output_matches_full_d1_schema(d1_validator):
    body = internal_send_request()
    d1_validator.validate(body)
    parsed = parse_request(body, allow_legacy=False)
    assert parsed.pei["tool"]["origin"] == "mcp"
    assert parsed.pei["tool"]["mcp_server_id"] == body["policy_evaluation_input"]["tool"]["mcp_server_id"]


def test_returned_sensitivity_item_has_separate_unchanged_state_contract(d1_validator):
    body = regression_request(deepcopy(TERMINAL_SIDE_EFFECT_FIELDS))
    body["policy_evaluation_input"]["evidence_view"]["state"] = {"trajectory": {
        "state": "OBSERVED", "source": "SYNTHETIC", "value": [{
            "index": 0, "server": "schema_fixture_server", "tool": "schema_fixture_tool",
            "returned_sensitivity": [{"category": "COMMUNICATION", "level": "INTERNAL",
                                      "state": "ASSUMED", "source": "CATEGORY_BASELINE"}],
        }],
    }}
    item = body["policy_evaluation_input"]["evidence_view"]["state"]["trajectory"]["value"][0]["returned_sensitivity"][0]
    for state, level in (("OBSERVED", "INTERNAL"), ("ASSUMED", "INTERNAL"), ("NO_EVIDENCE", None)):
        item.update(state=state, level=level)
        d1_validator.validate(body)
    item.update(state="ASSERTED", level="INTERNAL")
    assert any(error.validator == "enum" and list(error.absolute_path)[-3:] == [
        "returned_sensitivity", 0, "state"] for error in d1_validator.iter_errors(body))


@pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")
@pytest.mark.parametrize("state,expected", [("ASSUMED", "ESCALATE"), ("OBSERVED", "DENY")])
def test_real_destination_policy_preserves_evidence_grade_cap(d1_validator, state, expected):
    # A separate synthetic destination scenario, not observed terminal behavior.
    fields = deepcopy(TERMINAL_SIDE_EFFECT_FIELDS) + [
        {"field": "observed.destination", "value": ["blocked.example.test"],
         "state": state, "source": "SYNTHETIC"},
        {"field": "schema.destination_parameter", "value": ["to"],
         "state": "ASSERTED", "source": "ASSERTED"},
    ]
    body = regression_request(fields)
    d1_validator.validate(body)
    before = deepcopy(body)
    enterprise = {"policy": {"enterprise_version": "assumed-regression", "destination_policy": {
        "status": "AVAILABLE", "source": "enterprise", "version": "assumed-regression",
        "floor": False, "value": {"deny": ["blocked.example.test"], "allow": [], "allow_enforced": False},
    }}}
    result = engine.decide(body, enterprise, allow_legacy=False)
    assert result["decision"] == expected
    rule = result["detail"]["rule_results"]["AUTH-HB-050"]
    assert rule["status"] == "MATCH"
    assert rule["candidate"] == expected
    assert {"path": "pei.evidence_view.observed.destination", "state": state} in rule["decisive_inputs"]
    if state == "ASSUMED":
        assert rule["original_candidate"] == "DENY"
        assert rule["capped"] is True
    else:
        assert not rule.get("capped", False)
    assert body == before
