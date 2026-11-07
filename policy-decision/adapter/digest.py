"""evaluation_digest 검증 (API v0.1 §20).

PROPOSED: 직렬화 규칙이 ARSF와 아직 합의되지 않았다. 아래는 임시 규칙이며
engine.decide(verify_digest=True)일 때만 쓴다. 합의 전에 켜면 정상 요청도 불일치로 거부될 수 있다.

임시 규칙: policy_evaluation_input을 키 정렬, 공백 없는 JSON(UTF-8)으로 직렬화 → SHA-256.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def compute(pei: dict[str, Any]) -> str:
    # NaN·Infinity는 JSON이 아니다. 받으면 OPA에서 비교가 깨져 한도 DENY가 약해진다 (ValueError → 400)
    canonical = json.dumps(pei, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def matches(pei: dict[str, Any], digest: str) -> bool:
    return compute(pei) == digest
