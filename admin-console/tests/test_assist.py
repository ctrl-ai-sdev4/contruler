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
