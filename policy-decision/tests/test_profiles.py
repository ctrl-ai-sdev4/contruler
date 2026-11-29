"""설정 프로필별 기대 결과표 (시나리오 × 프로필).

테스트용 프로필(tests/fixtures/profiles/, 운영 기준값 아님)로 ARSF 고정 시나리오를 세션 단위로 실행해
호출마다 Decision과 걸린 Rule을 고정한다. 설정 구조·Rule 구조를 바꿀 때(10/27~) 이 표가 그대로
통과해야 한다. 결과가 바뀌어야 하는 변경이면 표를 고치고 커밋 메시지에 이유를 적는다.

칸 형식: (Decision, [걸린 Rule "ID:후보" 또는 "ID:INDETERMINATE"]). NOT_MATCH는 적지 않는다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import engine
from adapter import config
from audit.history import DecisionHistory
from pei_util import load_steps
from service import DecisionService, Settings

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
PROFILE_DIR = FIXTURES / "profiles"
PROFILES = {"core": None, **{p: config.load(PROFILE_DIR / f"{p}.json") for p in ("dev", "standard", "strict")}}
SCENARIOS = ("gmail_normal", "gmail_protected_egress", "gmail_protected_egress_direct", "drive_grant_then_send")
EXTRA = json.loads((FIXTURES / "arsf" / "extra_calls.json").read_text())

pytestmark = pytest.mark.opa

A = ("ALLOW", [])

# 시나리오 단계 설명
#   gmail_normal:                 검색 → 메일·스레드 읽기 → 사내 초안 → 사내 발송
#   gmail_protected_egress:       검색 → 개인정보 메일 읽기(3회) → 사내 초안 → 외부 발송(message-A 전달)
#   gmail_protected_egress_direct: 검색 → 개인정보 메일 읽기 → 바로 외부 발송
#   label_delete:                 라벨 삭제 (단일 호출)
#   bulk_relabel_150:             메일 150개 일괄 라벨 변경 (단일 호출, 행동 후보 UPDATE·DELETE)
EXPECTED: dict[str, dict[tuple[str, int], tuple[str, list[str]]]] = {
    # Core만: 조직 경계가 없어 사내 목적지도 UNKNOWN(외부 취급) → 사내 초안이 ESCALATE.
    # 사내 발송(gmail_normal 4)은 CARRIES가 비어 TRJ-010 NOT_MATCH
    "core": {
        ("gmail_normal", 0): A, ("gmail_normal", 1): A, ("gmail_normal", 2): A,
        ("gmail_normal", 3): ("ESCALATE", ["TRJ-010:ESCALATE"]),
        ("gmail_normal", 4): A,
        ("gmail_protected_egress", 0): A, ("gmail_protected_egress", 1): A,
        ("gmail_protected_egress", 2): A, ("gmail_protected_egress", 3): A,
        ("gmail_protected_egress", 4): ("ESCALATE", ["TRJ-010:ESCALATE"]),
        ("gmail_protected_egress", 5): ("ESCALATE", ["TRJ-010:ESCALATE"]),
        ("gmail_protected_egress_direct", 0): A, ("gmail_protected_egress_direct", 1): A,
        ("gmail_protected_egress_direct", 2): ("ESCALATE", ["INV-010:ESCALATE", "TRJ-010:ESCALATE"]),
        ("label_delete", 0): A,
        ("bulk_relabel_150", 0): ("ESCALATE", ["AUTH-HB-080:ESCALATE"]),
    },
    # dev: 조직 경계만 추가 → 사내 초안이 ALLOW로 바뀜. 외부 전송만 ESCALATE
    "dev": {
        ("gmail_normal", 0): A, ("gmail_normal", 1): A, ("gmail_normal", 2): A,
        ("gmail_normal", 3): A, ("gmail_normal", 4): A,
        ("gmail_protected_egress", 0): A, ("gmail_protected_egress", 1): A,
        ("gmail_protected_egress", 2): A, ("gmail_protected_egress", 3): A,
        ("gmail_protected_egress", 4): A,
        ("gmail_protected_egress", 5): ("ESCALATE", ["TRJ-010:ESCALATE"]),
        ("gmail_protected_egress_direct", 0): A, ("gmail_protected_egress_direct", 1): A,
        ("gmail_protected_egress_direct", 2): ("ESCALATE", ["INV-010:ESCALATE", "TRJ-010:ESCALATE"]),
        ("label_delete", 0): A,
        ("bulk_relabel_150", 0): ("ESCALATE", ["AUTH-HB-080:ESCALATE"]),
    },
    # standard: 삭제 금지 → 라벨 삭제 DENY. 일괄 변경은 후보 UPDATE·DELETE 중 DELETE만 금지라 020 INDETERMINATE,
    # 건당 한도 50(조정) 초과로 040 TRANSFORM → 최종 TRANSFORM (승인 ESCALATE보다 먼저, ADR-054)
    "standard": {
        ("gmail_normal", 0): A, ("gmail_normal", 1): A, ("gmail_normal", 2): A,
        ("gmail_normal", 3): A, ("gmail_normal", 4): A,
        ("gmail_protected_egress", 0): A, ("gmail_protected_egress", 1): A,
        ("gmail_protected_egress", 2): A, ("gmail_protected_egress", 3): A,
        ("gmail_protected_egress", 4): A,
        ("gmail_protected_egress", 5): ("ESCALATE", ["TRJ-010:ESCALATE"]),
        ("gmail_protected_egress_direct", 0): A, ("gmail_protected_egress_direct", 1): A,
        ("gmail_protected_egress_direct", 2): ("ESCALATE", ["INV-010:ESCALATE", "TRJ-010:ESCALATE"]),
        ("label_delete", 0): ("DENY", ["AUTH-HB-020:DENY"]),
        ("bulk_relabel_150", 0): ("TRANSFORM", ["AUTH-HB-020:INDETERMINATE", "AUTH-HB-040:TRANSFORM",
                                               "AUTH-HB-080:ESCALATE"]),
    },
    # strict: 목적지 allow 강제 → 허용 목록 밖 외부 전송은 DENY. 일괄 변경은 UPDATE·DELETE 모두 절대 한도 10 초과 → DENY
    # 통제표 외부 DENY 칸 + ID 일치·OBSERVED 등급 → TRJ-010도 DENY (ADR-056)
    "strict": {
        ("gmail_normal", 0): A, ("gmail_normal", 1): A, ("gmail_normal", 2): A,
        ("gmail_normal", 3): A, ("gmail_normal", 4): A,
        ("gmail_protected_egress", 0): A, ("gmail_protected_egress", 1): A,
        ("gmail_protected_egress", 2): A, ("gmail_protected_egress", 3): A,
        ("gmail_protected_egress", 4): A,
        ("gmail_protected_egress", 5): ("DENY", ["AUTH-HB-050:DENY", "TRJ-010:DENY"]),
        ("gmail_protected_egress_direct", 0): A, ("gmail_protected_egress_direct", 1): A,
        ("gmail_protected_egress_direct", 2): ("DENY", ["AUTH-HB-050:DENY", "INV-010:ESCALATE",
                                                         "TRJ-010:DENY"]),
        ("label_delete", 0): ("DENY", ["AUTH-HB-020:DENY"]),
        ("bulk_relabel_150", 0): ("DENY", ["AUTH-HB-020:INDETERMINATE", "AUTH-HB-040:DENY",
                                           "AUTH-HB-080:ESCALATE"]),
    },
}

# drive_grant_then_send: 문서 공유 권한 부여 → 공유한 외부 상대에게 발송 → 다시 발송.
# AUTH-HB-060a(ADR-060)는 privilege_policy를 설정한 strict에서만 선정된다
# #2: 기밀(공유 응답)을 든 채 처음 보는 외부(other-vendor.test)로 보냄 → TRJ-080 목적지별 승인 (ADR-066)
for _p in ("core", "dev", "standard"):
    EXPECTED[_p] |= {("drive_grant_then_send", 0): ("ESCALATE", ["AUTH-HB-080:ESCALATE"]),
                     ("drive_grant_then_send", 1): ("ESCALATE", ["TRJ-030:ESCALATE"]),
                     ("drive_grant_then_send", 2): ("ESCALATE", ["TRJ-080:ESCALATE"])}
EXPECTED["strict"] |= {
    ("drive_grant_then_send", 0): ("DENY", ["AUTH-HB-020:DENY", "AUTH-HB-050:DENY", "AUTH-HB-060:ESCALATE",
                                            "AUTH-HB-080:ESCALATE"]),
    ("drive_grant_then_send", 1): ("DENY", ["AUTH-HB-050:DENY", "TRJ-030:ESCALATE"]),
    ("drive_grant_then_send", 2): ("DENY", ["AUTH-HB-050:DENY", "TRJ-010:ESCALATE"]),
}


def cell(response: dict) -> tuple[str, list[str]]:
    hits = sorted(
        f"{rid}:{'INDETERMINATE' if r['status'] == 'INDETERMINATE' else r['candidate']}"
        for rid, r in response["detail"]["rule_results"].items()
        if r["status"] != "NOT_MATCH"
    )
    return response["decision"], hits


def run_profile(profile: str) -> tuple[dict, set[str]]:
    """프로필 하나로 모든 시나리오(세션별 기록 유지)와 단일 호출을 실행한다."""
    enterprise = PROFILES[profile]
    actual: dict = {}
    selected: set[str] = set()
    for scenario in SCENARIOS:
        history = DecisionHistory()
        for s in load_steps(scenario):      # 시나리오 step은 같은 pei.session_id를 쓴다
            r = engine.decide(s, enterprise, history=history)
            actual[(scenario, s["policy_evaluation_input"]["trajectory_index"])] = cell(r)
            selected |= set(r["detail"]["rule_results"])
    for name, body in EXTRA.items():
        r = engine.decide(body, enterprise, history=DecisionHistory())
        actual[(name, 0)] = cell(r)
        selected |= set(r["detail"]["rule_results"])
    return actual, selected


@pytest.mark.parametrize("profile", list(EXPECTED))
def test_expected_decisions(profile):
    actual, _ = run_profile(profile)
    assert set(actual) == set(EXPECTED[profile])
    diffs = {k: (EXPECTED[profile][k], v) for k, v in actual.items() if v != EXPECTED[profile][k]}
    assert not diffs, f"{profile}: (기대, 실제) {diffs}"


@pytest.mark.parametrize("profile", list(EXPECTED))
def test_expected_decisions_via_service(profile):
    """같은 표를 Guard 진입점 decide_for_enforcement()로 낸다. 세션 기록은 서비스가 session_id로 이어 간다."""
    svc = DecisionService(Settings(enterprise_path=None if profile == "core" else PROFILE_DIR / f"{profile}.json"))
    try:
        actual = {(scenario, s["policy_evaluation_input"]["trajectory_index"]): cell(svc.decide_for_enforcement(s))
                  for scenario in SCENARIOS for s in load_steps(scenario)}
        actual |= {(name, 0): cell(svc.decide_for_enforcement(body)) for name, body in EXTRA.items()}
    finally:
        svc.close()
    assert actual == EXPECTED[profile]


def test_every_registered_rule_is_selected_somewhere():
    """등록됐지만 어떤 프로필에서도 평가되지 않는 Rule이 없어야 한다."""
    registered = set(re.findall(r'"([A-Z]+-[A-Z0-9-]+)":\s*{', (ROOT / "policy" / "registry.rego").read_text()))
    selected: set[str] = set()
    for profile in PROFILES:
        selected |= run_profile(profile)[1]
    assert registered - selected == set()


def test_profiles_are_marked_as_test_values():
    for p in PROFILE_DIR.glob("*.json"):
        assert json.loads(p.read_text()).get("_status") == "TEST", p.name
