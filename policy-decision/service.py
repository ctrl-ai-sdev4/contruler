"""Decision Engine 서비스 계층. 계약: docs/contract/Decision_API_계약_v0.1.md

HTTP(server.py)든 같은 프로세스의 함수 호출이든 이 계층을 거친다. 보안 규칙은 여기에 둔다.

  - 판단 문맥(ctx)은 서버가 만든다. 요청 본문 값을 ctx로 넘기지 않는다 (계약 4절).
    evaluated_at, decision_history를 호출자가 정하면 승인 만료(AUTH-HB-080)와 TRJ-060·070을 피할 수 있다.
  - 같은 세션의 요청은 하나씩 처리한다. 조회 → 평가 → 기록이 끊기면 서로의 기록을 못 본다 (7.2).
  - 같은 evaluation_id의 재시도는 다시 평가하지 않는다. 세션 기록이 두 번 남지 않게 한다 (7.3).

Guard 내부(1차)는 연결 계층(호출자)이 decide_and_enforce()로 PD 결과와 EN 결과를 함께 받는다 (enforce.py).
DecisionResult만 필요하면 decide_for_enforcement(). 호출자가 지킬 것은 계약 9.2.
HTTP D1(server.py)은 PD 단독 테스트용이며 접수 확인만 돌려준다. Decision은 EV에 주지 않는다
(팀 합의: Decision은 EN에만).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import uuid
import weakref
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import engine
import opa_client
from adapter import config, digest
from adapter.pei import SUPPORTED_SCHEMA_VERSIONS, InvalidEvaluationInput, parse_request
from audit import record
from audit.history import DecisionHistory
from resolver import response

log = logging.getLogger("ctrlai.decision")

ROOT = Path(__file__).resolve().parent
ALLOWED_TOP_LEVEL_KEYS = frozenset({"request_id", "policy_evaluation_input", "integrity"})

# 승인 서비스·IAM 연동 전. 공급원이 없으므로 NOT_PROVIDED (계약 4.2, 10.2)
APPROVALS_NOT_PROVIDED = {"lookup_status": "NOT_PROVIDED", "records": []}
AUTHORIZATION_NOT_PROVIDED = {"status": "NOT_PROVIDED"}


@dataclass
class Settings:
    core_path: Path = ROOT / "data" / "core-0.1.0.json"
    enterprise_path: Path | None = None
    api_token: str = ""
    opa_bin: str = "opa"
    opa_timeout: float = 2.0
    opa_concurrency: int = 4
    opa_queue_wait: float = 1.0
    max_body_bytes: int = 1024 * 1024
    max_cached_evaluations: int = 10_000
    # 판정 기록(audit/record.py 1행)을 한 줄씩 붙이는 JSONL 파일. 없으면 남기지 않는다
    audit_path: Path | None = None
    # 판정 기록 DB (Console migrations/001_initial.sql의 audit.decisions, INSERT 전용 계정). 비밀번호는 PGPASSWORD로
    audit_dsn: str = ""
    # 적용 중 Enterprise 설정을 시작 때 DB(Console policy.*)에서 읽는다. 있으면 enterprise_path보다 우선. 바꾸려면 재시작
    policy_dsn: str = ""
    opa_url: str | None = None

    @property
    def opa_target(self) -> str:
        return self.opa_url or self.opa_bin

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        ent = env.get("DECISION_ENTERPRISE_PATH")
        audit = env.get("DECISION_AUDIT_PATH")
        return cls(
            core_path=Path(env.get("DECISION_CORE_PATH", cls.core_path)),
            enterprise_path=Path(ent) if ent else None,
            api_token=env.get("DECISION_API_TOKEN", ""),
            opa_bin=env.get("DECISION_OPA_BIN", "opa"),
            opa_url=env.get("DECISION_OPA_URL") or None,
            opa_timeout=float(env.get("DECISION_OPA_TIMEOUT", 2.0)),
            opa_concurrency=int(env.get("DECISION_OPA_CONCURRENCY", 4)),
            opa_queue_wait=float(env.get("DECISION_OPA_QUEUE_WAIT", 1.0)),
            max_body_bytes=int(env.get("DECISION_MAX_BODY_BYTES", 1024 * 1024)),
            audit_path=Path(audit) if audit else None,
            audit_dsn=env.get("DECISION_AUDIT_DSN", ""),
            policy_dsn=env.get("DECISION_POLICY_DSN", ""),
        )


@dataclass
class Outcome:
    """HTTP status와 호출자(EV)에게 줄 본문. result는 저장한 DecisionResult (없으면 None)."""
    status: int
    body: dict[str, Any]
    result: dict[str, Any] | None = None


@dataclass
class _Cached:
    """같은 evaluation_id 재시도에 돌려줄 접수 확인과 그때 저장한 DecisionResult (7.3)."""
    pei_hash: str
    ack: dict[str, Any]
    result: dict[str, Any]


def _ids(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        return {"request_id": None, "evaluation_id": None, "session_id": None, "call_id": None}
    pei = body.get("policy_evaluation_input")
    pei = pei if isinstance(pei, dict) else {}

    def text(v: Any) -> str | None:
        return v if isinstance(v, str) and v else None

    return {"request_id": text(body.get("request_id")), "evaluation_id": text(pei.get("evaluation_id")),
            "session_id": text(pei.get("session_id")), "call_id": text(pei.get("call_id"))}


def _digest(body: Any) -> str | None:
    """요청의 integrity.evaluation_digest echo. 검증하지 않는다 (계약 3.1). 없으면 None."""
    integrity = body.get("integrity") if isinstance(body, dict) else None
    value = integrity.get("evaluation_digest") if isinstance(integrity, dict) else None
    return value if isinstance(value, str) and value else None


def error_body(code: str, message: str, ids: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    status, retryable = response.ERRORS[code]
    return status, {**ids, "error": {"code": code, "message": message, "retryable": retryable}}


class DecisionService:
    def __init__(self, settings: Settings, *, persistence=None):
        self.settings = settings
        self.persistence = persistence
        self._decision_context = ContextVar('pd_context_' + str(id(self)), default=None)
        self._decision_policy_path = ContextVar('pd_policy_' + str(id(self)), default=None)
        self.history = DecisionHistory()
        self._opa_slots = threading.BoundedSemaphore(settings.opa_concurrency)
        self._guard = threading.Lock()                      # 아래 dict들 보호
        self._audit_lock = threading.Lock()                 # 다른 세션이 동시에 써도 줄이 섞이지 않게
        self._session_locks: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
        self._evaluations: OrderedDict[tuple[str, str], _Cached] = OrderedDict()
        self._results: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self.core: dict[str, Any] | None = None
        self.enterprise: dict[str, Any] | None = None
        self.policy_version: str | None = None
        self.checks: dict[str, str] = {}
        # 시작 때 한 번 결합해 쓴 OPA data 파일. 요청마다 다시 결합하거나 쓰지 않는다
        # close()를 부르지 않으면 프로세스가 끝나도 파일이 남는다. OPA 서버 모드(OQ-13)로 갈 때 없앤다
        self._policy_path: Path | None = None
        self._load()

    def close(self) -> None:
        """이 서비스가 만든 OPA data 파일을 지운다. 이후 평가는 DECISION_SERVICE_UNAVAILABLE. 여러 번 불러도 된다."""
        path, self._policy_path = self._policy_path, None
        if path is not None:
            path.unlink(missing_ok=True)

    # ---------- 시작 시 Policy 로드와 준비 상태 (계약 1.2) ----------

    def _load(self) -> None:
        s = self.settings
        # 평가에 필요한 것만 본다. HTTP 토큰(auth)은 server.py가 따로 본다
        checks = {"core_bundle": "OK", "enterprise_config": "NOT_CONFIGURED",
                  "policy_settings": "OK", "opa": "OK"}
        try:
            self.core = config.load(s.core_path)
            if not self.core["policy"].get("bundle_version"):
                raise ValueError("bundle_version 없음")
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.error("Core Bundle 로드 실패: %s", e)
            self.core, checks["core_bundle"] = None, "LOAD_FAILED"
        if s.policy_dsn and s.enterprise_path is not None:
            log.warning("DECISION_POLICY_DSN이 있어 DECISION_ENTERPRISE_PATH는 쓰지 않음")
        if s.policy_dsn or s.enterprise_path is not None:
            try:
                self.enterprise = self._db_enterprise() if s.policy_dsn else config.load(s.enterprise_path)
                if not isinstance(self.enterprise.get("policy"), dict):
                    raise ValueError("policy 키 없음")
                checks["enterprise_config"] = "OK"
            except (OSError, ValueError, TypeError) as e:
                # 지정된 Enterprise 설정을 못 읽으면 Core만으로 평가하지 않는다 (ADR-023)
                log.error("Enterprise 설정 로드 실패: %s", e)
                self.enterprise, checks["enterprise_config"] = None, "LOAD_FAILED"
        try:
            opa_client.version(s.opa_target)
        except opa_client.EvaluationUnavailable as e:
            log.error("OPA 점검 실패: %s", e)
            checks["opa"] = "UNAVAILABLE"
        merged = None
        if checks["core_bundle"] == "OK" and checks["enterprise_config"] != "LOAD_FAILED":
            try:
                merged = config.merge(self.core, self.enterprise)
            except (ValueError, KeyError, TypeError) as e:     # 값 모양이 틀려 결합 중 깨진 경우 포함
                log.error("Enterprise 설정 형식 오류: %s", e)
                self.enterprise, checks["enterprise_config"] = None, "LOAD_FAILED"
        if merged is not None:
            p = merged["policy"]
            self.policy_version = response.policy_version(p.get("bundle_version"), p.get("enterprise_version"))
            self._policy_path = opa_client.write_data(merged)
            if checks["opa"] == "OK":
                try:
                    errors = opa_client.selection_errors(self._policy_path, s.opa_target, timeout=10.0)
                except opa_client.EvaluationUnavailable as e:
                    log.error("시작 시 점검 평가 실패: %s", e)
                    errors, checks["opa"] = [], "UNAVAILABLE"
                if errors:
                    log.error("Policy 설정 선정 오류: %s", errors)
                    checks["policy_settings"] = "LOAD_FAILED"
            else:
                checks["policy_settings"] = "UNAVAILABLE"
        else:
            checks["policy_settings"] = "UNAVAILABLE"
        self.checks = checks

    def _db_enterprise(self) -> dict[str, Any]:
        """적용 중 버전의 설정. Console이 저장한 sha256과 다시 계산한 값이 다르면 쓰지 않는다 (설계 3-3)."""
        cfg, stored = self._fetch_active_policy(self.settings.policy_dsn)
        canonical = json.dumps(cfg, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        if stored != "sha256:" + hashlib.sha256(canonical).hexdigest():
            raise ValueError("정책 지문(sha256) 불일치")
        return cfg

    @staticmethod
    def _fetch_active_policy(dsn: str) -> tuple[dict[str, Any], str]:
        """적용 중 = 가장 최근 적용 기록의 버전 (되돌리기도 새 기록). DB 오류는 ValueError로 (로드 실패와 같게)."""
        import psycopg   # DB를 쓸 때만 필요
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn:
                row = conn.execute(
                    "SELECT v.config, v.sha256 FROM policy.policy_applies a"
                    " JOIN policy.enterprise_versions v ON v.version_no = a.to_version"
                    " ORDER BY a.applied_at DESC, a.id DESC LIMIT 1").fetchone()
        except psycopg.Error as e:
            raise ValueError(f"DB 정책 읽기 실패: {e}") from e
        if row is None:
            raise ValueError("적용 기록 없음")
        return row[0], row[1]

    @staticmethod
    def _ready(checks: dict[str, str]) -> bool:
        return all(v in ("OK", "NOT_CONFIGURED") for v in checks.values())

    def readiness(self) -> tuple[bool, dict[str, Any]]:
        """/readyz용. OPA 실행 가능 여부를 지금 다시 본다. 평가 경로는 시작 점검 결과만 쓴다 (OPA 장애는 run_opa가 503으로 올림)."""
        checks = dict(self.checks)
        if checks["opa"] == "OK":
            try:
                opa_client.version(self.settings.opa_target)
            except opa_client.EvaluationUnavailable:
                checks["opa"] = "UNAVAILABLE"
        ready = self._ready(checks)
        return ready, {"status": "READY" if ready else "NOT_READY", "policy_version": self.policy_version,
                       "supported_schema_versions": list(SUPPORTED_SCHEMA_VERSIONS), "checks": checks}

    # ---------- D1 ----------

    def evaluate(self, body: Any) -> Outcome:
        ids = _ids(body)
        if not isinstance(body, dict):
            return self._error("INVALID_EVALUATION_INPUT", "요청 본문이 JSON 객체가 아님", ids)
        extra = sorted(set(body) - ALLOWED_TOP_LEVEL_KEYS)
        if extra:
            # ctx 등 판단 문맥은 서버가 만든다. 받은 척하지 않고 거부한다 (계약 3.1, 4절)
            return self._error("INVALID_EVALUATION_INPUT", f"허용되지 않는 최상위 키: {extra}", ids)
        # 재시도 캐시도 검증을 우회하지 않는다. 같은 PEI에 잘못된 request_id나
        # integrity를 붙인 요청에는 이전 정상 Decision을 반환하지 않는다.
        # 준비 상태보다 먼저 본다. 고쳐야 할 요청에 재시도 가능한 503을 주지 않는다.
        try:
            parse_request(body, allow_legacy=False)
            # 같은 evaluation_id 재시도 판별용. 요청의 evaluation_digest와 같은 규칙 (adapter/digest.py)
            pei_hash = digest.compute(body["policy_evaluation_input"])
        except InvalidEvaluationInput as e:
            return self._error(e.code, str(e), ids)
        except (TypeError, ValueError) as e:
            # parse_request는 JSON 값인지 보지 않는다. 같은 프로세스 호출은 datetime 등을 넣을 수 있다
            return self._error("INVALID_EVALUATION_INPUT", f"policy_evaluation_input이 JSON 값이 아님: {e}", ids)
        if self.persistence is not None:
            return self.persistence.evaluate(self, body, ids, pei_hash)
        return self._evaluate_memory(body, ids, pei_hash)

    def _evaluate_memory(self, body, ids, pei_hash):
        """Original single-process computation; durable adapters own its commit."""
        if not self._ready(self.checks) or self._policy_path is None:
            return self._error("DECISION_SERVICE_UNAVAILABLE", "Decision Engine 준비 안 됨 (/readyz)", ids)

        from adapter.owner_identity import session_key
        session_id = session_key(ids["session_id"], body["policy_evaluation_input"].get("identity"))
        evaluation_id = ids["evaluation_id"]
        with self._session_lock(session_id):
            key = (session_id, evaluation_id)
            with self._guard:
                cached = self._evaluations.get(key)
            if cached is not None:
                if cached.pei_hash != pei_hash:
                    return self._error("EVALUATION_DIGEST_MISMATCH",
                                       "같은 evaluation_id에 다른 policy_evaluation_input", ids)
                return Outcome(202, {**cached.ack, "request_id": ids["request_id"]}, cached.result)
            outcome = self._decide(body, ids)
            if outcome.status == 202:
                self._put(self._evaluations, key, _Cached(pei_hash, outcome.body, outcome.result))
            return outcome

    def result_for(self, session_id: str, call_id: str, *, identity=None) -> dict[str, Any] | None:
        """(session_id, call_id)의 마지막 DecisionResult. 시험 확인용. 판단 경로에서는 쓰지 않는다 (재시도는 evaluation_id 캐시)."""
        if self.persistence is not None:
            return self.persistence.result_for(session_id, call_id, identity=identity)
        from adapter.owner_identity import session_key
        with self._guard:
            r = self._results.get((session_key(session_id, identity), call_id))
        return copy.deepcopy(r) if r is not None else None

    def decide_for_enforcement(self, body: Any) -> dict[str, Any]:
        """같은 프로세스 호출용 (Guard 연결 계층). evaluate()를 거치고 항상 DecisionResult(5.0.1)를 돌려준다.

        Decision이 없으면 저장 error 형식과 같은 {ids, decision_id, decision: None, error}다 (6.2).
        같은 evaluation_id의 재시도는 그때 저장한 결과를 그대로 받는다 (재시도 캐시가 결과를 함께 든다).
        거부된 요청에 같은 (session_id, call_id)의 예전 결과를 돌려주지 않는다 (이번 입력과 무관한 Decision).
        """
        ids = _ids(body)
        outcome = self.evaluate(body)
        if outcome.result is not None:
            return {**copy.deepcopy(outcome.result), "request_id": ids["request_id"]}
        return {**ids, "decision_id": f"dec-{uuid.uuid4().hex}", "evaluation_digest": _digest(body),
                "decision": None, "error": outcome.body["error"]}

    def decide_and_enforce(self, body: Any) -> dict[str, Any]:
        """PD → EN 같은 프로세스 연결 (enforce.py). 반환: {pd_result, en_result}.

        en_result는 Adapter 응답용 EN 결과, pd_result는 감사·기록용 이번 DecisionResult (밖으로 내보내지 않음).
        PD error는 enforce.DecisionUnavailable, ID 불일치는 EN DecisionLinkError로 나간다 (호출자는 실행하지 않는다).
        EN은 여기서만 import한다.
        """
        from enforce import decide_and_enforce
        return decide_and_enforce(self, body)

    # ---------- 내부 ----------

    def _decide(self, body: dict[str, Any], ids: dict[str, Any]) -> Outcome:
        # 한 번만 읽는다. None을 engine에 넘기면 engine이 Core만으로 결합해 Enterprise 통제가 빠진다 (close() 경합)
        policy_path = self._decision_policy_path.get() or self._policy_path
        if policy_path is None:
            return self._error("DECISION_SERVICE_UNAVAILABLE", "Decision Engine 종료됨 (close)", ids)
        if not self._opa_slots.acquire(timeout=self.settings.opa_queue_wait):
            return self._error("DECISION_SERVICE_UNAVAILABLE", "동시 평가 한도 초과", ids)
        try:
            ctx = copy.deepcopy(self._decision_context.get()) or {
                "evaluated_at": response._now(),
                "approvals": copy.deepcopy(APPROVALS_NOT_PROVIDED),
                "authorization": copy.deepcopy(AUTHORIZATION_NOT_PROVIDED),
            }
            # decision_history는 engine.decide가 history.lookup()으로 넣는다 (history를 항상 넘김)
            r = engine.decide(body, ctx=ctx, history=self.history, policy_data=policy_path,
                              allow_legacy=False, verify_digest=False,
                              opa_timeout=self.settings.opa_timeout, opa_bin=self.settings.opa_target)
        finally:
            self._opa_slots.release()

        result = {k: v for k, v in r.items() if k != "http_status"}
        result.update(decision_id=f"dec-{uuid.uuid4().hex}",
                      session_id=ids["session_id"], call_id=ids["call_id"])
        result.setdefault("evaluation_digest", _digest(body))   # error 결과에도 키를 둔다 (5.1, 6절)
        if ids["session_id"] and ids["call_id"]:
            from adapter.owner_identity import session_key
            owner = body["policy_evaluation_input"].get("identity")
            self._put(self._results, (session_key(ids["session_id"], owner), ids["call_id"]), result)   # 저장 키 (5.0)
        if result.get("decision") is None:
            status = r.get("http_status", 503)
            return Outcome(status, {**ids, "error": result["error"]}, result)
        log.info("decision %s session=%s call=%s evaluation=%s decision_id=%s",
                 result["decision"], ids["session_id"], ids["call_id"], ids["evaluation_id"],
                 result["decision_id"])
        self._write_audit(body["policy_evaluation_input"], result)
        return Outcome(202, {**ids, "status": "ACCEPTED"}, result)

    def _write_audit(self, pei: dict[str, Any], result: dict[str, Any]) -> None:
        """판정 1건을 Audit 파일(DECISION_AUDIT_PATH)과 DB(DECISION_AUDIT_DSN)에 남긴다 (CTRLAI-88·106).
        재시도는 _decide를 타지 않아 두 번 남지 않는다.

        쓰기 실패는 로그만 남기고 판정은 그대로 낸다 (설계 1-3 ①안: 기록은 판정 근거가 아니다).
        """
        path, dsn = self.settings.audit_path, self.settings.audit_dsn
        if path is None and not dsn:
            return
        try:
            row = record.build_row(pei, result)
            if path is not None:
                line = json.dumps(row, ensure_ascii=False)
                with self._audit_lock, path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            if dsn:
                self._insert_audit(dsn, row)
        except Exception as e:   # DB 드라이버 오류까지: 기록 때문에 판정이 막히면 안 된다
            log.error("Audit 기록 실패 decision_id=%s: %s", result.get("decision_id"), e)

    @staticmethod
    def _insert_audit(dsn: str, row: dict[str, Any]) -> None:
        """shortcut: 판정마다 새로 접속한다 (RDS에서는 판정당 수십 ms), 느려지면 커넥션 풀로 바꾼다."""
        import psycopg   # DB 기록을 켤 때만 필요 (PD 기본 실행에 의존성을 늘리지 않음)
        from psycopg.types.json import Jsonb
        sql = (f"INSERT INTO audit.decisions ({', '.join(row)}) "
               f"VALUES ({', '.join(['%s'] * len(row))})")
        values = [Jsonb(v) if isinstance(v, dict) else v for v in row.values()]
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            conn.execute(sql, values)

    def _error(self, code: str, message: str, ids: dict[str, Any]) -> Outcome:
        status, body = error_body(code, message, ids)
        return Outcome(status, body)

    def _put(self, store: OrderedDict, key: tuple[str, str], value: Any) -> None:
        """상한 있는 저장 (7.1). 가장 오래된 것부터 버린다."""
        with self._guard:
            store[key] = value
            store.move_to_end(key)
            while len(store) > self.settings.max_cached_evaluations:
                store.popitem(last=False)

    def _session_lock(self, session_id: str) -> threading.Lock:
        with self._guard:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._session_locks[session_id] = lock
        return lock
