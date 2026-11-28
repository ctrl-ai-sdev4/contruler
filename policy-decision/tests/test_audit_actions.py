"""Audit 행 actions 칸 (audit/record.actions_of). 엔진(lib/request.rego actions_from)과 같은 기준으로 행동을 뽑는다."""

from audit.record import action_candidates, actions_of


def pei(actual=None, static=None):
    def f(value, state):
        return {"value": value, "state": state}
    return {"evidence_view": {
        "observed": {"actual_action": f(actual, "OBSERVED" if actual else "NO_EVIDENCE")},
        "schema": {"static_action": f(static, "ASSERTED" if static else "NO_EVIDENCE")},
    }}


def cat(*names):
    return [{"category": n, "types": []} for n in names]


def test_observed_action_wins_over_static():
    assert actions_of(pei(cat("READ"), cat("READ", "DELETE"))) == ["READ"]


def test_single_static_action_is_used_when_nothing_observed():
    assert actions_of(pei(None, cat("TRANSFER"))) == ["TRANSFER"]


def test_several_static_actions_are_only_candidates_so_empty():
    assert actions_of(pei(None, cat("READ", "DISCOVER"))) == []


def test_no_evidence_is_empty_and_string_form_is_accepted():
    assert actions_of(pei()) == []
    assert actions_of(pei(["SHARE", "SHARE"])) == ["SHARE"]


def test_candidates_are_static_actions_only_when_not_confirmed():
    assert action_candidates(pei(None, cat("READ", "DISCOVER"))) == ["DISCOVER", "READ"]
    assert action_candidates(pei(cat("READ"), cat("READ", "DELETE"))) == []   # 확정됐으면 후보 없음
    assert action_candidates(pei(None, cat("TRANSFER"))) == []               # 1개면 확정(actions)이라 후보 아님
    assert action_candidates(pei()) == []
