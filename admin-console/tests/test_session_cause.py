"""세션 화면 판정 패널 재료 (11-27): 호출 하나가 왜 그렇게 판정됐나를 4칸으로.
앞에서 온 것 · 이번 호출 → 걸린 규칙 → 결말(판정 상세의 결말 줄 재사용, 여기선 안 다룸).
원인 칸은 대표 규칙 하나로만 정한다 (도구 · 시나리오별 분기 없음):
  판단 보류 = missing(확인 못 함) · 흐름 규칙(TRJ) = prior(앞에서 온 것) · 그 외 = this(이번 호출) · 허용 · 시스템 오류 = None."""

from console import store


def step(i, decision="ALLOW", results=None, **kw):
    return {"trajectory_index": i, "decision": decision, "rule_results": results or {}, "rule_id": None,
            "reason_code": "NO_MATCHING_RULE", "fail_closed": False, "tool_name": "t", "target_count": 1,
            "held_level": None, "held_unknown": False, "carried_ids": [], "actions": [], "action_candidates": [],
            "destination_domains": [], "destination_classes": [], **kw}


def causes(steps):
    return store.call_causes(steps, store.cause_arcs(steps)["arcs"])


def test_trajectory_rule_points_at_prior_calls():
    res = {"TRJ-060": {"status": "MATCH", "counted_calls": [1, 2]}}
    steps = [step(0), step(1, target_count=8), step(2, target_count=8),
             step(3, "ESCALATE", res, rule_id="TRJ-060", reason_code="CUMULATIVE_LIMIT_EXCEEDED", target_count=5)]
    c = causes(steps)[3]
    assert c["cause"] == "prior"
    # 판정 근거 아치와 같은 값. 같은 이유는 첫 호출 한 줄 + 그 뒤 N개 (11-27 개선안)
    assert [(r["kind"], r["at"], r["text"], r["more"]) for r in c["prior"]["rows"]] == [("rule", 1, "8건 누적", 1)]
    assert c["rule"] == {"rule_id": "TRJ-060", "name": "누적 실행 한도", "status": "MATCH", "others": 0}
    assert c["this"]["count"] == 5


def test_single_call_rule_points_at_this_call():
    res = {"AUTH-HB-080": {"status": "MATCH"}, "TRJ-080": {"status": "MATCH"}, "AUTH-HB-010": {"status": "NOT_MATCH"}}
    t = step(0, "ESCALATE", res, rule_id="AUTH-HB-080", reason_code="APPROVAL_REQUIRED", action_candidates=["COMMUNICATE"],
             destination_domains=["p.test"], destination_classes=["EXTERNAL"])
    c = causes([t])[0]
    assert c["cause"] == "this"
    assert c["rule"]["others"] == 1 and c["checked"] == 3       # 대표 말고 걸린 규칙 1개, 검사한 규칙 3개
    assert c["this"]["actions"] == ["보내기"] and c["this"]["confirmed"] is False   # 후보만 = 확인된 행동 아님
    assert c["this"]["dest"] == "외부 · p.test"
    assert c["this"]["missing"] == []


def test_indeterminate_rule_means_missing_evidence():
    res = {"AUTH-HB-080": {"status": "INDETERMINATE", "missing_inputs": ["pei.evidence_view.observed.actual_scope"]}}
    c = causes([step(0, "ESCALATE", res, rule_id="AUTH-HB-080", reason_code="REQUIREMENT_UNDETERMINED")])[0]
    assert c["cause"] == "missing"
    assert c["this"]["missing"] == ["대상 건수"]


def test_allow_and_system_error_have_no_cause():
    allow = step(0, results={"AUTH-HB-010": {"status": "NOT_MATCH"}, "TRJ-010": {"status": "NOT_MATCH"}})
    error = step(1, "DENY", fail_closed=True, reason_code="PD_UNAVAILABLE")
    a, e = causes([allow, error])
    assert (a["cause"], a["rule"], a["checked"]) == (None, None, 2)
    assert (e["cause"], e["rule"]) == (None, None)


def test_held_level_says_since_which_call():
    # 실린 자료는 앞 호출이 다룬 것만 '앞에서 온 것' (b는 이 호출이 처음 다룸 → 세지 않음. 판정 상세 _flows와 같은 기준)
    steps = [step(0, target_ids=["a"]), step(1, held_level="CONFIDENTIAL"),
             step(2, held_level="CONFIDENTIAL", carried_ids=["a", "b"]), step(3, held_unknown=None)]
    # 예전 행(returned · carries_from 없음): 가진 데이터 = 등급이 처음 그 값이 된 #2의 바로 앞 #1, 실린 a = 처음 다룬 #1 (둘 다 추정)
    c = causes(steps)
    assert (c[0]["prior"]["held"], c[0]["prior"]["rows"]) == ("없음", [])
    assert [(r["kind"], r["at"], r["text"], r["ids"], r["guess"]) for r in c[2]["prior"]["rows"]] == \
        [("held", 0, "기밀", [], True), ("data", 0, None, ["a"], True)]
    assert c[3]["prior"]["held"] == "미수집"   # 기록이 없는 옛 행은 '없음'이 아님


def test_undecided_call_has_no_panel():
    steps = [step(0), {"undecided": True, "tool_name": "x"}]
    assert causes(steps)[1] is None
