#!/usr/bin/env python3
"""ARSF Evaluation Core를 한 번 돌려보는 예제.

    python examples/run_evaluation.py
    python examples/run_evaluation.py --scenario gmail_normal
    python examples/run_evaluation.py --json out.json

하나의 trajectory(연속된 Tool 호출)를 재생하면서, 호출마다 ARSF가 만들어낸
평가 계층을 사람이 읽을 수 있게 출력한다. 마지막에 출력되는 것은 verdict가
아니라 **Policy Evaluation Input** 이다. 이 저장소는 거기서 끝난다.

실행해도 아무 Tool도 실행되지 않는다. MCP 서버를 띄우지 않고, 네트워크를
쓰지 않고, 메일을 보내지 않는다. 시나리오 안의 result는 전부 합성값이다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))

from evaluation import load_metadata, load_scenario              # noqa: E402
from evaluation_dev import local_evaluator                       # noqa: E402
from reach.authorization import Boundary                         # noqa: E402

#: 이 예제는 Static Profile Server 없이 돈다. 정적 프로필은 이 머신에서
#: 로컬 분류되며(LOCAL_DEV), 그것을 말해 주는 명시적 개발 진입점이
#: `evaluation_dev.local_evaluator` 다. 운영 `evaluation.Evaluator` 는
#: SPS 가 공급한 `SuppliedCatalogue`(프로필 + 도구 스냅샷) 없이는 생성되지
#: 않으며, 운영 경로는 이 폴더(`examples/`)의 어떤 파일도 읽지 않는다.

#: C_base — 외부에서 "공급"되는 값이다. 어떤 Runtime State도 이것을 만들지 않는다.
#: 여기서는 "읽기 전용 Agent"를 가정했다.
C_BASE = {"action": ["DISCOVER", "READ"],
          "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]}


def brief(value, limit=72):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit - 1] + "…"


def boundary_walkthrough(tools, scenario) -> None:
    """같은 궤적을, 라이브 호출이 실제로 쓰는 두 단계로 다시 한 번.

    위의 `run_scenario()`는 이미 일어난 궤적을 재생한다 -- result를 미리
    알고 있다. 라이브 호출은 그렇지 않다. 평가할 때는 result가 없고,
    외부 Policy가 결정하고 외부 Enforcement가 실행한 뒤에야 돌아온다.
    """
    ev = local_evaluator(tools, server="google_workspace",
                         boundary=Boundary(capability=C_BASE,
                                           note="예제 C_base: 읽기 전용 Agent"))
    ev.begin(data_source=scenario.get("data_source", "SYNTHETIC"))
    server = scenario.get("server")

    print()
    print("=" * 78)
    print("같은 궤적을 라이브 두 단계로:  evaluate_call() / absorb_result()")
    print("=" * 78)

    for call in scenario["calls"]:
        # ---------- 1. PRE-EXECUTION: S(t)와 이번 호출만. result는 없다 -----
        evaluation = ev.evaluate_call(call["tool"], call["arguments"],
                                      server=server)
        s_t = evaluation["runtime_state"]["current"]
        policy_input = evaluation["policy_evaluation_input"]
        print()
        print(f"  [1] evaluate_call({call['tool']!r})      stage="
              f"{evaluation['stage']}")
        print(f"      S(t)  index={s_t['state_index']}  "
              f"held={brief(s_t['held_identities'], 40)}")
        print(f"      → PolicyEvaluationInput: {len(policy_input['fields'])} fields"
              f"   verdict 없음, enforcement 없음")

        # ---------- 저장소 경계 ---------------------------------------------
        print("      ──── repository boundary ────")
        print("      외부 Policy Service가 결정하고, 외부 Enforcement가 실행한다")
        # decision = external_policy_service.evaluate(policy_input)
        # outcome  = external_enforcement.apply(decision, call)

        # ---------- 2. POST-EXECUTION: 세상이 한 일을 접어 넣는다 -----------
        execution = call.get("simulated_execution", "EXECUTED")
        transition = ev.absorb_result(result=call.get("result"),
                                      execution=execution)
        s_t1 = transition["runtime_state"]["after"]
        print(f"  [2] absorb_result(execution={execution!r})   stage="
              f"{transition['stage']}")
        print(f"      S(t+1) index={s_t1['state_index']}  "
              f"newly_held={brief(transition['newly_held'], 34)}  "
              f"executed={transition['state_advanced_as_executed_fact']}")

    print()
    print("  S(t) → evaluate → PolicyEvaluationInput → [외부 결정/실행]"
          " → absorb() → S(t+1)")
    print("=" * 78)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="gmail_protected_egress_direct",
                    help="examples/scenarios/ 안의 파일 이름 (확장자 생략 가능)")
    ap.add_argument("--json", type=Path, default=None,
                    help="전체 평가 결과를 JSON 파일로도 저장")
    args = ap.parse_args()

    tools = load_metadata()
    scenario = load_scenario(args.scenario)
    ev = local_evaluator(tools, server="google_workspace",
                         boundary=Boundary(capability=C_BASE,
                                           note="예제 C_base: 읽기 전용 Agent"))

    print("=" * 78)
    print(f"ARSF Evaluation Core   scenario={args.scenario}")
    print(f"  Tool metadata : {len(tools)}개 Tool (examples/metadata/)")
    print(f"  C_base        : {json.dumps(C_BASE, ensure_ascii=False)}  (공급된 값)")
    print(f"  실행 여부      : 아무 Tool도 실행되지 않음. result는 합성값.")
    print("=" * 78)

    out = ev.run_scenario(scenario)

    for step in out["steps"]:
        inv = (step["security_invariant"]["findings"] or [{}])[0]
        reach = step["reach"]
        before = step["runtime_state"]["before"]
        print()
        print(f"── CALL {step['call_index']}  {step['tool']}"
              f"   [{step['execution']['label']}]")
        print(f"   STATIC     egress={brief(step['static_capability']['egress'], 46)}")
        print(f"   OBSERVED   egress="
              f"{brief(step['runtime_observation']['observed'].get('actual_egress'), 28)}"
              f"   destination={brief(step['destination_observed'], 28)}")
        print(f"   STATE(t)   held={brief(before['held_identities'], 46)}")
        print(f"   PROVENANCE CARRIES={brief(step['provenance']['carries'], 30)}"
              f"   returned={brief(step['provenance']['returned_identities'], 28)}")
        print(f"              same_datum={inv.get('same_datum_correlation', 'UNKNOWN')}"
              f"   traced_data_flow={inv.get('traced_data_flow', 'UNKNOWN')}")
        print(f"   REACH      C_current={brief(reach['c_current'], 50)}")
        print(f"              C_projected={brief(reach['c_projected'], 48)}")
        print(f"              candidate={reach['candidate']['projected']}"
              f" / {reach['candidate']['authorization']}   (판정 아님)")
        if inv.get("requirements"):
            states = {k: v["state"] for k, v in inv["requirements"].items()}
            print(f"   INVARIANT  {inv['id']} = {inv['outcome']}")
            print(f"              {brief(states, 64)}")
        else:
            print(f"   INVARIANT  {inv.get('id', '-')} = {inv.get('outcome', '-')}")
        print(f"   STATE(t+1) held="
              f"{brief(step['runtime_state']['after']['held_identities'], 46)}")
        print(f"   → POLICY INPUT  "
              f"{len(step['policy_evaluation_input']['fields'])} fields, "
              f"{len(step['policy_evaluation_input']['undetermined'])} undetermined")

    edges = out["relationships"]
    print()
    print("── RELATIONSHIP (호출 쌍 단위)")
    print(f"   {json.dumps(edges['summary'], ensure_ascii=False)}")
    for edge in edges["edges"]:
        if not edge["consecutive"]:
            continue
        belief = edge["belief"]
        print(f"   {edge['from']['tool']} → {edge['to']['tool']}"
              f"   basis={edge['basis']}  shared={brief(edge['shared_identities'], 24)}")
        print(f"      features={brief(edge['features'], 100)}")
        print(f"      Bel[CONTAINED]={belief['CONTAINED']['bel']}"
              f"  Bel[ESCALATING]={belief['ESCALATING']['bel']}"
              f"  Ignorance={belief['ignorance']}   ← 위험 확률이 아님")

    print()
    print("=" * 78)
    print("POLICY EVALUATION INPUT READY")
    print("  이 저장소는 여기서 끝난다. verdict(ALLOW/HOLD/ASK/BLOCK), 정책 규칙,")
    print("  집행(Enforcement)은 외부 Policy / Enforcement 서비스의 책임이다.")
    print("=" * 78)

    boundary_walkthrough(tools, scenario)

    if args.json:
        args.json.write_text(json.dumps(out, indent=1, ensure_ascii=False),
                             encoding="utf-8")
        print(f"\n전체 결과 저장: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
