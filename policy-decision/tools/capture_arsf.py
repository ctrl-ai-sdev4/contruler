#!/usr/bin/env python3
"""ARSF 시나리오를 실행해 호출별 PEI를 고정 파일(fixture)로 저장한다.

    python tools/capture_arsf.py --arsf ../execution-evaluation --out tests/fixtures/arsf \
        [--extra tests/fixtures/extra_calls.json] [--scenarios tests/fixtures/scenarios]

ARSF는 같은 저장소의 execution-evaluation/에 있으며 경로로 참조한다.
저장하는 것은 Decision Engine이 실제로 받는 값(tool, server, PEI fields)뿐이다.
원문 인자는 저장하지 않는다 (개인정보 최소화 원칙).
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
    args = ap.parse_args()

    root = args.arsf.resolve()
    sys.path.insert(0, str(root / "core"))
    from evaluation import Evaluator, load_metadata, load_scenario  # noqa: E402
    from reach.authorization import Boundary                        # noqa: E402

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
                       boundary=Boundary(capability=C_BASE, note="read-only agent"),
                       content_evidence=bool(scenario.get("content_evidence")))
        ev.begin(data_source=scenario.get("data_source", "SYNTHETIC"))
        steps = []
        for i, call in enumerate(scenario["calls"]):
            evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=server)
            steps.append({
                "index": i,
                "tool": evaluation["tool"],
                "server": evaluation["server"],
                "policy_evaluation_input": {
                    "fields": evaluation["policy_evaluation_input"]["fields"],
                },
            })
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
                           boundary=Boundary(capability=C_BASE, note="read-only agent"))
            ev.begin(data_source="SYNTHETIC")
            evaluation = ev.evaluate_call(call["tool"], arguments, server=server)
            out_steps[name] = {
                "index": 0, "tool": evaluation["tool"], "server": evaluation["server"],
                "policy_evaluation_input": {"fields": evaluation["policy_evaluation_input"]["fields"]},
            }
        out = args.out / "extra_calls.json"
        out.write_text(json.dumps(out_steps, ensure_ascii=False, indent=1) + "\n")
        print(f"{out}  ({len(out_steps)} calls)")


if __name__ == "__main__":
    main()
