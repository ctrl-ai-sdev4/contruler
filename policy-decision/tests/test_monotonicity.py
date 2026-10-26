"""근거 하나를 모르게(NO_EVIDENCE·필드 없음·INFERRED) 바꿔도 막히던 호출이 ALLOW가 되지 않는다 (ADR-015, ADR-019).

ARSF 고정 시나리오 × 테스트 프로필 전체를 필드 하나씩 흔든다. 상세 보기와 WEAKER(DENY → ESCALATE 등) 목록은
`python3 tools/monotonicity_check.py`. 1분 가까이 걸린다: 빠르게 돌릴 때는 `pytest -m "not slow"`.
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import monotonicity_check as mono   # noqa: E402

pytestmark = [pytest.mark.opa, pytest.mark.slow]


@pytest.mark.parametrize("profile", mono.PROFILES)
def test_unknown_evidence_never_turns_blocked_call_into_allow(profile):
    with ThreadPoolExecutor(max_workers=8) as pool:
        to_allow = [f for f in mono.check_profile(profile, pool) if f["kind"] == "TO_ALLOW"]
    assert not to_allow, to_allow
