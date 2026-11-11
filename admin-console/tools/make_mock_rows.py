#!/usr/bin/env python3
"""목데이터: PD가 실제로 판정한 행(fixtures/decisions.json)을 세션째 여러 날에 다시 놓아 JSONL로 쓴다.

    python tools/make_mock_rows.py                       # 30일, 시드 1 → $CONSOLE_DATA_DIR/decisions.jsonl
    python tools/make_mock_rows.py --days 7 --seed 2 --out .console-data/decisions.jsonl

행 내용은 손대지 않고 세션 ID·decision_id·evaluation_id·시각만 바꾼다 (PD 출력 모양 그대로).
세션 ID는 mock-로 시작해 실제 기록과 구분한다. 파일 형식은 PD DECISION_AUDIT_PATH와 같다 (한 줄 = 판정 1건).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
WORK_HOURS = range(8, 20)   # 대부분 업무 시간, 일부(10%)는 아무 시각


def generate(templates: list[dict[str, Any]], *, days: int, seed: int, now: datetime,
             weekday: tuple[int, int] = (20, 40), weekend: tuple[int, int] = (5, 12)) -> list[dict[str, Any]]:
    sessions: dict[str, list[dict[str, Any]]] = {}
    for r in templates:
        sessions.setdefault(r["session_id"], []).append(r)
    names = sorted(sessions)
    for calls in sessions.values():
        calls.sort(key=lambda r: r["trajectory_index"] or 0)

    rng = random.Random(seed)
    start = now - timedelta(days=days)
    today = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    out, n = [], 0
    for back in range(days - 1, -1, -1):
        day = today - timedelta(days=back)
        low, high = weekend if day.weekday() >= 5 else weekday
        for _ in range(rng.randint(low, high)):
            name = rng.choice(names)
            if back == 0:   # 오늘은 0시~지금(세션 길이만큼 앞)에 고르게: 새벽에 만들어도 '오늘'이 비지 않게
                t = day + timedelta(seconds=rng.uniform(0, max(0.0, (now - day).total_seconds() - 900)))
            else:
                hour = rng.choice(WORK_HOURS) if rng.random() < 0.9 else rng.randrange(24)
                t = day + timedelta(hours=hour, seconds=rng.randrange(3600))
            times = []
            for _call in sessions[name]:
                t += timedelta(seconds=rng.uniform(4, 90))
                times.append(t)
            if times[0] < start or times[-1] > now:   # 기간 밖이나 미래에 걸치면 세션째 뺀다
                continue
            n += 1
            sid = f"mock-{n:05d}-{name.removeprefix('s-')}"
            for r, at in zip(sessions[name], times):
                row = copy.deepcopy(r)
                i = r["trajectory_index"]
                row.update(session_id=sid, decision_id=f"dec-{sid}-{i}",
                           decided_at=at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
                if r.get("evaluation_id") is not None:
                    row["evaluation_id"] = f"eval-{sid}-{i}"
                out.append(row)
    return sorted(out, key=lambda r: r["decided_at"])


def main() -> None:
    data_dir = Path(os.environ.get("CONSOLE_DATA_DIR") or ROOT / ".console-data")
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--source", type=Path, default=ROOT / "fixtures" / "decisions.json")
    ap.add_argument("--out", type=Path, default=data_dir / "decisions.jsonl")
    args = ap.parse_args()
    if args.days < 1:
        ap.error("--days는 1 이상")

    rows = generate(json.loads(args.source.read_text()), days=args.days, seed=args.seed,
                    now=datetime.now(timezone.utc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"{len(rows)} rows, {len({r['session_id'] for r in rows})} sessions → {args.out}")


if __name__ == "__main__":
    main()
