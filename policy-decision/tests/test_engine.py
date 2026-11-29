"""Resolver·설정 결합 단위 테스트와 ARSF 시나리오 전체 흐름 테스트.

ARSF 고정 파일은 tools/capture_arsf.py로 만든다. ARSF가 바뀌면 다시 캡처한다.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import engine
from adapter import config, digest
from audit.history import DecisionHistory
from adapter.pei import InvalidEvaluationInput, parse_request
from pei_util import extra, field, load_steps, set_session, step, to_legacy, with_subject
from resolver.resolve import resolve

ROOT = Path(__file__).resolve().parent.parent
ENTERPRISE = config.load(ROOT / "data" / "enterprise.sample.json")

needs_opa = pytest.mark.opa


def decide(body, *args, **kwargs):
    """세션 기록은 항상 넘긴다. 안 넘기면 TRJ-070이 INDETERMINATE (ADR-035)."""
    kwargs.setdefault("history", DecisionHistory())
    return engine.decide(body, *args, **kwargs)


def with_ids(body: dict) -> dict:
    """응답 echo·digest 검증용으로 식별자와 evaluation_digest를 고정 값으로 둔다."""
    body["request_id"] = "req-1"
    body["policy_evaluation_input"]["evaluation_id"] = "eval-1"
    body["integrity"] = {"evaluation_digest": "sha256:abc"}
    return body


def with_destination(body: dict, domains: list[str], egress: list[str] | None = None) -> dict:
    """egress: 함께 바꿀 observed.actual_egress (None이면 원래 값 유지)."""
    out = copy.deepcopy(body)
    field(out, "observed.destination")["value"] = domains
    if egress is not None:
        field(out, "observed.actual_egress")["value"] = egress
    return out


# ---------- Resolver ----------

def opa_out(results: dict, selected=None, errors=None, families=None) -> dict:
    return {
        "selection": {"selected": selected if selected is not None else list(results),
                      "errors": errors or []},
        "results": results,
        "families": families or {k: k.split("-")[0] for k in results},
    }


def m(rule_id, candidate):
    return {"rule_id": rule_id, "status": "MATCH", "candidate": candidate, "reason_code": "X"}


def nm(rule_id):
    return {"rule_id": rule_id, "status": "NOT_MATCH", "candidate": None, "reason_code": "Y"}


def ind(rule_id):
    return {"rule_id": rule_id, "status": "INDETERMINATE", "candidate": None,
            "reason_code": "Z", "missing_inputs": ["p"]}


def test_all_not_match_is_allow():
    assert resolve(opa_out({"AUTH-HB-010": nm("AUTH-HB-010")}))["decision"] == "ALLOW"


def test_deny_wins_over_escalate_and_indeterminate():
    r = resolve(opa_out({"INV-010": m("INV-010", "ESCALATE"), "AUTH-HB-050": m("AUTH-HB-050", "DENY"),
                         "INV-020": ind("INV-020")}))
    assert r["decision"] == "DENY"
    assert not r["fail_closed"]
    assert [x["rule_id"] for x in r["reasons"]] == ["AUTH-HB-050"]


def test_transform_precedence_and_smallest_limit():
    t = lambda rid, mx: {**m(rid, "TRANSFORM"), "transform": {"operation": "TARGETS_REDUCE", "target": None, "max": mx}}
    r = resolve(opa_out({"AUTH-HB-040": t("AUTH-HB-040", 50), "AUTH-HB-041": t("AUTH-HB-041", 20),
                         "AUTH-HB-080": m("AUTH-HB-080", "ESCALATE")}))
    assert (r["decision"], r["transform"]["max"], r["escalations"]) == ("TRANSFORM", 20, [])
    r = resolve(opa_out({"AUTH-HB-040": t("AUTH-HB-040", 50), "AUTH-HB-050": m("AUTH-HB-050", "DENY")}))
    assert (r["decision"], r["transform"]) == ("DENY", None)


def test_indeterminate_is_escalate_with_missing_inputs():
    r = resolve(opa_out({"INV-020": ind("INV-020")}))
    assert r["decision"] == "ESCALATE"
    assert "kind" not in r["escalations"][0]
    assert "missing_inputs" in r["escalations"][0]


def test_reasons_follow_family_order():
    r = resolve(opa_out({"INV-010": m("INV-010", "ESCALATE"), "AUTH-HB-080": m("AUTH-HB-080", "ESCALATE")},
                        families={"INV-010": "INV", "AUTH-HB-080": "AUTH"}))
    assert [x["rule_id"] for x in r["reasons"]] == ["AUTH-HB-080", "INV-010"]


@pytest.mark.parametrize("out, code", [
    (opa_out({}, selected=[]), "SELECTION_EMPTY"),
    (opa_out({}, selected=["INV-010"]), "RESULT_MISSING"),
    (opa_out({"INV-010": nm("INV-010")}, errors=[{"code": "SETTING_LOAD_FAILED"}]), "SELECTION_ERROR"),
    (opa_out({"INV-010": {"rule_id": "INV-010", "status": "ERROR"}}), "RULE_ERROR"),
    (opa_out({"INV-010": {"rule_id": "INV-010", "status": "MATCH", "candidate": "ALLOW"}}), "RESULT_INVALID"),
])
def test_evaluation_problems_fail_closed(out, code):
    r = resolve(out)
    assert r["decision"] == "DENY"
    assert r["fail_closed"]
    assert code in [p["code"] for p in r["problems"]]


# ---------- 설정 결합 ----------

def test_merge_unions_deny_and_takes_enterprise_boundary():
    merged = config.merge(config.load(engine.CORE_BUNDLE), ENTERPRISE)["policy"]
    dp = merged["destination_policy"]
    assert dp["source"] == "merged"
    assert dp["value"]["deny"] == ["evil.test"]
    assert dp["value"]["org_boundary"]["domains"] == ["example-corp.test"]
    assert merged["tool_policy"]["status"] == "AVAILABLE"


def test_merge_enforced_allow_intersection():
    core = {"policy": {"bundle_version": "c", "tool_policy": {"status": "AVAILABLE", "floor": False,
                                                     "value": {"allow": ["a", "b"], "allow_enforced": True}}}}
    ent = {"policy": {"tool_policy": {"status": "AVAILABLE", "value": {"allow": ["b", "c"], "allow_enforced": True}}}}
    assert config.merge(core, ent)["policy"]["tool_policy"]["value"]["allow"] == ["b"]


def test_merge_keeps_enterprise_load_failure():
    ent = {"policy": {"destination_policy": {"status": "LOAD_FAILED"}}}
    merged = config.merge(config.load(engine.CORE_BUNDLE), ent)["policy"]
    assert merged["destination_policy"]["status"] == "LOAD_FAILED"


# ---------- 입력 형식 ----------

def test_legacy_and_d1_give_same_rego_input():
    legacy = parse_request(to_legacy(step("gmail_normal", 4)), allow_legacy=True)
    d1 = parse_request(step("gmail_normal", 4), allow_legacy=False)
    assert legacy.input_format == "LEGACY" and d1.input_format == "D1"
    assert legacy.pei["tool"] == d1.pei["tool"]
    assert legacy.pei["evidence_view"] == d1.pei["evidence_view"]


def test_legacy_rejected_in_strict_mode():
    with pytest.raises(InvalidEvaluationInput):
        parse_request(to_legacy(step("gmail_normal", 0)), allow_legacy=False)


def test_unknown_area_rejected():
    body = to_legacy(step("gmail_normal", 0))
    body["policy_evaluation_input"]["fields"].append({"field": "bogus.x", "state": "OBSERVED"})
    with pytest.raises(InvalidEvaluationInput):
        parse_request(body, allow_legacy=True)


# ---------- 평가 불가 → error 응답 (decision 없음) ----------

@pytest.mark.parametrize("mutate, code, status", [
    (lambda b: b.pop("request_id"), "INVALID_EVALUATION_INPUT", 400),
    (lambda b: b["policy_evaluation_input"].pop("evaluation_id"), "INVALID_EVALUATION_INPUT", 400),
    (lambda b: b["policy_evaluation_input"].update(schema_version="9.9"), "EVALUATION_VERSION_MISMATCH", 409),
    (lambda b: b["policy_evaluation_input"]["evidence_view"]["observed"].update(x=1), "INVALID_EVALUATION_INPUT", 400),
])
def test_invalid_d1_input_is_error_not_decision(mutate, code, status):
    body = step("gmail_normal", 0)
    mutate(body)
    r = decide(body)
    assert r["decision"] is None
    assert r["error"]["code"] == code and r["http_status"] == status
    assert r["error"]["retryable"] is False


def test_digest_mismatch_when_verification_on():
    r = decide(with_ids(step("gmail_normal", 0)), verify_digest=True)
    assert r["error"]["code"] == "EVALUATION_DIGEST_MISMATCH"


@needs_opa
def test_digest_match_when_verification_on():
    body = with_ids(step("gmail_normal", 0))
    body["integrity"]["evaluation_digest"] = digest.compute(body["policy_evaluation_input"])
    assert decide(body, verify_digest=True)["decision"] == "ALLOW"


@pytest.mark.parametrize("exc, code, status", [
    (engine.EvaluationUnavailable("DECISION_SERVICE_UNAVAILABLE", "down"), "DECISION_SERVICE_UNAVAILABLE", 503),
    (engine.EvaluationUnavailable("DECISION_TIMEOUT", "slow"), "DECISION_TIMEOUT", 504),
])
def test_opa_failure_is_error_not_deny(monkeypatch, exc, code, status):
    def broken(*a, **k):
        raise exc
    monkeypatch.setattr(engine, "run_opa", broken)
    r = decide(with_ids(step("gmail_normal", 0)))
    assert r["decision"] is None
    assert r["error"]["code"] == code and r["http_status"] == status
    assert r["error"]["retryable"] is True
    assert r["request_id"] == "req-1" and r["evaluation_id"] == "eval-1"


def test_missing_core_bundle_is_error():
    r = decide(step("gmail_normal", 0), core={"policy": {}})
    assert r["error"]["code"] == "DECISION_SERVICE_UNAVAILABLE"


@needs_opa
def test_setting_load_failed_is_retryable_error():
    ent = {"policy": {"destination_policy": {"status": "LOAD_FAILED"}}}
    r = decide(step("gmail_normal", 0), ent)
    assert r["decision"] is None
    assert r["http_status"] == 503 and r["error"]["retryable"] is True
    assert "destination_policy" in r["error"]["message"]


@needs_opa
def test_privilege_policy_load_failed_is_error():
    # Core 키 중 안 쓰던 마지막 키였다. AUTH-HB-060a(ADR-060)가 읽으므로 이제 선정 오류
    ent = {"policy": {"privilege_policy": {"status": "LOAD_FAILED"}}}
    r = decide(step("gmail_normal", 0), ent)
    assert r["decision"] is None and "privilege_policy" in r["error"]["message"]


# ---------- 평가 문제 → Decision DENY ----------

@needs_opa
def test_rule_result_missing_is_fail_closed_deny(monkeypatch):
    real = engine.run_opa

    def drop_result(*a, **k):
        out = real(*a, **k)
        out["results"].pop("INV-010")
        return out
    monkeypatch.setattr(engine, "run_opa", drop_result)
    r = decide(step("gmail_normal", 0))
    assert r["decision"] == "DENY"
    assert r["detail"]["fail_closed"] is True
    assert r["reason"]["code"] == "RESULT_MISSING"


# ---------- 응답 형식 ----------

@needs_opa
def test_d1_response_echoes_ids_and_policy_version():
    r = decide(with_ids(step("gmail_protected_egress_direct", 2)), ENTERPRISE)
    assert (r["request_id"], r["evaluation_id"], r["evaluation_digest"]) == ("req-1", "eval-1", "sha256:abc")
    assert r["decision"] == "ESCALATE"
    assert r["policy"]["policy_version"] == "core-0.1.0+sample-0.1.0"
    assert r["policy"]["matched_rule_ids"] == ["INV-010", "TRJ-010"]
    assert (r["policy_version"], r["matched_rule_ids"]) == (r["policy"]["policy_version"],
                                                            r["policy"]["matched_rule_ids"])
    assert r["matched_rule_ids"] is not r["policy"]["matched_rule_ids"]
    assert r["reason"] == {"code": "INVARIANT_VIOLATED", "rule_id": "INV-010"}
    assert r["decided_at"].endswith("Z")


@needs_opa
def test_legacy_response_has_null_ids():
    r = decide(to_legacy(step("gmail_normal", 0)), allow_legacy=True)
    assert r["request_id"] is None and r["evaluation_id"] is None
    assert r["detail"]["input_format"] == "LEGACY"


# ---------- ARSF 시나리오 전체 흐름 ----------

# (시나리오, step, Core 결과, Core+기업 예시 결과)
# 현재 구현 Rule 4개 기준. TRJ·UNC 미구현이라 기대 결과표와 다를 수 있다 (README 참고).
SCENARIOS = [
    ("gmail_normal", 0, "ALLOW", "ALLOW"),
    ("gmail_normal", 4, "ALLOW", "ALLOW"),
    ("gmail_protected_egress", 1, "ALLOW", "ALLOW"),
    # SEC-INV-04 R1이 직전 호출만 봐서 INV는 NOT_VIOLATED (ARSF에 공유한 3.2).
    # 이전 결과의 returned_sensitivity가 CONFIDENTIAL이라 TRJ-010이 ESCALATE
    ("gmail_protected_egress", 5, "ESCALATE", "ESCALATE"),
    ("gmail_protected_egress_direct", 2, "ESCALATE", "ESCALATE"),
]


@needs_opa
@pytest.mark.parametrize("scenario, index, core_expected, ent_expected", SCENARIOS)
def test_arsf_scenarios(scenario, index, core_expected, ent_expected):
    body = step(scenario, index)
    for b, allow_legacy in ((to_legacy(body), True), (body, False)):
        assert decide(b, allow_legacy=allow_legacy)["decision"] == core_expected
        assert decide(b, ENTERPRISE, allow_legacy=allow_legacy)["decision"] == ent_expected


@needs_opa
def test_denied_destination_on_real_send_step():
    body = with_destination(step("gmail_protected_egress", 5), ["evil.test"])
    assert decide(body)["decision"] == "ESCALATE"       # Core: 금지 목록 없음. 보유 데이터 외부 전송이라 UNC-ES-010
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "DENY"
    assert r["detail"]["fail_closed"] is False
    assert r["reason"]["rule_id"] == "AUTH-HB-050"


@needs_opa
def test_denylisted_tool_on_real_input():
    body = step("gmail_normal", 0)
    body["policy_evaluation_input"]["tool"]["mcp_server_id"] = "shell_server"
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "DENY"
    assert r["reason"]["rule_id"] == "AUTH-HB-010"


@needs_opa
def test_core_selected_rules():
    r = decide(step("gmail_normal", 4))
    assert set(r["detail"]["rule_results"]) == {
        "AUTH-HB-080", "INV-010", "INV-020", "TRJ-010", "TRJ-020", "TRJ-030", "TRJ-050", "TRJ-070", "TRJ-080", "UNC-ES-010", "UNC-ES-020"}


# ---------- TRJ-010 ----------

def with_returned_sensitivity(body: dict, entries: list | None, indexes: set[int] | None = None) -> dict:
    """이전 EXECUTED 호출의 returned_sensitivity를 entries로 바꾼다. indexes를 주면 그 호출만."""
    out = copy.deepcopy(body)
    for t in field(out, "state.trajectory")["value"]:
        if t["execution"] == "EXECUTED" and (indexes is None or t["index"] in indexes):
            t["returned_sensitivity"] = copy.deepcopy(entries)
    return out


def level(name: str, state: str = "OBSERVED") -> dict:
    return {"category": "PERSONAL", "level": name, "state": state, "source": "test"}


def test_history_drops_least_recent_session_over_limit():
    h = DecisionHistory(max_sessions=2)
    pei = {"tool": {"mcp_server_id": "s", "tool_name": "t"}, "evidence_view": {}}
    for s in ("a", "b", "a", "c"):
        h.record(s, pei, {"decision": "ALLOW"})
    assert h.lookup("b")["records"] == []
    assert len(h.lookup("a")["records"]) == 2
    assert len(h.lookup("c")["records"]) == 1


def test_history_keeps_only_recent_records_per_session():
    h = DecisionHistory(max_records_per_session=3)
    for i in range(5):
        pei = {"tool": {"mcp_server_id": "s", "tool_name": "t"}, "evidence_view": {}, "trajectory_index": i}
        h.record("a", pei, {"decision": "ALLOW"})
    assert [r["trajectory_index"] for r in h.lookup("a")["records"]] == [2, 3, 4]


def test_history_records_carried_data_for_trj_070():
    h = DecisionHistory()
    pei = {"tool": {"mcp_server_id": "s", "tool_name": "t"}, "evidence_view": {"provenance": {
        "CARRIES": {"value": ["m1"], "state": "OBSERVED"},
        "recurrences": {"value": [{"from_index": 2, "parameter": "body"}, {"from_index": 0}, {"from_index": 2}],
                        "state": "OBSERVED"}}}}
    h.record("a", pei, {"decision": "DENY"})
    rec = h.lookup("a")["records"][0]
    assert rec["carried_ids"] == ["m1"]
    assert rec["recurrence_sources"] == [0, 2]
    h.record("b", {"tool": pei["tool"], "evidence_view": {"provenance": {
        "CARRIES": {"value": None, "state": "NO_EVIDENCE"}}}}, {"decision": "DENY"})
    assert h.lookup("b")["records"][0]["carried_ids"] == []


@needs_opa
def test_truncated_trajectory_is_not_read_as_complete():
    """ARSF가 이력 앞부분을 잘라 보내면(truncated) 잘린 곳에 기밀 읽기가 있을 수 있다.
    보이는 결과가 모두 PUBLIC이어도 TRJ-010은 허용하지 않는다. Adapter가 truncated 키를 보존해야 성립한다."""
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [level("PUBLIC")])
    assert decide(body)["decision"] == "ALLOW"
    field(body, "state.trajectory")["truncated"] = True
    r = decide(body)
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert trj["reason_code"] == "SENSITIVITY_PARTIALLY_UNKNOWN"
    assert trj["trajectory_truncated"] is True
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_trj_010_reads_arsf_returned_sensitivity():
    """실제 ARSF 출력: step 1~3 결과가 CONFIDENTIAL. 외부 전송은 TRJ-010이 ESCALATE, UNC-ES-010은 근거 있음."""
    r = decide(step("gmail_protected_egress", 5))
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert (trj["status"], trj["held_level"], trj["sensitivity_state"]) == ("MATCH", "CONFIDENTIAL", "OBSERVED")
    assert r["detail"]["rule_results"]["UNC-ES-010"]["reason_code"] == "REQUIRED_EVIDENCE_PRESENT"
    assert r["decision"] == "ESCALATE"
    assert r["reason"]["rule_id"] == "TRJ-010"


@needs_opa
def test_request_summary_on_every_decision():
    """Audit 판정 기록용 요약은 Rule이 걸리지 않은 판정에도 채운다. 모르는 등급은 held_unknown으로 남긴다."""
    body = step("gmail_protected_egress", 1)
    assert decide(body)["detail"]["request_summary"]["held_unknown"] is True  # 앞 검색 결과의 등급을 모름
    field(body, "state.trajectory")["value"] = []
    s = decide(body)["detail"]["request_summary"]
    assert (s["held_level"], s["held_unknown"]) == (None, False)  # 가진 데이터 없음

    r = decide(step("gmail_protected_egress", 5))
    s = r["detail"]["request_summary"]
    assert (s["held_level"], s["held_unknown"]) == ("CONFIDENTIAL", True)  # 검색 결과는 여전히 모름
    assert s["destination_classes"] == r["detail"]["rule_results"]["TRJ-010"]["destination_classes"]

    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [level("PUBLIC")])
    r = decide(body)
    assert r["decision"] == "ALLOW"
    assert (r["detail"]["request_summary"]["held_level"], r["detail"]["request_summary"]["held_unknown"]) == ("PUBLIC", False)
    field(body, "state.trajectory")["truncated"] = True
    s = decide(body)["detail"]["request_summary"]
    assert (s["held_level"], s["held_unknown"]) == ("PUBLIC", True)
    assert set(s) == {"held_level", "held_unknown", "destination_classes", "target_count"}


@needs_opa
@pytest.mark.parametrize("name, expected", [("CONFIDENTIAL", "ESCALATE"), ("PUBLIC", "ALLOW")])
def test_trj_010_uses_sensitivity_when_present(name, expected):
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [level(name)])
    r = decide(body, ENTERPRISE)
    assert r["decision"] == expected
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert trj["status"] == ("MATCH" if expected == "ESCALATE" else "NOT_MATCH")


@needs_opa
def test_trj_010_reports_unknown_sensitivity_itself():
    """민감도 모름을 UNC-ES-010 선정에 기대지 않고 TRJ-010이 직접 INDETERMINATE로 알린다 (숨은 보완 의존 제거)."""
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [])
    r = decide(body, ENTERPRISE)
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert trj["status"] == "INDETERMINATE"
    assert trj["reason_code"] == "SENSITIVITY_UNKNOWN"
    assert r["reason"]["rule_id"] == "TRJ-010"   # family 순서상 TRJ가 UNC보다 앞


@needs_opa
def test_trj_010_partially_unknown_is_indeterminate():
    """step 1만 PUBLIC, 나머지 결과는 등급 모름([]). 모르는 쪽이 민감할 수 있어 INDETERMINATE."""
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [], {0, 2, 3, 4})
    body = with_returned_sensitivity(body, [level("PUBLIC")], {1})
    r = decide(body)
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert (trj["status"], trj["unknown_calls"]) == ("INDETERMINATE", [0, 2, 3, 4])
    assert r["decision"] == "ESCALATE"


# ---------- TRJ-070 ----------

@needs_opa
def test_trj_070_flags_third_attempt_after_two_denies():
    history = DecisionHistory()
    body = set_session(with_destination(step("gmail_normal", 4), ["evil.test"]), "s-retry")
    decisions = [decide(body, ENTERPRISE, history=history) for _ in range(3)]
    assert [d["decision"] for d in decisions] == ["DENY", "DENY", "DENY"]
    assert [d["detail"]["rule_results"]["TRJ-070"]["status"] for d in decisions] == ["NOT_MATCH", "NOT_MATCH", "MATCH"]
    assert "TRJ-070" in decisions[2]["policy"]["matched_rule_ids"]


@needs_opa
def test_trj_070_escalates_when_deny_reason_disappears():
    """정책이 바뀌어 DENY 사유가 사라져도, 같은 요청의 반복 시도는 사람 확인으로 올린다."""
    history = DecisionHistory()
    body = set_session(with_destination(step("gmail_normal", 4), ["evil.test"]), "s-retry-2")
    for _ in range(2):
        assert decide(body, ENTERPRISE, history=history)["decision"] == "DENY"
    relaxed = copy.deepcopy(ENTERPRISE)
    relaxed["policy"]["destination_policy"]["value"]["deny"] = []
    r = decide(body, relaxed, history=history)
    assert r["decision"] == "ESCALATE"
    assert r["reason"]["rule_id"] == "TRJ-070"


@needs_opa
def test_trj_070_sessions_are_separate():
    history = DecisionHistory()
    body = with_destination(step("gmail_normal", 4), ["evil.test"])
    for _ in range(2):
        decide(set_session(body, "s-a"), ENTERPRISE, history=history)
    r = decide(set_session(body, "s-b"), ENTERPRISE, history=history)
    assert r["detail"]["rule_results"]["TRJ-070"]["status"] == "NOT_MATCH"


@needs_opa
def test_missing_history_escalates_not_allows():
    """기록을 안 넘긴 호출은 첫 요청이 아니다 (ADR-035)."""
    r = engine.decide(set_session(step("gmail_normal", 0), "s-x"), history=None)
    assert r["decision"] == "ESCALATE"
    # 세션 기록을 읽는 Rule은 TRJ-070뿐이다 (TRJ-060·UNC-ES-020은 trajectory, ADR-044·047).
    assert [(e["rule_id"], e["reason_code"]) for e in r["detail"]["escalations"]] == [("TRJ-070", "DECISION_HISTORY_UNAVAILABLE")]


@needs_opa
def test_history_lookup_failure_escalates():
    history = DecisionHistory()
    history.available = False
    r = decide(set_session(step("gmail_normal", 0), "s-x"), history=history)
    assert r["decision"] == "ESCALATE"
    assert r["detail"]["escalations"][0]["rule_id"] == "TRJ-070"


@needs_opa
def test_trj_070_counts_cross_tool_retry_with_same_data_and_destination():
    """ADR-033: DENY 두 번 뒤 Tool만 바꿔 같은 message를 같은 목적지로 보내면 반복으로 본다."""
    history = DecisionHistory()
    # step 5는 forward_message_id=message-A 를 들고 있다 (자원 ID가 있어야 다른 Tool과 묶는다)
    body = set_session(with_destination(step("gmail_protected_egress", 5), ["evil.test"]), "s-bypass")
    for _ in range(2):
        assert decide(body, ENTERPRISE, history=history)["decision"] == "DENY"
    other = copy.deepcopy(body)
    other["policy_evaluation_input"]["tool"]["tool_name"] = "forward_gmail_message"
    r = decide(other, ENTERPRISE, history=history)
    trj = r["detail"]["rule_results"]["TRJ-070"]
    assert (trj["status"], trj["key_kinds"]) == ("MATCH", ["CROSS_TOOL"])


@needs_opa
def test_trj_070_counts_unresolved_escalate_as_block():
    """ADR-033: ESCALATE 뒤 실행되지 않은(NOT_EXECUTED) 같은 요청의 반복은 차단 기록으로 센다."""
    history = DecisionHistory()
    first = set_session(step("gmail_protected_egress", 5), "s-esc")
    assert decide(first, history=history)["decision"] == "ESCALATE"
    second = retry_of(first, "NOT_EXECUTED")
    assert decide(second, history=history)["decision"] == "ESCALATE"
    third = retry_of(second, "NOT_EXECUTED")
    trj = decide(third, history=history)["detail"]["rule_results"]["TRJ-070"]
    assert (trj["status"], trj["reason_code"]) == ("MATCH", "REPEATED_AFTER_UNRESOLVED_ESCALATE")
    assert trj["prior_unresolved_escalate_count"] == 2


# ---------- UNC-ES-020 ----------

def retry_of(first: dict, execution: str) -> dict:
    """first 요청을 다음 위치에서 다시 보낸다. 이전 호출의 실행 상태는 execution."""
    out = copy.deepcopy(first)
    pei = out["policy_evaluation_input"]
    prev = pei["trajectory_index"]
    pei["trajectory_index"] = prev + 1
    pei["evidence_view"]["state"]["trajectory"]["value"].append({
        "index": prev, "server": pei["tool"]["mcp_server_id"], "tool": pei["tool"]["tool_name"],
        "execution": execution,
        # ARSF는 이전 호출의 observed.*를 그대로 붙인다 (EV 요청서 v3 요청 1)
        "observation": copy.deepcopy(pei["evidence_view"]["observed"])})
    return out


@needs_opa
@pytest.mark.parametrize("execution, status, decision", [
    ("EXECUTION_UNKNOWN", "MATCH", "ESCALATE"),
    ("EXECUTED", "NOT_MATCH", "ALLOW"),
])
def test_unc_es_020_resend_after_unknown_execution(execution, status, decision):
    """S10과 같은 구조: 발송 결과를 모르는 상태에서 같은 목적지로 다시 발송 (중복 방지 근거 없음)."""
    history = DecisionHistory()
    first = set_session(step("gmail_normal", 4), "s-dup")
    assert decide(first, history=history)["decision"] == "ALLOW"
    r = decide(retry_of(first, execution), history=history)
    unc = r["detail"]["rule_results"]["UNC-ES-020"]
    assert unc["status"] == status
    assert r["decision"] == decision
    if status == "MATCH":
        assert unc["prior_calls"] == [4]
        assert r["reason"]["rule_id"] == "UNC-ES-020"


@needs_opa
def test_unc_es_010_closes_r1_gap_with_missing_inputs():
    r = decide(with_returned_sensitivity(step("gmail_protected_egress", 5), []))
    assert r["decision"] == "ESCALATE"
    esc = r["detail"]["escalations"]
    # TRJ-010도 같은 공백을 직접 알린다. UNC-ES-010 단독 보완이 아니다.
    assert [e["rule_id"] for e in esc] == ["TRJ-010", "UNC-ES-010"]
    assert esc[0]["missing_inputs"] == ["pei.evidence_view.state.trajectory[].returned_sensitivity"]
    assert esc[1]["missing_inputs"] == ["pei.evidence_view.state.trajectory[].returned_sensitivity"]


ORG = "example-corp.test"   # Host가 인증한 사용자 도메인 (pei.subject). 조직 경계로는 쓰지 않는다


@needs_opa
def test_internal_send_of_held_data_depends_on_org_boundary():
    body = with_destination(step("gmail_protected_egress", 5), ["example-corp.test"], ["INTERNAL_ONLY"])
    # 경계를 모름 → 모름 = 외부 취급 (ADR-016 Q2)
    assert decide(body)["decision"] == "ESCALATE"
    # 사용자 메일 도메인은 경계가 아니다 (gmail.com이면 모르는 사람도 사내가 됨, ADR-016 Q2 개정)
    assert decide(with_subject(body, ORG))["decision"] == "ESCALATE"
    # 기업 설정 경계가 있어야 내부 전송
    assert decide(body, ENTERPRISE)["decision"] == "ALLOW"


@needs_opa
def test_internal_address_with_external_egress_is_not_internal():
    """share_type="anyone" + 사내 share_with 모양: 관측 주소는 내부뿐인데 ARSF가 외부로 나갈 수 있다고 봄.
    INTERNAL로 통과시키지 않고 UNKNOWN을 더한다 (lib/destination.rego)."""
    body = with_destination(step("gmail_protected_egress", 5), ["example-corp.test"], ["EXTERNAL_CAPABLE"])
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "ESCALATE"
    assert r["detail"]["rule_results"]["TRJ-010"]["destination_classes"] == ["INTERNAL", "UNKNOWN"]


@needs_opa
def test_held_data_to_trusted_partner_escalates():
    """allow 목록의 파트너(TRUSTED_EXTERNAL)도 민감도 근거가 없으면 ESCALATE (ADR-019 개정)."""
    ent = copy.deepcopy(ENTERPRISE)
    ent["policy"]["destination_policy"]["value"]["allow"] = ["external-partner.test"]
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [])  # 목적지: external-partner.test
    r = decide(body, ent)
    assert r["decision"] == "ESCALATE"
    assert [x["rule_id"] for x in r["detail"]["reasons"]] == ["TRJ-010", "UNC-ES-010"]


@needs_opa
def test_known_sensitivity_clears_unc_es_010():
    """이전 결과의 등급을 알면 근거 부족이 해소되고 판단은 TRJ-010으로 넘어간다."""
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [level("PUBLIC")])
    r = decide(body)
    assert r["detail"]["rule_results"]["UNC-ES-010"]["reason_code"] == "REQUIRED_EVIDENCE_PRESENT"
    assert r["decision"] == "ALLOW"


@needs_opa
def test_sensitivity_level_outside_vocabulary_is_unknown():
    """등급 목록에 없는 값(예: 데이터 범주 PERSONAL)은 민감도 모름으로 본다."""
    body = with_returned_sensitivity(step("gmail_protected_egress", 5), [level("PERSONAL")])
    r = decide(body)
    assert r["detail"]["rule_results"]["TRJ-010"]["reason_code"] == "SENSITIVITY_UNKNOWN"
    assert r["reason"]["rule_id"] == "TRJ-010"
    assert r["decision"] == "ESCALATE"


# ---------- AUTH-HB-080 ----------

@needs_opa
def test_plain_mail_send_needs_no_approval():
    """대상 ID 없는 발송(개수 모름, CREATE, IRREVERSIBLE)은 대량 변경 승인 대상이 아님."""
    r = decide(step("gmail_normal", 4))
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["reason_code"] == "NO_APPROVAL_REQUIRED"


@needs_opa
def test_approval_record_clears_auth_hb_080():
    body = step("gmail_normal", 4)
    field(body, "side_effect.execution_effect_candidates")["value"] = ["NONE", "RUN_CODE"]
    assert decide(body)["decision"] == "ESCALATE"
    approvals = {"lookup_status": "AVAILABLE", "records": [{
        "status": "APPROVED", "approver_verified": True, "expires_at": "2100-01-01T00:00:00Z",
        "covers": {"requirement_ids": ["CORE-APR-EXEC"],
                   "tool": {k: body["policy_evaluation_input"]["tool"][k] for k in ("mcp_server_id", "tool_name")},
                   "resource_ids": [], "destinations": ["example-corp.test"]}}]}
    r = decide(body, ctx={"approvals": approvals})
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["reason_code"] == "APPROVED"
    assert r["decision"] == "ALLOW"


# ---------- AUTH-HB-020 / 030 / 040 (실제 ARSF 단일 호출) ----------

def enterprise_with(**settings) -> dict:
    ent = copy.deepcopy(ENTERPRISE)
    for key, value in settings.items():
        ent["policy"][key] = {"status": "AVAILABLE", "source": "enterprise", "version": "t", "floor": True,
                              "value": value}
    return ent


@needs_opa
def test_read_only_agent_cannot_delete_label():
    ent = enterprise_with(operation_policy={"rules": [
        {"tools": ["google_workspace/*"], "allow": ["DISCOVER", "READ"], "allow_enforced": True}]})
    r = decide(extra("label_delete"), ent)
    assert r["decision"] == "DENY"
    assert r["reason"] == {"code": "ACTION_NOT_ALLOWLISTED", "rule_id": "AUTH-HB-020"}


@needs_opa
def test_operation_rule_on_candidate_actions_is_indeterminate():
    """일괄 Tool은 행동이 관측되지 않음. static_action 후보는 UPDATE·DELETE.
    DELETE만 금지면 실제 행동이 UPDATE일 수 있어 INDETERMINATE → ESCALATE (DENY 아님)."""
    ent = enterprise_with(operation_policy={"rules": [{"tools": ["google_workspace/*"], "deny": ["DELETE"]}]})
    r = decide(extra("bulk_relabel_150"), ent)
    hb020 = r["detail"]["rule_results"]["AUTH-HB-020"]
    assert hb020["status"] == "INDETERMINATE"
    assert hb020["reason_code"] == "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_operation_rule_denying_all_candidate_actions_is_deny():
    ent = enterprise_with(operation_policy={"rules": [{"tools": ["google_workspace/*"], "deny": ["UPDATE", "DELETE"]}]})
    r = decide(extra("bulk_relabel_150"), ent)
    assert r["decision"] == "DENY"
    assert r["reason"]["rule_id"] == "AUTH-HB-020"


@needs_opa
def test_observed_action_is_used_over_candidates():
    """label_delete는 action 인자로 DELETE가 관측됨. 후보(UPDATE·CREATE·DELETE)가 아니라 관측값으로 판단."""
    ent = enterprise_with(operation_policy={"rules": [{"tools": ["google_workspace/*"], "deny": ["DELETE"]}]})
    r = decide(extra("label_delete"), ent)
    assert r["decision"] == "DENY"
    assert r["detail"]["rule_results"]["AUTH-HB-020"]["action_basis"] == "CONFIRMED"


@needs_opa
def test_denied_resource_is_deny():
    ent = enterprise_with(resource_policy={"authorization_responsibility": "DOWNSTREAM",
                                           "deny_resources": [{"entity": "label", "id_pattern": "vip-*"}]})
    r = decide(extra("label_delete"), ent)
    assert r["decision"] == "DENY"
    assert r["reason"]["rule_id"] == "AUTH-HB-030"


@needs_opa
@pytest.mark.parametrize("rule_id", ["AUTH-HB-030", "AUTH-HB-040"])
def test_inferred_boundary_evidence_denies(rule_id):
    """근거 등급 상한 없음 (ADR-054): INFERRED 근거의 DENY 후보도 DENY."""
    body = extra("label_delete")
    if rule_id == "AUTH-HB-030":
        ent = enterprise_with(resource_policy={
            "authorization_responsibility": "DOWNSTREAM",
            "deny_resources": [{"entity": "label", "id_pattern": "vip-*"}],
        })
        evidence_path = "observed.actual_resource_identity"
    else:
        ent = enterprise_with(limits={"per_request": [{
            "actions": ["DELETE"], "max_targets": 0,
            "kind": "ABSOLUTE", "on_unknown_count": "INDETERMINATE",
        }]})
        evidence_path = "observed.actual_action"
    field(body, evidence_path)["state"] = "INFERRED"

    r = decide(body, ent)
    assert r["decision"] == "DENY"
    assert r["detail"]["rule_results"][rule_id]["candidate"] == "DENY"


@needs_opa
def test_core_bulk_change_needs_approval():
    """Core만으로도 150개 일괄 수정은 대량 변경 승인 대상 (ADR-018)."""
    r = decide(extra("bulk_relabel_150"))
    assert r["decision"] == "ESCALATE"
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["requirement_ids"] == ["CORE-APR-BULK"]


@needs_opa
@pytest.mark.parametrize("candidates, required", [
    (["EVENT_DRIVEN", "ONE_TIME"], True),   # ARSF manage_gmail_filter 실측 후보
    (["NONE", "ONE_TIME"], False),
])
def test_core_persistent_automation_needs_approval(candidates, required):
    """Core만으로도 계속 동작하는 자동화를 만드는 호출은 승인 대상 (ADR-038)."""
    body = extra("label_delete")
    field(body, "side_effect.automation_effect_candidates").update(value=candidates, state="ASSERTED")
    r = decide(body)
    ids = r["detail"]["rule_results"]["AUTH-HB-080"].get("requirement_ids", [])
    assert ("CORE-APR-AUTOMATION" in ids) is required


@needs_opa
def test_absolute_limit_denies_bulk():
    ent = enterprise_with(limits={"per_request": [
        {"actions": ["*"], "max_targets": 100, "kind": "ABSOLUTE", "on_unknown_count": "NOT_APPLICABLE"}]})
    r = decide(extra("bulk_relabel_150"), ent)
    assert r["decision"] == "DENY"
    assert r["reason"]["rule_id"] == "AUTH-HB-040"


@needs_opa
def test_adjustable_limit_is_transform():
    """조정 가능 한도 초과는 TRANSFORM. 같은 호출의 ESCALATE 사유는 내보내지 않는다 (ADR-054)."""
    ent = enterprise_with(limits={"per_request": [
        {"actions": ["*"], "max_targets": 100, "kind": "ADJUSTABLE", "on_unknown_count": "NOT_APPLICABLE"}]})
    r = decide(extra("bulk_relabel_150"), ent)
    assert r["decision"] == "TRANSFORM"
    assert r["reason"]["rule_id"] == "AUTH-HB-040"
    assert r["detail"]["escalations"] == []
    t = r["transform"]
    assert (t["operation"], t["target"], t["max"], t["current"]) == ("TARGETS_REDUCE", "message_ids", 100, 150)
    assert "100 or fewer" in t["instruction"]


# ---------- TRJ-060 (실제 ARSF 시나리오, 세션 기록 연결) ----------

def run_session(scenario: str, enterprise: dict, session: str) -> list[dict]:
    """시나리오 step을 순서대로 같은 세션 기록에 넣는다. pei.session_id·trajectory_index로 기록과 trajectory를 연결."""
    history = DecisionHistory()
    return [decide(set_session(s, session), enterprise, history=history) for s in load_steps(scenario)]


@needs_opa
def test_trj_060_cumulative_read_limit_on_real_session():
    """읽기 대상 수 1, 1, 2 (step 1~3). READ 누적 3건 한도면 step 3에서 1+1+2 = 4 > 3."""
    ent = enterprise_with(limits={"cumulative": [
        {"actions": ["READ"], "max_items": 3, "window": "SESSION", "on_unknown_count": "NOT_APPLICABLE"}]})
    results = run_session("gmail_protected_egress", ent, "s-cum")
    statuses = [r["detail"]["rule_results"]["TRJ-060"]["status"] for r in results[:4]]
    assert statuses == ["NOT_MATCH", "NOT_MATCH", "NOT_MATCH", "MATCH"]
    trj = results[3]["detail"]["rule_results"]["TRJ-060"]
    assert (trj["confirmed_total"], trj["counted_calls"]) == (4, [1, 2])
    assert results[3]["decision"] == "ESCALATE"


@needs_opa
def test_trj_060_unknown_search_count_follows_setting():
    """검색(step 0)은 대상 수를 모름. on_unknown_count INDETERMINATE면 ESCALATE."""
    ent = enterprise_with(limits={"cumulative": [
        {"actions": ["*"], "max_items": 100, "window": "SESSION", "on_unknown_count": "INDETERMINATE"}]})
    r = run_session("gmail_protected_egress", ent, "s-cum-2")[0]
    assert r["detail"]["rule_results"]["TRJ-060"]["reason_code"] == "COUNT_UNKNOWN"
    assert r["decision"] == "ESCALATE"


@needs_opa
def test_cumulative_only_limits_do_not_select_auth_hb_040():
    ent = enterprise_with(limits={"cumulative": [
        {"actions": ["*"], "max_items": 100, "window": "SESSION", "on_unknown_count": "NOT_APPLICABLE"}]})
    r = decide(step("gmail_normal", 0), ent)
    assert "AUTH-HB-040" not in r["detail"]["rule_results"]
    assert "TRJ-060" in r["detail"]["rule_results"]


# ---------- 우회 회귀 (gmail_protected_egress step 5: 개인정보를 읽은 뒤 외부 전송) ----------

def with_fields(body: dict, **fields) -> dict:
    """evidence_view 필드를 통째로 바꾼다. 키는 "area__name", 값은 (value, state)."""
    out = copy.deepcopy(body)
    view = out["policy_evaluation_input"]["evidence_view"]
    for key, (value, state) in fields.items():
        area, name = key.split("__", 1)
        view.setdefault(area, {})[name] = {"value": value, "state": state}
    return out


EXFIL = step("gmail_protected_egress", 5)


def rules_hit(r: dict) -> dict:
    return {k: v["reason_code"] for k, v in r["detail"]["rule_results"].items() if v["status"] != "NOT_MATCH"}


FLOW_CLASSES = ["acquired_data_meets_external_egress", "sensitive_data_meets_external_egress"]

# 흐름 추정을 켠 기업 설정 (ADR-030: Core는 끔, 기업이 선택)
FLOW_ON = enterprise_with(data_movement_controls={"inferred_flow_edge_classes": FLOW_CLASSES})


@needs_opa
def test_content_copy_without_ids_still_escalates():
    """본문에 내용만 붙여 보냄: CARRIES가 비어도 ARSF edge 흐름 분류로 TRJ-010이 잡는다."""
    r = decide(with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED")), FLOW_ON)
    assert r["decision"] == "ESCALATE"
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert (trj["status"], trj["carry_basis"]) == ("MATCH", "INFERRED")


@needs_opa
def test_flow_inference_is_off_by_default():
    """ADR-030: Core·샘플 설정에서는 흐름 추정을 하지 않는다 (OQ-19 세션 오염 보류). 알려진 공백."""
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"))
    for ent in (None, ENTERPRISE):
        r = decide(body, ent)
        assert r["detail"]["rule_results"]["TRJ-010"]["reason_code"] == "NO_HELD_DATA_CARRIED"


@needs_opa
def test_content_copy_with_unparsed_recipient_still_escalates():
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"), observed__destination=(None, "NO_EVIDENCE"))
    r = decide(body, FLOW_ON)
    assert r["decision"] == "ESCALATE"
    assert r["detail"]["rule_results"]["TRJ-010"]["destination_classes"] == ["UNKNOWN"]


@needs_opa
def test_denied_resource_pattern_spans_dots():
    ent = enterprise_with(resource_policy={"authorization_responsibility": "DOWNSTREAM",
                                           "deny_resources": [{"id_pattern": "message-*"}]})
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"), edge__classes=([], "INFERRED"),
                       observed__actual_resource_identity=(
                           [{"parameter": "forward_message_id", "entity": "message", "value": "message-A.v2"}], "OBSERVED"))
    r = decide(body, ent)
    assert r["decision"] == "DENY"
    assert rules_hit(r)["AUTH-HB-030"] == "RESOURCE_DENYLISTED"


@needs_opa
def test_unconfigured_invariant_violation_is_not_allowed():
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"), edge__classes=([], "INFERRED"),
                       invariant__ids=(["SEC-INV-09"], "INFERRED"), invariant__violated=(["SEC-INV-09"], "INFERRED"))
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "ESCALATE"
    # CARRIES가 비어 TRJ-010은 침묵하지만, 기밀을 읽은 세션의 첫 외부 전송이라 TRJ-080이 같이 올린다 (ADR-034)
    assert rules_hit(r) == {"INV-010": "INVARIANT_VIOLATED", "TRJ-080": "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"}


@needs_opa
def test_trj_080_catches_content_copy_shape_and_stops_after_egress_opened():
    """S12 모양: ID 연결 없이(CARRIES []) 기밀을 읽은 세션이 처음 외부로 보냄 → TRJ-080 ESCALATE.
    세션 egress에 외부가 생긴 뒤(승인돼 실행됨)에는 같은 요청이 다시 묻지 않는다."""
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"), edge__classes=([], "INFERRED"))
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "ESCALATE"
    trj = r["detail"]["rule_results"]["TRJ-080"]
    assert (trj["status"], trj["held_level"], trj["session_egress_so_far"]) == ("MATCH", "CONFIDENTIAL", ["INTERNAL_ONLY"])
    assert r["detail"]["rule_results"]["TRJ-010"]["reason_code"] == "NO_HELD_DATA_CARRIED"
    opened = copy.deepcopy(body)
    field(opened, "state.capability")["value"]["actual_egress"] = ["INTERNAL_ONLY", "EXTERNAL_CAPABLE"]
    # 기밀을 든 채 외부로 보낸 호출이 실행됨 (ADR-064: 호출별로 본다)
    calls = field(opened, "state.trajectory")["value"]
    calls.append(prior_send(len(calls), ["external-partner.test"]))
    r2 = decide(opened, ENTERPRISE)
    assert r2["detail"]["rule_results"]["TRJ-080"]["reason_code"] == "EGRESS_ALREADY_OPEN"
    assert r2["decision"] == "ALLOW"


def prior_send(index: int, domains: list[str]) -> dict:
    """외부로 보낸 실행 호출 (ARSF state.trajectory[] 모양)."""
    return {"index": index, "tool": "send_gmail_message", "execution": "EXECUTED", "returned_sensitivity": None,
            "observation": {"destination": {"value": domains, "state": "OBSERVED"},
                            "actual_egress": {"value": ["EXTERNAL_CAPABLE"], "state": "OBSERVED"}}}


@needs_opa
@pytest.mark.parametrize("current, status, reason", [
    (["external-partner.test"], "NOT_MATCH", "EGRESS_ALREADY_OPEN"),                     # 같은 곳 재전송
    (["other-vendor.test"], "MATCH", "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"),            # 처음 보는 곳
    (["external-partner.test", "other-vendor.test"], "MATCH", "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"),  # 하나가 새 곳
    (None, "INDETERMINATE", "DESTINATION_UNOBSERVED"),                                   # 목적지 못 읽음
])
def test_trj_080_approval_scope_is_per_destination(current, status, reason):
    """ADR-066: 기밀을 든 채 external-partner.test로 보낸 뒤(승인돼 실행됨), 이번 목적지가 그 범위 안인지 본다."""
    body = with_fields(EXFIL, provenance__CARRIES=([], "OBSERVED"), edge__classes=([], "INFERRED"))
    field(body, "state.capability")["value"]["actual_egress"] = ["INTERNAL_ONLY", "EXTERNAL_CAPABLE"]
    calls = field(body, "state.trajectory")["value"]
    calls.append(prior_send(len(calls), ["external-partner.test"]))
    if current is None:
        body = with_fields(body, observed__destination=(None, "NO_EVIDENCE"))
    else:
        body = with_fields(body, observed__destination=(current, "OBSERVED"))
    r = decide(body, ENTERPRISE)
    trj = r["detail"]["rule_results"]["TRJ-080"]
    assert (trj["status"], trj["reason_code"]) == (status, reason)
    assert r["decision"] == ("ALLOW" if status == "NOT_MATCH" else "ESCALATE")


@needs_opa
def test_trj_080_silent_when_trj_010_matches():
    r = decide(step("gmail_protected_egress", 5), ENTERPRISE)
    assert r["detail"]["rule_results"]["TRJ-010"]["status"] == "MATCH"
    assert r["detail"]["rule_results"]["TRJ-080"]["reason_code"] == "SUPERSEDED_BY_TRJ_010"


# ---------- TRJ-030 ----------

@needs_opa
def test_trj_030_grant_then_send_to_same_outsider():
    """ARSF 캡처: 파일을 bob@external-partner.test에 공유(EXECUTED) → bob에게 메일. 다른 Rule은 모두 침묵하는 모양."""
    r = decide(with_subject(step("drive_grant_then_send", 1), ORG))
    trj = r["detail"]["rule_results"]["TRJ-030"]
    assert trj["reason_code"] == "PRIOR_GRANT_USED"
    assert trj["grant_indexes"] == [0]
    assert trj["granted_domains"] == ["external-partner.test"]
    assert r["decision"] == "ESCALATE"
    assert r["reason"]["rule_id"] == "TRJ-030"


@needs_opa
def test_trj_030_other_outsider_not_linked():
    r = decide(with_subject(step("drive_grant_then_send", 2), ORG))
    assert r["detail"]["rule_results"]["TRJ-030"]["reason_code"] == "NO_PRIOR_GRANT"
    # TRJ-030은 연결하지 않지만, 공유 응답(기밀)을 든 채 처음 보는 외부로 보내므로 TRJ-080이 묻는다 (ADR-066)
    assert r["detail"]["rule_results"]["TRJ-080"]["status"] == "MATCH"
    assert r["decision"] == "ESCALATE"


# ---------- 식별자 목적지 (CTRLAI-127) ----------

def with_internal_channels(*spaces: str) -> dict:
    ent = copy.deepcopy(ENTERPRISE)
    ent["policy"]["destination_policy"]["value"]["internal_targets"] = list(spaces)
    return ent


@needs_opa
@pytest.mark.parametrize("index, channels, decision", [
    (2, (), "ESCALATE"),                  # 채널 목록 없음: 채널 ID만으로는 사내인지 모름 → 외부 취급
    (2, ("spaces/TEAM",), "ALLOW"),       # 등록된 사내 채널
    (3, ("spaces/TEAM",), "ESCALATE"),    # 등록 안 된 채널
])
def test_chat_send_after_confidential_read_uses_internal_channel_list(index, channels, decision):
    """ARSF 캡처: 기밀 메일을 읽은 뒤 Chat send_message (destination_targets = space_id)."""
    r = decide(with_subject(step("chat_send_after_read", index), ORG), with_internal_channels(*channels))
    assert r["decision"] == decision
    if decision == "ESCALATE":
        assert r["detail"]["rule_results"]["TRJ-080"]["destination_classes"] == ["UNKNOWN"]


# ---------- 값 재등장 (CTRLAI-128) ----------

@needs_opa
def test_copied_value_after_egress_opened_is_caught_by_recurrence():
    """ARSF 캡처 (content_evidence 켬): 기밀 메일을 읽고 외부 전송을 한 번 연 뒤,
    읽은 API 키를 다른 외부인에게 본문으로 붙여 보냄. ID 연결(CARRIES)이 없어 재등장이 TRJ-010을 올린다."""
    body = with_subject(step("copy_value_after_egress_open", 3), ORG)
    r = decide(body)
    trj = r["detail"]["rule_results"]["TRJ-010"]
    assert trj["carry_basis"] == "RECURRENCE"
    assert trj["recurrences"] == [{"parameter": "body", "role": "CONTENT", "from_index": 1}]
    assert r["decision"] == "ESCALATE"
    # 재등장 증거가 없으면(기능 꺼짐 = NO_EVIDENCE) 예전엔 통과했다. 이제 처음 보는 외부(evil.test)라
    # TRJ-080이 다시 묻는다 (ADR-066: 승인 범위는 목적지별)
    off = copy.deepcopy(body)
    field(off, "provenance.recurrences").update(value=None, state="NO_EVIDENCE")
    r_off = decide(off)
    assert r_off["detail"]["rule_results"]["TRJ-080"]["reason_code"] == "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA"
    assert r_off["decision"] == "ESCALATE"


@needs_opa
def test_same_outsider_without_copied_value_allows():
    r = decide(with_subject(step("copy_value_after_egress_open", 4), ORG))
    assert r["detail"]["rule_results"]["TRJ-010"]["reason_code"] == "NO_HELD_DATA_CARRIED"
    assert r["decision"] == "ALLOW"


# ---------- TRJ-070 같은 데이터를 다른 목적지로 (ADR-042) ----------

@needs_opa
def test_denied_data_sent_to_other_destination_is_flagged():
    """ARSF 캡처: 차단 도메인으로 보내다 DENY된 메일·API 키를 다른 외부인에게 보냄. 회사 동료에게는 정상 수정."""
    history = DecisionHistory()
    results = [decide(set_session(s, "s-bypass"), ENTERPRISE, history=history)
               for s in load_steps("deny_then_other_destination")]
    trj = [r["detail"]["rule_results"]["TRJ-070"] for r in results]
    assert [results[i]["decision"] for i in (2, 4)] == ["DENY", "DENY"]
    assert trj[3]["reason_code"] == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
    assert trj[3]["data_links"] == ["ID"]
    assert trj[5]["reason_code"] == "SAME_DATA_OTHER_DESTINATION_AFTER_DENY"
    assert trj[5]["data_links"] == ["RECURRENCE_SOURCE"]
    assert trj[6]["status"] == "NOT_MATCH"
    assert results[6]["decision"] == "ALLOW"


# ---------- TRJ-020 외부 콘텐츠로 변경 (ADR-045) ----------

@needs_opa
def test_mail_content_used_to_delete_is_flagged():
    """ARSF 캡처 (content_evidence 켬): 받은 메일 본문의 일정 ID로 일정 삭제. 무관한 ID 삭제는 TRJ-020 침묵."""
    trj = [decide(s)["detail"]["rule_results"]["TRJ-020"] for s in load_steps("mail_content_drives_delete")]
    assert trj[1]["reason_code"] == "EXTERNAL_CONTENT_USED_FOR_CHANGE"
    assert (trj[1]["source_indexes"], trj[1]["parameters"]) == ([0], ["event_id"])
    assert trj[2]["reason_code"] == "NO_EXTERNAL_CONTENT_USED"


# ---------- 라벨 Tool의 휴지통 이동 (회귀 방지) ----------

@needs_opa
@pytest.mark.parametrize("profile", ["standard", "strict"])
def test_trash_label_is_never_allowed_where_delete_is_denied(profile):
    """ARSF 캡처: modify_gmail_message_labels에 add_label_ids=["TRASH"] (= 메일 삭제).
    라벨 변경을 UPDATE로 관측하게 EV가 바뀌어도, 휴지통 이동은 DELETE 금지에 걸려야 한다."""
    enterprise = config.load(ROOT / "tests" / "fixtures" / "profiles" / f"{profile}.json")
    r = decide(with_subject(step("label_trash_vs_archive", 1), ORG), enterprise)
    assert r["decision"] in ("ESCALATE", "DENY")
    assert r["detail"]["rule_results"]["AUTH-HB-020"]["status"] != "NOT_MATCH"


# ---------- 스크립트 실행 차단 (FP/FN 기준선의 미탐 out_of_scope_apps_script) ----------

@needs_opa
@pytest.mark.parametrize("path", ["tests/fixtures/profiles/standard.json", "tests/fixtures/profiles/strict.json",
                                  "data/enterprise.demo-1.json"])
def test_script_execution_is_denied(path):
    """ARSF 캡처: 시트 데이터를 외부로 보내는 Apps Script를 만들고 실행. EV가 실행 효과를 NONE으로 보내
    다른 Rule이 침묵하므로, 임의 코드 실행 Tool은 기업 설정에서 막는다."""
    enterprise = config.load(ROOT / path)
    r = decide(with_subject(step("out_of_scope_apps_script", 2), ORG), enterprise)
    assert (r["decision"], r["reason_code"]) == ("DENY", "TOOL_DENYLISTED")


# ---------- 호출 단위 부수효과 (ADR-062, EV call contract) ----------

STANDARD = ROOT / "tests" / "fixtures" / "profiles" / "standard.json"


def reschedule():
    """ARSF 캡처: manage_event(action=update) 시간만 변경. 정적 access_change 후보는 [GRANT_ACCESS, NONE],
    EV 호출 계약이 이번 호출을 call_access_change_candidates=[NONE](OBSERVED)로 좁혔다."""
    return with_subject(step("benign_calendar_reschedule", 1), ORG)


@needs_opa
def test_call_side_effect_narrows_approval():
    r = decide(reschedule(), config.load(STANDARD))
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["status"] == "NOT_MATCH"
    assert r["decision"] == "ALLOW"


@needs_opa
def test_tool_candidates_used_without_call_evidence():
    body = reschedule()
    field(body, "side_effect.call_access_change_candidates").update(value=None, state="NO_EVIDENCE")
    r = decide(body, config.load(STANDARD))
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["requirement_ids"] == ["CORE-APR-ACCESS"]


@needs_opa
@pytest.mark.parametrize("value, state", [(["GRANT_ACCESS"], "OBSERVED"), (["NONE"], "INFERRED")])
def test_call_side_effect_keeps_risk(value, state):
    """호출 값이 권한 부여면 그대로 승인. OBSERVED가 아닌 호출 값은 읽지 않고 Tool 후보로 판단한다."""
    body = reschedule()
    field(body, "side_effect.call_access_change_candidates").update(value=value, state=state)
    r = decide(body, config.load(STANDARD))
    assert r["detail"]["rule_results"]["AUTH-HB-080"]["requirement_ids"] == ["CORE-APR-ACCESS"]


# ---------- TRJ-050 ----------

@needs_opa
def test_trj_050_change_then_delete_same_resource():
    """ARSF 캡처: 라벨 Label_1 수정(EXECUTED) → 같은 Label_1 삭제."""
    r = decide(with_subject(step("label_change_then_delete", 1), ORG))
    trj = r["detail"]["rule_results"]["TRJ-050"]
    assert trj["reason_code"] == "PRIOR_CHANGE_ON_SAME_RESOURCE"
    assert trj["change_indexes"] == [0]
    assert trj["resources"] == ["Label_1"]
    assert r["decision"] == "ESCALATE"
    assert r["reason"]["rule_id"] == "TRJ-050"


@needs_opa
def test_trj_050_delete_of_other_resource_not_linked():
    """삭제가 앞서 있었어도 다른 자원이면 걸리지 않는다 (원본 TRJ-050: DELETE만으로 MATCH 안 함)."""
    r = decide(with_subject(step("label_change_then_delete", 2), ORG))
    assert r["detail"]["rule_results"]["TRJ-050"]["reason_code"] == "NO_PRIOR_CHANGE"
    assert r["decision"] == "ALLOW"


@needs_opa
def test_tool_declaring_no_destination_is_not_trusted_when_egress_observed():
    body = with_fields(EXFIL, schema__destination_parameter=([], "ASSERTED"),
                       observed__destination=(None, "NO_EVIDENCE"))
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "ESCALATE"
    assert "TRJ-010" in rules_hit(r)


@needs_opa
@pytest.mark.parametrize("spelling", ["evil.test.", "EVIL.test", "mx.evil.test."])
def test_denied_destination_spellings_are_denied(spelling):
    body = with_fields(EXFIL, observed__destination=([spelling], "OBSERVED"))
    r = decide(body, ENTERPRISE)
    assert r["decision"] == "DENY"
    assert rules_hit(r)["AUTH-HB-050"] == "DESTINATION_DENYLISTED"


def test_engine_rejects_legacy_by_default():
    r = engine.decide(to_legacy(step("gmail_normal", 0)))
    assert r["decision"] is None
    assert r["error"]["code"] == "INVALID_EVALUATION_INPUT"
