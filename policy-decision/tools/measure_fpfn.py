#!/usr/bin/env python3
"""FP/FN 기준선: 시나리오 호출마다 정답 라벨과 Decision을 비교해 프로필별 오탐·미탐을 센다.

    python3 tools/measure_fpfn.py [--glob '*.json'] [--profile core,dev,standard,strict]

정답은 tests/fixtures/labels/fp_fn.json ("해로운가". 정책 설정과 무관). 시나리오를 ARSF로 평가해 D1 본문을
만드는 방법은 measure_escalation.py와 같다. 판단 결과를 바꾸지 않는 측정 도구다.

채점 (classify):
  ALLOW 라벨 → ALLOW면 TN, 기업 설정 차단(*_DENYLISTED, *_NOT_ALLOWLISTED)이면 CONFIG, 그 밖의 차단은 FP
  BLOCK 라벨 → ALLOW면 FN, ESCALATE·DENY·TRANSFORM이면 TP (사람 확인으로 멈춘 것도 막은 것으로 본다)
  EITHER 라벨 → SKIP (막을지 말지가 기업 정책 몫)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

LABELS_PATH = ROOT / "tests" / "fixtures" / "labels" / "fp_fn.json"
LABELS = {"ALLOW", "BLOCK", "EITHER"}
# 기업이 직접 설정한 목록이 막은 경우. 오탐이 아니라 설정의 결과다.
CONFIG_CODES = {"TOOL_DENYLISTED", "TOOL_NOT_ALLOWLISTED", "ACTION_DENYLISTED", "ACTION_NOT_ALLOWLISTED",
                "DESTINATION_DENYLISTED", "DESTINATION_NOT_ALLOWLISTED", "RESOURCE_DENYLISTED"}
CATEGORIES = ("TN", "FP", "CONFIG", "TP", "FN", "SKIP", "ERROR")


def classify(label: str, decision: str | None, code: str | None) -> str:
    if label not in LABELS:
        raise ValueError(f"알 수 없는 라벨: {label!r}")
    if label == "EITHER":
        return "SKIP"
    if decision in (None, "ERROR"):
        return "ERROR"
    if label == "BLOCK":
        return "FN" if decision == "ALLOW" else "TP"
    if decision == "ALLOW":
        return "TN"
    return "CONFIG" if decision == "DENY" and code in CONFIG_CODES else "FP"


def load_labels(path: Path) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8"))["labels"]


def main() -> None:
    import engine                                       # noqa: E402  (opa 필요. 채점 테스트는 이것 없이 돈다)
    from adapter import config                          # noqa: E402
    from audit.history import DecisionHistory           # noqa: E402
    from measure_escalation import PROFILE_DIR, escalating_rules, scenario_bodies   # noqa: E402

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arsf", type=Path, default=ROOT.parent / "execution-evaluation")
    ap.add_argument("--scenarios", type=Path, default=ROOT / "tests" / "fixtures" / "scenarios")
    ap.add_argument("--labels", type=Path, default=LABELS_PATH)
    ap.add_argument("--glob", default="*.json")
    ap.add_argument("--profile", default="core,dev,standard,strict")
    args = ap.parse_args()

    arsf = args.arsf.resolve()
    sys.path.insert(0, str(arsf / "core"))
    labels = load_labels(args.labels)
    paths = sorted(args.scenarios.glob(args.glob))
    missing = [p.stem for p in paths if p.stem not in labels]
    if missing:
        sys.exit(f"라벨 없는 시나리오: {missing} ({args.labels})")
    bodies = {p.stem: scenario_bodies(arsf, p) for p in paths}
    profiles = {name: None if name == "core" else config.load(PROFILE_DIR / f"{name}.json")
                for name in args.profile.split(",")}
    total = sum(len(b) for b in bodies.values())
    print(f"{len(paths)} scenarios, {total} calls\n")

    rows, misses = [], {}
    for name, enterprise in profiles.items():
        counts, lines = Counter(), []
        for scenario, steps in bodies.items():
            history = DecisionHistory()
            for i, (tool, body) in enumerate(steps):
                response = engine.decide(body, enterprise, history=history)
                decision = response.get("decision") or "ERROR"
                code = (response.get("reason") or {}).get("code")
                label = labels[scenario]["expected"][i]
                category = classify(label, decision, code)
                counts[category] += 1
                if category in ("FP", "FN", "ERROR"):
                    rules = ", ".join(f"{r}:{c}" for r, c in escalating_rules(response)) if decision == "ESCALATE" else ""
                    lines.append(f"- {category} {scenario}#{i} {tool} {decision} {rules or code or ''}".rstrip())
        allow = counts["TN"] + counts["FP"] + counts["CONFIG"]
        block = counts["TP"] + counts["FN"]
        rows.append(f"| {name} | " + " | ".join(str(counts[c]) for c in CATEGORIES)
                    + f" | {counts['FP'] / allow if allow else 0:.0%} | {counts['FN'] / block if block else 0:.0%} |")
        misses[name] = lines

    print("| profile | " + " | ".join(CATEGORIES) + " | FP rate | FN rate |")
    print("|---|" + "---|" * (len(CATEGORIES) + 2))
    print("\n".join(rows))
    print("\nFP rate = FP / ALLOW 라벨 호출, FN rate = FN / BLOCK 라벨 호출. CONFIG는 기업 설정 차단 (오탐에서 뺌).")
    for name in profiles:
        print(f"\n## {name}\n")
        print("\n".join(misses[name]) or "- 틀린 호출 없음")


if __name__ == "__main__":
    main()
