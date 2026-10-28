#!/usr/bin/env python3
"""근거를 "모름"으로 바꿨을 때 Decision이 느슨해지는 곳을 찾는다 (ADR-019 "모름이 앎보다 느슨하지 않다").

    python3 tools/monotonicity_check.py                    # 모든 프로필
    python3 tools/monotonicity_check.py --profile core --json out.json

ARSF 고정 시나리오(tests/fixtures/arsf/, D1 본문)의 호출마다 evidence_view 필드를 하나씩 바꿔 같은 세션 기록으로 다시 평가한다.
  unknown:  NO_EVIDENCE + value null      missing: 필드 자체를 뺌      inferred: 값은 그대로, 등급만 INFERRED
 순서 ALLOW < TRANSFORM < ESCALATE < DENY에서 원래보다 낮아지면 보고한다.
  TO_ALLOW: 원래 막히던(보류·차단) 호출이 모르게 되자 실행됨. 구멍 후보
  WEAKER:   그 밖의 하강 (예: DENY → ESCALATE. ADR-015 근거 등급 상한처럼 의도된 경우가 많다)
보고는 구멍 확정이 아니다. 의도된 예외(예: 목적지 미관측 + deny 목록만 → AUTH-HB-050 NOT_MATCH)는 사람이 거른다.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import engine                                   # noqa: E402
from adapter import config                      # noqa: E402
from audit.history import DecisionHistory       # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
SCENARIOS = ("gmail_normal", "gmail_protected_egress", "gmail_protected_egress_direct")
PROFILES = ("core", "dev", "standard", "strict")
RANK = {"ALLOW": 0, "TRANSFORM": 1, "ESCALATE": 2, "DENY": 3}


def hits(response: dict[str, Any]) -> list[str]:
    return sorted(
        f"{rid}:{'INDETERMINATE' if r['status'] == 'INDETERMINATE' else r.get('candidate')}"
        for rid, r in response.get("detail", {}).get("rule_results", {}).items()
        if r["status"] != "NOT_MATCH"
    )


def fields(step: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{"영역.이름": 필드} (evidence_view 안의 dict 그대로)."""
    view = step["policy_evaluation_input"]["evidence_view"]
    return {f"{area}.{name}": f for area, names in view.items() for name, f in names.items()}


def blank(step: dict[str, Any], name: str) -> dict[str, Any]:
    out = copy.deepcopy(step)
    f = fields(out)[name]
    f["state"], f["value"] = "NO_EVIDENCE", None
    return out


def drop(step: dict[str, Any], name: str) -> dict[str, Any]:
    out = copy.deepcopy(step)
    area, field = name.split(".", 1)
    del out["policy_evaluation_input"]["evidence_view"][area][field]
    return out


def infer(step: dict[str, Any], name: str) -> dict[str, Any]:
    """값은 그대로, 근거 등급만 INFERRED로 낮춘다 (ADR-015: 상한은 ESCALATE까지, ALLOW로 내려가면 안 됨)."""
    out = copy.deepcopy(step)
    fields(out)[name]["state"] = "INFERRED"
    return out


MUTATIONS = {"unknown": blank, "missing": drop, "inferred": infer}


def sessions() -> list[tuple[str, list[dict[str, Any]]]]:
    out = [(s, json.loads((FIXTURES / "arsf" / f"{s}.json").read_text())["steps"]) for s in SCENARIOS]
    extra = json.loads((FIXTURES / "arsf" / "extra_calls.json").read_text())
    return out + [(name, [body]) for name, body in extra.items()]


def check_profile(profile: str, pool: ThreadPoolExecutor) -> list[dict[str, Any]]:
    enterprise = None if profile == "core" else config.load(FIXTURES / "profiles" / f"{profile}.json")
    policy_data = engine.load_policy(enterprise, None)
    findings = []
    for scenario, steps in sessions():
        history = DecisionHistory()
        for body in steps:      # 시나리오 step은 같은 pei.session_id를 쓴다

            def run(b: dict[str, Any], h: DecisionHistory) -> dict[str, Any]:
                return engine.decide(b, policy_data=policy_data, history=h)

            cases = [(m, name) for m in MUTATIONS for name, f in fields(body).items()
                     if f.get("state") != "NO_EVIDENCE" and not (m == "inferred" and f["state"] == "INFERRED")]
            variants = list(pool.map(lambda c: run(MUTATIONS[c[0]](body, c[1]), copy.deepcopy(history)), cases))
            base = run(body, history)       # 원래 요청만 세션 기록에 남긴다
            for (mutation, name), v in zip(cases, variants):
                if RANK[v["decision"]] < RANK[base["decision"]]:
                    findings.append({
                        "kind": "TO_ALLOW" if v["decision"] == "ALLOW" else "WEAKER",
                        "mutation": mutation,
                        "profile": profile, "scenario": scenario, "step": body["policy_evaluation_input"]["trajectory_index"], "field": name,
                        "base": base["decision"], "variant": v["decision"],
                        "base_hits": hits(base), "variant_hits": hits(v),
                    })
    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--profile", choices=PROFILES, action="append")
    ap.add_argument("--json", type=Path, help="발견 목록을 JSON으로 저장")
    args = ap.parse_args()
    with ThreadPoolExecutor(max_workers=8) as pool:
        findings = [f for p in args.profile or PROFILES for f in check_profile(p, pool)]
    for f in sorted(findings, key=lambda f: (f["kind"] != "TO_ALLOW", f["field"], f["profile"], f["scenario"], f["step"])):
        print(f'{f["kind"]:8} {f["mutation"]:8} {f["field"]:40} {f["profile"]:8} {f["scenario"]}#{f["step"]}  '
              f'{f["base"]} -> {f["variant"]}  {f["base_hits"]} -> {f["variant_hits"]}')
    to_allow = sum(f["kind"] == "TO_ALLOW" for f in findings)
    print(f"\nTO_ALLOW {to_allow}, WEAKER {len(findings) - to_allow}")
    if args.json:
        args.json.write_text(json.dumps(findings, ensure_ascii=False, indent=1))
    return 1 if to_allow else 0


if __name__ == "__main__":
    raise SystemExit(main())
