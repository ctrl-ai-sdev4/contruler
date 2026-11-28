"""질문 폼 ↔ 정책 JSON 변환 (11-25, Policy '질문으로 만들기'). 저장·검증은 store.create_version(PD inspect_policy)."""

from __future__ import annotations

import copy
import json

import pytest
from starlette.datastructures import FormData

from console import policy_check, policy_form
from console.policy_form import FormError

EMPTY = {"policy": {}}


def valid(config) -> dict:
    """PD 등록 검사를 통과하는지 (실패하면 PolicyError)."""
    return policy_check.check(json.dumps(config).encode(), enterprise_version="ent-t")[0]


def filled() -> dict:
    v = policy_form.from_config(EMPTY)
    v.update(org=["example-corp.test"], trusted=["partner.test"], deny_dest=["evil.test"],
             tool_deny=["shell_server/*"], op_rules=[{"tools": ["gmail/*"], "mode": "allow", "actions": ["DISCOVER", "READ"]}],
             res=["drive://HR/*"], per_max=100, per_kind="ADJUSTABLE", cum_max=1000,
             limit_actions=["UPDATE", "DELETE", "COMMUNICATE"], priv_on=True, priv_allowed=["GRANT_ACCESS"],
             secret_on=True, secret_cats=["CREDENTIAL", "FINANCIAL"])
    v["move"]["EXTERNAL"]["deny"] = "RESTRICTED"
    return v


def test_core_only_values_show_core_thresholds():
    v = policy_form.from_config(EMPTY)
    assert v["org"] == [] and v["op_rules"] == [] and v["per_max"] is None and v["priv_on"] is False
    assert v["secret_on"] is False and v["secret_cats"] == []   # Core는 기밀 정보 반출 검사 꺼짐 (ADR-057)
    # Core: 기밀 이상을 등록된 외부·외부·모름으로 보내면 승인 요청. 사내는 기준 없음
    assert v["move"]["EXTERNAL"] == {"esc": "CONFIDENTIAL", "deny": None}
    assert v["move"]["INTERNAL"] == {"esc": None, "deny": None}
    assert v["appr_off"] == []


def test_unchanged_core_values_make_empty_overlay():
    assert policy_form.to_config(policy_form.from_config(EMPTY), EMPTY) == EMPTY


def test_filled_form_builds_pd_valid_policy():
    out = policy_form.to_config(filled(), EMPTY)["policy"]
    assert out["destination_policy"]["value"] == {
        "org_boundary": {"domains": ["example-corp.test"], "source": "CONFIGURED"}, "allow": ["partner.test"], "deny": ["evil.test"]}
    assert out["operation_policy"]["value"] == {"rules": [{"tools": ["gmail/*"], "allow": ["DISCOVER", "READ"], "allow_enforced": True}]}
    assert out["resource_policy"]["value"] == {"deny_resources": [{"id_pattern": "drive://HR/*"}]}
    assert out["limits"]["value"]["per_request"] == [{"actions": ["UPDATE", "DELETE", "COMMUNICATE"], "max_targets": 100,
                                                     "kind": "ADJUSTABLE", "on_unknown_count": "INDETERMINATE"}]
    assert out["data_movement_controls"]["value"]["matrix"] == [
        {"min_level": "RESTRICTED", "destination": "EXTERNAL", "control": "DENY"}]
    assert out["privilege_policy"]["value"] == {"allowed_access_changes": ["GRANT_ACCESS"]}
    assert out["secret_policy"]["value"] == {"categories": ["CREDENTIAL", "FINANCIAL"]}
    valid({"policy": out})


def test_secret_policy_needs_a_category_and_keeps_destinations():
    # 종류 없이 켜면 PD에서 '비적용'이라 켠 것처럼 보이기만 한다 → 막는다
    v = policy_form.from_config(EMPTY)
    v["secret_on"] = True
    with pytest.raises(FormError, match="종류를 하나 이상"):
        policy_form.to_config(v, EMPTY)
    # 폼은 종류만 고른다. 시작 버전에 적힌 목적지는 그대로 둔다
    base = {"policy": {"secret_policy": {"status": "AVAILABLE", "source": "enterprise",
                                         "value": {"categories": ["CREDENTIAL"], "destinations": ["EXTERNAL"]}}}}
    v = policy_form.from_config(base)
    assert v["secret_on"] is True and v["secret_cats"] == ["CREDENTIAL"]
    v["secret_cats"] = ["CREDENTIAL", "HEALTH"]
    assert policy_form.to_config(v, base)["policy"]["secret_policy"]["value"] == {
        "categories": ["CREDENTIAL", "HEALTH"], "destinations": ["EXTERNAL"]}
    v["secret_on"] = False   # 끄기 = 설정을 지움 (Core가 꺼져 있어 완화 이유 필요 없음)
    assert "secret_policy" not in policy_form.to_config(v, base)["policy"]


def test_round_trip_keeps_form_values():
    v = filled()
    assert policy_form.from_config(policy_form.to_config(v, EMPTY)) == v


def test_turning_off_core_check_needs_reason():
    v = policy_form.from_config(EMPTY)
    v["move"]["TRUSTED_EXTERNAL"]["esc"] = None
    with pytest.raises(FormError, match="완화 이유"):
        policy_form.to_config(v, EMPTY)
    v["reason"] = "협력사와 계약상 기밀 공유 허용"
    out = valid(policy_form.to_config(v, EMPTY))
    assert out["policy"]["data_movement_controls"]["relax"] == {
        "cells": [{"destination": "TRUSTED_EXTERNAL", "min_level": "CONFIDENTIAL", "control": "NONE"}], "reason": v["reason"]}


def test_core_threshold_can_be_lowered_but_not_raised():
    v = policy_form.from_config(EMPTY)
    v["move"]["EXTERNAL"]["esc"] = "INTERNAL"   # 더 엄격하게 = 그냥 추가
    assert policy_form.to_config(v, EMPTY)["policy"]["data_movement_controls"]["value"]["matrix"] == [
        {"min_level": "INTERNAL", "destination": "EXTERNAL", "control": "ESCALATE"}]
    v["move"]["EXTERNAL"]["esc"] = "RESTRICTED"   # PD 결합 규칙상 기준 등급을 올리는 완화는 표현할 수 없음
    with pytest.raises(FormError, match="올릴 수 없어요"):
        policy_form.to_config(v, EMPTY)


def test_turned_off_destination_cannot_also_block():
    v = policy_form.from_config(EMPTY)
    v.update(reason="r")
    v["move"]["EXTERNAL"] = {"esc": None, "deny": "CRITICAL"}
    with pytest.raises(FormError, match="차단 등급"):
        policy_form.to_config(v, EMPTY)


def test_core_approval_off_needs_reason_and_uses_relax_disable():
    v = policy_form.from_config(EMPTY)
    v["appr_off"] = ["CORE-APR-BULK"]
    with pytest.raises(FormError, match="완화 이유"):
        policy_form.to_config(v, EMPTY)
    v["reason"] = "대량 작업은 별도 승인 절차"
    out = valid(policy_form.to_config(v, EMPTY))["policy"]["approval_requirements"]
    assert out["relax"] == {"disable": ["CORE-APR-BULK"], "reason": v["reason"]}


def test_settings_the_form_does_not_cover_are_kept():
    base = {"policy": {
        "irreversible_change_controls": {"status": "AVAILABLE", "source": "enterprise",
                                         "value": {"prior_change_actions": ["UPDATE", "DELETE"], "current_actions": ["DELETE", "UPDATE"]}},
        "operation_policy": {"status": "AVAILABLE", "source": "enterprise",
                             "value": {"rules": [{"tools": ["a/*"], "allow": ["READ"], "deny": ["DELETE"]}]}}}}
    v = policy_form.from_config(base)
    assert v["op_rules"] == []   # 허용·금지가 섞인 규칙은 폼으로 못 보여 주고 그대로 둔다
    out = policy_form.to_config(v, base)["policy"]
    assert out["irreversible_change_controls"] == base["policy"]["irreversible_change_controls"]
    assert out["operation_policy"]["value"]["rules"] == base["policy"]["operation_policy"]["value"]["rules"]
    assert policy_form.kept(base) == ["irreversible_change_controls"]


def test_demo_policy_round_trips():
    demo = policy_check._pd_config().load(policy_check.PD_ROOT / "data" / "enterprise.demo-1.json")
    v = policy_form.from_config(demo)
    assert v["op_rules"] == [{"tools": ["google_workspace/*"], "mode": "deny", "actions": ["DELETE"]}]
    again = policy_form.to_config(v, demo)
    again["policy"]["enterprise_version"] = demo["policy"]["enterprise_version"]   # 이름은 저장할 때 Console이 붙임
    assert policy_check.effective(again) == policy_check.effective(demo)


def form(**fields) -> FormData:
    items = []
    for k, val in fields.items():
        items += [(k, x) for x in val] if isinstance(val, list) else [(k, val)]
    return FormData(items)


def test_parse_reads_lines_numbers_and_rows():
    v = policy_form.parse(form(org="Example-Corp.test\n\n partner2.test ", per_max="100", per_kind="ABSOLUTE", cum_max="",
                               limit_act=["UPDATE"], op_n="2", op_tools_0="gmail/*", op_mode_0="allow", op_act_0=["READ"],
                               op_tools_1="", esc_EXTERNAL="CONFIDENTIAL", deny_EXTERNAL="", appr_on=["CORE-APR-EXEC"],
                               secret_on="1", secret_cat=["CREDENTIAL", "NOT_A_CATEGORY"]))
    assert v["secret_on"] is True and v["secret_cats"] == ["CREDENTIAL"]   # 모르는 종류는 버림
    assert v["org"] == ["example-corp.test", "partner2.test"] and v["per_max"] == 100 and v["cum_max"] is None
    assert v["op_rules"] == [{"tools": ["gmail/*"], "mode": "allow", "actions": ["READ"]}]
    assert v["move"]["EXTERNAL"] == {"esc": "CONFIDENTIAL", "deny": None}
    assert set(v["appr_off"]) == {"CORE-APR-ACCESS", "CORE-APR-AUTOMATION", "CORE-APR-BULK"}


@pytest.mark.parametrize("fields, message", [
    ({"per_max": "열"}, "0 이상의 정수"),
    ({"per_max": "10", "limit_act": []}, "행동을 하나 이상"),
    ({"op_n": "1", "op_tools_0": "gmail/*", "op_mode_0": "allow"}, "행동을 하나 이상"),
])
def test_parse_rejects_with_clear_message(fields, message):
    with pytest.raises(FormError, match=message):
        policy_form.to_config(policy_form.parse(form(**fields)), EMPTY)


def test_to_config_does_not_change_base():
    base = {"policy": {"tool_policy": {"status": "AVAILABLE", "source": "enterprise", "value": {"deny": ["x/*"]}}}}
    keep = copy.deepcopy(base)
    policy_form.to_config(policy_form.from_config(base), base)
    assert base == keep


# ---- 화면: 설정 · 버전 위의 '새 초안 만들기' 모달 (11-25)
import re  # noqa: E402

from test_app import client, csrf_of, login  # noqa: E402,F401


def _modal(page: str) -> str:
    return page.split('<dialog class="modal pn-modal"')[1].split("</dialog>")[0]


def test_policy_page_has_closed_draft_modal_and_one_entry(client):
    login(client)
    page = client.get("/policy").text
    head = '<dialog class="modal pn-modal"' + page.split('<dialog class="modal pn-modal"')[1].split(">")[0]
    assert " open" not in head and 'data-open="1"' not in head   # 눌러야 열린다
    assert 'href="/policy?new=1" data-open-draft' in page          # 머리줄 버튼 (JS가 없으면 이 주소로 열림)
    assert 'class="upload"' not in page and "질문으로 만들기</a>" not in page   # 입구는 하나
    assert '<textarea id="org" name="org"' in _modal(page) and "example-corp.test</textarea>" in _modal(page)
    assert all(f'id="q{n}"' in _modal(page) for n in range(1, 7))


def test_new_query_opens_modal_from_given_version(client):
    login(client)
    m = client.get("/policy?new=1&from=1").text
    assert 'data-open="1"' in m and 'name="from" value="1"' in _modal(m)
    assert client.get("/policy?new=1&from=99").status_code == 404
    r = client.get("/policy/new?from=1", follow_redirects=False)   # 예전 주소
    assert (r.status_code, r.headers["location"]) == (303, "/policy?new=1&from=1")


def _post(client, csrf, **fields):
    page = _modal(client.get("/policy").text)
    data = {k: v for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page)}
    data.update(csrf=csrf, **fields)
    return client.post("/policy/new", data=data, follow_redirects=False)


def test_new_policy_form_saves_validated_draft(client):
    from console import store
    login(client)
    csrf = csrf_of(client.get("/policy").text)
    r = _post(client, csrf, org="example-corp.test\nsub.example-corp.test", tool_deny="shell_server/*",
              per_max="50", per_kind="ABSOLUTE", limit_act=["UPDATE", "DELETE"], note="질문으로 만든 초안",
              esc_TRUSTED_EXTERNAL="CONFIDENTIAL", esc_EXTERNAL="CONFIDENTIAL", esc_UNKNOWN="CONFIDENTIAL",
              appr_on=["CORE-APR-EXEC", "CORE-APR-ACCESS", "CORE-APR-AUTOMATION", "CORE-APR-BULK"])
    assert r.status_code == 303 and r.headers["location"] == "/policy?v=3"
    saved = store.list_versions()[0]
    assert saved["note"] == "질문으로 만든 초안" and saved["status"] == "draft"
    p = saved["config"]["policy"]
    assert p["destination_policy"]["value"]["org_boundary"]["domains"] == ["example-corp.test", "sub.example-corp.test"]
    assert p["limits"]["value"]["per_request"][0]["max_targets"] == 50


def test_new_policy_form_keeps_input_on_error(client):
    login(client)
    csrf = csrf_of(client.get("/policy").text)
    r = _post(client, csrf, org="kept.test", per_max="열", note="x")
    assert r.status_code == 400 and 'data-open="1"' in r.text   # 모달을 연 채로 다시 그림
    m = _modal(r.text)
    assert "저장하지 않았어요" in m and "0 이상의 정수" in m and "kept.test</textarea>" in m and 'value="열"' in m


def test_new_policy_form_requires_csrf(client):
    login(client)
    assert _post(client, "wrong", note="x").status_code == 403


def test_new_policy_form_explains_format_and_effect(client):
    # 11-25 피드백: 여러 개를 어떻게 적는지, 적으면 무슨 일인지, 다음에 뭘 하는지
    login(client)
    page = re.sub(r"\s+", " ", _modal(client.get("/policy").text))
    help_ = page.split('id="trusted-help">')[1].split("</p>")[0]
    assert "여러 개 넣을 수 있어요" in help_ and 'data-jump="5"' in help_
    assert 'aria-describedby="org-help"' in page and "아래를 켜야 효과가 있어요" in page


def test_movement_question_has_secret_policy_switch(client):
    login(client)
    q5 = _modal(client.get("/policy").text).split('id="q5"')[1].split("</section>")[0]
    assert 'name="secret_on" value="1"' in q5
    assert all(f'name="secret_cat" value="{c}"' in q5 for c in policy_form.SECRET_CATEGORIES)


def test_approval_items_explain_when_they_ask():
    names = policy_form.approval_names()
    assert set(names) == set(policy_form.core_approvals())
    assert all(help_ for _, help_ in names.values())
    assert names["CORE-APR-BULK"][0] == "대량 변경 (100건 초과)"   # 건수는 Core 값에서


def test_parse_skips_deleted_operation_rows():
    # 11-25: 줄 추가·삭제는 브라우저에서. 지운 줄 번호는 비어서 오므로 건너뛴다
    v = policy_form.parse(form(op_n="4", op_tools_0="a/*", op_mode_0="allow", op_act_0=["READ"],
                               op_tools_3="b/*", op_mode_3="deny", op_act_3=["DELETE"]))
    assert [r["tools"] for r in v["op_rules"]] == [["a/*"], ["b/*"]]


def test_operation_rows_can_be_added(client):
    login(client)
    m = _modal(client.get("/policy").text)
    tpl = m.split('<template id="pn-op-row">')[1].split("</template>")[0]
    assert 'name="op_tools___i__"' in tpl and 'name="op_act___i__"' in tpl
    assert 'data-op-add' in m and 'data-op-del' in m


def test_movement_table_cells_stay_table_cells(client):
    login(client)
    table = _modal(client.get("/policy").text).split('class="pc-tb pn-move"')[1].split("</table>")[0]
    assert '<td class="pc-mut">' not in table   # .pc-mut는 display:block이라 칸이 어긋남
    ops = _modal(client.get("/policy").text).split('class="pc-tb pn-ops"')[1].split("</table>")[0]
    assert '<td class="pn-acts">' not in ops   # .pn-acts는 display:flex — 칸 안 div에만


# ---- JSON 받기 (11-25): 지금 버전 그대로 받기 · 설명 달린 양식 받기
def test_template_is_valid_policy_with_notes():
    t = policy_form.template()
    assert t["_안내"] and all(k.startswith("_") or k == "policy" for k in t)
    for key in ("destination_policy", "tool_policy", "operation_policy", "resource_policy", "limits",
                "data_movement_controls", "privilege_policy", "secret_policy"):
        assert t["policy"][key]["_설명"], key
    valid(t)   # 설명(_ 키)을 지우지 않고 올려도 PD 검사를 통과
    assert policy_form.from_config(t)["org"] == ["example-corp.com"]


def test_template_download(client):
    login(client)
    r = client.get("/policy/template.json")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    assert 'filename="policy-template.json"' in r.headers["content-disposition"]
    assert r.json() == policy_form.template()


def test_version_download_is_saved_config(client):
    from console import store
    login(client)
    r = client.get("/policy/versions/2.json")
    assert r.status_code == 200 and 'filename="demo-1.json"' in r.headers["content-disposition"]
    assert r.json() == next(v for v in store.list_versions() if v["version_no"] == 2)["config"]
    assert client.get("/policy/versions/99.json").status_code == 404


def test_downloads_need_login(client):
    for path in ("/policy/template.json", "/policy/versions/2.json"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_json_tab_offers_both_downloads(client):
    login(client)
    m = _modal(client.get("/policy").text)
    json_tab = m.split('data-panel="json"')[1]
    assert 'href="/policy/versions/2.json"' in json_tab and 'href="/policy/template.json"' in json_tab


def test_template_does_not_offer_floor_settings(monkeypatch):
    core = policy_check.core()
    core["policy"]["high_impact_definition"]["floor"] = True
    monkeypatch.setattr(policy_check, "_core_file", lambda: core)
    offered = policy_form.template()["_안내"][-1]
    assert "high_impact_definition" not in offered and "retry_controls" in offered
