#!/usr/bin/env python3
"""OQ-27 승인 피로 측정: 정상 업무 시나리오에서 ESCALATE가 얼마나, 어떤 Rule 때문에 나오는지 센다.

    python3 tools/measure_escalation.py [--glob 'benign_*.json'] [--profile core,dev,standard,strict]

tests/fixtures/scenarios/ 의 시나리오를 ARSF로 한 호출씩 평가해 D1 본문을 만들고(trace_scenario.py와 같은 방법),
프로필마다 새 세션 기록으로 Decision Engine에 넣는다. 프로필별 Decision 수, ESCALATE를 만든 Rule·reason_code를
markdown 표로 출력한다. 판단 결과를 바꾸지 않는 측정 도구다.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import engine                                   # noqa: E402
from adapter import config                      # noqa: E402
from audit.history import DecisionHistory       # noqa: E402
from capture_arsf import C_BASE                 # noqa: E402
from trace_scenario import build_body           # noqa: E402

PROFILE_DIR = ROOT / "tests" / "fixtures" / "profiles"


def scenario_bodies(arsf: Path, path: Path) -> list[dict]:
    from evaluation import Evaluator, load_metadata, load_scenario
    from profiler.local_dev import classify_locally
    from reach.authorization import Boundary
    scenario = load_scenario(path)
    server = scenario.get("server") or "google_workspace"
    tools = load_metadata(arsf / "examples/metadata/google_workspace_tools.json")
    ev = Evaluator(tools, profiles=classify_locally(tools, server=server), server=server,
                   boundary=Boundary(capability=C_BASE, note="read-only agent"),
                   content_evidence=bool(scenario.get("content_evidence")))
    ev.begin(data_source=scenario.get("data_source", "SYNTHETIC"))
    bodies = []
    for i, call in enumerate(scenario["calls"]):
        evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=scenario.get("server"))
        bodies.append((call["tool"], build_body(evaluation, i, f"measure-{path.stem}", None)))
        ev.absorb_result(result=call.get("result"), execution=call.get("simulated_execution", "EXECUTED"))
    return bodies


def escalating_rules(response: dict) -> list[tuple[str, str]]:
    """ESCALATE 쪽으로 기여한 Rule: 후보 ESCALATE인 MATCH, 또는 INDETERMINATE (resolver가 ESCALATE로 바꿈)."""
    return [(rule_id, r.get("reason_code") or "-")
            for rule_id, r in sorted(response["detail"]["rule_results"].items())
            if r.get("status") == "INDETERMINATE" or (r.get("status") == "MATCH" and r.get("candidate") == "ESCALATE")]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arsf", type=Path, default=ROOT.parent / "execution-evaluation")
    ap.add_argument("--scenarios", type=Path, default=ROOT / "tests" / "fixtures" / "scenarios")
    ap.add_argument("--glob", default="benign_*.json")
    ap.add_argument("--profile", default="core,dev,standard,strict")
    args = ap.parse_args()

    arsf = args.arsf.resolve()
    sys.path.insert(0, str(arsf / "core"))
    paths = sorted(args.scenarios.glob(args.glob))
    bodies = {p.stem: scenario_bodies(arsf, p) for p in paths}
    profiles = {name: None if name == "core" else config.load(PROFILE_DIR / f"{name}.json")
                for name in args.profile.split(",")}
    total = sum(len(b) for b in bodies.values())
    print(f"{len(paths)} scenarios, {total} calls\n")

    rows, by_rule, by_reason, calls = [], {}, {}, {}
    for name, enterprise in profiles.items():
        decisions, rules, reasons, hits = Counter(), Counter(), Counter(), []
        for scenario, steps in bodies.items():
            history = DecisionHistory()
            for i, (tool, body) in enumerate(steps):
                response = engine.decide(body, enterprise, history=history)
                decision = response.get("decision") or "ERROR"
                decisions[decision] += 1
                if decision != "ALLOW":
                    found = escalating_rules(response) if decision == "ESCALATE" else []
                    hits.append(f"{scenario}#{i} {tool} {decision} " + (", ".join(f"{r}:{c}" for r, c in found)
                                                                       or response.get("reason", {}).get("code", "")))
                    rules.update({r for r, _ in found})
                    reasons.update(f"{r}:{c}" for r, c in found)
        rate = decisions["ESCALATE"] / total if total else 0
        rows.append(f"| {name} | {total} | {decisions['ALLOW']} | {decisions['ESCALATE']} | {decisions['DENY']} "
                    f"| {decisions['TRANSFORM']} | {decisions['ERROR']} | {rate:.0%} |")
        by_rule[name], by_reason[name], calls[name] = rules, reasons, hits

    print("| profile | calls | ALLOW | ESCALATE | DENY | TRANSFORM | ERROR | ESCALATE rate |")
    print("|---|---|---|---|---|---|---|---|")
    print("\n".join(rows))
    for name in profiles:
        print(f"\n## {name}\n\nRule (ESCALATE 호출 수): " + (", ".join(f"{r} {n}" for r, n in by_rule[name].most_common()) or "-"))
        print("reason_code: " + (", ".join(f"{r} {n}" for r, n in by_reason[name].most_common()) or "-"))
        for line in calls[name]:
            print(f"- {line}")


if __name__ == "__main__":
    main()
