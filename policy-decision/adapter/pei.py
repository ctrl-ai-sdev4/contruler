"""D1 Request를 검증하고 Rego input으로 바꾼다.

내부 기준은 API v0.1 D1 형식 하나다. 형식 차이는 이 파일에만 둔다.

받는 형식 두 가지:
  1. D1 (API v0.1 §12.1)
       {"request_id", "policy_evaluation_input": {"schema_version", "evaluation_id", ...,
        "tool": {"origin"?, "mcp_server_id", "tool_name"}, "evidence_view": {<영역>: {<필드>: {...}}}, ...},
        "integrity": {"evaluation_digest"}}
  2. legacy: 현재 ARSF 출력 (테스트 단계)
       {"tool", "server", "policy_evaluation_input": {"fields": [{"field": "observed.destination", ...}]}}
     D1 형식으로 바꾸고 식별자는 null로 둔다. allow_legacy=False면 거부한다.

형식이 잘못되면 InvalidEvaluationInput. 이것은 "평가 불가"이며 Decision을 만들지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SUPPORTED_SCHEMA_VERSIONS = ("1.0", "1.1")
# Evidence Contract의 state. subject/ctx의 VERIFIED와 혼동하지 않는다.
EVIDENCE_STATES = ("OBSERVED", "ASSERTED", "ASSUMED", "INFERRED",
                   "BELOW_THRESHOLD", "DEFERRED", "NO_EVIDENCE")

# evidence_view 영역 8개 (API v0.1 §10, ARSF 구현과 이름 같음)
AREAS = ("observed", "schema", "side_effect", "containment",
         "edge", "invariant", "provenance", "state")

# API v0.1 §12.1 Request Field의 필수 항목 (D1 형식에만 적용)
REQUIRED_PEI_KEYS = ("schema_version", "evaluation_id", "session_id", "call_id",
                     "tool", "static_profile_ref", "evidence_view", "authorization", "reach")

# truncated: state.trajectory 앞부분을 ARSF가 잘라 보냄 (pei-1.1 schema). Rule이 잘린 부분을 모름으로 본다
_FIELD_KEYS = ("value", "state", "source", "why", "read", "truncated")

# tool.origin (Adapter 요청과 같은 값). 내장 Tool은 서버 자리를 예약어로 채운다 (_tool)
TOOL_ORIGINS = ("mcp", "built_in")
BUILTIN_SERVER = "builtin"


class InvalidEvaluationInput(ValueError):
    """요청 형식 오류. code는 API v0.1 §13 Error Code."""

    def __init__(self, message: str, code: str = "INVALID_EVALUATION_INPUT"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DecisionRequest:
    request_id: str | None
    evaluation_id: str | None
    evaluation_digest: str | None
    input_format: str            # "D1" | "LEGACY"
    pei: dict[str, Any]          # D1 형식 policy_evaluation_input (검증·정규화 후)

    def rego_input(self, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"pei": self.pei, "ctx": ctx or {}}


def _check_field(area: str, name: str, f: Any) -> dict[str, Any]:
    if not isinstance(f, dict) or "state" not in f:
        raise InvalidEvaluationInput(f"evidence_view.{area}.{name}: value/state 형식 아님")
    if f["state"] not in EVIDENCE_STATES:
        raise InvalidEvaluationInput(f"evidence_view.{area}.{name}: 알 수 없는 state")
    return {k: f[k] for k in _FIELD_KEYS if k in f}


def _check_evidence_view(view: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(view, dict):
        raise InvalidEvaluationInput("evidence_view가 객체가 아님")
    unknown = set(view) - set(AREAS)
    if unknown:
        raise InvalidEvaluationInput(f"알 수 없는 evidence_view 영역: {sorted(unknown)}")
    out: dict[str, dict[str, Any]] = {area: {} for area in AREAS}
    for area, fields in view.items():
        if not isinstance(fields, dict):
            raise InvalidEvaluationInput(f"evidence_view.{area}가 객체가 아님")
        for name, f in fields.items():
            out[area][name] = _check_field(area, name, f)
    return out


def _name(value: Any, path: str) -> str:
    # "/"는 Tool 참조("<서버>/<Tool>")의 구분자라 이름 안에 있으면 참조가 모호해진다.
    if not isinstance(value, str) or not value or "/" in value:
        raise InvalidEvaluationInput(f"{path}: 비어 있지 않은 문자열이어야 하고 '/'를 포함할 수 없음")
    return value


def _tool(tool: Any) -> dict[str, Any]:
    """Tool 식별 정규화 (PROPOSED: built-in Tool 지원).

    origin "mcp"(생략 시 기본): mcp_server_id 필수. 예약어 BUILTIN_SERVER는 쓸 수 없다.
    origin "built_in": Host 내장 Tool (예: terminal). 서버가 없으므로 mcp_server_id는 없거나 null.
      내부에서는 mcp_server_id를 BUILTIN_SERVER로 채워 Rule이 "builtin/<tool_name>"으로 비교한다.
      MCP 서버가 같은 이름을 쓸 수 없으므로 MCP Tool이 built-in 정책(허용 목록 등)에 섞이지 않는다.
    """
    if not isinstance(tool, dict):
        raise InvalidEvaluationInput("tool이 객체가 아님")
    origin = tool.get("origin", "mcp")
    if origin not in TOOL_ORIGINS:
        raise InvalidEvaluationInput(f"tool.origin은 {list(TOOL_ORIGINS)} 중 하나: {origin!r}")
    tool_name = _name(tool.get("tool_name"), "tool.tool_name")
    if origin == "built_in":
        if tool.get("mcp_server_id") is not None:
            raise InvalidEvaluationInput("built_in Tool에는 mcp_server_id를 넣지 않음")
        server = BUILTIN_SERVER
    else:
        server = _name(tool.get("mcp_server_id"), "tool.mcp_server_id")
        if server == BUILTIN_SERVER:
            raise InvalidEvaluationInput(f"mcp_server_id {BUILTIN_SERVER!r}는 built-in Tool 예약어")
    # Tool 식별은 Host가 가로챈 요청에서 온 사실이다 (ARSF 추론 아님).
    return {"origin": origin, "mcp_server_id": server, "tool_name": tool_name,
            "state": "OBSERVED", "source": "HOST"}


def _from_d1(body: dict[str, Any]) -> DecisionRequest:
    pei = body["policy_evaluation_input"]
    missing = [k for k in REQUIRED_PEI_KEYS if k not in pei]
    if not body.get("request_id"):
        missing.insert(0, "request_id")
    if missing:
        raise InvalidEvaluationInput(f"필수 필드 없음: {missing}")
    for key, value in [("request_id", body["request_id"]),
                       *((key, pei[key]) for key in ("evaluation_id", "session_id", "call_id"))]:
        if not isinstance(value, str) or not value.strip():
            raise InvalidEvaluationInput(f"{key}: 비어 있지 않은 문자열이어야 함")
    integrity = body.get("integrity", {})
    if not isinstance(integrity, dict):
        raise InvalidEvaluationInput("integrity는 객체여야 함")
    evaluation_digest = integrity.get("evaluation_digest")
    if evaluation_digest is not None and (not isinstance(evaluation_digest, str) or not evaluation_digest.strip()):
        raise InvalidEvaluationInput("evaluation_digest는 비어 있지 않은 문자열이어야 함")
    if pei["schema_version"] not in SUPPORTED_SCHEMA_VERSIONS:
        raise InvalidEvaluationInput(
            f"지원하지 않는 schema_version: {pei['schema_version']!r}",
            code="EVALUATION_VERSION_MISMATCH")
    normalized = dict(pei)
    if "identity" in pei:
        from .owner_identity import validate_identity
        try:
            normalized["identity"] = validate_identity(pei["identity"])
        except (ValueError, UnicodeError):
            raise InvalidEvaluationInput("identity 형식 오류") from None
    normalized["tool"] = _tool(pei["tool"])
    normalized["evidence_view"] = _check_evidence_view(pei["evidence_view"])
    return DecisionRequest(
        request_id=body["request_id"],
        evaluation_id=pei["evaluation_id"],
        evaluation_digest=evaluation_digest,
        input_format="D1",
        pei=normalized,
    )


def _from_legacy(body: dict[str, Any]) -> DecisionRequest:
    fields = body["policy_evaluation_input"]["fields"]
    if not isinstance(fields, list):
        raise InvalidEvaluationInput("fields가 목록이 아님")
    view: dict[str, dict[str, Any]] = {area: {} for area in AREAS}
    for f in fields:
        path = f.get("field") if isinstance(f, dict) else None
        if not isinstance(path, str) or "." not in path:
            raise InvalidEvaluationInput(f"field path 형식 오류: {path!r}")
        area, name = path.split(".", 1)
        if area not in view:
            raise InvalidEvaluationInput(f"알 수 없는 evidence_view 영역: {area!r}")
        view[area][name] = _check_field(area, name, f)
    pei = {
        "schema_version": None, "evaluation_id": None, "session_id": None, "call_id": None,
        "trajectory_index": body.get("index"),
        "tool": _tool({"mcp_server_id": body.get("server"), "tool_name": body.get("tool")}),
        "static_profile_ref": None, "evidence_view": view,
        "authorization": None, "reach": None,
    }
    return DecisionRequest(request_id=body.get("request_id"), evaluation_id=None,
                           evaluation_digest=None, input_format="LEGACY", pei=pei)


def parse_request(body: Any, *, allow_legacy: bool) -> DecisionRequest:
    if not isinstance(body, dict) or not isinstance(body.get("policy_evaluation_input"), dict):
        raise InvalidEvaluationInput("policy_evaluation_input 없음")
    pei = body["policy_evaluation_input"]
    if "evidence_view" in pei:
        return _from_d1(body)
    if "fields" in pei:
        if not allow_legacy:
            raise InvalidEvaluationInput("legacy fields[] 형식은 허용되지 않음 (allow_legacy=False)")
        return _from_legacy(body)
    raise InvalidEvaluationInput("evidence_view도 fields도 없음")
