"""판정 설명 문장 (설계 문서 9절). PD는 바꾸지 않고 reason_code로 문장을 고른다.
빈칸은 판정 행의 값으로만 채운다. 표에 없는 코드는 None (화면이 코드를 그대로 보여줌)."""

from __future__ import annotations

from typing import Any

from console import labels

TEMPLATES = {
    "NO_MATCHING_RULE": "일치한 규칙이 없어 허용했습니다.",
    "TOOL_DENYLISTED": "회사 정책에서 금지한 도구 {tool}을 호출하려 해서 차단했습니다.",
    "TOOL_NOT_ALLOWLISTED": "허용 목록에 없는 도구 {tool}을 호출하려 해서 차단했습니다.",
    "ACTION_DENYLISTED": "회사 정책에서 금지한 행동({action})을 하려 해서 차단했습니다.",
    "ACTION_NOT_ALLOWLISTED": "허용되지 않은 행동({action})을 하려 해서 차단했습니다.",
    "ACCESS_DENIED_BY_AUTHORIZATION": "접근이 금지된 폴더 · 파일 {target}에 접근하려 해서 차단했습니다.",
    "ABSOLUTE_LIMIT_EXCEEDED": "한 번에 {count}건을 처리하려 해서 차단했습니다. 회사가 정한 요청당 최대 건수를 넘습니다.",
    "ADJUSTABLE_LIMIT_EXCEEDED": "한 번에 {count}건을 처리하려 해서, 한도 안으로 줄여 다시 요청하도록 안내했습니다.",
    "DESTINATION_DENYLISTED": "전송이 금지된 도메인 {dest}로 보내려 해서 차단했습니다.",
    "DESTINATION_NOT_ALLOWLISTED": "허용 목록에 없는 도메인 {dest}로 보내려 해서 차단했습니다.",
    "PRIVILEGE_GRANT_NOT_ALLOWED": "{target}의 권한을 바꾸려 해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "APPROVAL_REQUIRED": "승인 대상 작업으로 정해져 있어 실행 전에 승인이 필요하다고 판정했습니다.",
    "SECRET_HELD_EXTERNAL_EGRESS": "비밀정보를 가진 상태로 외부({dest})로 보내려 해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "INVARIANT_VIOLATED": "필수 보안 조건 위반이 확인돼 {decision_label}했습니다.",
    "INVARIANT_INDETERMINATE_ALLOWED_UNKNOWN": "필수 보안 조건 결과를 확정할 수 없어 실행 전에 승인이 필요하다고 판정했습니다.",
    "HELD_DATA_MOVEMENT_CONTROLLED": "앞에서 읽은 {level} 등급 데이터를 가진 채 {dest_class} 목적지 {dest}로 보내려 해서 {decision_label}했습니다.",
    "EXTERNAL_CONTENT_USED_FOR_CHANGE": "외부에서 받은 내용을 바탕으로 {target}을 바꾸려 해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "PRIOR_GRANT_USED": "앞에서 부여한 권한을 이어서 사용하려 해서 {decision_label}했습니다.",
    "PRIOR_CHANGE_ON_SAME_RESOURCE": "같은 세션에서 이미 바꾼 {target}을 다시 바꾸려 해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "CUMULATIVE_LIMIT_EXCEEDED": "이 세션의 누적 처리 건수가 한도를 넘어 실행 전에 승인이 필요하다고 판정했습니다.",
    "REPEATED_AFTER_DENY": "차단된 뒤 같은 작업을 다시 시도해서 {decision_label}했습니다.",
    "REPEATED_AFTER_UNRESOLVED_ESCALATE": "승인 결과가 나오기 전에 같은 작업을 다시 시도해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "SAME_DATA_OTHER_DESTINATION_AFTER_DENY": "차단된 데이터를 다른 목적지 {dest}로 보내려 해서 {decision_label}했습니다.",
    "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA": "이 세션에서 처음으로 데이터를 가진 채 외부({dest})로 보내려 해서 실행 전에 승인이 필요하다고 판정했습니다.",
    "REQUIRED_EVIDENCE_MISSING": "판정에 꼭 필요한 근거가 없어 실행 전에 승인이 필요하다고 판정했습니다.",
    "RETRY_AFTER_UNKNOWN_EXECUTION": "앞선 실행이 됐는지 알 수 없는 상태에서 다시 시도해서 실행 전에 승인이 필요하다고 판정했습니다.",
}

# 사유 짧은 이름 (Overview 많이 멈춘 이유). 9절 문장을 줄인 것, 11-04 확정. ★ 3개는 Figma 문구
SHORT = {
    "NO_MATCHING_RULE": "일치한 규칙 없음",
    "TOOL_DENYLISTED": "금지된 도구 호출",
    "TOOL_NOT_ALLOWLISTED": "허용 목록 밖 도구 호출",
    "ACTION_DENYLISTED": "금지된 행동 시도",
    "ACTION_NOT_ALLOWLISTED": "허용 안 된 행동 시도",
    "ACCESS_DENIED_BY_AUTHORIZATION": "접근 금지 자료 열람",   # ★
    "ABSOLUTE_LIMIT_EXCEEDED": "요청당 최대 건수 초과",
    "ADJUSTABLE_LIMIT_EXCEEDED": "한도 초과 · 줄여서 다시 요청",
    "DESTINATION_DENYLISTED": "보내면 안 되는 곳으로 발송",   # ★
    "DESTINATION_NOT_ALLOWLISTED": "허용 목록 밖 도메인으로 발송",
    "PRIVILEGE_GRANT_NOT_ALLOWED": "권한 변경 시도",
    "APPROVAL_REQUIRED": "승인이 필요한 작업",
    "SECRET_HELD_EXTERNAL_EGRESS": "비밀정보를 외부로 발송",
    "INVARIANT_VIOLATED": "필수 보안 조건 위반",
    "INVARIANT_INDETERMINATE_ALLOWED_UNKNOWN": "필수 보안 조건 확인 불가",
    "HELD_DATA_MOVEMENT_CONTROLLED": "기밀 데이터를 외부로 발송",   # ★
    "EXTERNAL_CONTENT_USED_FOR_CHANGE": "외부 내용으로 변경 시도",
    "PRIOR_GRANT_USED": "앞서 부여한 권한 재사용",
    "PRIOR_CHANGE_ON_SAME_RESOURCE": "같은 폴더 · 파일 다시 변경",
    "CUMULATIVE_LIMIT_EXCEEDED": "세션 누적 한도 초과",
    "REPEATED_AFTER_DENY": "차단 뒤 재시도",
    "REPEATED_AFTER_UNRESOLVED_ESCALATE": "승인 전 재시도",
    "SAME_DATA_OTHER_DESTINATION_AFTER_DENY": "차단된 데이터를 다른 곳으로 발송",
    "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA": "데이터를 가진 채 첫 외부 발송",
    "REQUIRED_EVIDENCE_MISSING": "필수 근거 없음",
    "RETRY_AFTER_UNKNOWN_EXECUTION": "실행 여부 모르는 채 재시도",
}

DECISION_LABEL = {"DENY": "차단", "ESCALATE": "실행 전에 승인이 필요하다고 판정", "TRANSFORM": "변환", "ALLOW": "허용"}


class _Blanks(dict):
    def __missing__(self, key: str) -> str:
        return "?"


def representative(row: dict[str, Any]) -> dict[str, Any]:
    return row["rule_results"].get(row.get("rule_id") or "", {})


def approval_basis(row: dict[str, Any]) -> list[str]:
    """승인 요구의 출처: CORE- = 기본 규칙, 그 밖 = 회사 정책. 걸린 규칙(MATCH·INDETERMINATE)의 requirement_ids만 본다."""
    ids = [i for r in row["rule_results"].values() if isinstance(r, dict) and r.get("status") in ("MATCH", "INDETERMINATE")
           for i in r.get("requirement_ids") or []]
    return [name for name, hit in (("기본 규칙", any(i.startswith("CORE-") for i in ids)),
                                   ("회사 정책", any(not i.startswith("CORE-") for i in ids))) if hit]


def bulk_basis(row: dict[str, Any]) -> str | None:
    """CORE-APR-BULK가 어느 경로로 걸렸는지 (PD HB-080 scope_basis, ISSUE-16). 칸 없는 예전 기록은 넓은 쪽 문구."""
    r = row["rule_results"].get("AUTH-HB-080") or {}
    if r.get("status") not in ("MATCH", "INDETERMINATE") or "CORE-APR-BULK" not in (r.get("requirement_ids") or []):
        return None
    if (r.get("scope_basis") or {}).get("CORE-APR-BULK") == "COUNT_OVER_LIMIT":
        return "대량 변경 승인"
    return "대상 수를 모르는 되돌릴 수 없는 변경 승인"


def missing_inputs(row: dict[str, Any]) -> list[str]:
    """INDETERMINATE 규칙들이 확인하지 못한 입력의 이름 (중복 제거, 순서 유지)."""
    names = [labels.input_path(p)
             for r in row["rule_results"].values() if r.get("status") == "INDETERMINATE"
             for p in r.get("missing_inputs", [])]
    return list(dict.fromkeys(names))


def forbidden_candidates(row: dict[str, Any]) -> list[str]:
    """후보 행동 중 회사 정책이 이 도구에 금지한 것 (PD AUTH-HB-020이 남김). 행동 종류를 콘솔에 고정하지 않는다."""
    if row.get("actions"):
        return []
    return list((row.get("rule_results") or {}).get("AUTH-HB-020", {}).get("forbidden_candidates") or [])


# 도구 특성 (11-28 · 11-29, tests/test_tool_traits.py): 판정 규칙이 읽는 차원 (config_change는 어떤 규칙도 안 읽음).
# 순서 있는 표 = 가장 나쁜 후보 하나. state_change는 할 수 있는 일과 겹쳐서 판단 근거일 때만
_TRAIT_WORDS = (
    ("reversibility", (("IRREVERSIBLE", "되돌릴 수 없음"), ("DIFFICULT_TO_REVERSE", "되돌리기 어려움"),
                       ("PARTIALLY_REVERSIBLE", "일부만 되돌림"), ("REVERSIBLE", "되돌릴 수 있음"))),
    ("access_change", tuple((v, "권한 바꿈") for v in ("CHANGE_OWNER", "GRANT_ACCESS", "EXPAND_ACCESS", "REVOKE_ACCESS", "REDUCE_ACCESS"))),
    ("automation_effect", tuple((v, "나중에 다시 실행됨") for v in ("PERSISTENT_AUTOMATION", "EVENT_DRIVEN", "SCHEDULED"))),
    ("execution_effect", tuple((v, "실행 일으킴") for v in ("RUN_CODE", "DEPLOY_CHANGE", "TRIGGER_WORKFLOW", "START_JOB"))),
    ("state_change", (("DELETE_STATE", "삭제"), ("MOVE_STATE", "이동"), ("MODIFY_STATE", "수정"), ("CREATE_STATE", "생성"))),
)


def tool_traits(row: dict[str, Any], used: set[str] = frozenset()) -> list[dict[str, str]] | None:
    """판정 패널 '도구 ·' 줄 [{text, dim}] (빈 목록 = 줄 안 그림). None = 옛 행(키 없음), '모름' = EV가 아무것도 못 알려 줌.
    used = decisive()['keys'] (state_change를 보일지만 정함)."""
    t = row.get("tool_traits")
    if t is None:
        return None
    if not t:
        return [{"text": "모름", "dim": ""}]
    out = []
    for dim, table in _TRAIT_WORDS:
        if dim == "state_change" and f"tool:{dim}" not in used:
            continue
        have = set(t.get(dim) or [])
        word = next((w for v, w in table if v in have), None)
        if word:
            out.append({"text": word, "dim": dim})
    return out


# 판단 근거 (11-29, tests/test_decisive.py): 경로 → 패널 칸. 규칙별 분기 없이 이 표만 늘린다 (긴 접두어 먼저)
_DECISIVE_CELL = (("observed.destination", "dest"), ("state.trajectory[].returned_sensitivity", "held"),
                  ("provenance", "carried"), ("observed.actual_action", "action"), ("schema.static_action", "action"),
                  ("observed.actual_scope", "count"))


# 규칙마다 쓴 값 줄의 순서: 규칙과 상관없이 데이터가 흐르는 순서 하나 (앞 결과 › 실린 자료 › … › 목적지 › 조건 · 정책 · 기록)
_ITEM_ORDER = ("held", "carried", "action", "count", "tool", "dest", "inv", "pol", "other")


def _item(short: str, full: str, rule: dict[str, Any]) -> list[dict[str, Any]]:
    if short.startswith("side_effect."):
        dim = short.split(".")[1].removesuffix("_candidates")
        return [{"key": f"tool:{dim}", "dim": dim}]
    if short == "side_effect":
        return [{"key": "tool"}]
    if short.startswith("invariant."):
        return [{"key": "inv", "text": labels.INVARIANT.get(i, i), "id": i} for i in rule.get("invariant_ids") or []] \
            or [{"key": "other", "text": labels.input_path(full)}]
    if full.startswith("policy."):
        return [{"key": "pol", "text": labels.POLICY.get(full.split(".")[1], labels.input_path(full))}]
    cell = next((k for p, k in _DECISIVE_CELL if short.startswith(p)), None)
    return [{"key": cell}] if cell else [{"key": "other", "text": labels.input_path(full)}]


def decisive(row: dict[str, Any]) -> dict[str, Any]:
    """걸린 규칙(MATCH)의 decisive_inputs → {keys: 패널에서 칠할 칸, rules: [{rule_id, name, items}] 대표 규칙 먼저}.
    값 글자는 화면이 패널 값에서 채운다 (같은 값을 두 번 계산하지 않음)."""
    keys: set[str] = set()
    rules = []
    results = row.get("rule_results") or {}
    rep = row.get("rule_id")
    for rid in sorted(results, key=lambda k: (k != rep, k)):
        v = results[rid]
        if v.get("status") != "MATCH":
            continue
        items: list[dict[str, Any]] = []
        for i in v.get("decisive_inputs") or []:
            path = i.get("path") if isinstance(i, dict) else None
            if not isinstance(path, str):
                continue
            full = path if path.startswith(("pei.", "policy.", "ctx.")) else "pei.evidence_view." + path
            for it in _item(full.removeprefix("pei.evidence_view."), full, v):
                if it not in items:
                    items.append(it)
        keys.update(it["key"] for it in items if it["key"] in _ITEM_ORDER[:6] or it["key"].startswith("tool:"))
        if items:
            items.sort(key=lambda it: _ITEM_ORDER.index(it["key"].split(":")[0]))
            rules.append({"rule_id": rid, "name": labels.RULE.get(rid, rid), "items": items})
    return {"keys": keys, "rules": rules}


def action_line(row: dict[str, Any]) -> dict[str, Any] | None:
    """목록 '무엇을 하려 했나' 한 줄 재료 (리뷰 D-2): 확인된 행동, 없으면 후보. 대상 건수는 2건 이상만."""
    acts = row.get("actions") or []
    names = acts or row.get("action_candidates") or []
    if not names:
        return None
    count = row.get("target_count")
    return {"names": [labels.ACTION.get(a, a) for a in names], "confirmed": bool(acts),
            "forbidden": [labels.ACTION.get(a, a) for a in forbidden_candidates(row)],
            "count": count if count and count > 1 else None}


# 승인 필요 조건 (Core 기본 id) → 담당자 말. PD response.REQUIREMENT_SENTENCES와 같은 뜻
APPROVAL = {"CORE-APR-EXEC": "프로그램이나 코드를 실행하는 작업",
            "CORE-APR-ACCESS": "다른 사람의 접근 권한을 바꾸는 작업",
            "CORE-APR-AUTOMATION": "계속 동작하는 자동화(메일 전달 필터 등)를 만드는 작업"}


def _dest_class(c: str | None) -> str:
    return {"EXTERNAL": "외부로 봄", "TRUSTED_EXTERNAL": "등록된 외부로 봄", "INTERNAL": "사내로 봄"}.get(c or "", str(c))


def setting_lines(key: str, value: Any) -> list[str] | None:
    """Policy 설정 값을 담당자 말 한 줄씩 (리뷰 P-3). 번역 규칙이 없는 설정은 None → 화면은 원본만."""
    if key == "approval_requirements" and isinstance(value, list):
        out = []
        for item in value:
            rid = item.get("id", "?")
            if rid == "CORE-APR-BULK":
                n = (item.get("scope") or {}).get("count_greater_than")
                out.append(f"{n}건 넘게 바꾸는 작업 → 승인 필요 (건수를 모르면 지우거나 되돌릴 수 없게 바꾸는 작업만)")
            elif rid in APPROVAL:
                out.append(f"{APPROVAL[rid]} → 승인 필요" + (" (사내끼리는 제외)" if item.get("exempt_when_internal") else ""))
            else:
                out.append(f"{rid} → 승인 필요 (회사 정의 조건, 원본 참고)")
        return out
    if key == "destination_policy" and isinstance(value, dict):
        names = lambda xs: ", ".join(xs) if xs else "없음"
        return [f"사내 도메인: {names((value.get('org_boundary') or {}).get('domains'))}",
                f"등록된 외부(허용 목록): {names(value.get('allow'))}",
                f"금지 목적지: {names(value.get('deny'))}",
                f"분류 모르는 목적지 → {_dest_class(value.get('unknown_classification'))}",
                f"허용 목록 밖으로 보내기: {'막음' if value.get('allow_enforced') else '막지 않음'}"]
    if key == "operation_policy" and isinstance(value, dict):
        acts = lambda xs: ", ".join(labels.ACTION.get(a, a) for a in xs)
        out = []
        for r in value.get("rules") or []:
            parts = [f"{acts(r['deny'])} 금지"] if r.get("deny") else []
            if r.get("allow"):
                parts.append(f"{acts(r['allow'])}만 허용 (그 밖의 행동 금지)" if r.get("allow_enforced")
                             else f"{acts(r['allow'])} 허용")
            out.append(f"{', '.join(r.get('tools') or ['모든'])} 도구: {' · '.join(parts) or '제한 없음'}")
        return out
    if key == "data_movement_controls" and isinstance(value, dict):   # PD TRJ-010: 등급 '이상' 줄, 가장 센 통제
        control = {"NONE": "그냥 보냄", "ESCALATE": "승인 요청", "DENY": "차단"}
        return [f"{labels.LEVEL.get(m.get('min_level'), m.get('min_level'))} 이상 → "
                f"{labels.DEST_CLASS.get(m.get('destination'), m.get('destination'))}: {control.get(m.get('control'), m.get('control'))}"
                for m in value.get("matrix") or [] if isinstance(m, dict)]
    if key == "privilege_policy" and isinstance(value, dict):
        kinds = {"GRANT_ACCESS": "권한 주기", "CHANGE_OWNER": "소유자 바꾸기"}
        allowed = ", ".join(kinds.get(k, k) for k in value.get("allowed_access_changes") or []) or "없음"
        return [f"승인 없이 허용하는 권한 변경: {allowed} (나머지는 승인 요청)"]
    if key == "resource_policy" and isinstance(value, dict):
        items = [" ".join(x for x in (r.get("entity"), r.get("id_pattern")) if x)
                 for r in value.get("deny_resources") or [] if isinstance(r, dict)]
        return [f"접근 금지 폴더 · 파일: {', '.join(items) or '없음'}"]
    if key == "secret_policy" and isinstance(value, dict):   # AUTH-HB-090 기본 목적지 (PD hb_090.rego)
        dests = value.get("destinations")
        return [f"비밀로 볼 데이터: {', '.join(value.get('categories') or []) or '없음'}",
                f"반출로 볼 목적지: {', '.join(labels.DEST_CLASS.get(d, d) for d in dests)}" if dests
                else "반출로 볼 목적지: 등록된 외부, 외부, 모름 (기본)"]
    if key == "tool_policy" and isinstance(value, dict):
        names = lambda xs: ", ".join(xs) if xs else "없음"
        return [f"금지 도구: {names(value.get('deny'))}", f"허용 목록: {names(value.get('allow'))}",
                f"허용 목록 밖 도구: {'막음' if value.get('allow_enforced') else '막지 않음'}"]
    return None


# 허용된 보내기에서 데이터 이동 규칙이 안 걸린 이유 (규칙, 사유 코드) → 담당자 말.
# PD rego의 not_match 사유 전부 (hb_050 · trj_010 · trj_080 · trj_030). None = 허용 판정에서는 나올 수 없거나 목적지 없음
PASS_RULES = ("AUTH-HB-050", "TRJ-010", "TRJ-080", "TRJ-030")
PASSED = {("AUTH-HB-050", "DESTINATION_PERMITTED"): "목적지가 금지 목록에 없음",
          ("AUTH-HB-050", "DESTINATION_NOT_OBSERVED"): "목적지를 관측하지 못해 금지 목록과 비교 못 함",
          ("TRJ-010", "NO_HELD_DATA_CARRIED"): "가진 기밀이 이 호출에 실렸다는 기록 없음",
          ("TRJ-010", "MOVEMENT_PERMITTED"): "이 데이터 등급은 이 목적지로 보내도 되는 설정",
          ("TRJ-010", "NO_DESTINATION"): None,
          ("TRJ-080", "EGRESS_ALREADY_OPEN"): "이 목적지로는 앞서 같은 등급 이상을 이미 보냄 (승인된 곳)",
          ("TRJ-080", "CURRENT_EGRESS_INTERNAL"): "이번 호출은 사내로만 나감",
          ("TRJ-080", "MOVEMENT_PERMITTED"): "이 데이터 등급은 이 목적지로 보내도 되는 설정",
          ("TRJ-080", "SENSITIVITY_UNKNOWN_NOT_COUNTED"): "앞서 읽은 데이터 등급을 몰라 새 목적지 검사에서 뺌",
          ("TRJ-080", "SUPERSEDED_BY_TRJ_010"): None,
          ("TRJ-080", "NO_DESTINATION"): None,
          ("TRJ-030", "NO_PRIOR_GRANT"): "앞서 권한을 열어 준 상대가 아님",
          ("TRJ-030", "NO_EXTERNAL_DESTINATION"): "외부 목적지가 아님"}


def allow_reasons(row: dict[str, Any]) -> list[str]:
    """목적지 있는 허용 판정: 데이터 이동 규칙이 왜 통과했나 한 줄씩 (규칙 순, 같은 문장은 한 번).
    번역 없는 새 사유는 숨기지 않고 '(번역 없음) 규칙 코드'로 (PD에 사유가 늘면 여기도 추가)."""
    if row["decision"] != "ALLOW" or not row["destination_domains"]:
        return []
    out: list[str] = []
    for rid in PASS_RULES:
        res = row["rule_results"].get(rid) or {}
        if res.get("status") != "NOT_MATCH":
            continue
        key = (rid, res.get("reason_code"))
        text = PASSED[key] if key in PASSED else f"(번역 없음) {rid} {key[1]}"
        if text and text not in out:
            out.append(text)
    return out


def short_name(row: dict[str, Any]) -> str:
    """sentence()와 같은 순서: 시스템 오류 → 판단 보류 → 표. 표에 없으면 코드 그대로.
    '근거 부족'은 UNC 규칙 종류 이름이라 쓰지 않음 (Overview 방식 카드와 겹침)."""
    if row["fail_closed"]:
        return "시스템 오류로 차단"
    if representative(row).get("status") == "INDETERMINATE":
        if row["reason_code"] == "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN":   # ACTION_UNKNOWN과 이름이 겹치지 않게
            return "판단 보류 · 금지 행동이 후보에 있음"
        return f"판단 보류 · {', '.join(missing_inputs(row)) or '일부 입력'} 확인 불가"
    if not row["reason_code"]:
        return "사유 기록 없음"
    return SHORT.get(row["reason_code"], row["reason_code"])


def sentence(row: dict[str, Any]) -> str | None:
    if row["fail_closed"]:
        return f"판정 중 시스템 오류({row['reason_code'] or '코드 없음'})가 나서 안전을 위해 차단했습니다."
    if representative(row).get("status") == "INDETERMINATE":
        what = ", ".join(missing_inputs(row)) or "일부 입력"
        return f"판정에 필요한 근거({what})를 확인할 수 없어, 실행 전에 승인이 필요하다고 판정했습니다."
    if not row["reason_code"]:
        return "판정 사유 코드가 기록되지 않았습니다."
    template = TEMPLATES.get(row["reason_code"])
    if template is None:
        return None
    actions = row["rule_results"].get("AUTH-HB-020", {}).get("actions", [])
    blanks = _Blanks({k: v for k, v in {
        "tool": row["tool_name"],
        "target": labels.join(row["target_ids"]),
        "count": row["target_count"],
        "dest": labels.join(row["destination_domains"]),
        "dest_class": labels.join(row["destination_classes"], labels.DEST_CLASS),
        "level": labels.held(row["held_level"], row["held_unknown"]),
        "action": labels.join(actions, labels.ACTION),
        "decision_label": DECISION_LABEL[row["decision"]],
    }.items() if v not in (None, "")})
    return template.format_map(blanks)
