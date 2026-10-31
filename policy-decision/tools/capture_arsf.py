#!/usr/bin/env python3
"""ARSF 시나리오를 실행해 호출별 PEI를 고정 파일(fixture)로 저장한다.

    python tools/capture_arsf.py --arsf ../execution-evaluation --out tests/fixtures/arsf \
        [--extra tests/fixtures/extra_calls.json] [--scenarios tests/fixtures/scenarios] \
        [--joint ../execution-evaluation/tests/fixtures/de_joint_q2_sec_inv_04_unread_result.json]

ARSF는 같은 저장소의 execution-evaluation/에 있으며 경로로 참조한다.
step마다 Decision Engine이 운영에서 받는 D1 v1.1 요청 본문을 저장한다. ARSF Runtime API `/d1`과 같은
방법(`runtime_api.d1.capture_d1_context` + `runtime.pei_d1.to_d1`)으로 만들어 `reach`·`authorization.c_base`·
`trajectory_index`까지 들어간다. 식별자는 재현 가능하게 고정한다 (req-/eval-<시나리오>-<i>, s-<시나리오>, call-<i>).
subject는 넣지 않는다 (ARSF D1도 넣지 않음). 원문 인자는 저장하지 않는다 (개인정보 최소화 원칙).

--joint: ARSF가 만든 DE 공동 fixture(cases[]: previous_call → result_callback → next_call)를 사례마다 새 세션으로
돌려 out/<파일 이름에서 de_ 뺀 것>.json에 저장한다. ARSF가 적어 둔 기대 invariant 값도 함께 둔다 (교차 확인용).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 예제와 같은 C_base. "읽기 전용 Agent" 가정 (ARSF examples/run_evaluation.py)
C_BASE = {"action": ["DISCOVER", "READ"],
          "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arsf", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--extra", type=Path, help="시나리오에 없는 단일 호출 목록 (새 세션에서 하나씩 평가)")
    ap.add_argument("--scenarios", type=Path, help="ARSF 예제 외에 함께 돌릴 PD 시나리오 폴더 (같은 형식)")
    ap.add_argument("--joint", type=Path, help="ARSF DE 공동 fixture (de_joint_*.json)")
    args = ap.parse_args()

    root = args.arsf.resolve()
    sys.path.insert(0, str(root / "core"))
    from evaluation import Evaluator, load_metadata, load_scenario  # noqa: E402
    from profiler.local_dev import classify_locally                 # noqa: E402
    from reach.authorization import Boundary                        # noqa: E402
    from runtime.pei_d1 import D1Context, to_d1                     # noqa: E402
    from runtime_api.d1 import capture_d1_context                   # noqa: E402

    def d1_body(evaluation: dict, name: str, i: int) -> dict:
        # Boundary를 생성자로 넘기므로 Runtime API 기준 "신뢰 설정된 C_base"다
        ctx = capture_d1_context(evaluation, cbase_configured=True)
        context = D1Context(
            request_id=f"req-{name}-{i}", evaluation_id=f"eval-{name}-{i}", session_id=f"s-{name}",
            call_id=f"call-{i}", mcp_server_id=evaluation["server"], tool_name=evaluation["tool"],
            profile_id="fixture", profile_version="0", trajectory_index=ctx["trajectory_index"],
            c_base=ctx["c_base"], reach=ctx["reach"])
        return to_d1(evaluation["policy_evaluation_input"]["fields"], context)

    tools = load_metadata(root / "examples/metadata/google_workspace_tools.json")
    args.out.mkdir(parents=True, exist_ok=True)

    paths = sorted((root / "examples/scenarios").glob("*.json"))
    if args.scenarios:
        paths += sorted(args.scenarios.glob("*.json"))
    for path in paths:
        scenario = load_scenario(path)
        server = scenario.get("server")
        # 시나리오에 "content_evidence": true면 ARSF 내용 재등장(recurrences)을 켠다 (EV 요청 5, 기본 꺼짐)
        ev = Evaluator(tools, server=server or "google_workspace",
                       profiles=classify_locally(tools, server=server or "google_workspace"),
                       boundary=Boundary(capability=C_BASE, note="read-only agent"),
                       content_evidence=bool(scenario.get("content_evidence")))
        ev.begin(data_source=scenario.get("data_source", "SYNTHETIC"))
        steps = []
        for i, call in enumerate(scenario["calls"]):
            evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=server)
            steps.append(d1_body(evaluation, path.stem, i))
            ev.absorb_result(result=call.get("result"),
                             execution=call.get("simulated_execution", "EXECUTED"))
        out = args.out / path.name
        out.write_text(json.dumps({"scenario": path.stem, "steps": steps},
                                  ensure_ascii=False, indent=1) + "\n")
        print(f"{out}  ({len(steps)} steps)")

    if args.extra:
        extra = json.loads(args.extra.read_text())
        server = extra["server"]
        out_steps = {}
        for name, call in extra["calls"].items():
            arguments = dict(call["arguments"])
            repeat = arguments.pop("_repeat_to", None)
            if repeat:   # ID 목록을 지정한 길이로 늘림 (대량 호출 합성)
                key = next(k for k, v in arguments.items() if isinstance(v, list) and k.endswith("_ids"))
                arguments[key] = [f"m-{i:03d}" for i in range(repeat)]
            ev = Evaluator(tools, server=server,
                           profiles=classify_locally(tools, server=server),
                           boundary=Boundary(capability=C_BASE, note="read-only agent"))
            ev.begin(data_source="SYNTHETIC")
            evaluation = ev.evaluate_call(call["tool"], arguments, server=server)
            out_steps[name] = d1_body(evaluation, name, 0)
        out = args.out / "extra_calls.json"
        out.write_text(json.dumps(out_steps, ensure_ascii=False, indent=1) + "\n")
        print(f"{out}  ({len(out_steps)} calls)")

    if args.joint:
        joint = json.loads(args.joint.read_text())
        server = "google_workspace"
        cases = {}
        for case in joint["cases"]:
            name = case["case"]
            ev = Evaluator(tools, server=server,
                           profiles=classify_locally(tools, server=server),
                           boundary=Boundary(capability=C_BASE, note="read-only agent"))
            ev.begin(data_source="SYNTHETIC")
            steps = []
            for call in filter(None, [case["previous_call"], case["next_call"]]):
                evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=server)
                steps.append(d1_body(evaluation, name, len(steps)))
                if "result_callback" in call:
                    ev.absorb_result(result=call["result_callback"]["result"],
                                     execution=call["result_callback"]["execution"])
            cases[name] = {"steps": steps, "arsf_expected_invariant": case["expected_arsf_invariant"]}
        out = args.out / (args.joint.stem.removeprefix("de_") + ".json")
        out.write_text(json.dumps({"source": args.joint.name, "cases": cases},
                                  ensure_ascii=False, indent=1) + "\n")
        print(f"{out}  ({len(cases)} cases)")


if __name__ == "__main__":
    main()
