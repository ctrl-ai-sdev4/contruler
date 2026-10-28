"""ARSF 고정 파일(D1 v1.1 요청 본문) 읽기·수정 도우미.

고정 파일은 tools/capture_arsf.py가 만든다. step 하나가 Decision Engine이 운영에서 받는 D1 본문이다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "arsf"


def load_steps(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text())["steps"]


def step(name: str, index: int) -> dict:
    return copy.deepcopy(load_steps(name)[index])


def extra(name: str) -> dict:
    return copy.deepcopy(json.loads((FIXTURES / "extra_calls.json").read_text())[name])


def field(body: dict, path: str) -> dict:
    """evidence_view의 "영역.이름" 필드 (body 안의 dict 그대로). 없으면 NO_EVIDENCE로 만든다."""
    area, name = path.split(".", 1)
    view = body["policy_evaluation_input"]["evidence_view"]
    return view.setdefault(area, {}).setdefault(name, {"value": None, "state": "NO_EVIDENCE"})


def set_session(body: dict, session_id: str) -> dict:
    out = copy.deepcopy(body)
    out["policy_evaluation_input"]["session_id"] = session_id
    return out


def with_subject(body: dict, domain: str) -> dict:
    """Host가 인증한 사용자 도메인. D1 1.1은 ctx.subject가 아니라 pei.subject만 본다 (lib/destination.rego)."""
    out = copy.deepcopy(body)
    out["policy_evaluation_input"]["subject"] = {"state": "VERIFIED", "source": "HOST", "domain": domain}
    return out


def to_legacy(body: dict) -> dict:
    """D1 본문을 예전 ARSF legacy 형식(fields[])으로 되돌린다. legacy 경로 자체를 시험할 때만 쓴다."""
    pei = body["policy_evaluation_input"]
    fields = [{"field": f"{area}.{name}", **copy.deepcopy(f)}
              for area, names in pei["evidence_view"].items() for name, f in names.items()]
    return {"index": pei.get("trajectory_index"), "tool": pei["tool"]["tool_name"],
            "server": pei["tool"]["mcp_server_id"], "policy_evaluation_input": {"fields": fields}}
