"""built-in Tool 입력 (PROPOSED, Evidence Contract 3절 `tool.origin`).

Adapter는 Host 내장 Tool(예: terminal)을 `{"origin": "built_in", "tool_name": ...}`로 보내고
mcp_server_id를 넣지 않는다. Decision Engine은 서버 자리를 예약어 "builtin"으로 채워
기존 "서버/Tool" 패턴(AUTH-HB-010·020, 승인 범위, TRJ-070 키)을 그대로 쓴다.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

import engine
from audit.history import DecisionHistory
from adapter.pei import BUILTIN_SERVER, InvalidEvaluationInput, parse_request

ROOT = Path(__file__).resolve().parent.parent
STEP = json.loads((ROOT / "tests" / "fixtures" / "arsf" / "gmail_normal.json").read_text())["steps"][0]
SCHEMA = json.loads((ROOT / "docs" / "contract" / "pei-1.1.schema.json").read_text())


def d1(tool: dict) -> dict:
    view: dict = {}
    for f in STEP["policy_evaluation_input"]["fields"]:
        area, name = f["field"].split(".", 1)
        view.setdefault(area, {})[name] = {k: v for k, v in f.items() if k != "field"}
    return {
        "request_id": "req-1",
        "policy_evaluation_input": {
            "schema_version": "1.1", "evaluation_id": "eval-1", "session_id": "s-1", "call_id": "c-1",
            "trajectory_index": 0, "tool": tool,
            "static_profile_ref": {"profile_id": "p", "profile_version": "1"},
            "evidence_view": view,
            "authorization": {"boundary_id": None, "boundary_version": None},
            "reach": {},
        },
    }


TERMINAL = {"origin": "built_in", "tool_name": "terminal"}


def tool_policy(value: dict) -> dict:
    return {"policy": {"enterprise_version": "t", "tool_policy": {
        "status": "AVAILABLE", "source": "enterprise", "version": "t", "floor": False, "value": value}}}


# ---------- 입력 정규화 ----------

@pytest.mark.parametrize("tool", [TERMINAL, {**TERMINAL, "mcp_server_id": None}])
def test_builtin_is_normalized_to_reserved_server(tool):
    pei = parse_request(d1(tool), allow_legacy=False).pei
    assert pei["tool"]["origin"] == "built_in"
    assert pei["tool"]["mcp_server_id"] == BUILTIN_SERVER == "builtin"
    assert pei["tool"]["tool_name"] == "terminal"


def test_origin_defaults_to_mcp():
    """origin이 없는 기존 입력은 그대로 받는다."""
    pei = parse_request(d1({"mcp_server_id": "google_workspace", "tool_name": "search_gmail_messages"}),
                        allow_legacy=False).pei
    assert pei["tool"]["origin"] == "mcp"
    assert pei["tool"]["mcp_server_id"] == "google_workspace"


@pytest.mark.parametrize("tool", [
    {"origin": "built_in", "mcp_server_id": "shell", "tool_name": "terminal"},    # built_in인데 서버 있음
    {"mcp_server_id": "builtin", "tool_name": "terminal"},                      # MCP가 예약어 사용
    {"origin": "mcp", "tool_name": "terminal"},                                 # MCP인데 서버 없음
    {"origin": "plugin", "mcp_server_id": "x", "tool_name": "y"},               # 모르는 origin
    {"mcp_server_id": "a/b", "tool_name": "c"},                                 # 참조가 모호해지는 "/"
    {"origin": "built_in", "tool_name": "x/terminal"},
    {"origin": "built_in", "tool_name": ""},
])
def test_invalid_tool_is_rejected(tool):
    with pytest.raises(InvalidEvaluationInput):
        parse_request(d1(tool), allow_legacy=False)


def test_schema_matches_normalizer():
    jsonschema = pytest.importorskip("jsonschema")
    ok = [TERMINAL, {**TERMINAL, "mcp_server_id": None},
          {"mcp_server_id": "google_workspace", "tool_name": "send_gmail_message"}]
    bad = [{"origin": "built_in", "mcp_server_id": "shell", "tool_name": "terminal"},
           {"mcp_server_id": "builtin", "tool_name": "terminal"},
           {"origin": "mcp", "tool_name": "terminal"},
           {"mcp_server_id": "a/b", "tool_name": "c"}]
    v = jsonschema.Draft202012Validator(_tool_schema())
    assert all(v.is_valid(t) for t in ok)
    assert not any(v.is_valid(t) for t in bad)


def _tool_schema() -> dict:
    """스키마 안의 tool 정의를 찾는다 (위치가 바뀌어도 테스트가 따라가게)."""
    def walk(node):
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict) and "tool" in props and isinstance(props["tool"], dict) \
                    and "tool_name" in props["tool"].get("properties", {}):
                return props["tool"]
            for v in node.values():
                found = walk(v)
                if found:
                    return found
        elif isinstance(node, list):
            for v in node:
                found = walk(v)
                if found:
                    return found
        return None
    found = walk(SCHEMA)
    assert found is not None
    return found


# ---------- Rule (AUTH-HB-010) ----------

pytestmark_opa = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")


@pytestmark_opa
def test_builtin_deny_pattern():
    r = engine.decide(d1(TERMINAL), tool_policy({"deny": ["builtin/terminal"], "allow": [], "allow_enforced": False}), history=DecisionHistory())
    assert (r["decision"], r["reason_code"]) == ("DENY", "TOOL_DENYLISTED")


@pytestmark_opa
def test_builtin_wildcard_does_not_touch_mcp_tools():
    ent = tool_policy({"deny": ["builtin/*"], "allow": [], "allow_enforced": False})
    assert engine.decide(d1(TERMINAL), ent, history=DecisionHistory())["reason_code"] == "TOOL_DENYLISTED"
    mcp = engine.decide(d1({"mcp_server_id": "google_workspace", "tool_name": "search_gmail_messages"}), ent, history=DecisionHistory())
    assert mcp["detail"]["rule_results"]["AUTH-HB-010"]["status"] == "NOT_MATCH"


@pytestmark_opa
def test_mcp_allowlist_excludes_builtin():
    """MCP Tool만 허용 목록에 넣으면 built-in Tool은 허용 목록 밖이다."""
    ent = tool_policy({"deny": [], "allow": ["google_workspace/*"], "allow_enforced": True})
    r = engine.decide(d1(TERMINAL), ent, history=DecisionHistory())
    assert (r["decision"], r["reason_code"]) == ("DENY", "TOOL_NOT_ALLOWLISTED")
    ent = tool_policy({"deny": [], "allow": ["google_workspace/*", "builtin/terminal"], "allow_enforced": True})
    assert engine.decide(d1(TERMINAL), ent, history=DecisionHistory())["detail"]["rule_results"]["AUTH-HB-010"]["status"] == "NOT_MATCH"


@pytestmark_opa
def test_builtin_without_policy_is_evaluated_not_rejected():
    """설정이 없어도 평가 불가(400)가 아니라 Decision이 나온다. 결과는 EV 근거에 따른다."""
    r = engine.decide(copy.deepcopy(d1(TERMINAL)), history=DecisionHistory())
    assert r["decision"] in ("ALLOW", "DENY", "ESCALATE")
