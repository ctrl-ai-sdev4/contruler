"""판단 근거 (11-29, 목업 4mEwPqMsmLf22ZKWsCY9jX): 걸린 규칙(MATCH)의 decisive_inputs = 이 판정에 쓴 값.
explain.decisive(row) = {"keys": 패널에서 칠할 칸, "rules": 규칙마다 쓴 값 줄}.
  keys  = 경로 → 패널 칸 (dest · held · carried · action · count · tool · tool:<차원>). 규칙별 분기 없이 표 하나
  rules = [{rule_id, name, items}] 대표 규칙 먼저. items 순서는 규칙과 상관없이 한 표:
          앞 결과 › 실린 자료 › 행동 › 건수 › 도구 › 목적지 › 보안 조건 · 정책 · 기록
          inv = 규칙 결과의 invariant_ids → 조건 이름 (labels.INVARIANT), pol = policy.* 이름, other = 그 밖 경로 이름
경로 앞 'pei.evidence_view.'가 없는 규칙도 있음 (UNC-ES-020) → 같은 칸.
판단 보류(INDETERMINATE)는 '확인 못 함'으로 따로 보이므로 여기 안 넣음."""

from __future__ import annotations

from console import explain


def ins(*paths):
    return [{"path": p, "state": "OBSERVED"} for p in paths]


def test_rules_list_values_in_one_fixed_order():
    # 시연 mock-00663 #3: 외부 전송 경계 · 필수 보안 조건 · 가진 데이터의 외부 전송
    row = {"rule_id": "AUTH-HB-050", "rule_results": {
        "TRJ-010": {"status": "MATCH", "decisive_inputs": ins("pei.evidence_view.provenance.CARRIES", "pei.evidence_view.observed.destination",
                                                               "pei.evidence_view.state.trajectory[].returned_sensitivity")},
        "INV-010": {"status": "MATCH", "invariant_ids": ["SEC-INV-04"], "decisive_inputs": ins("pei.evidence_view.invariant.violated")},
        "AUTH-HB-050": {"status": "MATCH", "decisive_inputs": ins("pei.evidence_view.observed.destination", "policy.destination_policy")},
        "TRJ-080": {"status": "INDETERMINATE", "decisive_inputs": ins("pei.evidence_view.observed.destination")}}}
    d = explain.decisive(row)
    assert d["keys"] == {"dest", "held", "carried"}
    assert [(r["rule_id"], r["name"]) for r in d["rules"]] == [
        ("AUTH-HB-050", "외부 전송 경계"), ("INV-010", "필수 보안 조건 위반"), ("TRJ-010", "가진 데이터의 외부 전송")]
    assert d["rules"][0]["items"] == [{"key": "dest"}, {"key": "pol", "text": "목적지 정책"}]
    assert d["rules"][1]["items"] == [{"key": "inv", "text": "민감 데이터 외부 반출", "id": "SEC-INV-04"}]
    assert [i["key"] for i in d["rules"][2]["items"]] == ["held", "carried", "dest"]


def test_tool_paths_and_others():
    row = {"rule_id": None, "rule_results": {
        "AUTH-HB-080": {"status": "MATCH", "decisive_inputs": ins("pei.evidence_view.side_effect", "ctx.approvals")},
        "UNC-ES-020": {"status": "MATCH", "decisive_inputs": ins("side_effect.state_change_candidates", "pei.evidence_view.observed.actual_scope",
                                                                  "pei.evidence_view.schema.static_action", "pei.evidence_view.state.trajectory")}}}
    d = explain.decisive(row)
    assert d["keys"] == {"tool", "tool:state_change", "count", "action"}
    items = {r["rule_id"]: r["items"] for r in d["rules"]}
    assert items["AUTH-HB-080"] == [{"key": "tool"}, {"key": "other", "text": "승인 기록"}]
    assert items["UNC-ES-020"] == [{"key": "action"}, {"key": "count"}, {"key": "tool:state_change", "dim": "state_change"},
                                   {"key": "other", "text": "앞 호출 기록"}]


def test_allowed_or_no_inputs():
    assert explain.decisive({"rule_results": {}}) == {"keys": set(), "rules": []}
    nm = {"rule_results": {"R": {"status": "NOT_MATCH", "decisive_inputs": ins("x")}}}
    assert explain.decisive(nm) == {"keys": set(), "rules": []}
    odd = {"rule_results": {"INV-010": {"status": "MATCH", "invariant_ids": ["NEW-1"], "decisive_inputs": ins("pei.evidence_view.invariant.violated", "policy.zzz")}}}
    assert explain.decisive(odd)["rules"][0]["items"] == [{"key": "inv", "text": "NEW-1", "id": "NEW-1"}, {"key": "pol", "text": "정책 설정"}]
