"""값 → 한국어 이름표. 우리가 정한 닫힌 목록만 번역한다 (도구 이름·도메인·대상 ID는 원문 그대로).
목록에 없는 값은 원래 값을 그대로 돌려준다."""

from __future__ import annotations

import json
from datetime import date, timedelta

from console.policy_check import CORE   # Core 파일 경로는 policy_check 한 곳에서만 정한다

# 민감도 순서는 Core 설정을 따른다 (PD 판정과 같은 기준)
LEVELS: list[str] = json.loads(CORE.read_text())["policy"]["data_movement_controls"]["value"]["levels"]
SENSITIVE_FROM = "CONFIDENTIAL"   # "기밀 이상" (설계 문서 3절)

DECISION = {"ALLOW": "허용", "DENY": "차단", "ESCALATE": "승인 요청", "TRANSFORM": "변환"}
# 멈춘 판정의 실제 결과 (store.stop_outcome). 순서 = 화면에 나오는 순서
OUTCOME_WORDS = (("not_run", "실행 안 됨"), ("approved_run", "승인 후 실행"), ("unapproved_run", "승인 기록 없이 실행"),
                 ("denied_run", "차단됐는데 실행"), ("unknown", "결과 모름"))
# Overview '지금 확인할 것' 카드 (review.CHECK_KINDS 순서 = 급한 순). 알약 색 = 그 호출이 받은 판정 색
CHECK_CARDS = {"out_of_control": ("통제 밖 실행", "esc", "건", "멈췄는데 실행된 호출", "승인 기록과 실행 기록 대조"),
               "sensitive_sent": ("기밀 포함 외부 요청", "esc", "건", "기밀 정보가 포함된 채 외부로 실제 나간 요청", "나간 내용과 받는 곳 확인"),
               "repeat": ("반복 시도", "deny", "세션", "차단 뒤 같은 곳으로 다시 시도", "반복한 세션 확인"),
               "judge_failed": ("판단 실패", "none", "건", "판단을 받지 못해 실행하지 않은 호출", "판단 서비스 상태·오류 확인")}
# 실행 기록을 안 받는 모드(파일)의 말: '실제 나감'을 모르니 허용된 시도까지만 (11-07 Codex 검토)
CHECK_UNTRACKED = {"sensitive_sent": "기밀 정보가 포함된 채 외부로 나가려 해 허용된 요청"}
LEVEL = {"PUBLIC": "공개", "INTERNAL": "사내", "CONFIDENTIAL": "기밀", "SENSITIVE": "민감",
         "RESTRICTED": "제한", "CRITICAL": "최고 기밀"}
# EV 데이터 종류 (execution-evaluation/config/taxonomy/data.json). 없는 종류는 코드 그대로
DATA_CATEGORY = {"CREDENTIAL": "인증 정보", "FINANCIAL": "금융", "SECURITY": "보안", "PERSONAL": "개인정보",
                 "BUSINESS": "업무", "TECHNICAL": "기술", "AI_DATA": "AI 데이터", "COMMUNICATION": "통신 내용",
                 "HEALTH": "건강", "LEGAL": "법무"}
METHOD = {"AUTH": "단일 호출 검사", "TRJ": "세션 흐름 분석", "INV": "필수 보안 조건", "UNC": "근거 부족"}   # 규칙 종류 (개요·판정 목록)
DEST_CLASS = {"INTERNAL": "사내", "TRUSTED_EXTERNAL": "등록된 외부", "EXTERNAL": "외부", "UNKNOWN": "모름"}
# 실제 실행 (runtime_status.execution). None = 결과가 아직 안 옴 — 실행 결과를 확인하지 못함과 다르다
EXECUTION = {"EXECUTED": "실행됨", "NOT_EXECUTED": "실행 안 됨", "EXECUTION_UNKNOWN": "실행 결과를 확인하지 못함", None: "결과 미보고"}
ACTION = {"DISCOVER": "검색", "READ": "읽기", "PROCESS": "처리", "CREATE": "생성", "UPDATE": "수정",
          "COMMUNICATE": "보내기", "TRANSFER": "전송", "AUTHENTICATE": "인증", "SHARE": "공유",
          "EXECUTE": "실행", "DELETE": "삭제"}

# 정책 설정 키 → 이름 (Policy 설정 항목)
SETTING = {
    "tool_policy": "도구 허용·금지",
    "operation_policy": "행동 허용·금지",
    "resource_policy": "접근 금지 폴더 · 파일",
    "limits": "처리 건수 한도",
    "destination_policy": "외부 전송 경계",   # Figma 문구
    "privilege_policy": "권한 변경",
    "approval_requirements": "승인이 필요한 작업",
    "secret_policy": "비밀정보 외부 전송",
    "invariant_response": "필수 보안 조건 대응",
    "data_movement_controls": "데이터 이동 통제",
    "external_content_controls": "외부 내용 기반 변경",
    "irreversible_change_controls": "되돌릴 수 없는 변경",
    "retry_controls": "재시도 통제",
    "required_evidence": "필수 근거",
    "high_impact_definition": "고영향 작업 정의",
}

# 설정 키 → 그 설정이 없으면 동작하지 않는 규칙. PD policy/registry.rego의 필수 settings와 같다 (optional 제외).
# 어긋나면 tests/test_reports.py가 알려 준다
SETTING_RULES = {
    "tool_policy": ("AUTH-HB-010",),
    "operation_policy": ("AUTH-HB-020",),
    "resource_policy": ("AUTH-HB-030",),
    "limits": ("AUTH-HB-040", "TRJ-060"),
    "destination_policy": ("AUTH-HB-050", "AUTH-HB-090", "TRJ-010", "TRJ-030", "TRJ-080", "UNC-ES-010"),
    "privilege_policy": ("AUTH-HB-060",),
    "approval_requirements": ("AUTH-HB-080",),
    "secret_policy": ("AUTH-HB-090",),
    "invariant_response": ("INV-010", "INV-020"),
    "data_movement_controls": ("TRJ-010", "TRJ-080"),
    "external_content_controls": ("TRJ-020",),
    "irreversible_change_controls": ("TRJ-050",),
    "retry_controls": ("TRJ-070", "UNC-ES-020"),
    "required_evidence": ("UNC-ES-010",),
    "high_impact_definition": ("UNC-ES-010",),
}

# 회사가 정해야 생기는 금지선 = 걸리면 차단(DENY)인 규칙의 설정 (PD policy/rules/auth/hb_010~050 첫 줄 '후보: DENY').
# 권한 변경(HB-060)·비밀정보(HB-090)는 승인 요청이라 넣지 않는다. Core에는 차단 값이 없다 (Policy '지금 적용 중' 카드)
BLOCK_SETTINGS = ("tool_policy", "operation_policy", "resource_policy", "limits", "destination_policy")
# 그 규칙들. '승인 요청' 칸(기본 보호)에서는 뺀다 — 금지 자원·목적지는 Core에 설정은 있지만 목록이 비어 아무것도 안 잡는다
BLOCK_RULES = ("AUTH-HB-010", "AUTH-HB-020", "AUTH-HB-030", "AUTH-HB-040", "AUTH-HB-050")

# 규칙 ID → 이름 (Decisions 일치한 규칙·규칙 필터). 무엇을 막는지만 말하고 판단 조건은 쓰지 않는다
RULE = {
    "AUTH-HB-010": "허용 도구 제한",
    "AUTH-HB-020": "행동 유형 제한",
    "AUTH-HB-030": "폴더 · 파일 접근 제한",
    "AUTH-HB-040": "처리 건수 제한",
    "AUTH-HB-050": "외부 전송 경계",
    "AUTH-HB-060": "권한 확대 통제",
    "AUTH-HB-080": "승인 필요 작업",
    "AUTH-HB-090": "비밀정보 반출 통제",
    "INV-010": "필수 보안 조건 위반",
    "INV-020": "필수 보안 조건 확인 불가",
    "TRJ-010": "가진 데이터의 외부 전송",
    "TRJ-020": "외부 내용으로 실행·변경",
    "TRJ-030": "앞서 연 권한의 사용",
    "TRJ-050": "되돌릴 수 없는 변경",
    "TRJ-060": "누적 실행 한도",
    "TRJ-070": "차단 후 반복 시도",
    "TRJ-080": "새 외부 목적지로 보유 데이터 첫 전송",
    "UNC-ES-010": "고영향 작업의 근거 부족",
    "UNC-ES-020": "실행 결과 모르는 채 재시도",
}

# 규칙 ID → 그 규칙을 조정하는 설정 키 (규칙 상태 '조정하는 설정 보기'). SETTING_RULES를 뒤집은 것
RULE_SETTINGS = {rid: tuple(k for k, rs in SETTING_RULES.items() if rid in rs) for rid in RULE}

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
    ("pei.evidence_view.invariant", "필수 보안 조건"),
    ("ctx.approvals", "승인 기록"),
    ("ctx.authorization", "접근 권한"),
    ("ctx.decision_history", "이전 판정 기록"),
    ("policy.", "정책 설정"),
]
# 판단 근거 줄 (11-29): PD decisive_inputs의 policy.<이름>. 없는 이름 = '정책 설정'
POLICY = {"destination_policy": "목적지 정책", "operation_policy": "작업 정책", "approval_requirements": "승인 필요 작업 설정",
          "high_impact_definition": "고영향 기준", "required_evidence": "필수 근거 설정", "irreversible_change_controls": "되돌릴 수 없는 변경 설정"}
# EV 필수 보안 조건 (execution-evaluation/config/policy/invariants.json). PD INV-010 결과 invariant_ids. 없는 ID = 그대로
INVARIANT = {"SEC-INV-01": "데이터 경계", "SEC-INV-02": "허가 없는 권한 확대", "SEC-INV-03": "파괴적 부수효과",
             "SEC-INV-04": "민감 데이터 외부 반출"}


def level_rank(level: str | None) -> int:
    return LEVELS.index(level) if level in LEVELS else -1


def is_sensitive(level: str | None) -> bool:
    return level_rank(level) >= LEVELS.index(SENSITIVE_FROM)


def held(level: str | None, unknown: bool) -> str:
    """모르는 결과가 있으면 낮은 등급만으로 보여주지 않는다 ('모름'을 '공개'로 바꾸지 않음)."""
    if unknown is None:
        return f'{LEVEL.get(level, level)} (일부 미수집)' if level else '미수집'
    if level is None:
        return "모름" if unknown else "없음"
    name = LEVEL.get(level, level)
    return f"{name} (일부 미확인)" if unknown else name


# PD 근거 상태 (decisive_inputs[].state). 모르는 값은 원문 그대로 (리뷰 C4)
EVIDENCE_STATE = {"OBSERVED": "관측됨", "VERIFIED": "검증됨", "ASSERTED": "에이전트 신고", "INFERRED": "추론",
                  "ASSUMED": "추정", "NO_EVIDENCE": "기록 없음", "UNKNOWN": "모름", "NOT_APPLICABLE": "해당 없음"}


def evidence_state(state: str) -> str:
    return EVIDENCE_STATE.get(state, state)


def input_path(path: str) -> str:
    return next((name for prefix, name in INPUT_PATHS if path.startswith(prefix)), path)


def join(values, table: dict[str, str] | None = None) -> str:
    return ", ".join(table.get(v, v) if table else v for v in values)


WEEKDAY = "월화수목금토일"


def day(d: date, today: date) -> str:
    """날짜 구분 줄 이름: 오늘·어제는 이름을 붙이고, 그 밖은 요일."""
    md = f"{d.month}월 {d.day}일"
    if d == today:
        return f"오늘 · {md}"
    if d == today - timedelta(days=1):
        return f"어제 · {md}"
    return f"{md} ({WEEKDAY[d.weekday()]})"
