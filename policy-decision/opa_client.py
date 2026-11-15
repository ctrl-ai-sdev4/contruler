"""OPA 호출 (ADR-023).

기본은 `opa eval` CLI. opa_bin이 HTTP(S) 주소면 별도 OPA 서버를 사용한다.
실패는 모두 EvaluationUnavailable(평가 불가)로 올린다. Decision을 지어내지 않는다.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import opa_http
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
POLICY_DIR = ROOT / "policy"
MAIN_QUERY = "data.ctrlai.main.output"
SELECTION_ERRORS_QUERY = "data.ctrlai.selection.errors"


class EvaluationUnavailable(RuntimeError):
    """평가 불가. code는 API v0.1 §13 Error Code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


PolicyData = dict[str, Any] | Path


def write_data(policy_data: dict[str, Any]) -> Path:
    """결합된 Policy 설정을 OPA data 파일로 쓴다. 설정이 바뀌지 않는 동안 재사용한다."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(policy_data, f)
    return Path(f.name)


def evaluate(query: str, rego_input: dict[str, Any], policy_data: PolicyData,
             opa_bin: str = "opa", timeout: float = 10.0) -> Any:
    """query 하나를 평가해 첫 결과 값을 돌려준다. policy_data는 dict 또는 write_data()가 만든 파일."""
    if opa_bin.startswith(("http://", "https://")):
        import opa_http
        try:
            return opa_http.evaluate(opa_bin, query, rego_input, policy_data, timeout=timeout)
        except opa_http.HttpFailure as exc:
            code = "DECISION_TIMEOUT" if exc.timeout else "DECISION_SERVICE_UNAVAILABLE"
            raise EvaluationUnavailable(code, str(exc)) from exc
    owned = isinstance(policy_data, dict)          # dict면 이 호출만을 위한 임시 파일
    data_path = write_data(policy_data) if owned else Path(policy_data)
    try:
        proc = subprocess.run(
            [opa_bin, "eval", "--format", "json", "--stdin-input",
             "-d", str(POLICY_DIR), "-d", str(data_path), query],
            input=json.dumps(rego_input), capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise EvaluationUnavailable("DECISION_TIMEOUT", f"OPA 시간 초과 ({timeout}s)") from e
    except OSError as e:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 실행 실패: {e}") from e
    finally:
        if owned:
            data_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 오류: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout)["result"][0]["expressions"][0]["value"]
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        # 결과가 비면 진입점 규칙이 정의되지 않은 것 (Policy 코드 오류)
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 결과 형식 오류: {e}") from e


def run_opa(rego_input: dict[str, Any], policy_data: PolicyData,
            opa_bin: str = "opa", timeout: float = 10.0) -> dict[str, Any]:
    """Rule 평가 진입점 (data.ctrlai.main.output)."""
    return evaluate(MAIN_QUERY, rego_input, policy_data, opa_bin, timeout)


def selection_errors(policy_data: PolicyData, opa_bin: str = "opa",
                     timeout: float = 10.0) -> list[dict[str, Any]]:
    """선정 오류(Bundle 없음, 등록 Rule이 쓰는 설정의 LOAD_FAILED). 입력과 무관하므로 빈 입력으로 평가한다."""
    if opa_bin.startswith(("http://", "https://")):
        import opa_http
        try:
            opa_http.verify_rules(opa_bin, POLICY_DIR, timeout=timeout)
        except opa_http.HttpFailure as exc:
            raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", str(exc)) from exc
    value = evaluate(SELECTION_ERRORS_QUERY, {}, policy_data, opa_bin, timeout)
    if not isinstance(value, list):
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", "OPA selection result is not an array")
    return value


def version(opa_bin: str = "opa", timeout: float = 5.0) -> str:
    if opa_bin.startswith(("http://", "https://")):
        import opa_http
        try:
            status = opa_http.health(opa_bin, timeout=timeout)
            opa_http.verify_rules(opa_bin, POLICY_DIR, timeout=timeout)
            return status
        except opa_http.HttpFailure as exc:
            raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", str(exc)) from exc
    try:
        proc = subprocess.run([opa_bin, "version"], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 실행 실패: {e}") from e
    if proc.returncode != 0:
        raise EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", f"OPA 오류: {proc.stderr.strip()}")
    return proc.stdout.splitlines()[0] if proc.stdout else ""
