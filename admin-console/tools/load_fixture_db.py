"""fixtures/의 시연 데이터를 DB에 넣는다 (스키마 = migrations/001_console.sql). 로컬 연습·시연용.

    LOAD_DB_DSN="dbname=console_demo" CONSOLE_COMPANY_ID=demo-company .venv/bin/python -m tools.load_fixture_db

- 판정: fixtures/decisions.json → audit.decisions. 증거 칸은 summary JSON 하나로 묶는다 (실제 worker
  console/projection.py와 같은 모양). 시각은 화면 fixture와 같이 옮겨 넣는다 (가장 최근 = 1분 전).
- 실행 결과: audit.runtime_status에 시연용 값 (demo_execution). 실제로는 Runtime worker가 채운다.
- 정책: policy_versions.json·policy_applies.json → policy.*. 적용 기록 id는 DB가 매긴다.
- 회사는 CONSOLE_COMPANY_ID (없으면 demo-company). 세션은 시연용 직원 3명·기기 4대에 나눈다 (owners).
접속은 LOAD_DB_DSN, 없으면 CONSOLE_DB_DSN. 비밀번호는 PGPASSWORD 환경변수로만 받는다.
한 트랜잭션이라 이미 넣은 행이 있으면 PK 중복 오류로 전체가 취소된다. 판정·정책은 트리거로 수정·삭제가
막혀 있으니 다시 넣으려면 DB를 새로 만든다.
"""

import hashlib
import json
import os
import sys

import psycopg
from psycopg.types.json import Jsonb

from console import store
from console.store import _fixture_rows

# 시연용 직원 3명·기기 4대 (emp-001은 노트북·데스크톱 2대). 실제 이름이 없으니 ID만
DEVICES = (("emp-001", "dev-01"), ("emp-002", "dev-03"), ("emp-001", "dev-02"), ("emp-003", "dev-04"))
SUMMARY = ("target_ids", "target_count", "destination_domains", "destination_classes", "carried_ids",
           "held_level", "held_unknown", "rule_results", "message", "actions", "action_candidates")


def session_ref(company: str, user: str, device: str, session: str) -> str:
    """worker와 같은 계산 — 직원이 다르면 세션 ID가 같아도 다른 세션."""
    body = json.dumps([company, user, device, session], ensure_ascii=False, separators=(",", ":")).encode()
    return "sr-" + hashlib.sha256(body).hexdigest()


def owners(sessions: list[str]) -> dict[str, tuple[str, str]]:
    """세션 → (직원, 기기). 세션 ID 정렬 순서로 돌려 배정해 넣는 순서와 상관없이 늘 같다."""
    return {s: DEVICES[i % len(DEVICES)] for i, s in enumerate(sorted(set(sessions)))}


def demo_execution(rows) -> dict[str, str | None]:
    """평가 ID → 시연용 실행 결과 (실제로는 Runtime worker가 runtime_status에 채운다).
    멈춘 호출 = 실행 안 됨, 허용 = 실행됨이되 정렬 순서로 7번째마다 결과 미보고(None)·11번째마다 실행 여부 모름."""
    out = {}
    for i, r in enumerate(sorted(rows, key=lambda r: r["evaluation_id"])):
        if r["decision"] in ("DENY", "ESCALATE"):
            out[r["evaluation_id"]] = "NOT_EXECUTED"
        elif i % 7 == 3:
            out[r["evaluation_id"]] = None
        elif i % 11 == 5:
            out[r["evaluation_id"]] = "EXECUTION_UNKNOWN"
        else:
            out[r["evaluation_id"]] = "EXECUTED"
    return out


def decision_row(r: dict, company: str, owner: tuple[str, str]) -> dict:
    user, device = owner
    return {"decision_id": r["decision_id"], "evaluation_id": r["evaluation_id"], "company_id": company,
            "user_id": user, "device_id": device, "session_id": r["session_id"],
            "session_ref": session_ref(company, user, device, r["session_id"]),
            "call_id": f"call-{r['decision_id']}", "decided_at": r["decided_at"], "decision": r["decision"],
            "reason_code": r["reason_code"] or "UNKNOWN", "rule_id": r["rule_id"], "fail_closed": r["fail_closed"],
            "tool_name": r["tool_name"], "tool_origin": "MCP", "trajectory_index": r["trajectory_index"],
            "policy_version": r["policy_version"], "summary_status": "AVAILABLE", "summary_schema_version": 1,
            "summary": Jsonb({k: r[k] for k in SUMMARY})}


def load(dsn: str, company: str) -> None:
    fixture = _fixture_rows()
    owner = owners([r["session_id"] for r in fixture])
    rows = [decision_row(r, company, owner[r["session_id"]]) for r in fixture]
    cols = list(rows[0])
    sql = f"INSERT INTO audit.decisions ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
    store.DB_DSN = None   # 정책 시드는 fixtures/ JSON에서 읽는다
    versions, applies = store._read("policy_versions.json"), store._read("policy_applies.json")
    with psycopg.connect(dsn) as conn:   # with 블록이 끝나면 커밋, 오류면 롤백
        conn.cursor().executemany(sql, [list(r.values()) for r in rows])
        execution = demo_execution(fixture)
        conn.cursor().executemany(
            "INSERT INTO audit.runtime_status (evaluation_id, company_id, user_id, device_id, session_id, session_ref,"
            " call_id, tool_name, status, received_at, execution, source_updated_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [(r["evaluation_id"], company, r["user_id"], r["device_id"], r["session_id"], r["session_ref"], r["call_id"],
              r["tool_name"], "RESULT_RECORDED" if execution[r["evaluation_id"]] else "PEI_READY",   # Runtime 상태 이름
              r["decided_at"], execution[r["evaluation_id"]], r["decided_at"]) for r in rows])
        for v in versions:   # 초안 올리기(store._insert_version)와 같은 칸
            conn.execute("INSERT INTO policy.enterprise_versions (company_id, version_no, config, sha256, core_version,"
                         " validation, note, created_by, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                         (company, v["version_no"], Jsonb(v["config"]), v["sha256"], v["core_version"],
                          Jsonb(v["validation"]), v["note"] or "", v["created_by"], v["created_at"]))
        for a in sorted(applies, key=lambda a: a["applied_at"]):
            conn.execute("INSERT INTO policy.policy_applies (company_id, to_version, applied_at, applied_by, note)"
                         " VALUES (%s, %s, %s, %s, %s)", (company, a["to_version"], a["applied_at"], a["applied_by"], a["note"]))
    print(f"{company}: decisions {len(rows)} (+ runtime_status), versions {len(versions)}, applies {len(applies)} inserted")


def main() -> None:
    dsn = os.environ.get("LOAD_DB_DSN") or os.environ.get("CONSOLE_DB_DSN")
    if not dsn:
        sys.exit("LOAD_DB_DSN (또는 CONSOLE_DB_DSN)이 필요합니다")
    load(dsn, (os.environ.get("CONSOLE_COMPANY_ID") or "").strip() or "demo-company")


if __name__ == "__main__":
    main()
