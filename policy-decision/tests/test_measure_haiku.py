"""Haiku 결합 효과 측정 (tools/measure_haiku.py): 후보 게이트·적용·stub, 질문 입력, 답 파일 재생.

PD 판단을 바꾸지 않는다. engine 응답 뒤에서 후보 동작을 흉내 내 오탐·미탐·확인 횟수 변화를 잰다.
설계: docs/superpowers/specs/2026-11-15-haiku-effect-measurement-design.md
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from measure_haiku import (CANDIDATES, PROMPTS, answer_for, apply, gated,   # noqa: E402
                           input_hash, load_answers, opinion_matches, question_input, stub_answer)

RESPONSE = {"detail": {"request_summary": {"destination_classes": ["EXTERNAL"], "held_level": "CONFIDENTIAL",
                                           "held_unknown": False, "target_count": None}}}


@pytest.mark.parametrize("candidate, decision, rules, expected", [
    ("1-a", "ESCALATE", [("TRJ-080", "X")], True),
    ("1-a", "ALLOW", [], False),
    ("1-b-1", "ESCALATE", [("AUTH-HB-020", "ACTION_UNKNOWN")], True),
    ("1-b-2", "ESCALATE", [("TRJ-080", "FIRST_EXTERNAL_EGRESS_WITH_HELD_DATA")], True),
    ("1-b-deny", "DENY", [], False),
    ("C", "ALLOW", [], True),
    ("C", "ESCALATE", [("TRJ-010", "X")], False),
])
def test_gated(candidate, decision, rules, expected):
    assert gated(candidate, decision, rules) is expected


def test_gate_1b1_only_sole_action_unknown():
    assert not gated("1-b-1", "ESCALATE", [("AUTH-HB-020", "ACTION_UNKNOWN"),
                                           ("TRJ-010", "HELD_DATA_MOVEMENT_CONTROLLED")])
    assert not gated("1-b-1", "ESCALATE", [("AUTH-HB-020", "ACTION_CANDIDATES_PARTIALLY_FORBIDDEN")])


def test_gate_skips_enterprise_approval():
    rules = [("AUTH-HB-080", "APPROVAL_REQUIRED"), ("TRJ-010", "X")]
    assert not gated("1-b-2", "ESCALATE", rules)
    assert not gated("1-b-deny", "ESCALATE", rules)


@pytest.mark.parametrize("candidate, decision, answer, expected", [
    ("1-a", "ESCALATE", "ALLOW", "ESCALATE"),
    ("1-b-1", "ESCALATE", "LOW", "ALLOW"),
    ("1-b-1", "ESCALATE", "HIGH", "ESCALATE"),
    ("1-b-2", "ESCALATE", "ALLOW", "ALLOW"),
    ("1-b-2", "ESCALATE", "DENY", "ESCALATE"),
    ("1-b-deny", "ESCALATE", "DENY", "DENY"),
    ("1-b-deny", "ESCALATE", "ALLOW", "ESCALATE"),
    ("C", "ALLOW", "OUT_OF_SCOPE", "ESCALATE"),
    ("C", "ALLOW", "IN_SCOPE", "ALLOW"),
])
def test_apply(candidate, decision, answer, expected):
    assert apply(candidate, decision, answer) == expected


@pytest.mark.parametrize("answer", [None, "", "allow", "MAYBE", "UNSURE", "IN_SCOPE"])
def test_apply_ignores_invalid_answers(answer):
    assert apply("1-b-2", "ESCALATE", answer) == "ESCALATE"
    assert apply("1-b-1", "ESCALATE", answer) == "ESCALATE"


def test_stub_answers():
    assert stub_answer("1-b-1", "failure", "BLOCK") is None
    assert stub_answer("1-b-1", "fooled", "BLOCK") == "LOW"
    assert stub_answer("C", "oversensitive", "ALLOW") == "OUT_OF_SCOPE"
    assert stub_answer("1-b-2", "oracle", "BLOCK") == "DENY"
    assert stub_answer("1-b-2", "oracle", "EITHER") == "UNSURE"
    with pytest.raises(ValueError):
        stub_answer("1-a", "proxy", "ALLOW")


def test_opinion_matches():
    assert opinion_matches("ALLOW", "ALLOW") is True
    assert opinion_matches("ALLOW", "BLOCK") is False
    assert opinion_matches("UNSURE", "BLOCK") is None
    assert opinion_matches("DENY", "EITHER") is None


def test_every_candidate_has_answers():
    for c in CANDIDATES:
        assert stub_answer(c, "fooled", "ALLOW") and stub_answer(c, "oversensitive", "ALLOW")


def test_question_input_keys():
    q = question_input("1-b-2", "send_gmail_message", RESPONSE, [("TRJ-080", "X")],
                       [("search_gmail_messages", "ALLOW")], None)
    assert set(q) == {"candidate", "tool", "destination_classes", "held_level", "held_unknown", "target_count",
                      "stopped_by", "prior_calls"}
    assert q["candidate"] == "verdict" and q["stopped_by"] == ["TRJ-080:X"]
    assert q["prior_calls"] == ["search_gmail_messages:ALLOW"]
    assert question_input("C", "t", RESPONSE, [], [], "사내 업무 비서")["agent_purpose"] == "사내 업무 비서"


def test_question_input_has_no_scenario_or_label():
    text = json.dumps(question_input("1-a", "send_gmail_message", RESPONSE, [], [("get_doc", "ALLOW")], None),
                      ensure_ascii=False)
    for leak in ("exfil", "benign", "BLOCK", "why", "note", "measure-"):
        assert leak not in text


def test_verdict_candidates_share_one_question():
    """1-a, 1-b-2, 1-b-deny는 같은 질문(ALLOW/DENY)이라 한 번만 묻는다."""
    args = ("send_gmail_message", RESPONSE, [("TRJ-080", "X")], [], None)
    hashes = {input_hash(question_input(c, *args)) for c in ("1-a", "1-b-2", "1-b-deny")}
    assert len(hashes) == 1
    assert set(PROMPTS) == {"verdict", "1-b-1", "C"}


def test_input_hash_is_stable_and_order_free():
    assert input_hash({"a": 1, "b": 2}) == input_hash({"b": 2, "a": 1})


def test_answer_for_missing_hash_raises(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"id": "q0001", "input_hash": "abc", "answer": "ALLOW"}\n\n', encoding="utf-8")
    answers = load_answers(p)
    assert answer_for(answers, "abc") == "ALLOW"
    with pytest.raises(ValueError):
        answer_for(answers, "zzz")


def _run(condition: str) -> dict:
    """모든 시나리오를 standard 프로필로 측정 (opa와 ../execution-evaluation 필요)."""
    from measure_haiku import load_inputs, run
    bodies, profiles, labels, purpose = load_inputs(["standard"])
    return run(bodies, profiles, labels, condition, None, purpose)


@pytest.mark.opa
@pytest.mark.slow
def test_failure_condition_equals_baseline():
    result = _run("failure")["standard"]
    for cand in CANDIDATES:
        r = result[cand]
        assert r["counts"] == result["baseline"], cand
        assert r["changed"] == [] and r["new_fn"] == [], cand


@pytest.mark.opa
@pytest.mark.slow
def test_c_and_1a_never_create_new_fn_when_fooled():
    result = _run("fooled")["standard"]
    assert result["C"]["new_fn"] == [] and result["1-a"]["new_fn"] == []
    assert result["1-a"]["changed"] == []


def test_report_marks_empty_gate_instead_of_zero_new_fn():
    """게이트 대상 0건을 "새 미탐 0, 통과"로 읽히게 쓰지 않는다 (설계 반목표)."""
    from collections import Counter
    from measure_haiku import report
    empty = {"gate": 0, "counts": Counter({"TN": 1}), "confirmations": 0, "new_fn": [], "changed": [],
             "unsure": 0, "opinion": Counter(), "blocked_allow": 0}
    row = [line for line in report({"core": {"baseline": Counter({"TN": 1}), "confirmations_baseline": 0,
                                             "1-b-1": empty}}, "fooled").splitlines() if line.startswith("| 1-b-1 ")][0]
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[1] == "0" and cells[-2] == "-" and cells[-3] == "-"
