#!/usr/bin/env python3
"""Decision Engine 프로토타입 진입점 (API v0.1 D1에 해당하는 처리).

    python engine.py --input request.json [--enterprise data/enterprise.sample.json] [--allow-legacy]

실패는 두 종류로 나눈다.

  평가 불가 → error 응답 (decision 없음, API v0.1 §13)
    Policy를 이 요청에 적용하지 못한 경우. 입력 형식 오류, schema_version 불일치,
    digest 불일치, Policy Bundle 없음, Rule이 쓰는 설정의 LOAD_FAILED, OPA 장애·시간 초과.
    실행 차단은 호출 측(Guard)이 fail-closed로 한다. Decision Engine이 DENY를 지어내지 않는다.

  평가 문제 → Decision DENY (원본 Policy 공통 5절)
    Policy를 적용했지만 결과를 믿을 수 없는 경우. 선정 0개, Rule ERROR,
    Rule 결과 누락·형식 오류. resolver/resolve.py가 처리한다.

  설정 LOAD_FAILED를 평가 불가로 두는 이유 (ADR-021 개정): 설정 서버 장애를 정책 위반(DENY)처럼
  보이게 하지 않고, 호출 측이 재시도 가능한 장애로 다루게 하기 위함. 실행을 막는 점은 같다.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from adapter import config, digest
from audit.history import DecisionHistory
from adapter.pei import InvalidEvaluationInput, parse_request
from resolver import response
from resolver.resolve import resolve

ROOT = Path(__file__).resolve().parent
POLICY_DIR = ROOT / "policy"
CORE_BUNDLE = ROOT / "data" / "core-0.1.0.json"
QUERY = "data.ctrlai.main.output"


class EvaluationUnavailable(RuntimeError):
    """평가 불가. code는 API v0.1 §13 Error Code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def run_opa(rego_input: dict[str, Any], policy_data: dict[str, Any],
            opa_bin: str = "opa", timeout: float = 10.0) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(policy_data, f)
        data_path = f.name
    try:
        proc = subprocess.run(
            [opa_bin, "eval", "--format", "json", "--stdin-input",
             "-d", str(POLICY_DIR), "-d", data_path, QUERY],
            input=json.dumps(rego_input), capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise EvaluationUnavailable("DECISION_TIMEOUT", f"OPA 시간 초과 ({timeout}s)") from e
    except OSError as e:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 실행 실패: {e}") from e
    finally:
        Path(data_path).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 오류: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout)["result"][0]["expressions"][0]["value"]
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        # 결과가 비면 진입점 규칙이 정의되지 않은 것 (Policy 코드 오류)
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 결과 형식 오류: {e}") from e


def load_policy(enterprise: dict[str, Any] | None, core: dict[str, Any] | None) -> dict[str, Any]:
    try:
        merged = config.merge(core or config.load(CORE_BUNDLE), enterprise)
    except (OSError, ValueError, KeyError) as e:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"Policy 로드 실패: {e}") from e
    if not merged["policy"].get("bundle_version"):
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", "Core Policy Bundle 없음")
    return merged


def check_selection(output: dict[str, Any]) -> None:
    """선정 오류(설정 LOAD_FAILED, Bundle 없음)는 평가 불가로 올린다.

    selection.rego는 등록된 Rule이 쓰는 설정만 검사한다. 어떤 Rule도 쓰지 않는 설정의 실패는 무시된다.
    """
    errors = (output.get("selection") or {}).get("errors") or []
    if errors:
        detail = ", ".join(sorted({e.get("setting") or e.get("code", "?") for e in errors}))
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"Policy 설정 로드 실패: {detail}")


def session_of(request, body: Any) -> str | None:
    """D1은 policy_evaluation_input.session_id. legacy는 요청 최상위 session_id(선택)."""
    return request.pei.get("session_id") or (body.get("session_id") if isinstance(body, dict) else None)


def decide(body: Any, enterprise: dict[str, Any] | None = None, *,
           core: dict[str, Any] | None = None, ctx: dict[str, Any] | None = None,
           history: DecisionHistory | None = None,
           allow_legacy: bool = False, verify_digest: bool = False) -> dict[str, Any]:
    """D1 Request 하나를 처리해 API 응답(성공 또는 error)을 돌려준다.

    history: 세션별 Decision 기록 (TRJ-070). None이면 이전 기록 없는 요청으로 평가하고 기록하지 않는다.
             운영에서는 항상 넘겨야 한다. 빠뜨리면 TRJ-070이 반복을 보지 못한다.
    allow_legacy: ARSF fields[] 형식 허용. 기본은 거부: legacy는 식별자·schema_version이 없어
             요청을 추적·검증할 수 없다. 테스트·trace 도구에서만 켠다.
    verify_digest: digest 직렬화 규칙 합의 전까지 False (adapter/digest.py).
    ctx.evaluated_at: 평가 시각 (RFC3339). 없으면 지금 시각을 넣는다. 승인 만료 비교(AUTH-HB-080)에 쓰며,
             같은 값으로 다시 평가하면 같은 결과가 나온다.
    """
    ids: dict[str, Any] = {}
    if isinstance(body, dict):
        ids["request_id"] = body.get("request_id")
        ids["evaluation_id"] = (body.get("policy_evaluation_input") or {}).get("evaluation_id")
    try:
        request = parse_request(body, allow_legacy=allow_legacy)
        if verify_digest and request.input_format == "D1":
            if not request.evaluation_digest:
                raise InvalidEvaluationInput("evaluation_digest 없음")
            if not digest.matches(body["policy_evaluation_input"], request.evaluation_digest):
                raise InvalidEvaluationInput("evaluation_digest 불일치", code="EVALUATION_DIGEST_MISMATCH")
        policy_data = load_policy(enterprise, core)
        full_ctx = dict(ctx or {})
        full_ctx.setdefault("evaluated_at", response._now())
        session_id = session_of(request, body)
        if history is not None:
            full_ctx["decision_history"] = history.lookup(session_id)
        output = run_opa(request.rego_input(full_ctx), policy_data)
        check_selection(output)
    except InvalidEvaluationInput as e:
        return response.error(e.code, str(e), **ids)
    except EvaluationUnavailable as e:
        return response.error(e.code, str(e), **ids)
    result = response.success(request, resolve(output))
    if history is not None:
        history.record(session_id, request.pei, result)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--enterprise", type=Path)
    ap.add_argument("--allow-legacy", action="store_true", help="legacy fields[] 형식 허용 (테스트용)")
    args = ap.parse_args()
    body = json.loads(args.input.read_text())
    enterprise = config.load(args.enterprise) if args.enterprise else None
    out = decide(body, enterprise, allow_legacy=args.allow_legacy)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
