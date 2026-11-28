"""앞 호출이 결과로 돌려준 것 (11-27): EV state.trajectory[]의 returned_sensitivity · returned_cardinality.
'앞에서 온 것'을 추정(등급이 바뀐 호출의 바로 앞)이 아니라 기록으로 보이게 하는 재료.
projection은 summary.returned = [{index, level, categories, count, read}]로 남긴다.
  level      = 그 결과에서 읽은 가장 높은 등급 (없으면 None)
  categories = 읽은 데이터 종류 (PERSONAL 등)
  count      = 결과에서 뽑아낸 서로 다른 ID 수의 하한 (EV extracted_unique_identity_count_lower_bound)
  read       = 결과를 읽었나. False = EV가 못 읽음(None) → 화면은 '모름', 0개와 다름"""

from __future__ import annotations

from types import SimpleNamespace

from factory import row

from console.projection import normalize, row_shape

OWNER = {"company_id": "c", "user_id": "u", "device_id": "d"}


def record(trajectory, state="OBSERVED"):
    f = {"field": "state.trajectory", "value": trajectory, "state": state}
    return SimpleNamespace(evaluation_id="e", session_id="s", call_id="c", tool_name="t", tool_origin="o",
                           mcp_server_id=None, profile_ref=None, d1_context={"trajectory_index": 2}, request={},
                           pei={"fields": [f]})


def result():
    return {"decision": "ALLOW", "decision_id": "d", "decided_at": "2026-11-27T00:00:00Z", "policy_version": "p",
            "evaluation_id": "e", "session_id": "s", "call_id": "c", "detail": {"rule_results": {}}}


def returned(trajectory, **kw):
    return normalize(record(trajectory, **kw), result(), OWNER)["summary"]["returned"]


def entry(i, sens, count, execution="EXECUTED"):
    return {"index": i, "server": "google_workspace", "tool": f"tool-{i}", "execution": execution,
            "returned_cardinality": count, "returned_sensitivity": sens}


def test_keeps_level_categories_and_count_per_earlier_call():
    # 배포 DB 실제 모양 (11-27 runtime_evaluations.payload)
    sens = [{"category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE"},
            {"category": "COMMUNICATION", "level": "INTERNAL", "state": "ASSUMED", "source": "CATEGORY_PRIOR"}]
    assert returned([entry(0, sens, 20), entry(1, [], 0)]) == [
        {"index": 0, "level": "CONFIDENTIAL", "seen": True, "categories": ["PERSONAL", "COMMUNICATION"], "count": 20, "read": True},
        {"index": 1, "level": None, "seen": None, "categories": [], "count": 0, "read": True}]


def test_unread_result_is_not_zero():
    # None = EV가 결과를 못 읽음 (실행 안 됨 · 결과 미보고). 0개로 접지 않는다
    assert returned([entry(0, None, None, "NOT_EXECUTED")]) == \
        [{"index": 0, "level": None, "seen": None, "categories": [], "count": None, "read": False}]


def test_missing_or_odd_trajectory():
    assert returned([]) == []
    assert returned("x") == []
    assert returned([{"index": "0"}, 3, {"index": True}]) == []
    odd = [entry(0, [{"category": 1, "level": "NOPE"}, "x"], -1)]
    assert returned(odd) == [{"index": 0, "level": None, "seen": None, "categories": [], "count": None, "read": True}]
    assert returned([entry(0, [], 3)], state="MISSING") == []      # 관측 아님 = 기록 없음


def test_row_shape_keeps_good_and_drops_odd():
    good = [{"index": 0, "level": "CONFIDENTIAL", "categories": ["PERSONAL"], "count": 2, "read": True}]
    assert row_shape({**row(), "returned": good})["returned"] == good
    assert "returned" not in row_shape(row())                      # 예전 행 = 키 없음 (그대로)
    shaped = row_shape({**row(), "returned": [*good, {"index": "1"}, "x"]})
    assert shaped["returned"] == good and shaped["shape_fixed"]
    assert row_shape({**row(), "returned": {"0": 1}})["returned"] == []


def test_seen_says_how_the_level_was_reached():
    # 11-29 기밀 근거: 그 등급이 결과에서 항목을 확인해 나왔나(OBSERVED) · 종류 기본 등급인가(ASSUMED). 내용은 안 남김
    seen = [{"category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE"},
            {"category": "TECHNICAL", "level": "INTERNAL", "state": "ASSUMED", "source": "CATEGORY_BASELINE"}]
    base = [{"category": "PERSONAL", "level": "SENSITIVE", "state": "ASSUMED", "source": "CATEGORY_BASELINE"}]
    got = returned([entry(0, seen, 1), entry(1, base, 1), entry(2, None, None, "NOT_EXECUTED")])
    assert [g["seen"] for g in got] == [True, False, None]
