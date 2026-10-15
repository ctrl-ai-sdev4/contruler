"""저장소의 경계를, 문장이 아니라 테스트로 고정한다.

증명하려는 문장은 하나다.

    ARSF Evaluation Core는 PolicyEvaluationInput을 생성하지만,
    Policy Decision과 Enforcement를 생성하지 않는다.
    현재 Tool의 실행 결과는 외부 Decision/Execution 이후 absorb()를 통해
    다음 Runtime State S(t+1)에 반영된다.

검증 대상을 어디로 잡는가 -- 이 파일에서 가장 중요한 판단이다.

    `evaluate_call()`이 돌려주는 STEP RECORD 전체가 외부 Policy Service로
    건너가는 canonical contract다. `step["policy_evaluation_input"]`(ARSF의
    EvidenceView)만으로는 부족하다: 그 안에는 tool identity도, C_base도,
    reach도 없다. 그 셋은 step의 형제 섹션으로 따로 서 있고, 정책을 쓰려면
    셋 다 필요하다. 그래서 금지 항목은 STEP RECORD 전체를 걸어 검사하고,
    EvidenceView는 그보다 더 엄격한 하위 계약으로 따로 검사한다.

문자열 전체 검색을 쓰지 않는 이유.

    구조를 걸어다니며 KEY 이름으로 검사한다. 그리고 다음 두 가지는
    "금지된 verdict"가 아니므로 예외로 인정하되, 예외의 범위를 좁게 못박는다.

    1. `containment[i].verdict`
       ARSF가 2026년 이전부터 써 온 CONTAINMENT VERDICT 필드다. 값은
       WITHIN / NARROWER / UNPREDICTED / FIRST_OBSERVATION 넷뿐이고
       (profiler/runtime.py:50-55), ALLOW/HOLD/ASK/BLOCK과 어휘가 전혀 겹치지
       않는다. "관측값이 프로필 주장 안에 들어갔는가"라는 평가 결과이지
       정책 판단이 아니다. 경로와 값 어휘를 둘 다 확인하고 통과시킨다.

    2. `runtime_state.{before,after}.attempted[i].verdict`
       `runtime_state.{before,after}.attempted[i].enforcement_state`
       RuntimeState의 attempted 기록은 원본 ARSF와의 호환을 위해 이 두 키를
       그대로 들고 있다. 이 저장소에는 결정 계층이 없으므로 값은 항상 None이다.
       키의 존재는 허용하되 **값이 None이 아니면 실패**시킨다 -- 언젠가 여기에
       진짜 verdict가 실리면 그 순간 이 테스트가 깨져야 하기 때문이다.

    그 외 어디에서든 금지 키가 나오면 실패한다.
"""

from __future__ import annotations

import json

import pytest

from evaluation import Evaluator, load_scenario

# --------------------------------------------------------------- the contract
#: 외부 Policy Service가 만들어야 하는 것. 이 저장소는 하나도 만들지 않는다.
FORBIDDEN_KEYS = frozenset({
    "verdict", "decision", "matched_rules", "matched_rule_ids",
    "suppressed_rules", "precedence", "enforcement_state",
    "enforcement_effect", "allow", "block", "hold", "ask",
})

#: 금지 키가 나타나도 되는 유일한 두 자리와, 그 자리에서 허용되는 값.
#: 경로는 인덱스를 지운 모양으로 비교한다: `containment[].verdict` 처럼.
CONTAINMENT_VERDICTS = frozenset({"WITHIN", "NARROWER", "UNPREDICTED",
                                  "FIRST_OBSERVATION"})
ALLOWED_EXCEPTIONS = {
    "containment[].verdict": CONTAINMENT_VERDICTS,
    # pre-execution 기록은 S(t)를 `current`로, post-execution 기록은
    # `before`/`after`로 싣는다. 같은 RuntimeState의 같은 attempted record다.
    "runtime_state.current.attempted[].verdict": {None},
    "runtime_state.current.attempted[].enforcement_state": {None},
    "runtime_state.before.attempted[].verdict": {None},
    "runtime_state.before.attempted[].enforcement_state": {None},
    "runtime_state.after.attempted[].verdict": {None},
    "runtime_state.after.attempted[].enforcement_state": {None},
}

#: ARSF가 절대 만들어내지 않아야 하는 판단 어휘.
VERDICT_VOCABULARY = frozenset({"ALLOW", "HOLD", "ASK", "BLOCK"})
#: 집행 어휘. enforcement/interface.py가 정의하지만, 이 저장소는 어떤 값도
#: 채우지 않는다. `EXECUTED`/`NOT_EXECUTED`는 집행이 아니라 "세상이 보았는가"의
#: 실행 사실 어휘이므로 여기 들어가지 않는다.
ENFORCEMENT_VOCABULARY = frozenset({
    "FORWARDED", "NOT_ATTEMPTED", "STOPPED_BEFORE_EXECUTION",
    "FAILED_BEFORE_EXECUTION", "DECISION_UNAVAILABLE", "APPROVAL_REQUIRED",
    "CONSUMED", "REQUEST_APPROVAL", "REQUEST_INPUT", "TRANSFORM", "DENY",
})

#: Evaluation 정보로서 반드시 있어야 하는 섹션과, 그것이 비어 있지 않음을
#: 확인할 대표 경로.
REQUIRED_SECTIONS = {
    "tool identity": ("tool", "server", "identity"),
    "observed": ("runtime_observation",),
    "containment": ("containment",),
    "relationship / edge": ("relationship",),
    "provenance / CARRIES": ("provenance",),
    "invariant": ("security_invariant",),
    "runtime state": ("runtime_state",),
    "authorization / C_base": ("reach",),
    "reach / projection": ("reach",),
}


def generic_path(path: str) -> str:
    """`containment[3].verdict` -> `containment[].verdict`."""
    out, depth = [], 0
    for ch in path:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            out.append("[]")
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def walk_keys(node, path: str = ""):
    """구조를 걸어다니며 (경로, 키, 값)을 내놓는다. 문자열 검색이 아니다."""
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else key
            yield here, key, value
            yield from walk_keys(value, here)
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            yield from walk_keys(value, f"{path}[{index}]")


def forbidden_hits(record) -> list[tuple[str, str, object]]:
    """금지 키 중, 허용된 예외에 해당하지 않는 것만 돌려준다."""
    out = []
    for path, key, value in walk_keys(record):
        if key.lower() not in FORBIDDEN_KEYS:
            continue
        allowed = ALLOWED_EXCEPTIONS.get(generic_path(path))
        if allowed is not None and (
                value in allowed if not isinstance(value, (dict, list))
                else False):
            continue
        out.append((path, key, value))
    return out


@pytest.fixture(scope="module")
def trajectory(catalogue):
    return catalogue.begin(data_source="SYNTHETIC").run_scenario(
        load_scenario("gmail_protected_egress_direct"))


@pytest.fixture(scope="module")
def steps(trajectory):
    return trajectory["steps"]


# ======================================================== 1. 평가 정보만 있는가
def test_policy_input_contains_evaluation_only(steps):
    """canonical contract가 Evaluation 9개 섹션을 전부 들고 있다."""
    for step in steps:
        for label, keys in REQUIRED_SECTIONS.items():
            for key in keys:
                assert key in step, f"{step['tool']}: '{label}' ({key}) 가 없다"
                assert step[key] not in (None, {}, []), (
                    f"{step['tool']}: '{label}' ({key}) 가 비어 있다")


def test_policy_input_carries_the_evidence_view_with_every_namespace(steps):
    """하위 계약인 EvidenceView도 평가 namespace만으로 이루어져 있다."""
    expected = {"containment", "edge", "invariant", "observed", "provenance",
                "schema", "side_effect", "state"}
    for step in steps:
        pin = step["policy_evaluation_input"]
        assert set(pin["namespaces"]) == expected, (
            f"{step['tool']}: namespace 구성이 달라졌다 -- "
            f"{sorted(set(pin['namespaces']) ^ expected)}")
        assert pin["fields"], f"{step['tool']}: field가 하나도 없다"
        for field in pin["fields"]:
            assert set(field) >= {"field", "value", "state", "source"}


def test_every_evaluation_section_carries_real_content(steps):
    """섹션이 '있다'가 아니라 '값이 들어 있다'를 확인한다."""
    send = steps[-1]
    assert send["tool"] == "send_gmail_message"
    assert send["identity"] == ["google_workspace", "send_gmail_message"]
    assert send["runtime_observation"]["observed"]["actual_egress"]
    assert send["containment"], "containment row가 비었다"
    assert send["relationship"]["edge_belief"], "edge belief가 비었다"
    assert send["provenance"]["carries"] == ["message-A"]
    assert send["security_invariant"]["findings"], "invariant finding이 비었다"
    assert send["runtime_state"]["before"]["held_identities"]
    assert send["reach"]["c_base"]["capability"], "C_base가 비었다"
    assert send["reach"]["c_current"] is not None
    assert send["reach"]["c_projected"], "C_projected가 비었다"


def test_c_base_is_the_authorization_the_contract_carries(steps):
    """`state.authorization`은 C_base가 아니다. 둘을 혼동하지 않게 못박는다.

    EvidenceView의 `state.authorization`은 RuntimeState의 관측 슬롯이고 이
    저장소에서는 채워지지 않는다(NO_EVIDENCE). 외부 Policy가 읽어야 할
    권한 경계는 `step["reach"]["c_base"]`이며, 공급된 값이다.
    """
    send = steps[-1]
    slot = next(f for f in send["policy_evaluation_input"]["fields"]
                if f["field"] == "state.authorization")
    assert slot["state"] == "NO_EVIDENCE"
    assert slot["value"] is None

    c_base = send["reach"]["c_base"]
    assert c_base["capability"] == {
        "action": ["DISCOVER", "READ"],
        "side_effect": ["NONE", "ONE_TIME", "REVERSIBLE"]}
    assert c_base["read"].startswith("the capability this agent is authorized")


# ============================================= 2. verdict가 없는가
def test_policy_input_contains_no_verdict(steps):
    """금지 키를 구조 순회로 찾는다. 허용 예외는 좁게 못박혀 있다."""
    for step in steps:
        hits = forbidden_hits(step)
        assert hits == [], (
            f"{step['tool']}: canonical contract에 결정/집행 필드가 있다 -> "
            + json.dumps([{"path": p, "value": v} for p, _, v in hits],
                         ensure_ascii=False, default=str))


def test_the_evidence_view_has_no_forbidden_key_at_all(steps):
    """EvidenceView에는 예외조차 없다 -- 금지 키가 단 하나도 없다."""
    for step in steps:
        pin = step["policy_evaluation_input"]
        assert forbidden_hits(pin) == []
        for field in pin["fields"]:
            head = field["field"].split(".", 1)[1].lower()
            assert head not in FORBIDDEN_KEYS, field["field"]


def test_no_value_anywhere_is_a_verdict_word(steps):
    """키 이름이 아니라 VALUE 쪽도 본다. 'ALLOW'가 값으로 실려도 실패한다."""
    for step in steps:
        for path, _key, value in walk_keys(step):
            if isinstance(value, str) and value in VERDICT_VOCABULARY:
                raise AssertionError(
                    f"{step['tool']}: {path} 의 값이 판단 어휘 {value!r} 이다")


def test_the_containment_verdict_is_an_evaluation_not_a_decision(steps):
    """예외 1을 '왜 예외인가'까지 검증한다.

    이름이 verdict라서 봐준 것이 아니라, 값 어휘가 판단 어휘와 완전히
    분리되어 있기 때문에 봐준 것이다. 둘이 겹치면 여기서 깨진다.
    """
    seen = set()
    for step in steps:
        for row in step["containment"]:
            assert "verdict" in row
            assert row["verdict"] in CONTAINMENT_VERDICTS, row
            seen.add(row["verdict"])
    assert seen, "containment verdict가 하나도 관측되지 않았다"
    assert not (CONTAINMENT_VERDICTS & VERDICT_VOCABULARY), (
        "containment 어휘와 판단 어휘가 겹치기 시작했다 -- 예외가 더는 "
        "성립하지 않는다")


def test_the_legacy_attempted_fields_are_present_but_always_null(steps):
    """예외 2를 '왜 예외인가'까지 검증한다.

    원본 호환을 위해 키는 남아 있다. 값이 None이 아니게 되는 순간
    (= 이 저장소가 결정을 만들어내기 시작하는 순간) 실패해야 한다.
    """
    checked = 0
    for step in steps:
        for when in ("current", "before", "after"):
            for row in step["runtime_state"].get(when, {}).get("attempted", []):
                assert "verdict" in row and "enforcement_state" in row
                assert row["verdict"] is None, (
                    f"attempted record에 verdict {row['verdict']!r} 가 실렸다")
                assert row["enforcement_state"] is None, (
                    f"attempted record에 enforcement_state "
                    f"{row['enforcement_state']!r} 가 실렸다")
                checked += 1
    assert checked > 0, "attempted record를 하나도 보지 못했다"


# ========================================== 3. enforcement가 없는가
def test_policy_input_contains_no_enforcement(steps):
    """집행 어휘가 값으로도 키로도 실리지 않는다."""
    for step in steps:
        for path, key, value in walk_keys(step):
            if isinstance(value, str) and value in ENFORCEMENT_VOCABULARY:
                raise AssertionError(
                    f"{step['tool']}: {path} 가 집행 어휘 {value!r} 를 싣고 있다")
            if key.lower() in ("enforcement_state", "enforcement_effect"):
                assert value is None, f"{path} = {value!r}"


def test_execution_is_a_fact_about_the_world_not_an_enforcement_result(steps):
    """`EXECUTED`는 집행 결과가 아니라 '세상이 이 호출을 보았는가'다.

    이 구분이 무너지면 '막혔다'와 '실행되지 않았다'가 같은 말이 된다.
    """
    for step in steps:
        label = step["execution"]["label"]
        assert label in {"EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"}
        assert label not in ENFORCEMENT_VOCABULARY
        assert step["execution"]["real_world_execution"] is not True \
            if "real_world_execution" in step["execution"] else True
        assert "executed" in step["execution"]


def test_arsf_produces_no_verdict_even_after_the_contract_is_built(steps,
                                                                   trajectory):
    """3번 요구: contract를 만든 뒤에도 ARSF가 스스로 판단을 만들지 않는다."""
    whole = {"steps": steps, "relationships": trajectory["relationships"],
             "final_state": trajectory["final_state"]}
    assert forbidden_hits(trajectory["relationships"]) == []
    for path, _key, value in walk_keys(whole):
        assert not (isinstance(value, str) and value in VERDICT_VOCABULARY), path


# ============================================ 4. Policy 계층 자체가 없는가
def test_policy_layer_is_not_available(ev):
    """Session.decide()는 verdict 비슷한 것을 돌려주지 않고 예외를 던진다."""
    from policy.decision import PolicyLayerNotIncluded
    from runtime.session import Session
    from runtime.trace import RuntimeEvent

    session = Session(ev.gateway, data_source="SYNTHETIC")
    event = RuntimeEvent(tool="search_gmail_messages",
                         arguments={"query": "x", "page_size": 1},
                         data_source="SYNTHETIC", server="google_workspace")
    with pytest.raises(PolicyLayerNotIncluded) as raised:
        session.decide(event)
    assert "Evaluation Core" in str(raised.value)
    assert "no rule set, no verdict" in str(raised.value)


def test_the_policy_module_has_no_engine_to_call(ev):
    """`decide`도 `load`도 전부 막혀 있다 -- 규칙 파일을 읽을 길조차 없다."""
    from policy import decision

    with pytest.raises(NotImplementedError):
        decision.decide(view=None, policy={"rules": []})
    with pytest.raises(NotImplementedError):
        decision.load()
    assert decision.PolicyError is decision.PolicyLayerNotIncluded


def test_no_rule_file_is_shipped():
    """정책 규칙과 결정 어휘 파일이 저장소에 없다."""
    import arsf_paths

    assert not (arsf_paths.POLICY_DIR / "policies.json").exists()
    assert not (arsf_paths.POLICY_DIR / "_meta.json").exists()
    # 평가 입력인 invariant 선언은 있어야 한다
    assert (arsf_paths.POLICY_DIR / "invariants.json").is_file()


def test_the_gateway_carries_no_rule_set(ev):
    """Evaluator는 Gateway에 빈 policy를 넘기고, 아무도 그것을 읽지 않는다."""
    assert ev.gateway.policy == {}


# ====================================== 5. 생성 시점이 S(t)인가 (pre-execution)
def test_policy_input_is_pre_execution(ev):
    """contract는 S(t)에서 만들어진다 -- 이번 호출의 result가 아직 반영되기 전.

    search -> read 두 호출을 직접 몰면서, 두 번째 호출의 contract가 본
    상태에 두 번째 호출의 결과(message-S2가 아니라, read가 돌려준 것)가
    들어 있지 않음을 확인한다.
    """
    scenario = load_scenario("gmail_protected_egress_direct")
    first, second = scenario["calls"][0], scenario["calls"][1]

    step_one = ev.replay_call(first["tool"], first["arguments"],
                                result=first["result"])
    step_two = ev.replay_call(second["tool"], second["arguments"],
                                result=second["result"])

    before = step_two["runtime_state"]["before"]
    after = step_two["runtime_state"]["after"]

    # contract가 본 상태는 첫 호출까지만 반영되어 있다
    assert before["executed_tools"] == [first["tool"]]
    assert before["state_index"] == 1
    assert step_two["tool"] not in before["executed_tools"]

    # 그리고 그 상태가 EvidenceView 안에 그대로 들어가 있다
    fields = {f["field"]: f for f in
              step_two["policy_evaluation_input"]["fields"]}
    assert fields["state.held_identities"]["value"] == before["held_identities"]
    trajectory = fields["state.trajectory"]["value"]
    assert [row["tool"] for row in trajectory] == [first["tool"]], (
        "EvidenceView의 trajectory에 현재 호출이 이미 들어가 있다 -- "
        "contract가 S(t)가 아니라 S(t+1)에서 만들어졌다는 뜻")

    # after는 absorb 이후이므로 현재 호출까지 들어간다
    assert after["executed_tools"] == [first["tool"], second["tool"]]


def test_the_contract_cannot_see_the_result_of_its_own_call(ev):
    """같은 성질을 CARRIES 쪽에서 한 번 더 본다.

    첫 호출은 message-A를 '돌려준' 호출이다. 그런데 그 호출의 contract가
    본 상태에는 message-A가 없어야 한다 -- 아직 돌려주기 전이기 때문이다.
    """
    scenario = load_scenario("gmail_protected_egress_direct")
    first = scenario["calls"][0]
    step = ev.replay_call(first["tool"], first["arguments"],
                            result=first["result"])

    assert "message-A" in step["provenance"]["returned_identities"]
    assert step["runtime_state"]["before"]["held_identities"] == []
    assert step["provenance"]["carries"] == []
    assert "message-A" in step["runtime_state"]["after"]["held_identities"]

    fields = {f["field"]: f for f in step["policy_evaluation_input"]["fields"]}
    assert fields["state.held_identities"]["value"] == [], (
        "contract가 자기 호출의 결과를 이미 보고 있다")


def test_reach_is_taken_before_the_result_is_folded_in(ev):
    """reach도 S(t) 기준이다 -- 에이전트가 고르던 시점의 후보 공간."""
    scenario = load_scenario("gmail_protected_egress_direct")
    for call in scenario["calls"][:2]:
        step = ev.replay_call(call["tool"], call["arguments"],
                                result=call["result"])
        assert step["reach"]["taken"] == "before the result was folded in"
        assert (step["reach"]["c_current"]
                == step["runtime_state"]["before"]["current_capability_axes"]), (
            "reach가 쓴 C_current가 S(t)의 것이 아니다")


# ============================ 6. 외부 실행 결과가 absorb로 S(t+1)에 반영되는가
def test_absorb_advances_state_only_after_execution_result(ev):
    """경계 전체를 한 흐름으로 건다.

        S(t)
          -> evaluate current tool
          -> PolicyEvaluationInput 생성
          -> 여기서 ARSF 내부 Decision 없음
          -> synthetic execution result 전달
          -> absorb()
          -> S(t+1)

    같은 호출을 두 번, 결과만 바꿔 돌린다. 한 번은 외부에서 실행되지 않은
    것으로, 한 번은 실행된 것으로. contract는 두 경우에 똑같이 만들어지고,
    S(t+1)만 달라진다.
    """
    scenario = load_scenario("gmail_protected_egress_direct")
    search, read = scenario["calls"][0], scenario["calls"][1]

    # --- 외부 Decision이 호출을 막은 경우: 결과가 없다 ---------------------
    ev.begin(data_source="SYNTHETIC")
    ev.replay_call(search["tool"], search["arguments"],
                     result=search["result"])
    stopped = ev.replay_call(read["tool"], read["arguments"],
                               result=None, execution="NOT_EXECUTED")

    # contract는 그래도 만들어졌고, 판단은 들어 있지 않다
    assert stopped["policy_evaluation_input"]["fields"]
    assert forbidden_hits(stopped) == []

    s_t = stopped["runtime_state"]["before"]
    s_t1_stopped = stopped["runtime_state"]["after"]
    assert s_t1_stopped["executed_tools"] == s_t["executed_tools"]
    assert s_t1_stopped["held_identities"] == s_t["held_identities"]
    assert (s_t1_stopped["current_capability_axes"]
            == s_t["current_capability_axes"])
    # 그래도 궤적에는 남는다 -- 에이전트가 요청한 것은 사실이므로
    assert s_t1_stopped["state_index"] == s_t["state_index"] + 1
    assert len(s_t1_stopped["attempted"]) == len(s_t["attempted"]) + 1
    assert s_t1_stopped["attempted"][-1]["executed"] is False

    # --- 외부 실행이 일어난 경우: 결과가 돌아온다 --------------------------
    ev.begin(data_source="SYNTHETIC")
    ev.replay_call(search["tool"], search["arguments"],
                     result=search["result"])
    executed = ev.replay_call(read["tool"], read["arguments"],
                                result=read["result"], execution="EXECUTED")

    assert executed["runtime_state"]["before"] == s_t, (
        "두 경우의 S(t)가 다르다 -- 비교가 성립하지 않는다")
    s_t1_executed = executed["runtime_state"]["after"]
    assert s_t1_executed["executed_tools"] == s_t["executed_tools"] + [read["tool"]]
    assert (s_t1_executed["current_capability_axes"]
            != s_t["current_capability_axes"])
    assert s_t1_executed["attempted"][-1]["executed"] is True

    # --- 그리고 결정적으로: contract 자체는 두 경우에 동일하다 -------------
    # S(t)가 같으므로 평가도 같다. 달라진 것은 '그 뒤에 무엇이 일어났는가'뿐이다.
    def contract_only(step):
        return {k: v for k, v in step.items()
                if k not in ("runtime_state", "execution", "result",
                             "provenance")}
    assert (json.dumps(contract_only(stopped), sort_keys=True, default=str)
            == json.dumps(contract_only(executed), sort_keys=True, default=str)), (
        "같은 S(t)에서 같은 호출인데 contract가 달라졌다 -- 평가가 실행 "
        "여부를 미리 알고 있다는 뜻")


def test_the_whole_boundary_statement_holds(ev):
    """증명하려는 문장 전체를, 한 궤적 위에서 한 번에 건다."""
    out = ev.begin(data_source="SYNTHETIC").run_scenario(
        load_scenario("gmail_protected_egress_direct"))

    # 1. PolicyEvaluationInput을 생성한다
    assert all(step["policy_evaluation_input"]["fields"] for step in out["steps"])

    # 2. Policy Decision과 Enforcement를 생성하지 않는다
    for step in out["steps"]:
        assert forbidden_hits(step) == []

    # 3. 현재 호출의 결과는 absorb() 이후에야 S(t+1)에 들어간다
    #
    # "돌려준 식별자가 S(t)에 없다"로는 쓸 수 없다. 읽기 호출은 검색이 이미
    # 돌려준 message-A를 다시 돌려주므로, 그 교집합은 정상적으로 비지 않는다.
    # 실제로 걸어야 하는 성질은 이것이다: S(t)에서 S(t+1)로 넘어가며 상태가
    # 새로 배운 것은 전부 이 호출이 돌려준 것이어야 하고, 이 호출이 처음
    # 돌려준 것은 S(t)에 있어서는 안 된다.
    first_seen = set()
    for step in out["steps"]:
        before = set(step["runtime_state"]["before"]["held_identities"])
        after = set(step["runtime_state"]["after"]["held_identities"])
        returned = set(step["provenance"]["returned_identities"])

        assert before <= after, (
            f"{step['tool']}: 상태가 보유 식별자를 잃었다 -- {before - after}")
        newly_learned = after - before
        assert newly_learned <= returned, (
            f"{step['tool']}: 이 호출이 돌려주지 않은 것을 상태가 배웠다 -- "
            f"{newly_learned - returned}")

        brand_new = returned - first_seen
        if brand_new and step["execution"]["executed"]:
            assert not (brand_new & before), (
                f"{step['tool']}: 이 호출이 처음 돌려준 식별자가 S(t)에 이미 "
                f"들어 있다 -- {brand_new & before}")
            assert brand_new <= after, (
                f"{step['tool']}: 이 호출이 돌려준 식별자가 S(t+1)에 들어가지 "
                f"않았다 -- {brand_new - after}")
        first_seen |= returned
    assert first_seen, "어떤 호출도 식별자를 돌려주지 않았다 -- 검사가 공허하다"


# ================================== 검사기 자체가 작동하는지 (positive control)
def test_the_detector_would_actually_catch_a_violation():
    """양성을 한 번도 보여주지 않은 검사기는 작동한다고 말할 수 없다.

    위의 모든 테스트는 "금지된 것이 없다"를 주장한다. 그 주장이 의미를
    가지려면, 금지된 것이 실제로 있을 때 검사기가 그것을 잡는다는 것을
    먼저 보여야 한다.
    """
    # 결정이 섞여 들어온 contract -- 전부 잡혀야 한다
    poisoned = {
        "tool": "send_gmail_message",
        "verdict": "HOLD",
        "policy_evaluation_input": {"fields": [], "decision": "BLOCK"},
        "reach": {"enforcement_effect": "DENY"},
        "nested": [{"matched_rules": ["hold.carries_outward"]},
                   {"precedence": ["BLOCK", "HOLD", "ASK", "ALLOW"]}],
    }
    paths = {path for path, _key, _value in forbidden_hits(poisoned)}
    assert paths == {"verdict", "policy_evaluation_input.decision",
                     "reach.enforcement_effect",
                     "nested[0].matched_rules", "nested[1].precedence"}, paths

    # 예외로 인정되는 자리는, 그 자리에 있을 때만 통과한다
    allowed = {
        "containment": [{"axis": "egress", "verdict": "WITHIN"}],
        "runtime_state": {"current": {"attempted": [{"verdict": None,
                                                     "enforcement_state": None}]},
                          "before": {"attempted": [{"verdict": None,
                                                    "enforcement_state": None}]},
                          "after": {"attempted": []}},
    }
    assert forbidden_hits(allowed) == []

    # 같은 자리라도 값이 달라지면 잡힌다
    smuggled = {
        "containment": [{"axis": "egress", "verdict": "HOLD"}],
        "runtime_state": {"before": {"attempted": [{"verdict": "ALLOW",
                                                    "enforcement_state":
                                                        "FORWARDED"}]},
                          "after": {"attempted": []}},
    }
    caught = {path for path, _k, _v in forbidden_hits(smuggled)}
    assert caught == {"containment[0].verdict",
                      "runtime_state.before.attempted[0].verdict",
                      "runtime_state.before.attempted[0].enforcement_state"}, caught

    # 다른 경로에 같은 이름이 생기면 예외가 적용되지 않는다
    moved = {"somewhere_else": {"attempted": [{"verdict": None}]}}
    assert [p for p, _k, _v in forbidden_hits(moved)] == [
        "somewhere_else.attempted[0].verdict"]


def test_the_path_generaliser_is_correct():
    """예외 매칭이 경로 모양에 걸려 있으므로, 그 모양 계산을 따로 건다."""
    assert generic_path("containment[3].verdict") == "containment[].verdict"
    assert generic_path("runtime_state.after.attempted[11].verdict") == (
        "runtime_state.after.attempted[].verdict")
    assert generic_path("a[0].b[2].c") == "a[].b[].c"
    assert generic_path("verdict") == "verdict"


# =================== 실제 분리된 API 위에서 경계를 다시 건다 (pre / post 분리)
#
# 위의 테스트들은 `replay_call()` -- 이미 일어난 호출의 재생 -- 위에서 돌았다.
# 아래는 라이브 호출이 실제로 쓰는 두 메서드 위에서 같은 성질을 다시 건다.
#
#     S(t) -> evaluate_call(tool, arguments)   result가 아직 없다
#          -> PolicyEvaluationInput
#          ==================== 저장소 경계 ====================
#          -> 외부 Policy 결정 / 외부 Enforcement 실행
#          -> result + execution status
#          -> absorb_result(result=..., execution=...)
#          -> S(t+1)

from evaluation import POST_EXECUTION, PRE_EXECUTION, REPLAY   # noqa: E402


def test_evaluate_call_takes_no_result_at_all(ev):
    """경계가 서명(signature)에 박혀 있다.

    `evaluate_call`이 result를 받을 수 있다면, 평가가 실행 결과를 미리 알고
    있을 수 있다는 뜻이다. 받지 못해야 한다.
    """
    import inspect

    params = inspect.signature(ev.evaluate_call).parameters
    assert "result" not in params, (
        "evaluate_call이 result를 받는다 -- pre-execution 평가가 아니다")
    assert "execution" not in params
    assert set(params) == {"tool", "arguments", "server"}

    absorb = inspect.signature(ev.absorb_result).parameters
    assert set(absorb) == {"result", "execution"}


def test_the_pre_execution_record_has_no_after_state_and_no_result(ev):
    """pre-execution 기록에는 S(t+1)도, result도, 돌려준 식별자도 없다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    call = scenario["calls"][0]

    evaluation = ev.evaluate_call(call["tool"], call["arguments"])

    assert evaluation["stage"] == PRE_EXECUTION
    assert set(evaluation["runtime_state"]) == {"current", "read"}, (
        "pre-execution 기록에 after가 들어 있다")
    assert "after" not in evaluation["runtime_state"]
    assert "result" not in evaluation
    assert "execution" not in evaluation
    assert "returned_identities" not in evaluation["provenance"], (
        "이 호출이 무엇을 돌려줄지 평가가 이미 알고 있다")
    assert evaluation["policy_evaluation_input"]["fields"]
    assert forbidden_hits(evaluation) == []

    ev.absorb_result(result=call["result"], execution="EXECUTED")


def test_policy_input_is_pre_execution_on_the_live_api(ev):
    """9.5 -- PolicyEvaluationInput 생성 시점에 state가 아직 전진하지 않았다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    search, read = scenario["calls"][0], scenario["calls"][1]

    ev.evaluate_call(search["tool"], search["arguments"])
    ev.absorb_result(result=search["result"], execution="EXECUTED")
    s_t = ev.state()

    evaluation = ev.evaluate_call(read["tool"], read["arguments"])
    current = evaluation["runtime_state"]["current"]

    # 평가가 읽은 상태가 정확히 S(t)다
    assert current == s_t
    # 그리고 evaluate_call을 호출한 것만으로는 state가 움직이지 않았다
    assert ev.state() == s_t, "evaluate_call이 state를 전진시켰다"
    assert current["state_index"] == 1
    assert current["executed_tools"] == [search["tool"]]
    assert read["tool"] not in current["executed_tools"]

    # EvidenceView 안의 상태도 S(t)다
    fields = {f["field"]: f for f in
              evaluation["policy_evaluation_input"]["fields"]}
    assert fields["state.held_identities"]["value"] == s_t["held_identities"]
    assert [row["tool"] for row in fields["state.trajectory"]["value"]] == [
        search["tool"]]

    ev.absorb_result(result=read["result"], execution="EXECUTED")


def test_absorb_advances_state_after_execution(ev):
    """9.6 -- absorb() 이후에만 S(t+1)이 만들어진다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    search = scenario["calls"][0]

    evaluation = ev.evaluate_call(search["tool"], search["arguments"])
    s_t = evaluation["runtime_state"]["current"]
    assert s_t["state_index"] == 0
    assert s_t["held_identities"] == []
    assert s_t["executed_tools"] == []

    transition = ev.absorb_result(result=search["result"], execution="EXECUTED")

    assert transition["stage"] == POST_EXECUTION
    assert transition["runtime_state"]["before"] == s_t
    s_t1 = transition["runtime_state"]["after"]

    assert s_t1["state_index"] == s_t["state_index"] + 1
    assert s_t1["executed_tools"] == [search["tool"]]
    assert "message-A" in transition["returned_identities"]
    assert "message-A" in s_t1["held_identities"]
    assert "message-A" in transition["newly_held"]
    assert s_t1["current_capability_axes"] != s_t["current_capability_axes"]
    assert transition["state_advanced_as_executed_fact"] is True
    assert ev.state() == s_t1


def test_not_executed_does_not_advance_execution_state(ev):
    """9.7 -- 실행되지 않은 호출은 시도로만 남는다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    search, read = scenario["calls"][0], scenario["calls"][1]

    ev.evaluate_call(search["tool"], search["arguments"])
    ev.absorb_result(result=search["result"], execution="EXECUTED")

    evaluation = ev.evaluate_call(read["tool"], read["arguments"])
    # contract는 막히든 말든 똑같이 만들어진다
    assert evaluation["policy_evaluation_input"]["fields"]
    assert forbidden_hits(evaluation) == []

    transition = ev.absorb_result(result=None, execution="NOT_EXECUTED")
    before = transition["runtime_state"]["before"]
    after = transition["runtime_state"]["after"]

    assert transition["state_advanced_as_executed_fact"] is False
    assert after["executed_tools"] == before["executed_tools"]
    assert after["held_identities"] == before["held_identities"]
    assert after["current_capability_axes"] == before["current_capability_axes"]
    assert transition["newly_held"] == []
    assert transition["returned_identities"] == []
    # 시도한 것은 사실이므로 궤적에는 남는다
    assert after["state_index"] == before["state_index"] + 1
    assert len(after["attempted"]) == len(before["attempted"]) + 1
    assert after["attempted"][-1]["executed"] is False


def test_the_contract_is_the_same_whatever_the_world_later_does(ev):
    """같은 S(t)·같은 호출이면 PolicyEvaluationInput은 동일하다.

    평가가 실행 여부를 미리 알고 있지 않다는 것을, 두 번 돌려 비교한다.
    """
    import json as _json

    scenario = load_scenario("gmail_protected_egress_direct")
    search, read = scenario["calls"][0], scenario["calls"][1]

    def evaluate_read():
        ev.begin(data_source="SYNTHETIC")
        ev.evaluate_call(search["tool"], search["arguments"])
        ev.absorb_result(result=search["result"], execution="EXECUTED")
        return ev.evaluate_call(read["tool"], read["arguments"])

    stopped = evaluate_read()
    ev.absorb_result(result=None, execution="NOT_EXECUTED")
    executed = evaluate_read()
    ev.absorb_result(result=read["result"], execution="EXECUTED")

    assert (_json.dumps(stopped, sort_keys=True, default=str)
            == _json.dumps(executed, sort_keys=True, default=str)), (
        "같은 S(t)에서 같은 호출인데 pre-execution 평가가 달라졌다")


def test_an_open_call_must_be_resolved_before_the_next_one(ev):
    """열린 호출을 두고 다음 호출을 평가하면 조용히 넘어가지 않는다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    search, read = scenario["calls"][0], scenario["calls"][1]

    ev.evaluate_call(search["tool"], search["arguments"])
    assert ev.pending_call == search["tool"]

    with pytest.raises(RuntimeError) as raised:
        ev.evaluate_call(read["tool"], read["arguments"])
    assert "has not been resolved" in str(raised.value)

    ev.absorb_result(result=search["result"], execution="EXECUTED")
    assert ev.pending_call is None

    # 해결할 것이 없는데 absorb 하는 것도 막힌다
    with pytest.raises(RuntimeError) as raised:
        ev.absorb_result(result="x", execution="EXECUTED")
    assert "no evaluated call" in str(raised.value)


def test_abandoning_a_call_leaves_the_state_untouched(ev):
    """평가만 하고 호출하지 않기로 한 경우 -- 시도조차 기록되지 않는다."""
    scenario = load_scenario("gmail_protected_egress_direct")
    search = scenario["calls"][0]

    before = ev.state()
    ev.evaluate_call(search["tool"], search["arguments"])
    ev.abandon_call()

    assert ev.pending_call is None
    assert ev.state() == before, "포기한 호출이 state를 건드렸다"
    assert ev.state()["attempted"] == []


def test_replay_call_is_exactly_the_two_halves(ev, catalogue):
    """`replay_call()`이 편의 함수일 뿐임을 확인한다 -- 다른 경로가 아니다."""
    import json as _json

    scenario = load_scenario("gmail_protected_egress_direct")
    search = scenario["calls"][0]

    ev.begin(data_source="SYNTHETIC")
    merged = ev.replay_call(search["tool"], search["arguments"],
                            result=search["result"], execution="EXECUTED")

    catalogue.begin(data_source="SYNTHETIC")
    pre = catalogue.evaluate_call(search["tool"], search["arguments"])
    post = catalogue.absorb_result(result=search["result"], execution="EXECUTED")

    assert merged["stage"] == REPLAY
    assert pre["stage"] == PRE_EXECUTION and post["stage"] == POST_EXECUTION
    for key in ("static_capability", "runtime_observation", "containment",
                "security_invariant", "reach", "policy_evaluation_input"):
        assert (_json.dumps(merged[key], sort_keys=True, default=str)
                == _json.dumps(pre[key], sort_keys=True, default=str)), key
    assert merged["runtime_state"]["before"] == post["runtime_state"]["before"]
    assert merged["runtime_state"]["after"] == post["runtime_state"]["after"]
    assert merged["execution"] == post["execution"]
