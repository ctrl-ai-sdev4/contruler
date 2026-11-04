"""Policy 보기·초안 올리기 (설계 6.6·11·12.3절 + 11-04 결정). 저장소는 임시 폴더의 JSON 파일."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest
from factory import T0, apply, deny, escalate, row, version

from console import policy_check, store
from console.policy_check import PolicyError


def test_active_is_latest_apply_record(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2"), version(3, "ent-3")],
           [apply(1, 1, 1), apply(2, 3, 5), apply(3, 2, 9)])   # 되돌리기도 새 적용 기록 → 2번이 적용 중
    rows += [row(version="core-0.1.0+ent-2")]
    s = store.policy_state()
    assert (s["active_version"], s["active_label"], s["latest_decision_version"]) == (
        "core-0.1.0+ent-2", "ent-2", "core-0.1.0+ent-2")


def test_no_apply_record_means_nothing_active(rows, policy):
    policy([version(1, "ent-1")], [])
    assert store.policy_state()["active_version"] is None


def test_versions_newest_first_with_status_and_period(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2"), version(3, "ent-3"), version(4, "ent-4")],
           [apply(1, 1, 1), apply(2, 2, 5), apply(3, 3, 9)])
    vs = store.list_versions()
    assert [(v["version_no"], v["status"]) for v in vs] == [(4, "draft"), (3, "active"), (2, "previous"),
                                                             (1, "previous")]
    assert (vs[1]["applied_from"], vs[1]["applied_until"]) == (T0 + timedelta(days=9), None)
    assert (vs[2]["applied_from"], vs[2]["applied_until"]) == (T0 + timedelta(days=5), T0 + timedelta(days=9))
    assert vs[0]["applied_from"] is None


def test_version_stats_count_decisions_made_with_it(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2")], [apply(1, 2, 1)])
    v = "core-0.1.0+ent-2"
    rows += [deny(version=v), escalate(version=v), row(version=v), row(version=v), deny(version="core-0.1.0+ent-1")]
    stats = {x["version_no"]: x["stats"] for x in store.list_versions()}
    assert stats[2] == {"total": 4, "deny_rate": 0.25, "escalate_rate": 0.25}
    assert stats[1]["total"] == 1


def test_missing_files_mean_no_versions(rows, policy, tmp_path):
    assert store.list_versions() == [] and store.policy_state()["active_version"] is None


DEMO = (policy_check.PD_ROOT / "data" / "enterprise.demo-1.json").read_bytes()


def saved(tmp_path) -> list[dict]:
    return json.loads((tmp_path / "policy_versions.json").read_text())


def test_upload_saves_next_number_as_draft(rows, policy, tmp_path):
    policy([version(1, "ent-1"), version(3, "ent-3")], [apply(1, 3, 1)])
    v = store.create_version(DEMO, note="거래처 추가", by="admin@sample.test")
    assert (v["version_no"], v["config"]["policy"]["enterprise_version"], v["core_version"]) == (4, "ent-4", "core-0.1.0")
    canonical = json.dumps(v["config"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assert v["sha256"] == "sha256:" + hashlib.sha256(canonical).hexdigest()
    assert [x["version_no"] for x in saved(tmp_path)] == [1, 3, 4]
    assert store.policy_state()["active_no"] == 3   # 올리기만 하고 적용하지 않음 (초안)
    assert next(x for x in store.list_versions() if x["version_no"] == 4)["status"] == "draft"


def test_first_upload_is_number_1(rows, policy, tmp_path):
    assert store.create_version(DEMO, note="", by="a@b.test")["version_no"] == 1   # 파일이 없어도 됨


def test_rejected_upload_saves_nothing(rows, policy, tmp_path):
    policy([version(1, "ent-1")], [])
    before = (tmp_path / "policy_versions.json").read_text()
    with pytest.raises(PolicyError):
        store.create_version(b'{"policy": {"limits": NaN}}', note="", by="a@b.test")
    with pytest.raises(PolicyError, match="메모"):
        store.create_version(DEMO, note="x" * 501, by="a@b.test")
    assert (tmp_path / "policy_versions.json").read_text() == before
    assert not list(tmp_path.glob("*.tmp"))   # 쓰다 만 임시 파일도 남지 않음


def demo_policy(**changes) -> dict:
    p = json.loads(DEMO)["policy"]
    p.pop("enterprise_version")
    return {**p, **changes}


def test_settings_show_only_changed_by_default(rows, policy):
    p1 = demo_policy()
    dest = {**p1["destination_policy"], "value": {**p1["destination_policy"]["value"], "deny": ["rival.test"]}}
    policy([version(1, "ent-1", **p1), version(2, "ent-2", **demo_policy(destination_policy=dest))], [])
    s = store.version_settings(2)
    assert (s["previous"], s["changed_count"]) == (1, 1)
    assert [(r["key"], r["source"], r["status"], r["changed"]) for r in s["rows"]] == [
        ("destination_policy", "회사", "적용", True)]
    assert "rival.test" in s["rows"][0]["value"]["deny"]   # 값은 Core와 합친 실제 적용 값


def test_settings_all_lists_every_core_setting(rows, policy):
    policy([version(1, "ent-1", **demo_policy())], [])
    every = {r["key"]: r for r in store.version_settings(1, show_all=True)["rows"]}
    core_keys = {k for k in policy_check.core()["policy"] if k not in ("bundle_version", "enterprise_version")
                 and not k.startswith("_")}
    assert set(every) == core_keys
    assert (every["tool_policy"]["source"], every["tool_policy"]["changed"]) == ("회사", True)   # 첫 버전은 Core 대비
    assert (every["secret_policy"]["source"], every["secret_policy"]["status"]) == ("Core", "설정 안 됨")


def test_settings_of_unknown_version(rows, policy):
    policy([], [])
    assert store.version_settings(9) is None


def test_history_mixes_uploads_and_applies_newest_first(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2")], [apply(1, 1, 1.5), apply(2, 2, 3)])
    assert [(h["kind"], h["label"], h.get("from_label")) for h in store.policy_history()] == [
        ("apply", "ent-2", "ent-1"), ("upload", "ent-2", None), ("apply", "ent-1", None), ("upload", "ent-1", None)]


def test_version_list_counts_changes_against_previous_version(rows, policy):
    p1 = demo_policy()
    dest = {**p1["destination_policy"], "value": {**p1["destination_policy"]["value"], "deny": ["rival.test"]}}
    policy([version(1, "ent-1", **p1), version(2, "ent-2", **demo_policy(destination_policy=dest)),
            version(3, "ent-3", **demo_policy(destination_policy=dest))], [])
    # 배너·표·설정 카드가 같은 기준(직전 버전 대비)을 쓴다. 첫 버전은 Core만 있을 때 대비
    assert [(v["version_no"], v["changed_count"]) for v in store.list_versions()] == [(3, 0), (2, 1), (1, 3)]
    assert store.version_settings(2)["changed_count"] == 1


def test_version_created_at_is_a_time_value(rows, policy):
    policy([version(1, "ent-1")], [])
    assert store.list_versions()[0]["created_at"] == T0 + timedelta(days=1)   # 화면이 KST로 바꿔 보여줌
