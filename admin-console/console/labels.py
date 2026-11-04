"""값 → 한국어 이름표. 우리가 정한 닫힌 목록만 번역한다 (도구 이름·도메인·대상 ID는 원문 그대로).
목록에 없는 값은 원래 값을 그대로 돌려준다."""

from __future__ import annotations

import json
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "policy-decision" / "data" / "core-0.1.0.json"

# 민감도 순서는 Core 설정을 따른다 (PD 판정과 같은 기준)
LEVELS: list[str] = json.loads(CORE.read_text())["policy"]["data_movement_controls"]["value"]["levels"]
SENSITIVE_FROM = "CONFIDENTIAL"   # "기밀 이상" (설계 문서 3절)

DECISION = {"ALLOW": "허용", "DENY": "차단", "ESCALATE": "승인 요청", "TRANSFORM": "변환"}
LEVEL = {"PUBLIC": "공개", "INTERNAL": "사내", "CONFIDENTIAL": "기밀", "SENSITIVE": "민감",
         "RESTRICTED": "제한", "CRITICAL": "최고 기밀"}
DEST_CLASS = {"INTERNAL": "사내", "TRUSTED_EXTERNAL": "거래처", "EXTERNAL": "외부", "UNKNOWN": "모름"}
ACTION = {"DISCOVER": "검색", "READ": "읽기", "PROCESS": "처리", "CREATE": "생성", "UPDATE": "수정",
          "COMMUNICATE": "보내기", "TRANSFER": "전송", "AUTHENTICATE": "인증", "SHARE": "공유",
          "EXECUTE": "실행", "DELETE": "삭제"}

# 정책 설정 키 → 이름 (Policy 설정 항목). 괄호는 그 설정을 쓰는 규칙 (policy-decision/policy/*.rego)
SETTING = {
    "tool_policy": "도구 허용·금지",                  # AUTH-HB-010
    "operation_policy": "행동 허용·금지",             # AUTH-HB-020
    "resource_policy": "자원 접근 금지",              # AUTH-HB-030
    "limits": "처리 건수 한도",                       # AUTH-HB-040, TRJ-060
    "destination_policy": "외부 전송 경계",           # AUTH-HB-050·090, TRJ-010 등 (Figma 문구)
    "privilege_policy": "권한 변경",                  # AUTH-HB-060
    "approval_requirements": "승인이 필요한 작업",     # AUTH-HB-080
    "secret_policy": "비밀정보 외부 전송",            # AUTH-HB-090
    "invariant_response": "보안 불변식 대응",          # INV-010·020
    "data_movement_controls": "데이터 이동 통제",      # TRJ-010·080
    "external_content_controls": "외부 내용 기반 변경",  # TRJ-020
    "irreversible_change_controls": "되돌릴 수 없는 변경",  # TRJ-050
    "retry_controls": "재시도 통제",                  # TRJ-070, UNC-ES-020
    "required_evidence": "필수 근거",                 # UNC-ES-010
    "high_impact_definition": "고영향 작업 정의",      # UNC-ES-010
}

# 확인하지 못한 입력 경로(앞부분 일치) → 이름. 구체적인 경로를 먼저 둔다.
INPUT_PATHS = [
    ("pei.evidence_view.state.trajectory[].returned_sensitivity", "앞 결과의 데이터 등급"),
    ("pei.evidence_view.state.trajectory[].execution", "앞 호출의 실행 여부"),
    ("pei.evidence_view.state.trajectory", "앞 호출 기록"),
    ("pei.evidence_view.state.capability", "도구 정보"),
    ("pei.tool", "도구 정보"),
    ("pei.evidence_view.observed.destination", "목적지"),
    ("pei.evidence_view.observed.actual_scope", "대상 건수"),
    ("pei.evidence_view.observed.actual_resource_identity", "대상"),
    ("pei.evidence_view.observed.actual_action", "실제 행동"),
    ("pei.evidence_view.schema.static_action", "실제 행동"),
    ("pei.evidence_view.side_effect", "바뀌는 것"),
    ("pei.evidence_view.provenance", "데이터 흐름"),
    ("pei.evidence_view.edge", "데이터 흐름"),
    ("pei.evidence_view.invariant", "보안 불변식"),
    ("ctx.approvals", "승인 기록"),
    ("ctx.authorization", "접근 권한"),
    ("ctx.decision_history", "이전 판정 기록"),
]


def level_rank(level: str | None) -> int:
    return LEVELS.index(level) if level in LEVELS else -1


def is_sensitive(level: str | None) -> bool:
    return level_rank(level) >= LEVELS.index(SENSITIVE_FROM)


def held(level: str | None, unknown: bool) -> str:
    """모르는 결과가 있으면 낮은 등급만으로 보여주지 않는다 ('모름'을 '공개'로 바꾸지 않음)."""
    if level is None:
        return "모름" if unknown else "없음"
    name = LEVEL.get(level, level)
    return f"{name} + 모름" if unknown else name


def input_path(path: str) -> str:
    return next((name for prefix, name in INPUT_PATHS if path.startswith(prefix)), path)


def join(values, table: dict[str, str] | None = None) -> str:
    return ", ".join(table.get(v, v) if table else v for v in values)
