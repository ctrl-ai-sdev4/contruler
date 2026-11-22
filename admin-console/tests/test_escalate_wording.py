"""ISSUE-11 (TC-078): 승인 요청 설명은 판정까지만 말한다.

판정 기록에는 '승인이 필요하다고 판정함'까지만 있고, 승인 창이 실제로 떴는지는 없다.
승인 요구는 Core 기본값에서도 오므로 '회사 정책상'이라고 단정하지 않는다.
"""

from __future__ import annotations

from console import explain


def row(reason_code: str, status: str = "MATCH") -> dict:
    return {"decision": "ESCALATE", "fail_closed": False, "reason_code": reason_code, "rule_id": "R",
            "rule_results": {"R": {"status": status, "missing_inputs": ["pei.evidence_view.observed.actual_action"]}},
            "tool_name": "send_gmail_message", "target_ids": ["doc-1"], "target_count": 2,
            "destination_domains": ["gmail.com"], "destination_classes": ["UNKNOWN"],
            "held_level": "CONFIDENTIAL", "held_unknown": False}


def escalate_sentences() -> list[str]:
    out = [explain.sentence(row(code)) for code in explain.TEMPLATES]
    out.append(explain.sentence(row("REQUIREMENT_UNDETERMINED", status="INDETERMINATE")))
    return out


def test_escalate_sentences_say_only_the_decision():
    for text in escalate_sentences():
        assert "승인을 요청" not in text, text
        assert "회사 정책상" not in text, text


def test_escalate_sentences_keep_their_meaning():
    assert explain.sentence(row("APPROVAL_REQUIRED")) == "승인 대상 작업으로 정해져 있어 실행 전에 승인이 필요하다고 판정했습니다."
    assert explain.sentence(row("REQUIREMENT_UNDETERMINED", status="INDETERMINATE")) == (
        "판정에 필요한 근거(실제 행동)를 확인할 수 없어, 실행 전에 승인이 필요하다고 판정했습니다.")
    # 판정 이름이 빈칸으로 들어가는 문장도 같은 기준
    held = explain.sentence(row("HELD_DATA_MOVEMENT_CONTROLLED"))
    assert held.endswith("실행 전에 승인이 필요하다고 판정했습니다."), held
