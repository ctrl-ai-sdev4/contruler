"""fixtures/의 시연 데이터를 DB에 넣는다. 로컬 연습·시연용.

판정 (fixtures/decisions.json → audit.decisions, PD와 같은 INSERT 전용 계정 pd_writer):
    PGPASSWORD=... .venv/bin/python -m tools.load_fixture_db
  시각은 화면 fixture와 같이 옮겨 넣는다 (가장 최근 = 1분 전). 다시 넣으려면 관리자로 TRUNCATE 후 실행.
정책 (policy_versions.json·policy_applies.json → policy.*, 정책을 쓸 수 있는 console_app):
    PGPASSWORD=... .venv/bin/python -m tools.load_fixture_db policy
  적용 기록 id는 DB가 매긴다 (applied_at 순서로 넣음).
접속은 LOAD_DB_DSN (기본: 로컬 Docker DB, 위 계정). 비밀번호는 PGPASSWORD 환경변수로만 받는다.
한 트랜잭션이라 이미 넣은 행이 있으면 PK 중복 오류로 전체가 취소된다 (중복으로 들어가지 않음).
ON CONFLICT로 건너뛰기는 못 쓴다: 기존 행 확인에 SELECT 권한이 필요한데 pd_writer는 INSERT만 있다.
"""

import os
import sys

import psycopg
from psycopg.types.json import Jsonb

from console import store
from console.store import _fixture_rows

LOCAL = "host=localhost port=5433 dbname=policy user="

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


def load_decisions(dsn: str) -> None:
    rows = _fixture_rows()
    with psycopg.connect(dsn) as conn:   # with 블록이 끝나면 커밋, 오류면 롤백
        with conn.cursor() as cur:
            cur.executemany(SQL, [values(r) for r in rows])
    print(f"{len(rows)} rows inserted")


def load_policy(dsn: str) -> None:
    store.DB_DSN = None   # 시드는 fixtures/ JSON에서 읽고
    versions, applies = store._read("policy_versions.json"), store._read("policy_applies.json")
    store.DB_DSN = dsn    # 초안 올리기와 같은 INSERT로 넣는다
    for v in versions:
        store._insert_version(v)
    with psycopg.connect(dsn) as conn:
        for a in sorted(applies, key=lambda a: a["applied_at"]):
            conn.execute("INSERT INTO policy.policy_applies (to_version, applied_at, applied_by, note)"
                         " VALUES (%s, %s, %s, %s)", (a["to_version"], a["applied_at"], a["applied_by"], a["note"]))
    print(f"{len(versions)} versions, {len(applies)} applies inserted")


def main() -> None:
    policy = sys.argv[1:] == ["policy"]
    dsn = os.environ.get("LOAD_DB_DSN", LOCAL + ("console_app" if policy else "pd_writer"))
    if policy:
        load_policy(dsn)
    else:
        load_decisions(dsn)


if __name__ == "__main__":
    main()
