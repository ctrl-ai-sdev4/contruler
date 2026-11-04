#!/usr/bin/env python3
"""ARSF 고정 시나리오를 Decision Engine으로 돌려 Audit 판정 기록 행(audit/record.py)을 JSON으로 저장한다.

    python tools/export_audit_rows.py --out ../../admin-console/admin-console/fixtures/decisions.json \
        [--enterprise data/enterprise.demo-1.json]

Admin Console 개발·시연용 fixture. 시나리오마다 고정 파일의 session_id를 그대로 쓰고(세션 기록 TRJ-060·070이 이어짐),
extra_calls는 호출마다 새 세션이다. decision_id는 재현 가능하게 dec-<session>-<index>로 고정한다.
decided_at은 실행 시각이라 Console fixture 저장소가 읽을 때 현재 시각 기준으로 옮긴다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from audit.record import build_row  # noqa: E402
from pei_util import FIXTURES, extra, load_steps  # noqa: E402
from service import DecisionService, Settings  # noqa: E402


def bodies() -> list[dict]:
    out = []
    for f in sorted(FIXTURES.glob("*.json")):
        if "steps" in json.loads(f.read_text()):
            out += load_steps(f.stem)
    for name in json.loads((FIXTURES / "extra_calls.json").read_text()):
        body = extra(name)
        body["policy_evaluation_input"]["session_id"] = f"s-extra-{name}"
        out.append(body)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--enterprise", type=Path, default=ROOT / "data" / "enterprise.demo-1.json")
    args = ap.parse_args()

    service = DecisionService(Settings(enterprise_path=args.enterprise))
    rows = []
    for body in bodies():
        result = service.decide_for_enforcement(body)
        if result.get("decision") is None:
            continue
        pei = body["policy_evaluation_input"]
        row = build_row(pei, result)
        row["decision_id"] = f"dec-{pei['session_id']}-{pei.get('trajectory_index')}"
        rows.append(row)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(rows)} rows → {args.out}")


if __name__ == "__main__":
    main()
