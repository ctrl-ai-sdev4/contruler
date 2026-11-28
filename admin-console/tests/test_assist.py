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
    assert (p["kind"], p["setting"], out["dropped"]) == ("tighten", "tool_policy", 0) and p["lines"]


def test_unknown_evidence_dropped(gw, answers):
    answers[0].append({"proposals": [tool_proposal(["gw/send_gmail_message"], evidence=["T42"])]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"] == 1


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


def test_two_settings_in_one_proposal_dropped(gw, answers):
    p = tool_proposal(["gw/send_gmail_message"])
    p["changes"]["secret_policy"] = f.env({"categories": ["CREDENTIAL"]})
    answers[0].append({"proposals": [p]})
    out = assist.propose(assist.facts("30d"), [], "")
    assert out["proposals"] == [] and out["dropped"] == 1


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
    assert out["proposals"] == [] and out["dropped"] == 1 and len(answers[1]) == 2


def test_relax_needs_approvals_and_no_rejection(rows, policy, answers):
    policy([], [])
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["EXTERNAL"]) for u in ("u1", "u2", "u1")]
    answers[0].extend([{"proposals": [dest_allow("partner.test")]}] * 2)
    assert assist.propose(assist.facts("30d"), [], "")["proposals"][0]["kind"] == "relax"
    rows.append(esc("DENY", "u3", domains=["partner.test"], classes=["EXTERNAL"]))
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_relax_with_one_approver_dropped(rows, policy, answers):
    policy([], [])
    rows += [esc("ALLOW", "u1", domains=["partner.test"], classes=["EXTERNAL"]) for _ in range(5)]
    answers[0].append({"proposals": [dest_allow("partner.test")]})
    assert assist.propose(assist.facts("30d"), [], "")["proposals"] == []


def test_kind_is_computed_not_read(rows, policy, answers):
    policy([], [])
    rows += [esc("ALLOW", u, domains=["partner.test"], classes=["EXTERNAL"]) for u in ("u1", "u2", "u1")]
    answers[0].append({"proposals": [{**dest_allow("partner.test"), "kind": "tighten"}]})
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


def test_proposal_input_has_no_ids_and_has_schema(gw, answers):
    answers[0].append({"proposals": []})
    assist.propose(assist.facts("30d"), [{"text": "메일", "evidence": ["T1"]}], "HR 폴더 금지")
    sent = answers[1][0][1]
    assert "rows" not in sent["facts"] and sent["admin_text"] == "HR 폴더 금지" and "tool_policy" in sent["schema"]


@pytest.mark.parametrize("setting,before,after,relax", [
    ("tool_policy", {"value": {"allow": ["a"], "allow_enforced": True}}, {"value": {"allow": ["a", "b"], "allow_enforced": True}}, True),
    ("tool_policy", {"value": {"deny": []}}, {"value": {"deny": ["x"]}}, False),
    ("tool_policy", {"value": {"allow": ["a"], "allow_enforced": True}}, {"value": {"allow": ["a"], "allow_enforced": False}}, True),
    ("operation_policy", {"value": {"rules": [{"tools": ["g/*"], "deny": ["DELETE"]}]}}, {"value": {"rules": []}}, True),
    ("limits", {"value": {"per_request": [{"actions": ["*"], "max_targets": 50}]}}, {"value": {"per_request": [{"actions": ["*"], "max_targets": 80}]}}, True),
    ("limits", {"value": {"per_request": [{"actions": ["*"], "max_targets": 50}]}}, {"value": {"per_request": [{"actions": ["*"], "max_targets": 20}]}}, False),
    ("privilege_policy", {"value": {"allowed_access_changes": []}}, {"value": {"allowed_access_changes": ["GRANT_ACCESS"]}}, True),
    ("destination_policy", {"value": {"org_boundary": {"domains": []}}}, {"value": {"org_boundary": {"domains": ["corp.test"]}}}, True),
    ("data_movement_controls", {"value": {"matrix": []}}, {"value": {"matrix": [], "relax": {"cells": [], "reason": "r"}}}, True),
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
