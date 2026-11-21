"""ISSUE-17 (나): 목적지 도메인은 있는데 분류가 비어 있으면 '사내'가 아니라 '분류 모름'이다."""

from __future__ import annotations

import re

from factory import escalate, row
from test_app import client, login  # noqa: F401  (client = fixture)

from console import store
from console.projection import dest_classes


def test_empty_classes_with_domain_mean_unknown():
    assert dest_classes([], ["sookmyung.ac.kr"]) == ["UNKNOWN"]
    assert dest_classes(["EXTERNAL"], ["gmail.com"]) == ["EXTERNAL"]
    assert dest_classes([], []) == []                    # 보내는 호출 아님
    assert dest_classes(["INTERNAL"], ["corp.test"]) == ["INTERNAL"]


def test_session_summary_and_data_flow_count_unclassified_as_outside(client, rows):
    login(client)
    s = "s-uncl"
    rows += [escalate(session_id=s, trajectory_index=1, execution="EXECUTED", user_decision="ALLOW",
                      domains=["gmail.com"], classes=["EXTERNAL"]),
             escalate(session_id=s, trajectory_index=2, execution="EXECUTED", user_decision="ALLOW",
                      domains=["sookmyung.ac.kr"], classes=[]),
             row("ALLOW", session_id=s, trajectory_index=3, domains=["corp.test"], classes=["INTERNAL"])]
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(f"/sessions?flag=all&selected={s}").text))
    assert "외부(gmail.com, sookmyung.ac.kr)로 2번" in text
    assert "사내로는 1번" in text                         # 진짜 사내(INTERNAL)만
    flow = store.data_flow("today")
    assert "sookmyung.ac.kr" in {d["domain"] for d in flow["destinations"]}
    assert flow["total"] == 3
