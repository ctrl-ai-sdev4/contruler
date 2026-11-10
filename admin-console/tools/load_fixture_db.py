"""fixtures/decisions.json(판정 행)을 DB audit.decisions에 넣는다. 로컬 연습·시연용.

실행 (PD와 같은 INSERT 전용 계정):
    PGPASSWORD=... .venv/bin/python tools/load_fixture_db.py
접속은 LOAD_DB_DSN (기본: 로컬 Docker DB, pd_writer). 비밀번호는 PGPASSWORD 환경변수로만 받는다.
한 트랜잭션이라 이미 넣은 행이 있으면 PK 중복 오류로 전체가 취소된다 (중복으로 들어가지 않음).
ON CONFLICT로 건너뛰기는 못 쓴다: 기존 행 확인에 SELECT 권한이 필요한데 pd_writer는 INSERT만 있다.
"""

import json
import os
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "decisions.json"
DSN = os.environ.get("LOAD_DB_DSN", "host=localhost port=5433 dbname=policy user=pd_writer")

COLUMNS = (
    "decision_id", "decided_at", "session_id", "trajectory_index", "evaluation_id", "tool_name",
    "actions", "action_candidates", "target_ids", "target_count", "destination_domains",
    "destination_classes", "carried_ids", "held_level", "held_unknown", "decision", "reason_code",
    "rule_id", "fail_closed", "policy_version", "rule_results", "message",
)
JSON_COLUMNS = {"rule_results", "message"}   # dict는 Jsonb로 감싸야 jsonb 칸에 들어간다

SQL = (f"INSERT INTO audit.decisions ({', '.join(COLUMNS)}) "
       f"VALUES ({', '.join(['%s'] * len(COLUMNS))})")


def values(row: dict) -> tuple:
    return tuple(Jsonb(row[c]) if c in JSON_COLUMNS and row[c] is not None else row[c] for c in COLUMNS)


def main() -> None:
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with psycopg.connect(DSN) as conn:   # with 블록이 끝나면 커밋, 오류면 롤백
        with conn.cursor() as cur:
            cur.executemany(SQL, [values(r) for r in rows])
    print(f"{len(rows)} rows inserted")


if __name__ == "__main__":
    main()
