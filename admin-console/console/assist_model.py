"""정책 도우미의 모델 호출 (Bedrock Converse). boto3는 이 파일에서만, 호출할 때만 불러온다.

모델 출력은 믿지 않는다: 여기서는 JSON 객체인지까지만 보고, 내용 확인은 assist.py가 한다.
"""
from __future__ import annotations

import json
import os
from typing import Any


class ModelError(Exception):
    """모델을 부르지 못했거나 답을 JSON 객체로 읽지 못함. 화면은 이것 하나만 잡는다."""


def enabled() -> bool:
    return bool(os.environ.get("CONSOLE_ASSIST_MODEL", "").strip())


def parse(text: str) -> dict[str, Any]:
    """답 글 → JSON 객체. 앞뒤 코드 펜스(```json … ```)는 벗긴다."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit("```", 1)[0]
    try:
        out = json.loads(s)
    except ValueError:
        raise ModelError("답이 JSON이 아님") from None
    if not isinstance(out, dict):
        raise ModelError("답이 JSON 객체가 아님")
    return out


def ask(system: str, user: dict[str, Any]) -> dict[str, Any]:
    """Converse 1회. 리전 · 자격 증명은 boto3 기본 경로 (환경 변수 · AWS 프로필)."""
    try:
        import boto3
        from botocore.config import Config
        client = boto3.client("bedrock-runtime", config=Config(read_timeout=30, retries={"max_attempts": 2}))
        r = client.converse(modelId=os.environ["CONSOLE_ASSIST_MODEL"].strip(),
                            system=[{"text": system}],
                            messages=[{"role": "user", "content": [{"text": json.dumps(user, ensure_ascii=False, default=str)}]}],
                            inferenceConfig={"maxTokens": 4000, "temperature": 0})
        content = r["output"]["message"]["content"]
    except Exception as exc:   # 라이브러리 없음, 자격 증명 · 권한 · 한도 · 시간 초과, 응답 모양 — 전부 '지금은 못 함'
        raise ModelError(type(exc).__name__) from None
    return parse(next((b["text"] for b in content if "text" in b), ""))


SUMMARY = """You help a company admin understand how their AI agents are actually used.

Input: JSON fact tables counted from the agents' tool-call decision records. Every table line has an "id" (T1, D2, R3 ...).
- T: tools (work = calls that ran, stopped = calls that were held, actions, max_count)
- D: destination domains (sent, stopped, approved / rejected by employees, users = employees who approved)
- M: held data level x destination class, A: approval requirements, P: access changes, R: rules that held calls, S: settings state

Task: describe the company's real work in 3 to 6 short sentences, in easy Korean, ending in the polite "~해요" style.
Rules:
- Every sentence must cite the table line ids it is based on in "evidence". Use only ids that exist in the input.
- Do not state any fact, number, tool, or domain that is not in the tables. Do not guess employees' intent.
- Do not write numbers yourself; the screen shows the counts from the cited lines.
- Output only this JSON, nothing else:
{"summary": [{"text": "...", "evidence": ["T1", "T2"]}]}"""
