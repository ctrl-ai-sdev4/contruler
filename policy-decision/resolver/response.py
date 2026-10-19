"""API v0.1 응답 형식 (§12.1 Success Response, §13 Error).

Decision 값은 CTRL+AI 확정안 ALLOW / DENY / ESCALATE / TRANSFORM (ADR-021).
API v0.1 원안의 ALLOW / HOLD / ASK / BLOCK은 쓰지 않는다.

API 필수 필드 밖의 정보(전체 사유, ESCALATE 성격, 평가 문제, Rule 결과)는 `detail`에 둔다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

DECISIONS = ("ALLOW", "DENY", "ESCALATE", "TRANSFORM")

# 평가 불가 오류 → HTTP status, retryable (API v0.1 §13)
ERRORS = {
    "INVALID_EVALUATION_INPUT": (400, False),
    "EVALUATION_VERSION_MISMATCH": (409, False),
    "EVALUATION_DIGEST_MISMATCH": (409, False),
    "UNSUPPORTED_POLICY_INPUT": (422, False),
    "DECISION_SERVICE_UNAVAILABLE": (503, True),
    "DECISION_TIMEOUT": (504, True),
    # HTTP 계층에서만 나옴 (Decision API 계약 v0.1 6.1에서 추가)
    "UNAUTHENTICATED": (401, False),
    "REQUEST_TOO_LARGE": (413, False),
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def policy_version(bundle: str | None, enterprise: str | None) -> str | None:
    if bundle and enterprise:
        return f"{bundle}+{enterprise}"
    return bundle


def _reason(resolved: dict[str, Any]) -> dict[str, str]:
    """대표 사유 1개. reasons는 이미 AUTH → INV → TRJ → UNC 순으로 정렬돼 있다."""
    if resolved["reasons"]:
        first = resolved["reasons"][0]
        return {"code": first["reason_code"], "rule_id": first["rule_id"]}
    if resolved["problems"]:
        return {"code": resolved["problems"][0]["code"]}
    return {"code": "NO_MATCHING_RULE"}


def success(request, resolved: dict[str, Any]) -> dict[str, Any]:
    decision = resolved["decision"]
    if decision not in DECISIONS:
        raise ValueError(f"Decision 값 오류: {decision!r}")
    matched = sorted(rid for rid, r in resolved["rule_results"].items() if r.get("status") == "MATCH")
    reason = _reason(resolved)
    version = policy_version(resolved.get("bundle_version"), resolved.get("enterprise_version"))
    return {
        "request_id": request.request_id,
        "evaluation_id": request.evaluation_id,
        "evaluation_digest": request.evaluation_digest,
        "decision": decision,
        "reason_code": reason["code"],          # EN 인터페이스 필수 필드. reason.code와 같은 값
        "policy_version": version,              # DecisionResult Draft v0.2 최상위 필드. policy와 같은 값
        "matched_rule_ids": matched,
        "policy": {
            "policy_version": version,
            "matched_rule_ids": list(matched),
        },
        "reason": reason,
        "decided_at": _now(),
        "detail": {
            "input_format": request.input_format,
            "fail_closed": resolved["fail_closed"],
            "reasons": resolved["reasons"],
            "escalations": resolved["escalations"],
            "problems": resolved["problems"],
            "rule_results": resolved["rule_results"],
        },
    }


def error(code: str, message: str, *, request_id: str | None = None,
          evaluation_id: str | None = None) -> dict[str, Any]:
    status, retryable = ERRORS[code]
    return {
        "http_status": status,
        "request_id": request_id,
        "evaluation_id": evaluation_id,
        "decision": None,
        "error": {"code": code, "message": message, "retryable": retryable},
    }
