"""최종 Decision 결정 (원본 1.5~1.8절).

Resolver는 Rule 근거를 다시 평가하지 않는다. 선정 결과와 Rule 결과만으로 결정한다.

처리 순서:
  1. 선정 0개(ADR-017 F8) / 결과 누락 / 형식 오류 → 평가 문제로 기록
     선정 오류(설정 LOAD_FAILED)는 engine.check_selection이 먼저 평가 불가로 처리한다.
     여기서 다시 잡는 것은 이중 방어다.
  2. 유효한 DENY 후보가 있으면 DENY (다른 평가 문제도 함께 기록)
  3. DENY 후보가 없어도 ERROR·누락·선정 문제가 있으면 DENY (fail-closed, "평가 문제")
     평가 자체를 못 한 경우("평가 불가")는 여기 오지 않는다. engine.py가 error 응답으로 처리
  4. TRANSFORM 후보가 있으면 TRANSFORM (원본 1.5.1: TRANSFORM을 승인보다 먼저 처리)
  5. INDETERMINATE, ESCALATE 후보가 있으면 ESCALATE
  6. 나머지는 ALLOW

TRANSFORM: 에이전트가 요청을 고쳐 새 Tool Call로 다시 보낸다 (ADR-054). 같은 호출의 ESCALATE 사유는
내보내지 않는다. 고친 요청을 평가할 때 다시 나온다. 변경 요구가 여럿이면 상한이 가장 작은 것 하나.
ESCALATE에는 성격(kind)을 붙이지 않는다 (ADR-054). EN은 PD가 만든 메시지를 보여주고 허용/거부만 받는다.
승인 기록은 AUTH-HB-080이 Rule 안에서 확인한다.
"""

from __future__ import annotations

from typing import Any

FAMILY_ORDER = {"AUTH": 0, "INV": 1, "TRJ": 2, "UNC": 3}
STATUSES = {"MATCH", "NOT_MATCH", "INDETERMINATE", "ERROR"}
CANDIDATES = {"DENY", "ESCALATE", "TRANSFORM"}


def _sort_key(families: dict[str, str]):
    def key(r: dict[str, Any]):
        fam = families.get(r["rule_id"], "")
        return (FAMILY_ORDER.get(fam, len(FAMILY_ORDER)), r["rule_id"])
    return key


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
                   or (r["status"] == "MATCH" and r["candidate"] == "ESCALATE")]

    if denies:
        decision, reasons = "DENY", denies
    elif problems:
        decision, reasons = "DENY", []
    elif transforms:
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
        "escalations": [{"rule_id": r["rule_id"], "reason_code": r.get("reason_code"),
                         "missing_inputs": r.get("missing_inputs", [])}
                        for r in escalations] if decision == "ESCALATE" else [],
        "transform": min((r["transform"] for r in transforms), key=lambda t: t["max"])
                     if decision == "TRANSFORM" else None,
        "problems": problems,
        "bundle_version": opa_output.get("bundle_version"),
        "enterprise_version": opa_output.get("enterprise_version"),
        "request_summary": opa_output.get("request_summary"),
        "rule_results": results,
    }
