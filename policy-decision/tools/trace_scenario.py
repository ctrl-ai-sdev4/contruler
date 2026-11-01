#!/usr/bin/env python3
"""ARSF 시나리오를 한 호출씩 Decision Engine에 넣고, PEI 값과 Rule 결과를 나란히 보여준다.

    python3 tools/trace_scenario.py --scenario gmail_protected_egress
    python3 tools/trace_scenario.py --scenario my_case.json --enterprise data/enterprise.sample.json \
        --fields schema.static_action,observed.destination --hits --step 5
    python3 tools/trace_scenario.py --scenario gmail_protected_egress --subject-domain example-corp.test

Rule 개발용 보기 도구다. 판단 결과를 바꾸지 않고 테스트도 대신하지 않는다.
시나리오는 이름(execution-evaluation/examples/scenarios/<이름>.json) 또는 파일 경로로 준다.
세션 기록(DecisionHistory)은 시나리오 안에서 이어지므로 TRJ-070도 실제 순서대로 평가된다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import engine                                   # noqa: E402
from adapter import config                      # noqa: E402
from audit.history import DecisionHistory       # noqa: E402
from capture_arsf import C_BASE                 # noqa: E402

DEFAULT_FIELDS = (
    "observed.actual_action",
    "schema.static_action",
    "schema.static_cardinality",
    "observed.actual_data",
    "observed.destination",
    "invariant.outcome",
)
# Rule 결과에서 매번 따로 찍는 키. 나머지 키는 extra로 한 줄에 붙인다.
RULE_KEYS = ("rule_id", "status", "candidate", "reason_code", "decisive_inputs")


def compact(value: Any, width: int) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= width else text[: width - 3] + "..."


def scenario_path(arsf: Path, name: str) -> Path:
    path = Path(name)
    if path.suffix == ".json" and path.exists():
        return path
    return arsf / "examples" / "scenarios" / f"{name}.json"


def build_body(evaluation: dict, index: int, session_id: str, subject_domain: str | None) -> dict:
    """운영과 같은 D1 v1.1 본문 (capture_arsf.py와 같은 방법). --subject-domain이면 Host 인증 subject를 붙인다."""
    from runtime.pei_d1 import D1Context, to_d1
    from runtime_api.d1 import capture_d1_context
    ctx = capture_d1_context(evaluation, cbase_configured=True)
    context = D1Context(
        request_id=f"req-{index}", evaluation_id=f"eval-{index}", session_id=session_id,
        call_id=f"call-{index}", mcp_server_id=evaluation["server"], tool_name=evaluation["tool"],
        profile_id="trace", profile_version="0", trajectory_index=ctx["trajectory_index"],
        c_base=ctx["c_base"], reach=ctx["reach"],
        subject={"state": "VERIFIED", "source": "HOST", "domain": subject_domain} if subject_domain else None,
    )
    return to_d1(evaluation["policy_evaluation_input"]["fields"], context)


def print_trajectory(field: dict | None, width: int) -> None:
    entries = (field or {}).get("value") or []
    if not entries:
        print("  TRJ   (이전 호출 없음)")
        return
    print("  TRJ   idx tool                                execution          card  sensitivity")
    for t in entries:
        print(f"        {t.get('index', '?'):>3} {t.get('tool', '?'):<35} {str(t.get('execution')):<18}"
              f" {str(t.get('returned_cardinality')):>4}  {compact(t.get('returned_sensitivity'), width)}")


def print_step(index: int, call: dict, evaluation: dict, response: dict, args) -> None:
    fields = {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}
    print(f"\n[step {index}] {evaluation['tool']}   (simulated_execution: {call.get('simulated_execution', 'EXECUTED')})")
    print(f"  ARGS  {compact(call['arguments'], args.width)}")

    for name in args.fields:
        f = fields.get(name)
        if f is None:
            print(f"  PEI   {name:<28} (필드 없음)")
            continue
        print(f"  PEI   {name:<28} {f.get('state', '?'):<12} {compact(f.get('value'), args.width)}")
    if not args.no_trajectory:
        print_trajectory(fields.get("state.trajectory"), args.width)

    if response.get("decision") is None:
        print(f"  => ERROR {response.get('error', response)}")
        return
    for rule_id, r in sorted(response["detail"]["rule_results"].items()):
        if args.hits and r.get("status") == "NOT_MATCH":
            continue
        extra = {k: v for k, v in r.items() if k not in RULE_KEYS}
        line = f"  RULE  {rule_id:<12} {r.get('status', '?'):<14} {str(r.get('candidate') or '-'):<9} {r.get('reason_code')}"
        if extra:
            line += f"  {compact(extra, args.width)}"
        print(line)
        if args.decisive and r.get("decisive_inputs"):
            for d in r["decisive_inputs"]:
                print(f"        decisive {compact(d, args.width)}")
    reason = response["reason"]
    print(f"  => {response['decision']}  ({reason.get('rule_id', '-')} {reason['code']})"
          + ("  fail_closed" if response["detail"]["fail_closed"] else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True, help="시나리오 이름 또는 .json 경로")
    ap.add_argument("--arsf", type=Path, default=ROOT.parent / "execution-evaluation")
    ap.add_argument("--enterprise", type=Path, help="기업 설정 (없으면 Core만)")
    ap.add_argument("--fields", default=",".join(DEFAULT_FIELDS), help="보여줄 PEI 필드 (쉼표 구분)")
    ap.add_argument("--step", type=int, help="이 step만 출력 (평가는 처음부터 순서대로 함)")
    ap.add_argument("--hits", action="store_true", help="NOT_MATCH Rule 숨김")
    ap.add_argument("--decisive", action="store_true", help="Rule별 decisive_inputs 출력")
    ap.add_argument("--no-trajectory", action="store_true", help="state.trajectory 표 숨김")
    ap.add_argument("--subject-domain", help="Host 인증 subject 도메인 (없으면 subject를 넣지 않음)")
    ap.add_argument("--dump", type=Path, help="step별 요청·응답 JSON을 이 폴더에 저장")
    ap.add_argument("--width", type=int, default=110, help="값 출력 최대 길이")
    args = ap.parse_args()
    args.fields = [f.strip() for f in args.fields.split(",") if f.strip()]

    arsf = args.arsf.resolve()
    sys.path.insert(0, str(arsf / "core"))
    from evaluation import Evaluator, load_metadata, load_scenario  # noqa: E402
    from profiler.local_dev import classify_locally                 # noqa: E402
    from reach.authorization import Boundary                        # noqa: E402

    path = scenario_path(arsf, args.scenario)
    scenario = load_scenario(path)
    server = scenario.get("server") or "google_workspace"
    tools = load_metadata(arsf / "examples/metadata/google_workspace_tools.json")
    enterprise = config.load(args.enterprise) if args.enterprise else None

    ev = Evaluator(tools, profiles=classify_locally(tools, server=server), server=server,
                   boundary=Boundary(capability=C_BASE, note="read-only agent"))
    ev.begin(data_source=scenario.get("data_source", "SYNTHETIC"))
    history = DecisionHistory()
    session_id = f"trace-{path.stem}"
    if args.dump:
        args.dump.mkdir(parents=True, exist_ok=True)

    print(f"scenario {path}  ({len(scenario['calls'])} calls, enterprise: {args.enterprise or 'none'},"
          f" input: D1 v1.1, subject: {args.subject_domain or 'none'})")
    for i, call in enumerate(scenario["calls"]):
        evaluation = ev.evaluate_call(call["tool"], call["arguments"], server=scenario.get("server"))
        body = build_body(evaluation, i, session_id, args.subject_domain)
        response = engine.decide(body, enterprise, history=history)
        if args.step is None or args.step == i:
            print_step(i, call, evaluation, response, args)
        if args.dump:
            (args.dump / f"step_{i:02d}.json").write_text(
                json.dumps({"request": body, "response": response}, ensure_ascii=False, indent=1) + "\n")
        ev.absorb_result(result=call.get("result"),
                         execution=call.get("simulated_execution", "EXECUTED"))


if __name__ == "__main__":
    main()
