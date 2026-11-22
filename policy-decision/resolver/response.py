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


# ---------- ESCALATE 사용자 메시지 (ADR-054) ----------
# EN은 그대로 보여주고 허용/거부만 받는다. 문장은 여기서만 관리한다.

MESSAGE_TITLE = "AI가 이 작업을 진행해도 될지 확인이 필요해요."

# MATCH(ESCALATE) reason_code → (칸, 문장). 여기 없는 코드는 missing_inputs로 문장을 만든다.
CODE_SENTENCES = {
    "APPROVAL_REQUIRED": ("risks", "회사 정책상 사람의 승인이 필요한 작업이에요."),
    "HELD_DATA_MOVEMENT_CONTROLLED": ("risks", "앞에서 열어 본 중요한 정보가 다른 곳으로 전달될 수 있어요."),
    "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA": ("risks", "앞에서 열어 본 정보를 가진 채 처음으로 회사 밖에 보내는 작업이에요."),
    "PRIVILEGE_GRANT_NOT_ALLOWED": ("risks", "이 에이전트에게 허용되지 않은, 다른 사람에게 권한을 주는 작업이에요."),
    "PRIOR_GRANT_USED":("risks", "앞에서 접근 권한을 준 외부 상대에게 다시 보내는 작업이에요."),
    "PRIOR_CHANGE_ON_SAME_RESOURCE": ("risks", "앞에서 바꾼 항목을 다시 바꾸는 작업이에요."),
    "EXTERNAL_CONTENT_USED_FOR_CHANGE": ("risks", "외부에서 받은 내용이 이번 작업에 그대로 쓰였어요."),
    "CUMULATIVE_LIMIT_EXCEEDED": ("risks", "이번 작업까지 합치면 정해진 처리 한도를 넘어요."),
    "REPEATED_AFTER_DENY": ("risks", "앞에서 막힌 작업을 다시 시도하고 있어요."),
    "REPEATED_AFTER_UNRESOLVED_ESCALATE": ("risks", "앞에서 확인을 기다리던 작업을 다시 시도하고 있어요."),
    "SAME_DATA_OTHER_DESTINATION_AFTER_DENY": ("risks", "앞에서 막힌 정보를 다른 곳으로 보내려고 해요."),
    "RETRY_AFTER_UNKNOWN_EXECUTION": ("risks", "실행됐는지 알 수 없는 앞 작업을 다시 하려고 해요. 두 번 실행될 수 있어요."),
    "SECRET_HELD_EXTERNAL_EGRESS": ("risks", "앞에서 비밀번호나 인증 키 같은 정보를 열어 본 상태로 회사 밖에 보내는 작업이에요."),
    "INVARIANT_VIOLATED":("risks", "기본 보안 규칙에 어긋나는 작업이에요."),
    "INVARIANT_INDETERMINATE_ALLOWED_UNKNOWN": ("unchecked", "기본 보안 규칙을 지키는지 끝까지 확인하지 못했어요."),
}

# 확인하지 못한 입력 경로(앞부분 일치) → 문장. 구체적인 경로를 먼저 둔다.
PATH_SENTENCES = [
    ("pei.evidence_view.state.trajectory[].returned_sensitivity", "앞에서 가져온 정보가 얼마나 중요한지 확인하지 못했어요."),
    ("pei.evidence_view.state.trajectory[].execution", "앞 작업이 실제로 실행됐는지 확인하지 못했어요."),
    ("pei.evidence_view.state.trajectory", "앞에서 한 작업들을 모두 확인하지 못했어요."),
    ("pei.evidence_view.state.capability", "어떤 도구인지 확인하지 못했어요."),
    ("pei.tool", "어떤 도구인지 확인하지 못했어요."),
    ("pei.evidence_view.observed.destination", "보내는 곳이 어디인지 확인하지 못했어요."),
    ("pei.evidence_view.observed.actual_scope", "몇 개의 항목을 다루는지 확인하지 못했어요."),
    ("pei.evidence_view.observed.actual_resource_identity", "어떤 항목을 다루는지 확인하지 못했어요."),
    ("pei.evidence_view.observed.actual_action", "어떤 종류의 작업인지 확인하지 못했어요."),
    ("pei.evidence_view.schema.static_action", "어떤 종류의 작업인지 확인하지 못했어요."),
    ("pei.evidence_view.side_effect", "이 작업이 무엇을 바꾸는지 확인하지 못했어요."),
    ("pei.evidence_view.provenance", "앞에서 가져온 정보가 이번 작업에 담기는지 확인하지 못했어요."),
    ("pei.evidence_view.edge", "앞에서 가져온 정보가 이번 작업에 담기는지 확인하지 못했어요."),
    ("pei.evidence_view.invariant", "기본 보안 규칙을 지키는지 확인하지 못했어요."),
    ("ctx.approvals", "승인 기록을 확인하지 못했어요."),
    ("ctx.authorization", "접근 권한을 확인하지 못했어요."),    ("ctx.decision_history", "이전 판단 기록을 확인하지 못했어요."),
]

# AUTH-HB-080 승인 요구사항 id → 문장. 여기 없는 id(Enterprise 정의)는 APPROVAL_REQUIRED 문장을 쓴다.
REQUIREMENT_SENTENCES = {
    "CORE-APR-ACCESS": "다른 사람의 접근 권한이 바뀌는 작업이에요.",
    "CORE-APR-BULK": "많은 항목을 한 번에 바꿀 수 있는 작업이에요.",
    "CORE-APR-EXEC": "프로그램이나 코드를 실행하는 작업이에요.",
    "CORE-APR-AUTOMATION": "자동으로 반복 실행되는 작업을 만드는 작업이에요.",
}

# CORE-APR-BULK가 대상 수를 몰라서 성립했을 때 (HB-080 scope_basis COUNT_UNKNOWN). Core 조건 = 되돌릴 수 없음 + 삭제·수정
BULK_COUNT_UNKNOWN = "되돌릴 수 없는 작업인데 대상이 몇 개인지 확인하지 못했어요."

GENERIC_RISK ="회사 정책상 확인이 필요한 작업이에요."
GENERIC_UNCHECKED = "이 작업에 필요한 정보 일부를 확인하지 못했어요."


def path_sentence(path: str) -> str:
    return next((text for prefix, text in PATH_SENTENCES if path.startswith(prefix)), GENERIC_UNCHECKED)


def _message(resolved: dict[str, Any]) -> dict[str, Any]:
    """escalations 순서(AUTH → INV → TRJ → UNC)대로 문장을 모으고 같은 문장은 한 번만 넣는다."""
    slots: dict[str, list[str]] = {"risks": [], "unchecked": []}

    def add(slot: str, text: str) -> None:
        if text not in slots[slot]:
            slots[slot].append(text)

    for e in resolved["escalations"]:
        if e["reason_code"] == "APPROVAL_REQUIRED":
            rr = resolved["rule_results"][e["rule_id"]]
            basis = rr.get("scope_basis") or {}
            for rid in rr.get("requirement_ids") or [None]:
                add("risks", BULK_COUNT_UNKNOWN if rid == "CORE-APR-BULK" and basis.get(rid) == "COUNT_UNKNOWN"
                    else REQUIREMENT_SENTENCES.get(rid, CODE_SENTENCES["APPROVAL_REQUIRED"][1]))
        elif e["reason_code"] in CODE_SENTENCES:
            add(*CODE_SENTENCES[e["reason_code"]])
        elif e["missing_inputs"]:
            for p in e["missing_inputs"]:
                add("unchecked", path_sentence(p))
        elif resolved["rule_results"][e["rule_id"]].get("status") == "INDETERMINATE":
            add("unchecked", GENERIC_UNCHECKED)
        else:
            add("risks", GENERIC_RISK)
    return {"title": MESSAGE_TITLE, **slots}


def _transform(t: dict[str, Any]) -> dict[str, Any]:
    """에이전트(LLM)에게 돌려줄 변경 요구. instruction은 영어 (사용자용 ESCALATE 메시지와 다름)."""
    what = t["target"] or "the target list"
    have = f"This request targets {t['current']} items, but" if t.get("current") is not None else "This request exceeds the limit:"
    return {**t, "instruction": f"{have} at most {t['max']} are allowed per request. "
                                f"Reduce {what} to {t['max']} or fewer and send the request again."}


def success(request, resolved: dict[str, Any]) -> dict[str, Any]:
    decision = resolved["decision"]
    if decision not in DECISIONS:
        raise ValueError(f"Decision 값 오류: {decision!r}")
    matched = sorted(rid for rid, r in resolved["rule_results"].items() if r.get("status") == "MATCH")
    reason = _reason(resolved)
    version = policy_version(resolved.get("bundle_version"), resolved.get("enterprise_version"))
    extra = ({"transform": _transform(resolved["transform"])} if decision == "TRANSFORM"
             else {"message": _message(resolved)} if decision == "ESCALATE" else {})
    return {
        **extra,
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
            "request_summary": resolved.get("request_summary"),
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
