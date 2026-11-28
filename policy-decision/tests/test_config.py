"""Core + Enterprise 결합 (adapter/config.py). 사례 번호는 설정 구조 설계 v0 §11."""

import copy

import pytest

import engine
from adapter import config

CORE = config.load(engine.CORE_BUNDLE)
CORE_APR = [x["id"] for x in CORE["policy"]["approval_requirements"]["value"]]
ENT_APR = {"id": "ENT-1", "side_effect": [{"dimension": "state_change_candidates", "includes": "MODIFY_STATE"}]}


def ent(**settings) -> dict:
    return {"policy": {"enterprise_version": "t", **{
        k: {"status": "AVAILABLE", "source": "enterprise", "version": "t", **v} for k, v in settings.items()}}}


def merged(e: dict) -> dict:
    return config.merge(CORE, e)["policy"]


def test_t1_adding_approval_keeps_core_items():
    ids = [x["id"] for x in merged(ent(approval_requirements={"value": [ENT_APR]}))["approval_requirements"]["value"]]
    assert ids == CORE_APR + ["ENT-1"]


def test_t2_relax_disable_drops_only_named_core_item():
    e = ent(approval_requirements={"value": [], "relax": {"disable": ["CORE-APR-EXEC"], "reason": "개발용 Agent"}})
    ids = [x["id"] for x in merged(e)["approval_requirements"]["value"]]
    assert ids == [i for i in CORE_APR if i != "CORE-APR-EXEC"]


def test_t7_deny_resources_union():
    core = copy.deepcopy(CORE)
    core["policy"]["resource_policy"]["value"]["deny_resources"] = [{"entity": "message", "id_pattern": "core-*"}]
    e = ent(resource_policy={"value": {"deny_resources": [{"entity": "message", "id_pattern": "legal-hold-*"}]}})
    got = config.merge(core, e)["policy"]["resource_policy"]["value"]["deny_resources"]
    assert [x["id_pattern"] for x in got] == ["core-*", "legal-hold-*"]


def test_t10_no_destination_keys_in_other_settings():
    e = ent(invariant_response={"value": {"SEC-INV-04": {"on_violated": "DENY"}}},
            resource_policy={"value": {"deny_resources": []}})
    m = merged(e)
    for key in ("invariant_response", "resource_policy"):
        assert not {"deny", "allow", "allow_enforced"} & set(m[key]["value"])


@pytest.mark.parametrize("e", [
    pytest.param(ent(destinaton_policy={"value": {}}), id="unknown-key"),
    pytest.param({"policy": {"tool_policy": {"status": "ON", "value": {}}}}, id="bad-status"),
    pytest.param(ent(approval_requirements={"value": [{"id": "CORE-APR-BULK"}]}), id="t13-core-id-redefined"),
    pytest.param(ent(approval_requirements={"value": [], "relax": {"disable": ["CORE-APR-TYPO"], "reason": "r"}}),
                 id="relax-unknown-id"),
    pytest.param(ent(approval_requirements={"value": [], "relax": {"disable": ["CORE-APR-EXEC"]}}),
                 id="relax-no-reason"),
    pytest.param(ent(destination_policy={"value": {}, "relax": {"disable": []}}), id="relax-on-unsupported-setting"),
    pytest.param(ent(approval_requirements={"value": {"id": "x"}}), id="id-list-not-a-list"),
])
def test_format_errors_raise(e):
    with pytest.raises(ValueError):
        config.merge(CORE, e)


def test_relax_cannot_disable_floor_item():
    core = copy.deepcopy(CORE)
    core["policy"]["approval_requirements"]["value"][0]["floor"] = True
    first = core["policy"]["approval_requirements"]["value"][0]["id"]
    with pytest.raises(ValueError):
        config.merge(core, ent(approval_requirements={"value": [], "relax": {"disable": [first], "reason": "r"}}))


def test_underscore_keys_ignored():
    e = ent(tool_policy={"value": {"deny": ["x/*"]}})
    e["policy"]["_comment"] = "메모"
    assert merged(e)["tool_policy"]["value"]["deny"] == ["x/*"]


def test_core_security_settings_are_floor():
    # ADR-065 (2026-11-29, 설정 구조 설계 v0 D2·D5 + external_content_controls): 기업이 풀어도 Core 값 유지
    loose = ent(invariant_response={"value": {"SEC-INV-04": {"on_violated": "ESCALATE", "on_indeterminate": {
                    "required_met": ["NEVER"], "allowed_unknown": [], "candidate": "ESCALATE"}}}},
                high_impact_definition={"value": {"any_of": []}},
                external_content_controls={"value": {"sources": []}})
    out = merged(loose)
    for key in ("invariant_response", "high_impact_definition", "external_content_controls"):
        assert CORE["policy"][key]["floor"] is True, key
        assert out[key]["value"] == CORE["policy"][key]["value"], key
    # floor는 Core에 없는 키를 막지 않는다: 설정 안 된 불변식의 기본 대응을 DENY로 강화하는 건 된다
    stricter = ent(invariant_response={"value": {"*": {"on_violated": "DENY"}}})
    assert merged(stricter)["invariant_response"]["value"]["*"] == {"on_violated": "DENY"}
