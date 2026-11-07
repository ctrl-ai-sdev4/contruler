"""ESCALATE·TRANSFORM이 어떤 경로로도 ALLOW가 되지 않는다 (CTRLAI-137).

  1. Resolver: ESCALATE·INDETERMINATE·TRANSFORM이 하나라도 있는 Rule 결과 조합은 ALLOW가 아니다 (전수)
  2. 재시도: 같은 evaluation_id 재시도는 저장한 ESCALATE를 그대로 돌려준다 (계약 3.2, 7.3)
  3. PD → EN: 실제 ESCALATE 결과는 EN에서 REQUEST_USER_DECISION이 된다 (CONTINUE 아님)
"""

from __future__ import annotations

import copy
import itertools

import pytest

from enforce import decide_and_enforce
from pei_util import load_steps
from resolver.resolve import resolve
from service import DecisionService, Settings

RESULTS = {
    "NOT_MATCH": {"status": "NOT_MATCH", "candidate": None, "reason_code": "X"},
    "INDETERMINATE": {"status": "INDETERMINATE", "candidate": None, "reason_code": "X", "missing_inputs": []},
    "ESCALATE": {"status": "MATCH", "candidate": "ESCALATE", "reason_code": "X"},
    "TRANSFORM": {"status": "MATCH", "candidate": "TRANSFORM", "reason_code": "X",
                  "transform": {"kind": "TARGETS_REDUCE", "max": 10}},
    "DENY": {"status": "MATCH", "candidate": "DENY", "reason_code": "X"},
    "ERROR": {"status": "ERROR", "candidate": None, "reason_code": "X"},
}
NOT_ALLOW = {"INDETERMINATE", "ESCALATE", "TRANSFORM"}
RULES = ("AUTH-A", "INV-B", "TRJ-C")


@pytest.mark.parametrize("combo", list(itertools.product(RESULTS, repeat=len(RULES))),
                         ids=lambda c: "-".join(c))
def test_resolver_never_allows_escalate_or_transform(combo):
    if not NOT_ALLOW & set(combo):
        pytest.skip("ESCALATE·TRANSFORM 없음")
    out = resolve({
        "selection": {"selected": list(RULES), "errors": []},
        "results": {rid: {"rule_id": rid, **RESULTS[s]} for rid, s in zip(RULES, combo)},
        "families": {rid: rid.split("-")[0] for rid in RULES},
    })
    assert out["decision"] != "ALLOW"


def escalate_body(n: int) -> dict:
    """Core에서 ESCALATE인 호출 (gmail_protected_egress 5번 외부 발송, tests/test_profiles.py)."""
    steps = load_steps("gmail_protected_egress")
    body = copy.deepcopy(steps[5])
    pei = body["policy_evaluation_input"]
    body["request_id"] = f"req-esc-{n}"
    pei.update(evaluation_id=f"eval-esc-{n}", session_id=f"esc-{n}", call_id="call-5")
    return body


@pytest.mark.opa
def test_retry_keeps_escalate():
    svc = DecisionService(Settings())
    body = escalate_body(0)
    first = svc.decide_for_enforcement(body)
    again = svc.decide_for_enforcement(copy.deepcopy(body))
    assert first["decision"] == again["decision"] == "ESCALATE"
    assert again["decision_id"] == first["decision_id"]


@pytest.mark.opa
def test_real_escalate_asks_user_not_continue():
    out = decide_and_enforce(DecisionService(Settings()), escalate_body(1))["en_result"]
    assert out["decision"] == "ESCALATE" and out["message"]["risks"]
    assert out["directive"] == "REQUEST_USER_DECISION"
