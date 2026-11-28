"""AUTH-HB-020: 행동을 모르는 Tool을 효과 후보로 배제하는 범위를 전체 Tool에서 확인한다 (시나리오 밖).

Google Workspace Tool 전부를 새 세션에서 한 번씩 평가해 standard 프로필(DELETE 금지)로 판정한다.
EV 분류나 MCP 주석이 바뀌어 범위가 달라지면 이 테스트가 먼저 알린다. opa와 ../execution-evaluation 필요.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

ARSF = ROOT.parent / "execution-evaluation"

# 효과 후보에 DELETE_STATE가 있어(MCP destructiveHint=true) 계속 묻는 Tool.
# send_message도 Tool 후보는 DELETE_STATE지만 EV가 호출 행동(COMMUNICATE)을 관측해 이 경로에 오지 않는다.
STILL_UNKNOWN = {"modify_sheet_values", "batch_update_presentation", "delete_script_project"}


@pytest.mark.opa
def test_action_unknown_tools_are_excluded_only_without_delete_effect():
    import engine
    from adapter import config
    from evaluation import Evaluator, load_metadata
    from profiler.local_dev import classify_locally
    from trace_scenario import build_body

    server = "google_workspace"
    tools = load_metadata(ARSF / "examples/metadata/google_workspace_tools.json")
    evaluator = Evaluator(classify_locally(tools, server=server), server=server)
    profile = config.load(ROOT / "tests/fixtures/profiles/standard.json")

    by_code: dict[str, set[str]] = {}
    for tool in tools:
        evaluator.begin(data_source="SYNTHETIC")
        body = build_body(evaluator.evaluate_call(tool["name"], {}, server=server), 0, "hb020-sweep", None)
        result = engine.decide(body, profile)["detail"]["rule_results"]["AUTH-HB-020"]
        by_code.setdefault(result.get("reason_code"), set()).add(tool["name"])

    excluded = by_code.get("FORBIDDEN_ACTION_EXCLUDED_BY_EFFECT", set())
    assert by_code.get("ACTION_UNKNOWN", set()) == STILL_UNKNOWN
    assert len(excluded) == 23
    assert not [name for name in excluded if any(word in name for word in ("delete", "remove", "trash", "clear"))]
