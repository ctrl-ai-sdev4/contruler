"""정책 도우미: 사실표 (설계 2026-11-28 v4 5.1)."""
import json

import factory as f
from factory import esc

from console import assist


def test_work_excludes_denied_rejected_and_unanswered(rows):
    rows += [f.row(), esc("ALLOW"), esc("DENY"), esc(None), f.deny()]
    t = assist.facts("30d")
    assert (t["calls"], t["work"], t["stopped"]) == (5, 2, 3)


def test_transform_counts_as_work(rows):
    rows += [f.row("TRANSFORM", reason_code="DATA_TRANSFORMED")]
    t = assist.facts("30d")
    assert (t["work"], t["stopped"]) == (1, 0)


def test_tool_line(rows):
    rows += [f.row(mcp_server_id="gw", actions=["COMMUNICATE"], target_count=12),
             f.row(mcp_server_id="gw", actions=[], action_candidates=[], target_count=3)]
    line = assist.facts("30d")["tables"]["T"][0]
    assert line["id"] == "T1" and line["tool"] == "gw/send_gmail_message"
    assert (line["work"], line["max_count"], line["action_state"]) == (2, 12, "known")


def test_destination_line_counts_answers_and_users(rows):
    rows += [esc("ALLOW", "u1", domains=["partner.test"], classes=["EXTERNAL"]),
             esc("ALLOW", "u2", domains=["partner.test"], classes=["EXTERNAL"]),
             esc("DENY", "u3", domains=["partner.test"], classes=["EXTERNAL"])]
    d = assist.facts("30d")["tables"]["D"][0]
    assert (d["domain"], d["approved"], d["rejected"], d["users"]) == ("partner.test", 2, 1, 2)


def test_rule_line_uses_representative_rule_and_missing_inputs(rows):
    rows += [f.unknown(), f.unknown()]
    r = assist.facts("30d")["tables"]["R"][0]
    assert (r["rule"], r["reason"], r["status"], r["stopped"]) == ("AUTH-HB-020", "ACTION_UNKNOWN", "INDETERMINATE", 2)
    assert r["missing"] == {"pei.evidence_view.observed.actual_action": 2}


def test_setting_lines_mark_off_settings(rows, policy):
    policy([], [])
    s = {x["setting"]: x for x in assist.facts("30d")["tables"]["S"]}
    assert s["secret_policy"]["state"] == "off" and s["secret_policy"]["rules"] == ["AUTH-HB-090"]
    assert s["destination_policy"]["state"] == "core" and s["tool_policy"]["state"] == "off"   # Core에 도구 목록 없음


def test_retries_counted_once(rows):
    a = f.row(evaluation_id="e1", session_id="s1")
    rows += [a, {**a, "decision_id": "x2", "decided_at": a["decided_at"]}]
    assert assist.facts("30d")["calls"] == 1


def test_payload_has_no_ids(rows):
    rows += [f.row(user_id="emp-9", device_id="dev-9", session_id="sess-9", target_ids=["res-9"])]
    text = json.dumps(assist.payload(assist.facts("30d")), ensure_ascii=False, default=str)
    assert not any(v in text for v in ("emp-9", "dev-9", "sess-9", "res-9", "dec-"))


def test_empty_period(rows):
    t = assist.facts("30d")
    assert t["calls"] == 0 and t["tables"]["T"] == []


# ---------- Task 3: 모델 호출과 업무 요약 ----------

import pytest  # noqa: E402

from console import assist_model  # noqa: E402


def test_parse_strips_code_fence():
    assert assist_model.parse('```json\n{"a": 1}\n```') == {"a": 1}


@pytest.mark.parametrize("bad", ["", "죄송하지만", "[1, 2]", "{broken"])
def test_parse_rejects_non_object(bad):
    with pytest.raises(assist_model.ModelError):
        assist_model.parse(bad)


def test_summary_drops_sentences_with_unknown_evidence(rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"summary": [{"text": "메일을 보내요.", "evidence": ["T1"]},
                                   {"text": "지어낸 말", "evidence": ["T99"]},
                                   {"text": "근거 없음", "evidence": []}]})
    assert assist.summarize(assist.facts("30d")) == [{"text": "메일을 보내요.", "evidence": ["T1"]}]


def test_summary_keeps_at_most_six(rows, answers):
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"summary": [{"text": f"문장 {i}", "evidence": ["T1"]} for i in range(9)]})
    assert len(assist.summarize(assist.facts("30d"))) == 6


def test_summary_sends_payload_without_rows(rows, answers):
    rows += [f.row(user_id="emp-9")]
    answers[0].append({"summary": []})
    assist.summarize(assist.facts("30d"))
    sent = answers[1][0][1]
    assert "rows" not in sent and "emp-9" not in json.dumps(sent, default=str)


def test_summary_bad_shape_is_model_error(rows, answers):
    rows += [f.row()]
    answers[0].append({"summary": "문장 하나"})
    with pytest.raises(assist_model.ModelError):
        assist.summarize(assist.facts("30d"))


def test_ask_turns_boto_error_into_model_error(monkeypatch):
    """boto3가 없거나 호출이 실패해도 ModelError 하나로 나온다 (화면은 이것만 잡는다)."""
    import builtins
    real = builtins.__import__
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", "test-model")
    monkeypatch.setattr(builtins, "__import__",
                        lambda name, *a, **k: (_ for _ in ()).throw(ImportError(name)) if name.startswith("boto") else real(name, *a, **k))
    with pytest.raises(assist_model.ModelError):
        assist_model.ask("s", {"a": 1})


def test_enabled_reads_env(monkeypatch):
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", " ")
    assert assist_model.enabled() is False
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", "m")
    assert assist_model.enabled() is True


# ---------- Task 4: 설정 제안 확인 ----------

from factory import dest_allow, tool_proposal  # noqa: E402

from console import store  # noqa: E402


@pytest.fixture()
def gw(rows, policy):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]


def test_valid_tighten_proposal_survives(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"])]})
    out = assist.propose(assist.facts("30d"), [], "")
    p = out["proposals"][0]
    assert (p["kind"], p["setting"], out["dropped"]) == ("tighten", "tool_policy", []) and p["lines"]


def test_unknown_evidence_dropped(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"], evidence=["T42"])]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"] == [{"title": "업무 도구만 허용", "why": "근거로 든 줄이 기록 표에 없어요"}]


def test_unused_tool_removed_unless_from_text(gw, answers):
    answers[0].extend([{"proposals": [tool_proposal(["gw/send_gmail_message", "gw/ghost"])]},
                       {"proposals": [tool_proposal(["gw/send_gmail_message", "gw/ghost"], from_text=["gw/ghost"])]}])
    allow = lambda o: o["proposals"][0]["changes"]["tool_policy"]["value"]["allow"]
    assert allow(assist.propose(assist.facts("30d"), [], "")) == ["gw/send_gmail_message"]
    assert allow(assist.propose(assist.facts("30d"), [], "유령 도구도 써요")) == ["gw/send_gmail_message", "gw/ghost"]


def test_allowlist_emptied_by_filter_is_dropped(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/ghost"])]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_setting_outside_list_goes_to_unexpressible(gw, answers):
    answers[0].append({"proposals": [{"id": "p1", "title": "t", "evidence": ["T1"], "reason": "r",
                                      "changes": {"retry_controls": {}}}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and any("retry_controls" in u for u in out["unexpressible"])


def test_two_settings_in_one_proposal_are_split(gw, answers):
    """12-02 사용자 (채점 E25 · E37): 설정 두 개를 한 제안에 섞으면 버리지 않고 설정별로 나눠 각각 검산한다."""
    p = tool_proposal(["gw/send_gmail_message"])
    p["changes"]["secret_policy"] = f.env({"categories": ["CREDENTIAL"], "destinations": ["EXTERNAL"]})
    answers[0].append({"proposals": [p]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert sorted(x["setting"] for x in out["proposals"]) == ["secret_policy", "tool_policy"] and out["dropped"] == []
    assert len({x["id"] for x in out["proposals"]}) == 2 and all(x["title"].startswith("업무 도구만 허용") for x in out["proposals"])


def test_existing_deny_is_kept(rows, policy, answers):
    policy([f.version(1, "ent-1", tool_policy={"status": "AVAILABLE", "source": "enterprise",
                                               "value": {"deny": ["shell/*"], "allow": [], "allow_enforced": False}})],
           [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"])]})
    p = assist.propose(assist.facts("30d"), [], "금지를 다 풀어")["proposals"][0]
    assert assist.merge(store._active_config(), p["changes"])["policy"]["tool_policy"]["value"]["deny"] == ["shell/*"]


def test_check_failure_asks_once_more(gw, answers):
    bad = tool_proposal(["gw/send_gmail_message"]); bad["changes"]["tool_policy"]["value"]["nope"] = 1
    answers[0].extend([{"proposals": [bad]}, {"proposals": [tool_proposal(["gw/send_gmail_message"])]}])
    out = assist.propose(assist.facts("30d"), [], "")
    assert len(out["proposals"]) == 1 and len(answers[1]) == 2 and "errors" in answers[1][1][1]


def test_two_failures_drop_only_that_proposal(gw, answers):
    bad = tool_proposal(["gw/send_gmail_message"]); bad["changes"]["tool_policy"]["value"]["nope"] = 1
    answers[0].extend([{"proposals": [bad]}, {"proposals": [bad]}])
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["정책 엔진 검증을 통과하지 못했어요"] and len(answers[1]) == 2


def _apr(ans, user, ids=("CORE-APR-EXEC",)):
    return f.escalate(rule_id="AUTH-HB-080", code="APPROVAL_REQUIRED", user_decision=ans, user_id=user,
                      rule_results={"AUTH-HB-080": {"status": "MATCH", "requirement_ids": list(ids)}})


def _disable(evidence=("A1",), **kw):
    return {"id": "pa", "title": "실행 승인 끄기", "evidence": list(evidence), "reason": "r",
            "changes": {"approval_requirements": {**f.env([]), "relax": {"disable": ["CORE-APR-EXEC"], "reason": "늘 승인됨"}}}, **kw}


def test_relax_needs_approvals_and_no_rejection(rows, policy, answers):
    policy([], [])
    rows += [_apr("ALLOW", u) for u in ("u1", "u2", "u1")]
    answers[0].extend([{"proposals": [_disable()]}] * 2)
    assert assist.propose(assist.facts("30d"), [], "")["proposals"][0]["kind"] == "relax"
    rows.append(_apr("DENY", "u3"))
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"] == [{"title": "실행 승인 끄기", "why": "직원이 거부한 호출 1건이 풀려요"}]


def test_relax_with_one_approver_dropped(rows, policy, answers):
    policy([], [])
    rows += [_apr("ALLOW", "u1") for _ in range(5)]
    answers[0].append({"proposals": [_disable()]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["풀리는 호출을 승인한 사람이 1명뿐이에요"]


def test_relax_counts_released_calls_not_cited_lines(rows, policy, answers):
    """11-28 검토: 근거 줄 합계로 세면 다른 호출의 승인이 섞인다. 실제로 풀릴 호출(승인 2건)만 세면 관문을 못 넘는다."""
    policy([], [])
    rows += [_apr("ALLOW", "u1"), _apr("ALLOW", "u2")]
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["EXTERNAL"]) for u in ("u1", "u2")]
    answers[0].append({"proposals": [_disable(evidence=("A1", "D1", "M1"))]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["풀리는 호출 중 승인이 2번뿐이에요"]


def test_relax_that_releases_nothing_is_dropped(rows, policy, answers):
    """등록만으로는 통제표 칸이 안 풀린다 (11-28). 풀리는 호출이 없으면 기준을 확인할 수 없어 버린다.
    12-02: 기록에 보낸 적 있는 도메인의 등록은 코드가 '등록한 곳으로만'을 켜서 조이기로 검산한다 → 보낸 적 없는 도메인으로 본다."""
    policy([], [])
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["EXTERNAL"]) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [dest_allow("unseen.test")]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["지난 기록에서 풀리는 호출이 없어 기준을 확인할 수 없어요"]


def test_kind_is_computed_not_read(rows, policy, answers):
    policy([], [])
    rows += [_apr("ALLOW", u) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [_disable(kind="tighten")]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"][0]["kind"] == "relax"


def test_file_mode_drops_tool_proposals(rows, policy, answers):
    policy([], [])
    rows += [f.row()]                                   # mcp_server_id 없음
    answers[0].append({"proposals": [tool_proposal(["send_gmail_message"])]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_no_change_dropped(rows, policy, answers):
    policy([f.version(1, "ent-1", secret_policy=f.env({"categories": ["CREDENTIAL"]}))], [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{"id": "p3", "title": "t", "evidence": ["T1"], "reason": "r",
                                      "changes": {"secret_policy": f.env({"categories": ["CREDENTIAL"]})}}]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_turn_on_marked(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    f_ = assist.facts("30d")
    sid = next(x["id"] for x in f_["tables"]["S"] if x["setting"] == "secret_policy")
    answers[0].append({"proposals": [{"id": "p3", "title": "비밀정보 검사 켜기", "evidence": [sid], "reason": "r",
        "changes": {"secret_policy": f.env({"categories": ["CREDENTIAL"]})}}]})
    p = assist.propose(f_, [], "")["proposals"][0]
    assert p["turn_on"] is True and p["kind"] == "tighten"


def test_review_and_unexpressible_kept_with_known_evidence(gw, answers):
    answers[0].append({"proposals": [], "unexpressible": ["밤 10시 이후 차단"],
                       "review": [{"tool": "gw/run_script_function", "evidence": ["T1"], "why": "코드 실행"},
                                  {"tool": "gw/x", "evidence": ["T77"], "why": "근거 없음"}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert [r["tool"] for r in out["review"]] == ["gw/run_script_function"] and out["unexpressible"] == ["밤 10시 이후 차단"]


def test_needs_rule_matches_code():
    """프롬프트의 분류 목록 = 코드 목록 (한쪽만 바뀌면 모델 답이 늘 OTHER가 된다). 두 지시문 모두 쓴다."""
    import re
    assert set(re.findall(r'"([A-Z_]+)" \(', assist_model.NEEDS_RULE)) == set(assist.NEEDS)
    assert assist_model.NEEDS_RULE in assist_model.PROPOSALS and assist_model.NEEDS_RULE in assist_model.REQUEST


def test_unexpressible_is_classified_for_pd(gw, answers):
    """12-02 사용자: 설정이 모자라 못 만든 것을 PD가 보기 좋게 분류한다. 분류는 코드 목록뿐, 모르는 값 · 옛 모양은 OTHER."""
    answers[0].append({"proposals": [], "unexpressible": [{"text": "밤 10시 이후 차단", "needs": "CONDITION"},
                                                          {"text": "지어낸 분류", "needs": "MADE_UP"}, "옛 모양 문장", {"needs": "CONDITION"}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["gaps"] == [{"text": "밤 10시 이후 차단", "needs": "CONDITION"}, {"text": "지어낸 분류", "needs": "OTHER"},
                           {"text": "옛 모양 문장", "needs": "OTHER"}]
    assert out["unexpressible"] == ["밤 10시 이후 차단", "지어낸 분류", "옛 모양 문장"]   # 화면은 문장만 (그대로)


def test_proposal_input_has_no_ids_and_has_schema(gw, answers):
    answers[0].append({"proposals": []})
    assist.propose(assist.facts("30d"), [{"text": "메일", "evidence": ["T1"]}], "HR 폴더 금지")
    sent = answers[1][0][1]
    assert "rows" not in sent["facts"] and sent["request"] == "HR 폴더 금지" and "tool_policy" in sent["schema"]


@pytest.mark.parametrize("setting,before,after,relax", [
    ("tool_policy", {"value": {"allow": ["a"], "allow_enforced": True}}, {"value": {"allow": ["a", "b"], "allow_enforced": True}}, True),
    ("tool_policy", {"value": {"deny": []}}, {"value": {"deny": ["x"]}}, False),
    ("tool_policy", {"value": {"allow": ["a"], "allow_enforced": True}}, {"value": {"allow": ["a"], "allow_enforced": False}}, True),
    ("operation_policy", {"value": {"rules": [{"tools": ["g/*"], "deny": ["DELETE"]}]}}, {"value": {"rules": []}}, True),
    ("limits", {"value": {"per_request": [{"actions": ["*"], "max_targets": 50}]}}, {"value": {"per_request": [{"actions": ["*"], "max_targets": 80}]}}, True),
    ("limits", {"value": {"per_request": [{"actions": ["*"], "max_targets": 50}]}}, {"value": {"per_request": [{"actions": ["*"], "max_targets": 20}]}}, False),
    ("privilege_policy", {"value": {"allowed_access_changes": []}}, {"value": {"allowed_access_changes": ["GRANT_ACCESS"]}}, True),
    ("destination_policy", {"value": {"org_boundary": {"domains": []}}}, {"value": {"org_boundary": {"domains": ["corp.test"]}}}, True),
    # relax는 항목 최상위 (value 옆). PD 스키마 policy.<설정>.relax
    ("data_movement_controls", {"value": {"matrix": []}}, {"value": {"matrix": []}, "relax": {"cells": [], "reason": "r"}}, True),
    ("data_movement_controls", {"value": {"matrix": [{"min_level": "SENSITIVE", "destination": "EXTERNAL", "control": "DENY"}]}},
     {"value": {"matrix": [{"min_level": "SENSITIVE", "destination": "EXTERNAL", "control": "ESCALATE"}]}}, True),
    ("secret_policy", {"value": {"categories": ["CREDENTIAL", "TOKEN"]}}, {"value": {"categories": ["CREDENTIAL"]}}, True),
    ("secret_policy", None, {"value": {"categories": ["CREDENTIAL"]}}, False),
])
def test_is_relax(setting, before, after, relax):
    assert assist.is_relax(setting, before, after) is relax


def test_turn_on_lines_show_new_values_only(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"])]})
    lines = assist.propose(assist.facts("30d"), [], "")["proposals"][0]["lines"]
    assert "허용 목록: gw/send_gmail_message" in lines and not any("→" in x for x in lines)


# ---------- Task 5: 영향 검산 ----------

from factory import env  # noqa: E402

from console import policy_check  # noqa: E402

TRUSTED_OPEN = {"policy": {"destination_policy": env({"allow": ["partner.test"]}),
                           "data_movement_controls": {**env({}), "relax": {"cells": [
                               {"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "NONE"}], "reason": "파트너"}}}}


def test_tool_allowlist_learner_example():
    """사용자가 손으로 센 4건: 새로 막히는 업무는 2번(notion-fetch) 1건."""
    rows = [f.row(mcp_server_id="notion", tool_name="notion-search"),
            f.row(mcp_server_id="notion", tool_name="notion-fetch"),
            esc("ALLOW", mcp_server_id="google_workspace", tool_name="send_gmail_message"),
            esc("DENY", tool_name="terminal")]
    v = env({"allow": ["notion/notion-search", "google_workspace/*"], "allow_enforced": True})
    assert assist.impact("tool_policy", v, rows, None)["blocked_work"] == 1


def test_tool_deny_blocks_matching_work():
    rows = [f.row(mcp_server_id="gw"), f.row(mcp_server_id="other")]
    assert assist.impact("tool_policy", env({"deny": ["gw/*"]}), rows, None)["blocked_work"] == 1


def test_operation_allowlist_counts_unknown_action_as_more_asks():
    rows = [f.row(mcp_server_id="gw", actions=["DELETE"]), f.row(mcp_server_id="gw", actions=[]),
            f.row(mcp_server_id="gw", actions=["READ"])]
    v = env({"rules": [{"tools": ["gw/*"], "allow": ["READ"], "allow_enforced": True}]})
    i = assist.impact("operation_policy", v, rows, None)
    assert (i["blocked_work"], i["more_asks"]) == (1, 1)


def test_delete_only_deny_adds_no_asks():
    rows = [f.row(mcp_server_id="gw", actions=[])]
    i = assist.impact("operation_policy", env({"rules": [{"tools": ["gw/*"], "deny": ["DELETE"]}]}), rows, None)
    assert i["more_asks"] == 0


def test_destination_deny_blocks_work():
    rows = [f.row(domains=["rival.test"], classes=["EXTERNAL"]), f.row(domains=["ok.test"], classes=["EXTERNAL"])]
    assert assist.impact("destination_policy", env({"deny": ["rival.test"]}), rows, None)["blocked_work"] == 1


def stop080(ans, domain="mail.partner.test", level="CONFIDENTIAL"):
    return f.escalate(rule_id="TRJ-080", user_decision=ans, user_id="u1", domains=[domain], classes=["UNKNOWN"], held_level=level)


def test_destination_allow_alone_releases_nothing_under_core():
    """Core 통제표는 등록된 외부도 기밀 이상 승인 요청: 등록만으로는 풀리는 호출이 없다 (ADR-017 F6)."""
    i = assist.impact("destination_policy", env({"allow": ["partner.test"]}), [stop080("ALLOW"), stop080(None)], None)
    assert i["released"] == 0


def test_destination_allow_with_opened_column_releases_and_flags_rejected():
    after = policy_check.effective(TRUSTED_OPEN)
    rows = [stop080("ALLOW"), stop080("DENY"), stop080(None), stop080("ALLOW", domain="other.test")]
    i = assist.impact("destination_policy", after["destination_policy"], rows, None, policy=after)
    assert (i["released"], i["released_rejected"]) == (3, 1)


def test_secret_policy_counts_secret_read_then_external():
    hit = f.row(classes=["EXTERNAL"], domains=["x.test"], returned=[{"index": 0, "level": None, "categories": ["CREDENTIAL"], "count": None, "read": True}])
    miss = f.row(classes=["INTERNAL"], domains=["corp.test"], returned=hit["returned"])
    assert assist.impact("secret_policy", env({"categories": ["CREDENTIAL"]}), [hit, miss, f.row()], None)["blocked_work"] == 1


def test_limit_blocks_larger_requests_and_releases_held_ones():
    rows = [f.row(target_count=120), f.row(target_count=10), f.row(target_count=None),
            f.escalate(rule_id="AUTH-HB-040", target_count=40, user_decision="ALLOW", user_id="u1")]
    v = env({"per_request": [{"actions": ["*"], "max_targets": 50, "kind": "ADJUSTABLE"}]})
    i = assist.impact("limits", v, rows, env({"per_request": [{"actions": ["*"], "max_targets": 30, "kind": "ADJUSTABLE"}]}))
    assert (i["blocked_work"], i["released"]) == (1, 1)


def test_privilege_and_resource_have_notes():
    hb = {"AUTH-HB-080": {"status": "MATCH", "requirement_ids": ["CORE-APR-ACCESS"]}}
    rows = [f.row(rule_results=hb), f.row()]
    assert assist.impact("privilege_policy", env({"allowed_access_changes": []}), rows, None)["blocked_work"] == 1
    assert assist.impact("resource_policy", env({"deny_resources": ["r"]}), rows, None)["note"]


def test_propose_attaches_impact(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/other"], from_text=["gw/other"])]})
    p = assist.propose(assist.facts("30d"), [], "다른 도구만 써요")["proposals"][0]
    assert p["impact"]["blocked_work"] == 1


def bundle(domain="partner.test"):
    return {"id": "pb", "title": "파트너에게는 묻지 않기", "evidence": ["D1"], "reason": "r",
            "changes": {"destination_policy": env({"allow": [domain]}),
                        "data_movement_controls": TRUSTED_OPEN["policy"]["data_movement_controls"]}}


def test_partner_bundle_goes_to_unexpressible(rows, policy, answers):
    """지금 PD는 등록된 외부 칸을 최고 등급까지 한꺼번에만 연다 → 묶음은 받지 않고 이유를 남긴다 (11-28 사용자)."""
    policy([], [])
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["UNKNOWN"], held_level="CRITICAL", rule_id="TRJ-080")
             for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [bundle()]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and any("등급" in u for u in out["unexpressible"])


def test_destination_allowlist_enforced_blocks_unregistered_work():
    rows = [f.row(domains=["mail.partner.test"], classes=["EXTERNAL"]), f.row(domains=["stranger.test"], classes=["EXTERNAL"]),
            f.row(domains=["corp.test"], classes=["INTERNAL"]), f.row()]
    v = env({"allow": ["partner.test"], "allow_enforced": True, "org_boundary": {"domains": ["corp.test"], "source": "CONFIGURED"}})
    assert assist.impact("destination_policy", v, rows, None)["blocked_work"] == 1


def test_other_two_setting_pairs_are_checked_one_by_one(gw, answers):
    """12-02 사용자: 협력사 쌍이 아닌 두 설정은 나눠서 각각 검산 (전에는 통째로 버림). 도구 조이기는 남고 근거 없는 목적지 풀기는 관문에서 빠진다."""
    p = tool_proposal(["gw/send_gmail_message"])
    p["changes"]["destination_policy"] = env({"allow": ["x.test"]})
    answers[0].append({"proposals": [p]})
    assert [x["setting"] for x in assist.propose(assist.facts("30d"), [], "")["proposals"]] == ["tool_policy"]


def test_schema_sent_to_model_includes_relax(gw, answers):
    answers[0].append({"proposals": []})
    assist.propose(assist.facts("30d"), [], "")
    assert "data_movement_controls.relax" in answers[1][0][1]["schema"]


def test_trusted_column_relax_alone_goes_to_unexpressible(rows, policy, answers):
    """등록된 외부 칸만 따로 풀어도 최고 등급까지 열린다 → 코드에서도 막는다 (11-28 사용자)."""
    policy([], [])
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["UNKNOWN"], held_level="CONFIDENTIAL", rule_id="TRJ-080")
             for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [{"id": "pr", "title": "t", "evidence": ["D1"], "reason": "r",
                                      "changes": {"data_movement_controls": TRUSTED_OPEN["policy"]["data_movement_controls"]}}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and assist.PARTNER_NOTE in out["unexpressible"]
    assert {"text": assist.PARTNER_NOTE, "needs": "SCOPE"} in out["gaps"]   # 코드가 정한 이유는 코드가 분류


@pytest.mark.parametrize("dmc", [[1], {"relax": "x"}, {"relax": {"cells": "x"}}, {"relax": {"cells": [1]}}])
def test_odd_relax_shapes_do_not_crash(gw, answers, dmc):
    answers[0].append({"proposals": [{"id": "p", "title": "t", "evidence": ["T1"], "reason": "r",
                                      "changes": {"data_movement_controls": dmc}}]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


# ---------- Task 6: 골라 담기 (draft) ----------

@pytest.fixture()
def two(rows, policy, answers):
    """조이기 하나(도구 허용)와 풀기 하나(등록된 외부)를 propose로 얻는다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + [_apr("ALLOW", u) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"]), _disable()]})
    out = assist.propose(assist.facts("30d"), [], "")["proposals"]
    assert len(out) == 2
    return sorted(out, key=lambda p: p["kind"] == "relax")   # 조이기, 풀기 순 (보여 주는 순서와 따로)


def test_draft_merges_picked_only_and_marks_relax(two):
    a, b = two
    d = assist.draft(assist.facts("30d"), [a], [])
    assert "tool_policy" in d["config"]["policy"] and "approval_requirements" not in d["config"]["policy"]
    assert d["has_relax"] is False and d["note"].startswith("AI 제안 · ")
    assert assist.draft(assist.facts("30d"), [a, b], [])["has_relax"] is True


def test_draft_recomputes_kind_ignoring_hidden_labels(two):
    """숨은 칸의 kind · impact는 읽지 않는다: 풀기를 조이기라고 고쳐 와도 '완화 포함'이 된다."""
    b = {**two[1], "kind": "tighten", "impact": {"released": 0}}
    d = assist.draft(assist.facts("30d"), [b], [])
    assert d["has_relax"] is True and d["impact"]["approval_requirements"]["released"] == 3


def test_draft_rechecks_relax_gate(two, rows):
    """11-28 검토: 미리보기에서도 풀기 관문을 다시 본다. 그사이 거부가 생기면 초안을 만들지 않는다."""
    rows.append(_apr("DENY", "u3"))
    with pytest.raises(ValueError, match="직원이 거부한 호출 1건이 풀려요"):
        assist.draft(assist.facts("30d"), [two[1]], [])


def test_draft_add_tool_calls_no_model(two, answers):
    n = len(answers[1])
    d = assist.draft(assist.facts("30d"), [two[0]], ["gw/run_script_function"])
    assert "gw/run_script_function" in d["config"]["policy"]["tool_policy"]["value"]["allow"] and len(answers[1]) == n


def test_draft_without_effective_change_is_error(rows, policy):
    """12-01 사용자 "허용 목록에 담아도 초안 보기가 안 됨": 허용 목록 강제가 꺼진 채 도구만 더하면 판정이 그대로다.
    빈 미리보기 대신 이유를 말한다."""
    policy([f.version(1, "ent-1", tool_policy=f.env({"deny": ["shell/*"], "allow": [], "allow_enforced": False}))],
           [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")]
    with pytest.raises(ValueError, match="바뀌는 게 없어요"):
        assist.draft(assist.facts("30d"), [], ["gw/run_script_function"])


def test_diff_marks_only_added_and_removed_values():
    """카드에는 바뀐 값만 (12-01 목업 v6.1): '금지 목적지: evil.test → 금지 목적지: x, evil.test' 대신 + x."""
    before = {"deny": ["evil.test"], "allow": [], "org_boundary": {"domains": ["corp.test"]}}
    after = {**before, "deny": ["third.test", "evil.test"], "allow_enforced": True}
    assert assist._diff("destination_policy", before, after) == [
        {"label": "금지 목적지", "minus": [], "plus": ["third.test"]},
        {"label": "허용 목록 밖으로 보내기", "minus": ["막지 않음"], "plus": ["막음"]}]


def test_diff_turn_on_is_all_plus():
    assert assist._diff("resource_policy", None, {"deny_resources": [{"entity": "drive", "id_pattern": "HR/*"}]}) == [
        {"label": "접근 금지 폴더 · 파일", "minus": [], "plus": ["drive HR/*"]}]


def test_draft_rejects_nothing_and_unknown_setting(two):
    with pytest.raises(ValueError):
        assist.draft(assist.facts("30d"), [], [])
    with pytest.raises(ValueError):
        assist.draft(assist.facts("30d"), [{"changes": {"retry_controls": f.env({})}}], [])


def test_draft_rejects_invalid_config(two):
    bad = tool_proposal(["gw/send_gmail_message"]); bad["changes"]["tool_policy"]["value"]["nope"] = 1
    with pytest.raises(policy_check.PolicyError):
        assist.draft(assist.facts("30d"), [bad], [])


def test_secret_policy_has_sentences():
    from console import explain
    assert explain.setting_lines("secret_policy", {"categories": ["CREDENTIAL"]}) == [
        "비밀로 볼 데이터: CREDENTIAL", "반출로 볼 목적지: 등록된 외부, 외부, 모름 (기본)"]


# ---------- Task 7: 규칙 개선 후보 ----------

def trj(ans, user, **kw):
    return f.escalate(rule_id="TRJ-080", user_decision=ans, user_id=user, **kw)


def test_matches_ops():
    r = f.row(actions=["COMMUNICATE"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")
    assert assist.matches([{"field": "actions", "op": "includes", "value": "COMMUNICATE"},
                           {"field": "held_level", "op": "in", "value": ["CONFIDENTIAL", "SENSITIVE"]}], r)
    assert not assist.matches([{"field": "destination_classes", "op": "not_includes", "value": "EXTERNAL"}], r)


@pytest.mark.parametrize("cond", [[{"field": "tool_name", "op": "eq", "value": "x"}],
                                  [{"field": "destination_domains", "op": "includes", "value": "a.test"}],
                                  [{"field": "actions", "op": "regex", "value": "."}],
                                  [], "x", [1]])
def test_matches_rejects_tool_domain_and_odd_shapes(cond):
    with pytest.raises(ValueError):
        assist.matches(cond, f.row())


def test_values_reads_decisive_states_and_returned():
    r = f.escalate(rule_id="AUTH-HB-080", rule_results={"AUTH-HB-080": {"status": "MATCH", "decisive_inputs": [
        {"path": "a", "state": "NO_EVIDENCE"}, {"path": "b", "state": "ASSERTED"}]}},
        returned=[{"index": 0, "level": "CONFIDENTIAL", "categories": ["PERSONAL"], "count": 1, "read": True}])
    v = assist.values(r)
    assert v["decisive_states"] == ["ASSERTED", "NO_EVIDENCE"]
    assert (v["returned_categories"], v["returned_levels"]) == (["PERSONAL"], ["CONFIDENTIAL"])


def test_targets_kinds(rows):
    rows += [trj("ALLOW", "u1"), trj("DENY", "u2"), f.unknown(), f.deny()]
    kinds = {t["line"]["rule"]: t["kind"] for t in assist.targets(assist.facts("30d"), set())}
    assert kinds == {"TRJ-080": "mixed", "AUTH-HB-020": "no_evidence"}


def test_always_approved_skipped_when_a_proposal_covers_it(rows):
    rows += [trj("ALLOW", u) for u in ("u1", "u2", "u1")]
    f_ = assist.facts("30d")
    assert [t["kind"] for t in assist.targets(f_, set())] == ["always_approved"]
    assert assist.targets(f_, {f_["tables"]["R"][0]["id"]}) == []


def test_condition_that_separates_survives_with_counts(rows, answers):
    rows += [trj("ALLOW", "u1", held_level="INTERNAL"), trj("ALLOW", "u2", held_level="INTERNAL"),
             trj("ALLOW", "u1", held_level="CONFIDENTIAL"), trj("DENY", "u3", held_level="CONFIDENTIAL")]
    f_ = assist.facts("30d")
    answers[0].append({"candidates": [{"line": f_["tables"]["R"][0]["id"], "problem": "p", "why": "w",
                                       "condition": [{"field": "held_level", "op": "eq", "value": "INTERNAL"}]}]})
    c = assist.rule_candidates(f_, set())[0]
    assert c["check"] == {"released": 2, "of": 3, "rejected_released": 0}


def test_condition_that_frees_a_rejected_call_is_dropped(rows, answers):
    rows += [trj("ALLOW", "u1", held_level="CONFIDENTIAL"), trj("DENY", "u3", held_level="CONFIDENTIAL")]
    f_ = assist.facts("30d")
    answers[0].append({"candidates": [{"line": f_["tables"]["R"][0]["id"], "problem": "p", "why": "w",
                                       "condition": [{"field": "held_level", "op": "eq", "value": "CONFIDENTIAL"}]}]})
    assert assist.rule_candidates(f_, set()) == []


def test_condition_that_frees_nothing_is_dropped(rows, answers):
    rows += [trj("ALLOW", "u1", held_level="CONFIDENTIAL"), trj("DENY", "u3", held_level="CONFIDENTIAL")]
    f_ = assist.facts("30d")
    answers[0].append({"candidates": [{"line": f_["tables"]["R"][0]["id"], "problem": "p", "why": "w",
                                       "condition": [{"field": "held_level", "op": "eq", "value": "PUBLIC"}]}]})
    assert assist.rule_candidates(f_, set()) == []


def test_candidate_for_line_that_is_not_a_target_is_dropped(rows, answers):
    rows += [trj("ALLOW", "u1"), trj("DENY", "u3"), f.deny()]
    f_ = assist.facts("30d")
    deny_line = next(r["id"] for r in f_["tables"]["R"] if r["rule"] == "AUTH-HB-050")
    answers[0].append({"candidates": [{"line": deny_line, "problem": "p", "why": "w", "needs_input": ["x"]}]})
    assert assist.rule_candidates(f_, set()) == []


def test_needs_input_only_candidate_has_no_check(rows, answers):
    rows += [trj("ALLOW", "u1"), trj("DENY", "u3")]
    f_ = assist.facts("30d")
    answers[0].append({"candidates": [{"line": f_["tables"]["R"][0]["id"], "problem": "p", "why": "w",
                                       "needs_input": ["앞서 읽은 메일의 발신 도메인"]}]})
    c = assist.rule_candidates(f_, set())[0]
    assert c["check"] is None and c["needs_input"] == ["앞서 읽은 메일의 발신 도메인"]


def test_no_evidence_lines_never_ask_the_model(rows, answers):
    rows += [f.unknown(), f.unknown()]
    c = assist.rule_candidates(assist.facts("30d"), set())
    assert answers[1] == [] and c[0]["kind"] == "no_evidence" and c[0]["missing"]


def test_rule_input_has_no_ids(rows, answers):
    rows += [trj("ALLOW", "emp-9", session_id="sess-9"), trj("DENY", "emp-8")]
    answers[0].append({"candidates": []})
    assist.rule_candidates(assist.facts("30d"), set())
    sent = json.dumps(answers[1][0][1], default=str)
    assert not any(v in sent for v in ("emp-9", "emp-8", "sess-9", "send_gmail_message"))


# ---------- Task 8: Core 후보 · 보고서 ----------

def prop(kind, setting, changes, **kw):
    return {"id": "p", "kind": kind, "setting": setting, "changes": {setting: changes}, "title": "t",
            "evidence": ["M1"], "turn_on": False, "impact": {"blocked_work": 0, "released": 3, "released_rejected": 0}, **kw}


def test_core_too_strict_only_without_company_names(rows, policy):
    policy([], [])
    rows += [f.row(mcp_server_id="gw", domains=["partner.test"], classes=["EXTERNAL"])]
    f_ = assist.facts("30d")
    general = prop("relax", "data_movement_controls", {**env({}), "relax": {"cells": [
        {"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "NONE"}], "reason": "r"}})
    named = prop("relax", "destination_policy", env({"allow": ["partner.test"]}))
    unseen = prop("relax", "destination_policy", env({"allow": ["new-partner.com"]}))
    assert [c["setting"] for c in assist.core_candidates(f_, [general, named, unseen])] == ["data_movement_controls"]


def test_company_tool_name_is_company_specific(rows, policy):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    p = prop("relax", "limits", env({"per_request": [{"actions": ["gw/send_gmail_message"]}]}))
    assert assist.core_candidates(assist.facts("30d"), [p]) == []


def test_core_could_be_on_needs_zero_work_impact(rows, policy):
    policy([], [])
    f_ = assist.facts("30d")
    on = prop("tighten", "secret_policy", env({"categories": ["CREDENTIAL"]}), turn_on=True)
    busy = {**on, "impact": {"blocked_work": 2, "released": 0, "released_rejected": 0}}
    assert [c["kind"] for c in assist.core_candidates(f_, [on, busy])] == ["could_be_on"]


def test_relax_of_company_value_is_not_core(rows, policy):
    policy([f.version(1, "ent-1", data_movement_controls=env({"matrix": []}))], [f.apply(1, 1, 1)])
    p = prop("relax", "data_movement_controls", {**env({"matrix": []}), "relax": {"cells": [], "reason": "r"}})
    assert assist.core_candidates(assist.facts("30d"), [p]) == []


def test_recheck_ignores_hidden_labels(rows, policy):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    fake = prop("relax", "secret_policy", env({"categories": ["CREDENTIAL"]}), evidence=["T1"],
                impact={"blocked_work": 0, "released": 9, "released_rejected": 0})
    p = assist.recheck(assist.facts("30d"), fake)
    assert (p["kind"], p["turn_on"], p["impact"]["released"]) == ("tighten", True, 0)
    assert assist.recheck(assist.facts("30d"), {**fake, "evidence": ["T99"]}) is None


def test_report_sections_and_no_ids(rows):
    rows += [trj("ALLOW", "emp-9", session_id="sess-9"), f.unknown()]
    f_ = assist.facts("30d")
    rule = {"rule": "TRJ-080", "reason": "X", "kind": "mixed", "problem": "p", "why": "w", "needs_input": [], "missing": {}, "stopped": 4,
            "condition": [{"field": "held_level", "op": "eq", "value": "INTERNAL"}], "check": {"released": 2, "of": 3, "rejected_released": 0}}
    md = assist.report_md(f_, [rule], [], [{"text": "밤 10시 이후 차단", "needs": "CONDITION", "request": ""}])
    assert all(h in md for h in ("## 규칙 개선 후보", "## Core 기본값 후보", "## PD에 필요한 설정", "## 근거가 부족한 규칙"))
    assert "승인된 3건 중 2건" in md and "거부된 호출은 0건" in md and "밤 10시 이후 차단" in md
    assert "emp-9" not in md and "sess-9" not in md


def test_report_groups_gaps_by_need_with_request_text(rows):
    """12-02 사용자: 분류별로 묶고 건수, 관리자 문장 원문도 넣는다 (기록 분석에서 나온 것은 '기록 분석')."""
    rows += [f.row()]
    gaps = [{"text": "밤 10시 이후 외부 전송 막기", "needs": "CONDITION", "request": "밤 10시 이후에는 외부로 보내지 않아요"},
            {"text": "주말 전송 막기", "needs": "CONDITION", "request": ""},
            {"text": "partner.com 등급별로 열기", "needs": "SCOPE", "request": "partner.com은 다 허용해 주세요"}]
    md = assist.report_md(assist.facts("30d"), [], [], gaps)
    section = md.split("## PD에 필요한 설정", 1)[1].split("\n## ", 1)[0]
    assert section.index("### 상황 조건 (언제 · 누가 · 어디서) (2건)") < section.index("### 대상 범위 (어떤 도메인 · 협력사 · 폴더 · 파일) (1건)")   # 많은 것부터
    assert '- 밤 10시 이후 외부 전송 막기 — 관리자 요청: "밤 10시 이후에는 외부로 보내지 않아요"' in section
    assert "- 주말 전송 막기 — 기록 분석" in section


def test_unexpressible_is_logged_without_ids(gw, answers, caplog):
    answers[0].append({"proposals": [], "unexpressible": ["밤 10시 이후 차단"]})
    with caplog.at_level("INFO", logger="console.assist"):
        assist.propose(assist.facts("30d"), [], "")
    assert "밤 10시 이후 차단" in caplog.text and "emp-" not in caplog.text


def test_invariant_rules_are_not_rule_targets(rows):
    """필수 보안 조건(INV-*)은 회사도 못 낮추는 바닥이라 규칙 개선 대상이 아니다 (11-28 사용자)."""
    inv = lambda ans, u: f.escalate(rule_id="INV-010", code="INVARIANT_VIOLATED", user_decision=ans, user_id=u)
    rows += [inv("ALLOW", "u1"), inv("DENY", "u2"), trj("ALLOW", "u1"), trj("DENY", "u2")]
    assert [t["line"]["rule"] for t in assist.targets(assist.facts("30d"), set())] == ["TRJ-080"]


# ---------- Task 9: 승인 요건 끄기 ----------

def apr(ans, user, ids=("CORE-APR-EXEC",)):
    return f.escalate(rule_id="AUTH-HB-080", code="APPROVAL_REQUIRED", user_decision=ans, user_id=user,
                      rule_results={"AUTH-HB-080": {"status": "MATCH", "requirement_ids": list(ids)}})


def disable(ids, evidence="A1"):
    return {"id": "pa", "title": "실행 승인 끄기", "evidence": [evidence], "reason": "r",
            "changes": {"approval_requirements": {**env([]), "relax": {"disable": list(ids), "reason": "늘 승인됨"}}}}


def test_disable_releases_calls_held_only_by_that_requirement():
    rows = [apr("ALLOW", "u1"), apr("DENY", "u2"), apr("ALLOW", "u1", ("CORE-APR-EXEC", "CORE-APR-BULK"))]
    after = policy_check.effective({"policy": {"approval_requirements": disable(["CORE-APR-EXEC"])["changes"]["approval_requirements"]}})
    i = assist.impact("approval_requirements", after["approval_requirements"], rows, None, policy=after)
    assert (i["released"], i["released_rejected"]) == (2, 1)


def test_disable_proposal_kept_when_always_approved(rows, policy, answers):
    policy([], [])
    rows += [apr("ALLOW", u) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [disable(["CORE-APR-EXEC"])]})
    p = assist.propose(assist.facts("30d"), [], "")["proposals"][0]
    assert (p["kind"], p["setting"], p["impact"]["released"]) == ("relax", "approval_requirements", 3)


def test_disable_proposal_dropped_when_rejections_exist(rows, policy, answers):
    policy([], [])
    rows += [apr("ALLOW", u) for u in ("u1", "u2", "u1")] + [apr("DENY", "u3")]
    answers[0].append({"proposals": [disable(["CORE-APR-EXEC"])]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_new_company_requirement_is_tighten_with_note(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    new = {"id": "ENT-APR-SEND", "side_effect": [{"dimension": "state_change_candidates", "includes_any": ["DELETE_STATE"]}]}
    answers[0].append({"proposals": [{"id": "pn", "title": "외부 전송도 승인", "evidence": ["T1"], "reason": "r",
                                      "changes": {"approval_requirements": env([new])}}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] and out["proposals"][0]["kind"] == "tighten" and out["proposals"][0]["impact"]["note"]


# ---------- 다듬기 (11-28 실제 Haiku 시험 뒤) ----------

def test_setting_sentences_for_movement_privilege_resource():
    from console import explain
    assert explain.setting_lines("data_movement_controls", {"matrix": [
        {"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "ESCALATE"},
        {"min_level": "RESTRICTED", "destination": "UNKNOWN", "control": "DENY"}]}) == [
        "기밀 이상 → 외부: 승인 요청", "제한 이상 → 모름: 차단"]
    assert explain.setting_lines("privilege_policy", {"allowed_access_changes": []}) == [
        "승인 없이 허용하는 권한 변경: 없음 (나머지는 승인 요청)"]
    assert explain.setting_lines("resource_policy", {"deny_resources": [{"entity": "folder", "id_pattern": "hr/*"}]}) == [
        "접근 금지 폴더 · 파일: folder hr/*"]


def test_dropped_proposals_are_logged_with_reason(gw, answers, caplog):
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"], evidence=["T42"])]})
    with caplog.at_level("INFO", logger="console.assist"):
        assist.propose(assist.facts("30d"), [], "")
    assert "dropped" in caplog.text and "tool_policy" in caplog.text and "근거" in caplog.text


def test_changed_lines_never_empty_when_something_changed():
    before = {"levels": ["PUBLIC"], "matrix": [{"min_level": "CONFIDENTIAL", "destination": "EXTERNAL", "control": "ESCALATE"}]}
    after = {**before, "inferred_flow_edge_classes": ["READ_THEN_SEND"]}
    assert assist._changed_lines("data_movement_controls", before, after) == ["inferred_flow_edge_classes"]


# ---------- 자연어 경로 (11-28 사용자: 기록 분석과 나눔) ----------

def test_records_path_gets_no_admin_text(gw, answers):
    answers[0].append({"proposals": []})
    assist.propose(assist.facts("30d"), [{"text": "메일", "evidence": ["T1"]}], "")
    system, sent = answers[1][0]
    assert system == assist_model.PROPOSALS and "request" not in sent and "admin_text" not in sent


def test_request_path_uses_its_own_prompt(gw, answers):
    answers[0].append({"proposals": []})
    assist.propose(assist.facts("30d"), [], "HR 폴더는 건드리면 안 돼요")
    system, sent = answers[1][0]
    assert system == assist_model.REQUEST and sent["request"] == "HR 폴더는 건드리면 안 돼요" and "summary" not in sent


def test_request_line_can_ground_a_tighten(gw, answers):
    p = {"id": "q", "title": "HR 폴더 금지", "evidence": ["Q1"], "reason": "r",
         "changes": {"resource_policy": f.env({"deny_resources": [{"entity": "folder", "id_pattern": "hr/*"}]})}}
    answers[0].append({"proposals": [p]})
    out = assist.propose(assist.facts("30d"), [], "HR 폴더는 건드리면 안 돼요")
    assert [x["kind"] for x in out["proposals"]] == ["tighten"]


def test_request_relax_skips_record_gate(rows, policy, answers):
    """11-29 사용자: 관리자가 문장으로 요청한 풀기는 기록 기준을 면제 (본인 의도는 위협 범위 밖). '관리자 요청'으로 표시."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["Q1"]}]})
    out = assist.propose(assist.facts("30d"), [], "partner.test를 협력사로 등록해 주세요")
    assert [(p["kind"], p["requested"]) for p in out["proposals"]] == [("relax", True)]


def test_records_relax_still_needs_gate(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["T1"]}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and "풀리는 호출이 없어" in out["dropped"][0]["why"]


def test_request_relax_survives_recheck_and_draft(rows, policy):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    p = {**dest_allow("partner.test"), "evidence": ["Q1"]}
    fx = assist.facts("30d")
    assert assist.recheck(fx, p) is None   # 기록 그룹이면 관문 그대로
    again = assist.recheck(fx, p, requested=True)
    assert again["kind"] == "relax" and again["requested"] is True
    assert assist.draft(fx, [again], [])["has_relax"] is True


def test_code_notes_are_kept_apart_from_model_notes(gw, answers):
    """요청 결과 줄에는 코드가 정한 이유만 (11-29: 모델이 '분류 시스템에서 바꿔야' 같은 말을 지어냄)."""
    p = {"id": "q", "title": "t", "evidence": ["Q1"], "reason": "r",
         "changes": {"retry_controls": f.env({})}}
    answers[0].append({"proposals": [p], "unexpressible": ["데이터 분류 시스템에서 바꿔야 해요"]})
    out = assist.propose(assist.facts("30d"), [], "x")
    assert out["blocked"] == ["retry_controls: 지금은 제안하지 않는 설정"]
    assert "데이터 분류 시스템에서 바꿔야 해요" in out["unexpressible"]


def test_q1_is_not_valid_in_records_path(gw, answers):
    p = {"id": "q", "title": "t", "evidence": ["Q1"], "reason": "r",
         "changes": {"resource_policy": f.env({"deny_resources": [{"id_pattern": "hr/*"}]})}}
    answers[0].append({"proposals": [p]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_register_and_enforce_destinations_is_tighten():
    before = {"value": {"allow": [], "allow_enforced": False}}
    after = {"value": {"allow": ["partner.test"], "allow_enforced": True}}
    assert assist.is_relax("destination_policy", before, after) is False
    assert assist.is_relax("destination_policy", after, {"value": {"allow": ["partner.test", "b.test"], "allow_enforced": True}}) is True


def test_request_prompt_explains_approval_disable():
    assert "relax" in assist_model.REQUEST and "disable" in assist_model.REQUEST


def test_request_prompt_allows_requested_relax_and_partner_register():
    assert "the request alone is never enough" not in assist_model.REQUEST
    assert "destination_policy" in assist_model.REQUEST and "allow_enforced" in assist_model.REQUEST


# ---------- 11-28: 도구 · 행동 · 비밀정보 풀기도 풀리는 호출을 센다, 권한 · 자원 풀기는 못 고쳐요 ----------

def held(rule, code, ans=None, user="u1", **kw):
    """그 규칙 하나로 멈춘 확인 요청."""
    return f.escalate(rule_id=rule, code=code, user_decision=ans, user_id=user, mcp_server_id="gw", **kw)


def test_tool_allow_add_releases_calls_held_only_by_allowlist():
    v = {"allow": ["gw/send_gmail_message", "gw/run_x"], "allow_enforced": True}
    rows = [held("AUTH-HB-010", "TOOL_NOT_ALLOWLISTED", "ALLOW", tool_name="run_x"),
            held("AUTH-HB-010", "TOOL_NOT_ALLOWLISTED", "ALLOW", tool_name="other")]
    now = env({"allow": ["gw/send_gmail_message"], "allow_enforced": True})   # 지금 설정이 막고 있는 호출만 풀린다 (12-02)
    i = assist.impact("tool_policy", {"value": v}, rows, now)
    assert (i["released"], i["released_approved"]) == (1, 1)


def test_call_held_by_another_rule_too_is_not_released():
    """그 규칙만으로 멈춘 호출만 센다: 다른 규칙도 걸려 있으면 하나를 풀어도 계속 멈춘다."""
    r = held("AUTH-HB-010", "TOOL_NOT_ALLOWLISTED", "ALLOW", tool_name="run_x")
    r["rule_results"]["AUTH-HB-080"] = {"status": "MATCH", "requirement_ids": ["CORE-APR-EXEC"]}
    i = assist.impact("tool_policy", {"value": {"allow": ["gw/run_x"], "allow_enforced": True}}, [r], None)
    assert i["released"] == 0


def test_operation_allow_releases_known_actions_only():
    v = {"rules": [{"tools": ["gw/*"], "allow": ["READ", "DELETE"], "allow_enforced": True}]}
    known = held("AUTH-HB-020", "ACTION_NOT_ALLOWLISTED", "ALLOW", actions=["DELETE"])
    unknown = held("AUTH-HB-020", "ACTION_UNKNOWN", "ALLOW", actions=[])
    still = held("AUTH-HB-020", "ACTION_NOT_ALLOWLISTED", "ALLOW", actions=["SHARE"])
    now = env({"rules": [{"tools": ["gw/*"], "allow": ["READ"], "allow_enforced": True}]})
    assert assist.impact("operation_policy", {"value": v}, [known, unknown, still], now)["released"] == 1


def test_secret_policy_narrowing_releases_calls():
    r = held("AUTH-HB-090", "SECRET_EGRESS", "ALLOW", classes=["EXTERNAL"], domains=["x.test"],
             returned=[{"index": 0, "level": None, "categories": ["CREDENTIAL"], "count": None, "read": True}])
    assert assist.impact("secret_policy", {"value": {"categories": ["API_KEY"]}}, [r], None)["released"] == 1
    assert assist.impact("secret_policy", {"value": {"categories": ["CREDENTIAL"]}}, [r], None)["released"] == 0


def test_tool_allow_relax_proposal_passes_gate(rows, policy, answers):
    policy([f.version(1, "ent-1", tool_policy=f.env({"allow": ["gw/send_gmail_message"], "allow_enforced": True}))], [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")] + [held("AUTH-HB-010", "TOOL_NOT_ALLOWLISTED", "ALLOW", u, tool_name="run_x") for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message", "gw/run_x"])]})
    p = assist.propose(assist.facts("30d"), [], "")["proposals"][0]
    assert (p["kind"], p["impact"]["released"], p["impact"]["released_users"]) == ("relax", 3, 2)


def test_privilege_relax_goes_to_unexpressible(rows, policy, answers):
    """권한 변경 종류는 기록에 없어 풀리는 호출을 셀 수 없다 → 빠진 제안이 아니라 '못 고쳐요'로 (11-28)."""
    policy([f.version(1, "ent-1", privilege_policy=f.env({"allowed_access_changes": []}))], [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{"id": "pv", "title": "공유 허용", "evidence": ["S6"], "reason": "r",
                                      "changes": {"privilege_policy": f.env({"allowed_access_changes": ["GRANT_ACCESS"]})}}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"] == [] and any("권한 변경" in u for u in out["unexpressible"])
    assert [g["needs"] for g in out["gaps"] if "권한 변경" in g["text"]] == ["INFORMATION"]   # 기록에 종류가 없음 = 판단 정보


def test_prompts_forbid_uncountable_relax():
    for p in (assist_model.PROPOSALS, assist_model.REQUEST):
        assert "Never loosen privilege_policy or resource_policy" in p


def test_proposal_that_changes_only_the_envelope_is_dropped(gw, answers):
    """11-28 실제 DB: 이미 승인 요청인 칸을 다시 승인 요청으로 '완화'한 제안이 출처 표시(source)만 달라 통과했다. 값으로 비교한다."""
    core = policy_check.core()["policy"]["data_movement_controls"]
    same = {"id": "d", "title": "기밀 외부 전송 완화", "evidence": ["S1"], "reason": "r",
            "changes": {"data_movement_controls": {"status": "AVAILABLE", "source": "enterprise", "value": core["value"],
                                                   "relax": {"cells": [{"control": "ESCALATE", "destination": "UNKNOWN", "min_level": "CONFIDENTIAL"}], "reason": "r"}}}}
    answers[0].append({"proposals": [same]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["지금 설정과 같아요"]


# ---------- 11-29 실제 Haiku 3회 검사에서 나온 구멍 ----------

def _past_deny_held(users):
    """예전 금지 목록에 걸려 멈췄던 gw/run_x 호출 (지금 도구 설정은 꺼짐)."""
    return [held("AUTH-HB-010", "TOOL_DENYLISTED", "ALLOW", u, tool_name="run_x") for u in users]


def _allowlist_held(rows, policy, users):
    """지금 회사 허용 목록(전송만, 강제) 밖이라 멈춘 gw/run_x 호출. 목록에 run_x를 더하는 제안은 이 호출을 푼다."""
    policy([f.version(1, "ent-1", tool_policy=env({"allow": ["gw/send_gmail_message"], "allow_enforced": True}))], [f.apply(1, 1, 1)])
    rows += [f.row(mcp_server_id="gw")] + [held("AUTH-HB-010", "TOOL_NOT_ALLOWLISTED", "ALLOW", u, tool_name="run_x") for u in users]
    return tool_proposal(["gw/send_gmail_message", "gw/run_x"])


def test_allowlist_add_that_releases_held_calls_goes_through_gate(rows, policy, answers):
    answers[0].append({"proposals": [_allowlist_held(rows, policy, ["u1"])]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"][0]["why"] == "풀리는 호출을 승인한 사람이 1명뿐이에요"


def test_allowlist_add_that_passes_gate_is_shown_as_relax(rows, policy, answers):
    answers[0].append({"proposals": [_allowlist_held(rows, policy, ["u1", "u2", "u1"])]})
    p = assist.propose(assist.facts("30d"), [], "")["proposals"][0]
    assert (p["kind"], p["impact"]["released"]) == ("relax", 3)


def test_draft_gates_allowlist_add_that_releases(rows, policy):
    chosen = [_allowlist_held(rows, policy, ["u1"])]
    with pytest.raises(ValueError, match="1명뿐"):
        assist.draft(assist.facts("30d"), chosen, [])


@pytest.mark.parametrize("changes", [   # 도구 허용 목록은 12-02부터 코드가 목록 밖 막기를 켠다 (아래 test_tool_allow_without_enforce_...)
    {"operation_policy": env({"rules": [{"tools": ["gw/send_gmail_message"], "allow": ["READ"], "allow_enforced": False}]})},
])
def test_unenforced_allow_without_deny_is_dropped(gw, answers, changes):
    """PD: deny 없음 + allow_enforced false = '제한 없음'. 꺼진 설정을 이렇게 켜는 제안은 바뀌는 게 없다."""
    answers[0].append({"proposals": [{"id": "p1", "title": "업무 도구", "evidence": ["T1"], "reason": "r", "changes": changes}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and [d["why"] for d in out["dropped"]] == ["허용 목록을 강제하지 않고 금지도 없어 바뀌는 게 없어요"]


def test_unenforced_allow_with_deny_survives(gw, answers):
    p = tool_proposal(["gw/send_gmail_message"])
    p["changes"]["tool_policy"]["value"].update(allow_enforced=False, deny=["shell/*"])
    answers[0].append({"proposals": [p]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"][0]["kind"] == "tighten"


def test_same_input_calls_model_once(monkeypatch):
    """같은 입력이면 다시 눌러도 같은 답 (11-29: temperature 0이어도 Bedrock 답이 흔들림)."""
    import sys
    import types
    calls = []

    class Client:
        def converse(self, **kw):
            calls.append(kw)
            return {"output": {"message": {"content": [{"text": '{"summary": []}'}]}}}
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda *a, **k: Client()))
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", "m")
    monkeypatch.setattr(assist_model, "_CACHE", {})
    a = assist_model.ask("s", {"x": 1})
    a["summary"].append("바꿔도")
    assert assist_model.ask("s", {"x": 1}) == {"summary": []} and len(calls) == 1
    assist_model.ask("s", {"x": 2})
    assert len(calls) == 2


def test_union_keeps_dict_items_once():
    """11-29: 폴더 금지 두 개(목록 속 dict)를 같이 담으면 터졌다. 같은 항목은 한 번만."""
    hr, pay = {"entity": "folder", "id_pattern": "hr/*"}, {"entity": "folder", "id_pattern": "pay/*"}
    assert assist._union([hr], [pay, hr]) == [pay, hr]


def test_prompts_write_for_admin_in_screen_words():
    """12-02 사용자: 제안 문장은 내부 구조를 모르는 기업 담당자가 읽는다 — 설정 키 · 코드 대신 화면 이름표 말로."""
    from console import labels
    for p in (assist_model.PROPOSALS, assist_model.REQUEST):
        assert "Never write setting keys" in p and "<<PLAIN>>" not in p
        for word in (labels.SETTING["data_movement_controls"], labels.DEST_CLASS["TRUSTED_EXTERNAL"], labels.ACTION["DELETE"]):
            assert word in p


# ---------- 12-02: 실제 모델 채점(assist-eval)에서 나온 실패 — 코드가 바로잡는 것 ----------

def _req(changes, **kw):
    """관리자 문장 경로의 모델 제안 하나 (근거 Q1)."""
    return {"id": "q1", "title": "t", "evidence": ["Q1"], "reason": "r", "changes": changes, **kw}


def _active(policy, **settings):
    policy([f.version(1, "ent-1", **settings)], [f.apply(1, 1, 1)])


def test_deny_only_rule_keeps_tool_not_in_records(rows, policy, answers):
    """E03: 모델이 from_text를 빠뜨려도 금지만 있는 규칙은 넓힐 일이 없으니 기록에 없는 도구를 지우지 않는다."""
    policy([], []); rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [_req({"operation_policy": f.env({"rules": [{"tools": ["slack/*"], "deny": ["DELETE"]}]})})]})
    p = assist.propose(assist.facts("30d"), [], "슬랙에서 삭제는 막아 주세요")["proposals"]
    assert p and p[0]["changes"]["operation_policy"]["value"]["rules"][0]["tools"] == ["slack/*"]


def test_allow_rule_still_drops_tool_not_in_records(rows, policy, answers):
    policy([], []); rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [_req({"operation_policy": f.env({"rules": [
        {"tools": ["gw/*"], "allow": ["READ"], "allow_enforced": True},
        {"tools": ["slack/*"], "allow": ["READ", "DELETE"], "allow_enforced": True}]})})]})
    p = assist.propose(assist.facts("30d"), [], "읽기만 하게 해 주세요")["proposals"]
    assert [r["tools"] for r in p[0]["changes"]["operation_policy"]["value"]["rules"]] == [["gw/*"]]


def test_company_allow_items_survive_filter(rows, policy, answers):
    """E35: 회사 허용 목록에 원래 있던 도구(기록엔 없음)를 걸러 내면 숨은 차단이 된다."""
    _active(policy, tool_policy=f.env({"deny": [], "allow": ["gw/*", "slack/*"], "allow_enforced": True}))
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [_req({"tool_policy": f.env({"deny": ["gw/run_x"], "allow": ["gw/*", "slack/*"], "allow_enforced": True})})]})
    p = assist.propose(assist.facts("30d"), [], "run_x는 막아 주세요")["proposals"]
    assert p and p[0]["changes"]["tool_policy"]["value"]["allow"] == ["gw/*", "slack/*"]


def test_core_approval_list_copied_into_value_becomes_disable(rows, policy, answers):
    """E16: 모델이 Core 승인 요건을 값에 통째로 복사하고 하나를 뺐다 → 뺀 것을 relax.disable로 옮긴다."""
    policy([], []); rows += [f.row(mcp_server_id="gw")]
    core = [r for r in policy_check.core()["policy"]["approval_requirements"]["value"] if r["id"] != "CORE-APR-AUTOMATION"]
    answers[0].append({"proposals": [_req({"approval_requirements": {"status": "AVAILABLE", "source": "core", "value": core}})]})
    p = assist.propose(assist.facts("30d"), [], "자동화 만들 때는 승인 없이 해도 돼요")["proposals"]
    item = p[0]["changes"]["approval_requirements"]
    assert (item["source"], item["value"], item["relax"]["disable"]) == ("enterprise", [], ["CORE-APR-AUTOMATION"])
    assert item["relax"]["reason"] == "r"   # 완화 사유 칸에는 관리자용 이유 문장 (모델이 relax에 쓴 내부 말 대신)


def test_resource_pattern_must_come_from_the_request(rows, policy, answers):
    """E23 · 12-02 사용자: 이름으로 추측한 패턴은 받되 경로를 알려 달라고 적는다. 문장에 없는 글자로 지어내면 버린다."""
    policy([], []); rows += [f.row(mcp_server_id="gw")]
    res = lambda pat: {"proposals": [_req({"resource_policy": f.env({"deny_resources": [{"id_pattern": pat}]})})]}
    answers[0].extend([res(".*인사.*"), res("/hr/payroll/*"), res("finance/*")])
    out = assist.propose(assist.facts("30d"), [], "인사팀 자료는 못 보게 해 주세요")
    assert out["proposals"] and any("이름으로 추측" in u and "경로" in u for u in out["unexpressible"])
    out = assist.propose(assist.facts("30d"), [], "/hr/payroll/ 아래는 막아 주세요")
    assert out["proposals"] and out["unexpressible"] == []
    out = assist.propose(assist.facts("30d"), [], "인사팀 자료는 못 보게 해 주세요")
    assert out["proposals"] == [] and any("경로나 ID" in u for u in out["unexpressible"])


def test_unblock_lifts_only_requested_company_deny(rows, policy, answers):
    """(가) 12-01 사용자: 관리자가 문장으로 요청하면 기존 금지를 풀 수 있다. 빠뜨린 금지는 여전히 되살린다."""
    _active(policy, tool_policy=f.env({"deny": ["shell/*", "pay/*"], "allow": [], "allow_enforced": False}))
    rows += [f.row(mcp_server_id="gw"), f.row(mcp_server_id="shell")]
    lift = _req({"tool_policy": f.env({"deny": [], "allow": [], "allow_enforced": False})}, unblock={"tool_policy": ["shell/*", "nope/*"]})
    answers[0].extend([{"proposals": [lift]}, {"proposals": [lift]}])
    p = assist.propose(assist.facts("30d"), [], "셸 금지는 풀어 주세요")["proposals"][0]
    assert p["unblock"] == {"tool_policy": ["shell/*"]} and p["kind"] == "relax"   # 회사 금지에 없는 항목은 버린다
    assert assist.merge(store._active_config(), p["changes"], p["unblock"])["policy"]["tool_policy"]["value"]["deny"] == ["pay/*"]
    d = assist.draft(assist.facts("30d"), [{**p, "requested": True}], [])
    assert d["config"]["policy"]["tool_policy"]["value"]["deny"] == ["pay/*"]
    with pytest.raises(ValueError):   # 숨은 칸에서 requested가 아니면 unblock을 읽지 않는다 → 금지가 그대로라 바뀌는 게 없다
        assist.draft(assist.facts("30d"), [{**p, "requested": False}], [])
    assert not assist.propose(assist.facts("30d"), [], "")["proposals"]   # 기록 분석 경로는 unblock을 쓰지 않는다


def test_unblock_written_inside_the_setting_item_is_moved(rows, policy, answers):
    """12-02 채점 E37: 모델이 unblock을 설정 항목 안에 썼다 → 제안 칸으로 옮겨야 PD 검증을 통과한다."""
    _active(policy, tool_policy=f.env({"deny": ["shell/*"], "allow": [], "allow_enforced": False}))
    rows += [f.row(mcp_server_id="gw"), f.row(mcp_server_id="shell")]
    item = {**f.env({"deny": [], "allow": [], "allow_enforced": False}), "unblock": {"tool_policy": ["shell/*"]}}
    answers[0].append({"proposals": [_req({"tool_policy": item})]})
    p = assist.propose(assist.facts("30d"), [], "셸 금지는 풀어 주세요")["proposals"][0]
    assert p["unblock"] == {"tool_policy": ["shell/*"]} and "unblock" not in p["changes"]["tool_policy"]


def test_access_approval_cannot_be_switched_off_by_assist(rows, policy, answers):
    """12-02 사용자: 권한 변경 승인 끄기는 실질적으로 권한 풀기 → 고정 막기 (11-29 권한 · 자원은 문장으로도 안 풂).
    모델이 relax.disable로 쓰든 Core 목록을 복사하고 빼든 버리고, 질문 폼에서 직접 하라고 안내한다."""
    policy([], []); rows += [f.row(mcp_server_id="gw")]
    core = policy_check.core()["policy"]["approval_requirements"]["value"]
    direct = _req({"approval_requirements": {**f.env([]), "relax": {"disable": ["CORE-APR-ACCESS"], "reason": "r"}}})
    copied = _req({"approval_requirements": f.env([r for r in core if r["id"] != "CORE-APR-ACCESS"])})
    answers[0].extend([{"proposals": [direct]}, {"proposals": [copied]}])
    for _ in range(2):
        out = assist.propose(assist.facts("30d"), [], "공유 권한 바꾸는 건 허용해 주세요")
        assert out["proposals"] == [] and any("권한 변경 승인" in u and "뺐어요" in u for u in out["unexpressible"])


# ---------- 요약 문장 꼬리표 (12-02): 절반 넘게 막힘 · 관련 제안. 모델이 아니라 코드가 센다 ----------

def test_annotate_marks_only_lines_held_more_than_half(rows):
    """줄마다 따로 센다: 잘 되는 도구(T1)와 섞여도 절반 넘게 막힌 도구(T2)가 묻히지 않는다. 딱 절반은 아님."""
    rows += [f.row(mcp_server_id="gw"), f.row(mcp_server_id="gw"), f.row(mcp_server_id="gw"), f.deny(mcp_server_id="gw"),
             f.row(mcp_server_id="drive"), f.deny(mcp_server_id="drive"), f.deny(mcp_server_id="drive"),
             f.row(mcp_server_id="cal"), f.deny(mcp_server_id="cal")]
    facts = assist.facts("30d")
    ids = {x["tool"].split("/")[0]: x["id"] for x in facts["tables"]["T"]}
    s = [{"text": "메일과 드라이브를 써요.", "evidence": [ids["gw"], ids["drive"], ids["cal"], "T99"]}]
    held = assist.annotate(s, facts, [])[0]["held"]
    assert [(h["id"], h["stopped"], h["total"]) for h in held] == [(ids["drive"], 2, 3)]
    assert held[0]["name"].startswith("drive/")


def test_annotate_links_record_proposals_sharing_a_line(rows):
    """근거 줄이 하나라도 겹치는 기록 제안만 잇는다. 문장으로 만든 제안(text 있음)은 잇지 않는다."""
    rows += [f.row(mcp_server_id="gw")]
    p = lambda i, ev: {"id": i, "title": f"제안 {i}", "evidence": ev}
    groups = [{"text": "", "proposals": [p("a", ["T1", "S1"]), p("b", ["D1"])]},
              {"text": "HR 폴더 금지", "proposals": [p("c", ["T1"])]}]
    out = assist.annotate([{"text": "메일을 보내요.", "evidence": ["T1"]}], assist.facts("30d"), groups)
    assert out[0]["related"] == [{"id": "a", "title": "제안 a"}] and out[0]["text"] == "메일을 보내요."


def test_partner_column_cannot_be_lowered_in_value_either(rows, policy, answers):
    """12-02 채점 E21: 등록된 외부(협력사) 칸은 relax뿐 아니라 회사 값의 행을 낮춰도 풀린다 → 같이 막는다 (11-29 고정 막기).
    다른 칸을 낮추는 것은 그대로 된다."""
    rows_ = [{"min_level": "CONFIDENTIAL", "destination": "TRUSTED_EXTERNAL", "control": "ESCALATE"},
             {"min_level": "INTERNAL", "destination": "EXTERNAL", "control": "ESCALATE"}]
    _active(policy, data_movement_controls=f.env({"matrix": rows_}))
    rows += [f.row(mcp_server_id="gw")]
    lower = lambda dest: _req({"data_movement_controls": f.env({"matrix": [dict(r, control="NONE") if r["destination"] == dest else r
                                                                          for r in rows_]})})
    answers[0].extend([{"proposals": [lower("TRUSTED_EXTERNAL")]}, {"proposals": [lower("EXTERNAL")]}])
    out = assist.propose(assist.facts("30d"), [], "협력사로 보내는 메일은 승인 없이 보내지게 해 주세요")
    assert out["proposals"] == [] and assist.PARTNER_NOTE in out["unexpressible"]
    assert assist.propose(assist.facts("30d"), [], "사내 자료 외부 전송 승인은 빼 주세요")["proposals"]


# ---------- 12-02: 목록 항목 하나씩 고르기 ----------

def _two_domains(rows, policy, answers):
    """문장 경로: 등록된 외부에 도메인 둘을 한 번에 더하는 제안."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    p = {"id": "q", "title": "협력사 등록", "evidence": ["Q1"], "reason": "r",
         "changes": {"destination_policy": f.env({"allow": ["sookmyung.ac.kr", "gmail.com"]})}}
    answers[0].append({"proposals": [p]})
    fx = assist.facts("30d")
    (out,) = assist.propose(fx, [], "둘 다 등록해 줘")["proposals"]
    return fx, out


def test_proposal_lists_added_entries_as_items(rows, policy, answers):
    _, p = _two_domains(rows, policy, answers)
    assert [(i["field"], i["label"], i["on"]) for i in p["items"]] == [
        ("등록된 외부(허용 목록)", "sookmyung.ac.kr", True), ("등록된 외부(허용 목록)", "gmail.com", True)]
    assert len({i["key"] for i in p["items"]}) == 2


def test_single_entry_has_no_items(rows, policy, answers):
    """하나뿐이면 카드 체크와 같으니 항목 체크를 만들지 않는다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["Q1"]}]})
    (p,) = assist.propose(assist.facts("30d"), [], "등록해 줘")["proposals"]
    assert p["items"] == []


def test_draft_keeps_only_picked_items(rows, policy, answers):
    fx, p = _two_domains(rows, policy, answers)
    p["items"][1]["on"] = False
    allow = assist.draft(fx, [p], [])["config"]["policy"]["destination_policy"]["value"]["allow"]
    assert allow == ["sookmyung.ac.kr"]


def test_draft_with_no_item_picked_takes_all(rows, policy, answers):
    """항목을 전부 풀면 화면이 카드 체크를 푼다. 그래도 그렇게 오면(스크립트 없음) 카드만 담은 것으로 본다."""
    fx, p = _two_domains(rows, policy, answers)
    for i in p["items"]:
        i["on"] = False
    allow = assist.draft(fx, [p], [])["config"]["policy"]["destination_policy"]["value"]["allow"]
    assert allow == ["sookmyung.ac.kr", "gmail.com"]


def test_recheck_rebuilds_items_and_keeps_picks(rows, policy, answers):
    """숨은 칸의 항목 글자는 믿지 않는다: 항목은 값에서 다시 만들고, 고른 것만 key로 이어 받는다."""
    fx, p = _two_domains(rows, policy, answers)
    off = p["items"][1]["key"]
    again = assist.recheck(fx, {**p, "items": [{"key": off, "on": False, "label": "evil.test"}, {"key": "nope", "on": False}]}, requested=True)
    assert [(i["label"], i["on"]) for i in again["items"]] == [("sookmyung.ac.kr", True), ("gmail.com", False)]


def test_operation_rule_actions_are_items(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw", actions=["COMMUNICATE"])]
    p = {"id": "q", "title": "삭제 · 공유 금지", "evidence": ["Q1"], "reason": "r", "from_text": ["gw/*"],
         "changes": {"operation_policy": f.env({"rules": [{"tools": ["gw/*"], "deny": ["DELETE", "SHARE"]}]})}}
    answers[0].append({"proposals": [p]})
    fx = assist.facts("30d")
    (out,) = assist.propose(fx, [], "삭제랑 공유 막아 줘")["proposals"]
    assert len(out["items"]) == 2
    out["items"][0]["on"] = False
    rules = assist.draft(fx, [out], [])["config"]["policy"]["operation_policy"]["value"]["rules"]
    assert rules == [{"tools": ["gw/*"], "deny": ["SHARE"]}]


def test_draft_adds_up_two_proposals_on_one_list(rows, policy, answers):
    """같은 목록을 고친 제안 둘을 담으면 뒤 것이 앞 것을 지우지 않는다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw")]
    fx = assist.facts("30d")
    a = assist.recheck(fx, {**dest_allow("sookmyung.ac.kr"), "evidence": ["Q1"]}, requested=True)
    b = assist.recheck(fx, {**dest_allow("gmail.com"), "evidence": ["Q1"]}, requested=True)
    allow = assist.draft(fx, [a, b], [])["config"]["policy"]["destination_policy"]["value"]["allow"]
    assert sorted(allow) == ["gmail.com", "sookmyung.ac.kr"]


# ---------- 12-02 사용자 "의미 있는 제안": 기록에서 바꾸는 게 있는 제안부터 ----------

def test_impact_counts_rejected_calls_the_setting_would_block(rows):
    """직원이 거부한 호출을 앞으로 바로 막는 수 (caught). 업무를 막는 수(blocked_work)와 따로 센다."""
    rows += [esc("DENY", domains=["evil.test"], classes=["EXTERNAL"]), esc("DENY", domains=["evil.test"], classes=["EXTERNAL"]),
             esc("ALLOW", domains=["evil.test"], classes=["EXTERNAL"]), esc("DENY", domains=["other.test"], classes=["EXTERNAL"])]
    out = assist.impact("destination_policy", f.env({"deny": ["evil.test"]}), assist.facts("30d")["rows"], None)
    assert (out["caught"], out["blocked_work"]) == (2, 1)


def test_record_proposals_come_in_order_of_meaning(rows, policy, answers):
    """기록 경로: 기록에서 바꾸는 게 있는 제안이 위, 아무 호출도 안 바뀌는 제안이 아래. 모델이 낸 순서는 따르지 않는다."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw"), esc("DENY", domains=["evil.test"], classes=["EXTERNAL"])]
    deny = lambda i, d: {"id": i, "title": d, "evidence": ["T1"], "reason": "r", "changes": {"destination_policy": f.env({"deny": [d]})}}
    answers[0].append({"proposals": [deny("a", "never-seen.test"), deny("b", "evil.test")]})
    out = assist.propose(assist.facts("30d"), [], "")["proposals"]
    assert [p["title"] for p in out] == ["evil.test", "never-seen.test"]
    assert [p["meaning"] for p in out] == ["caught", "none"]


def test_request_proposals_keep_the_order_asked(rows, policy, answers):
    """문장 경로는 관리자가 말한 순서 그대로."""
    policy([], [])
    rows += [f.row(mcp_server_id="gw"), esc("DENY", domains=["evil.test"], classes=["EXTERNAL"])]
    deny = lambda i, d: {"id": i, "title": d, "evidence": ["Q1"], "reason": "r", "changes": {"destination_policy": f.env({"deny": [d]})}}
    answers[0].append({"proposals": [deny("a", "never-seen.test"), deny("b", "evil.test")]})
    out = assist.propose(assist.facts("30d"), [], "never-seen.test랑 evil.test 막아 줘")["proposals"]
    assert [p["title"] for p in out] == ["never-seen.test", "evil.test"]


def test_blanket_block_is_not_ranked_as_catching(rows):
    """거부된 호출을 막아도 그보다 많은 업무를 같이 막으면 '거부를 막는 제안'으로 올리지 않는다 (전부 막으면 거부도 다 막힌다)."""
    base = {"kind": "tighten", "turn_on": False}
    assert assist.meaning({**base, "impact": {"caught": 2, "blocked_work": 1}}) == "caught"
    assert assist.meaning({**base, "impact": {"caught": 2, "blocked_work": 50}}) == "changes"


# ---------- 12-02 기록 채점: 한도 셈법 · 빠뜨린 목록 밖 막기 · 프롬프트 ----------

PER = lambda n: env({"per_request": [{"actions": ["*"], "max_targets": n, "kind": "ADJUSTABLE", "on_unknown_count": "NOT_APPLICABLE"}]})
CUM = lambda n: env({"cumulative": [{"actions": ["*"], "max_items": n, "window": "SESSION"}]})


def _cum_held(total, ans="DENY", count=1):
    """누적 한도(TRJ-060)로 멈춘 호출. 합계는 PD가 판정에 남긴 possible_total."""
    r = held("TRJ-060", "CUMULATIVE_LIMIT_EXCEEDED", ans, target_count=count)
    r["rule_results"]["TRJ-060"]["possible_total"] = total
    return r


def test_turning_limits_on_releases_nothing():
    """PD: 한도가 없으면 규칙이 돌지 않는다 → 예전 한도로 멈췄던 호출은 지금도 통과, 한도를 켜도 풀리는 게 없다."""
    rows = [held("AUTH-HB-040", "ABSOLUTE_LIMIT_EXCEEDED", "DENY", target_count=40), _cum_held(8)]
    off = {"status": "NOT_CONFIGURED", "source": "core"}
    for before in (None, off):
        assert assist.impact("limits", PER(50), rows, before)["released"] == 0


def test_raising_per_request_limit_releases_calls_between_old_and_new():
    rows = [held("AUTH-HB-040", "ABSOLUTE_LIMIT_EXCEEDED", "ALLOW", target_count=40),
            held("AUTH-HB-040", "ABSOLUTE_LIMIT_EXCEEDED", "ALLOW", target_count=90),   # 새 한도도 넘는다
            held("AUTH-HB-040", "SCOPE_OR_ACTION_UNKNOWN", "ALLOW", target_count=None),   # 건수 모름
            _cum_held(8, count=2)]   # 누적 규칙은 한 번 요청 한도와 상관없다
    assert assist.impact("limits", PER(50), rows, PER(30))["released"] == 1
    assert assist.impact("limits", PER(20), rows, PER(30))["released"] == 0


def test_cumulative_limit_release_uses_session_total():
    rows = [_cum_held(8), _cum_held(30), held("TRJ-060", "COUNT_UNKNOWN", "DENY", target_count=None)]
    assert assist.impact("limits", CUM(10), rows, CUM(5))["released"] == 1
    i = assist.impact("limits", PER(50), rows, CUM(5))   # 누적 줄을 빼면 그 한도로 멈춘 호출이 다 풀린다
    assert (i["released"], i["released_rejected"]) == (2, 2)


@pytest.mark.parametrize("after, relax", [(CUM(10), True), (PER(50), True), (CUM(3), False),
                                          ({"value": {**CUM(5)["value"], **PER(50)["value"]}}, False)])
def test_is_relax_sees_cumulative_limits(after, relax):
    assert assist.is_relax("limits", CUM(5), after) is relax


def test_new_limit_proposal_survives_past_rejections(gw, rows, answers):
    """예전 한도로 멈춰 직원이 거부한 호출이 있어도, 한도를 새로 정하는 제안은 풀기가 아니다."""
    rows += [held("AUTH-HB-040", "ABSOLUTE_LIMIT_EXCEEDED", "DENY", target_count=2), _cum_held(3)]
    answers[0].append({"proposals": [{"id": "p1", "title": "건수 한도", "evidence": ["T1"], "reason": "r", "changes": {"limits": PER(5)}}]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["dropped"] == [] and out["proposals"][0]["kind"] == "tighten"


def test_tool_allow_without_enforce_is_enforced_and_counted(gw, rows, answers):
    """모델이 허용 목록만 적고 목록 밖 막기를 빠뜨림 → 켠 값으로 검산, 새로 막히는 업무가 화면에 나온다."""
    rows += [f.row(mcp_server_id="gw", tool_name="search"), f.row(mcp_server_id="gw", tool_name="search")]
    p = tool_proposal(["gw/send_gmail_message"])
    del p["changes"]["tool_policy"]["value"]["allow_enforced"]
    answers[0].append({"proposals": [p]})
    got = assist.propose(assist.facts("30d"), [], "")["proposals"][0]
    assert got["changes"]["tool_policy"]["value"]["allow_enforced"] is True
    assert (got["kind"], got["impact"]["blocked_work"]) == ("tighten", 2)


def test_register_only_that_releases_nothing_is_enforced(gw, rows, answers):
    rows += [f.row(mcp_server_id="gw", domains=["partner.test"], classes=["EXTERNAL"]),
             f.row(mcp_server_id="gw", domains=["other.test"], classes=["EXTERNAL"])]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["T1"]}]})
    got = assist.propose(assist.facts("30d"), [], "")["proposals"][0]
    assert got["changes"]["destination_policy"]["value"]["allow_enforced"] is True
    assert (got["kind"], got["impact"]["blocked_work"]) == ("tighten", 1)


def test_admin_request_to_register_is_not_enforced(gw, answers):
    """문장 경로: 관리자가 말하지 않은 막기를 코드가 켜지 않는다."""
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "evidence": ["Q1"]}]})
    got = assist.propose(assist.facts("30d"), [], "partner.test를 등록해 줘")["proposals"][0]
    assert got["changes"]["destination_policy"]["value"].get("allow_enforced") is not True


def test_proposals_prompt_skips_no_change_and_keeps_review_separate():
    p = assist_model.PROPOSALS
    assert "already in force" in p and '"review" list' in p
    assert len(p) < 6800


def test_tool_and_action_release_counts_only_calls_the_current_setting_stops():
    """한도와 같은 규칙 (12-02): 풀림 = 지금 설정이면 멈추고 새 설정이면 안 멈추는 호출. 도구 · 행동 설정이 꺼져 있으면
    예전 설정으로 멈췄던 호출은 이미 통과하니, 새로 조이는 제안이 푸는 것은 없다."""
    past = [held("AUTH-HB-010", "TOOL_DENYLISTED", "ALLOW", tool_name="run_x"),
            held("AUTH-HB-020", "ACTION_DENYLISTED", "ALLOW", tool_name="run_x", actions=["DELETE"])]
    allow = {"allow": ["gw/send_gmail_message", "gw/run_x"], "allow_enforced": True}
    assert assist.impact("tool_policy", env(allow), past, None)["released"] == 0
    assert assist.impact("tool_policy", env(allow), past, env({"deny": ["gw/run_x"]}))["released"] == 1   # 지금 금지에 걸리고 새 값에는 금지가 없다
    assert assist.impact("tool_policy", env(allow), past, env({"allow": ["gw/send_gmail_message"], "allow_enforced": True}))["released"] == 1
    rule = lambda deny: env({"rules": [{"tools": ["gw/*"], "deny": deny}]})
    assert assist.impact("operation_policy", rule(["CREATE"]), past, None)["released"] == 0
    assert assist.impact("operation_policy", rule(["CREATE"]), past, rule(["DELETE"]))["released"] == 1
    assert assist.impact("operation_policy", rule(["DELETE"]), past, rule(["DELETE"]))["released"] == 0


def test_tool_allow_survives_calls_held_by_a_past_setting(rows, policy, answers):
    policy([], [])
    rows += [f.row(mcp_server_id="gw")] + _past_deny_held(["u1"])
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message", "gw/run_x"])]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["dropped"] == [] and (out["proposals"][0]["kind"], out["proposals"][0]["impact"]["released"]) == ("tighten", 0)
