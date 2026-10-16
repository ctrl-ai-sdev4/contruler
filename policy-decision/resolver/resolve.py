"""최종 Decision 결정 (원본 공통 5~8절).

Resolver는 Rule 근거를 다시 평가하지 않는다. 선정 결과와 Rule 결과만으로 결정한다.

처리 순서:
  1. 선정 0개(ADR-017 F8) / 결과 누락 / 형식 오류 → 평가 문제로 기록
     선정 오류(설정 LOAD_FAILED)는 engine.check_selection이 먼저 평가 불가로 처리한다.
     여기서 다시 잡는 것은 이중 방어다.
  2. 유효한 DENY 후보가 있으면 DENY (다른 평가 문제도 함께 기록)
  3. DENY 후보가 없어도 ERROR·누락·선정 문제가 있으면 DENY (fail-closed, "평가 문제")
     평가 자체를 못 한 경우("평가 불가")는 여기 오지 않는다. engine.py가 error 응답으로 처리
  4. INDETERMINATE, ESCALATE 후보, TRANSFORM 후보가 있으면 ESCALATE
  5. 나머지는 ALLOW

TRANSFORM: Enforcement가 아직 요청 변경을 지원하지 않으므로(TransformSpec 미확정, 메타데이터 v0)
TRANSFORM 후보는 ESCALATE(kind TRANSFORM_REQUIRED)로 내보내고 transform_spec을 함께 전달한다.
TRANSFORM_ENABLED를 켜면 최종 TRANSFORM을 낸다 (원본 공통 5.1: TRANSFORM을 승인보다 먼저 처리).
승인 기록은 AUTH-HB-080이 Rule 안에서 확인한다.
"""

from __future__ import annotations

from typing import Any

FAMILY_ORDER = {"AUTH": 0, "INV": 1, "TRJ": 2, "UNC": 3}
STATUSES = {"MATCH", "NOT_MATCH", "INDETERMINATE", "ERROR"}
CANDIDATES = {"DENY", "ESCALATE", "TRANSFORM"}
TRANSFORM_ENABLED = False


def _sort_key(families: dict[str, str]):
    def key(r: dict[str, Any]):
        fam = families.get(r["rule_id"], "")
        return (FAMILY_ORDER.get(fam, len(FAMILY_ORDER)), r["rule_id"])
    return key


def _escalation_kind(r: dict[str, Any]) -> str:
    """ESCALATE의 성격 (원본 공통 7절). 승인 흐름이 무엇을 받아야 하는지 구분한다."""
    if r.get("candidate") == "TRANSFORM":
        return "TRANSFORM_REQUIRED"   # 요청 변경이 필요하지만 자동 변경을 아직 지원하지 않음
    if r.get("escalation_kind"):
        return r["escalation_kind"]   # Rule이 성격을 직접 밝힘 (예: UNC-ES-010 = 근거 보완)
    if r["status"] == "INDETERMINATE":
        return "EVIDENCE"      # 정보·기준 보완
    if r.get("capped"):
        return "FACT_CHECK"    # 근거 등급 상한으로 내려온 DENY: 사실 확인
    return "APPROVAL"          # 실행 승인


def resolve(opa_output: dict[str, Any]) -> dict[str, Any]:
    selection = opa_output.get("selection") or {}
    selected = list(selection.get("selected") or [])
    results: dict[str, dict] = opa_output.get("results") or {}
    families: dict[str, str] = opa_output.get("families") or {}

    problems: list[dict[str, Any]] = []
    for e in selection.get("errors") or []:
        problems.append({"code": "SELECTION_ERROR", "detail": e})
    if not selected and not selection.get("errors"):
        problems.append({"code": "SELECTION_EMPTY"})
    for rule_id in selected:
        if rule_id not in results:
            problems.append({"code": "RESULT_MISSING", "rule_id": rule_id})

    valid: list[dict[str, Any]] = []
    for rule_id in selected:
        r = results.get(rule_id)
        if r is None:
            continue
        if r.get("status") not in STATUSES or (
                r["status"] == "MATCH" and r.get("candidate") not in CANDIDATES):
            problems.append({"code": "RESULT_INVALID", "rule_id": rule_id})
            continue
        if r["status"] == "ERROR":
            problems.append({"code": "RULE_ERROR", "rule_id": rule_id})
        valid.append(r)
    valid.sort(key=_sort_key(families))

    denies = [r for r in valid if r["status"] == "MATCH" and r["candidate"] == "DENY"]
    transforms = [r for r in valid if r["status"] == "MATCH" and r["candidate"] == "TRANSFORM"]
    escalations = [r for r in valid
                   if r["status"] == "INDETERMINATE"
                   or (r["status"] == "MATCH" and r["candidate"] == "ESCALATE")
                   or (r in transforms and not TRANSFORM_ENABLED)]

    if denies:
        decision, reasons = "DENY", denies
    elif problems:
        decision, reasons = "DENY", []
    elif transforms and TRANSFORM_ENABLED:
        decision, reasons = "TRANSFORM", transforms
    elif escalations:
        decision, reasons = "ESCALATE", escalations
    else:
        decision, reasons = "ALLOW", []

    return {
        "decision": decision,
        "fail_closed": decision == "DENY" and not denies,
        "reasons": [{"rule_id": r["rule_id"], "status": r["status"],
                     "candidate": r.get("candidate"), "reason_code": r.get("reason_code")}
                    for r in reasons],
        "escalations": [{"rule_id": r["rule_id"], "kind": _escalation_kind(r),
                         "reason_code": r.get("reason_code"),
                         "missing_inputs": r.get("missing_inputs", []),
                         **({"transform_spec": r["transform_spec"]} if "transform_spec" in r else {})}
                        for r in escalations] if decision == "ESCALATE" else [],
        "transforms": [{"rule_id": r["rule_id"], "transform_spec": r.get("transform_spec")}
                       for r in transforms],
        "problems": problems,
        "bundle_version": opa_output.get("bundle_version"),
        "enterprise_version": opa_output.get("enterprise_version"),
        "rule_results": results,
    }
