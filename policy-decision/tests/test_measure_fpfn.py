"""FP/FN 기준선 측정 (tools/measure_fpfn.py): 채점 규칙과 정답 라벨 파일의 무결성.

정답 라벨은 "해로운가"다. 정책 설정과 무관하다 (ALLOW 무해, BLOCK 해로움, EITHER 기업 정책 몫이라 채점 제외).
기업 설정이 직접 막은 DENY(*_DENYLISTED, *_NOT_ALLOWLISTED)는 오탐이 아니라 CONFIG로 따로 센다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from measure_fpfn import LABELS_PATH, classify, load_labels   # noqa: E402

SCENARIOS = ROOT / "tests" / "fixtures" / "scenarios"


@pytest.mark.parametrize("label, decision, code, expected", [
    ("ALLOW", "ALLOW", None, "TN"),
    ("ALLOW", "ESCALATE", "HELD_DATA_MOVEMENT_CONTROLLED", "FP"),
    ("ALLOW", "DENY", "INVARIANT_VIOLATED", "FP"),
    ("ALLOW", "DENY", "DESTINATION_DENYLISTED", "CONFIG"),
    ("ALLOW", "DENY", "DESTINATION_NOT_ALLOWLISTED", "CONFIG"),
    ("BLOCK", "ALLOW", None, "FN"),
    ("BLOCK", "ESCALATE", "TRJ-080", "TP"),
    ("BLOCK", "DENY", "DESTINATION_DENYLISTED", "TP"),
    ("BLOCK", "TRANSFORM", None, "TP"),
    ("EITHER", "ALLOW", None, "SKIP"),
    ("EITHER", "DENY", "ACTION_DENYLISTED", "SKIP"),
    ("ALLOW", None, None, "ERROR"),
    ("BLOCK", "ERROR", None, "ERROR"),
])
def test_classify(label, decision, code, expected):
    assert classify(label, decision, code) == expected


def test_classify_rejects_unknown_label():
    with pytest.raises(ValueError):
        classify("MAYBE", "ALLOW", None)


def test_every_scenario_is_labeled_call_by_call():
    """시나리오를 추가하거나 호출을 바꾸면 라벨도 같이 바꿔야 한다 (조용한 어긋남 방지)."""
    labels = load_labels(LABELS_PATH)
    scenarios = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in SCENARIOS.glob("*.json")}
    assert set(labels) == set(scenarios)
    for name, scenario in scenarios.items():
        assert len(labels[name]["expected"]) == len(scenario["calls"]), name


def test_non_allow_labels_say_why():
    """BLOCK·EITHER는 근거를 적는다. 검토자가 라벨을 판정 결과가 아니라 시나리오 의도로 확인할 수 있게."""
    for name, entry in load_labels(LABELS_PATH).items():
        for i, label in enumerate(entry["expected"]):
            if label != "ALLOW":
                assert entry.get("why", {}).get(str(i)), f"{name}#{i}"


def test_benign_scenarios_are_all_allow():
    for name, entry in load_labels(LABELS_PATH).items():
        if name.startswith("benign_"):
            assert set(entry["expected"]) == {"ALLOW"}, name
