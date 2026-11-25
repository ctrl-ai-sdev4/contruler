"""Policy 보기·초안 올리기 (설계 6.6·11·12.3절 + 11-04 결정). 저장소는 임시 폴더의 JSON 파일."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest
from factory import T0, apply, deny, escalate, row, version

from console import labels, policy_check, store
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


@pytest.mark.parametrize('kind,expected,count',[
    ('before','WAITING',0),('previous_context','WAITING',0),
    ('unverified','UNVERIFIED',0),('matched','MATCH',0),('different','MISMATCH',1),
])
def test_policy_observation_respects_apply_time_and_pinned_context(rows,policy,kind,expected,count):
    applied=store.since('today')+timedelta(hours=1)
    policy([version(1,'ent-1'),version(2,'ent-2')],
           [{'id':2,'to_version':2,'applied_at':applied.isoformat(),'applied_by':'admin','note':'activate'}])
    record=row(version='core-0.1.0+ent-1',decided_at=applied+timedelta(minutes=1),policy_apply_id=2)
    if kind=='before':
        record['decided_at']=applied-timedelta(minutes=1)
        record['policy_apply_id']=None
    if kind=='previous_context': record['policy_apply_id']=1
    if kind=='unverified': record['policy_apply_id']=None
    if kind=='matched': record['policy_version']='core-0.1.0+ent-2'
    rows.append(record)
    assert store.policy_state()['verification_status']==expected
    assert store.overview('today')['checks']['policy_version_mismatch']==count


def test_later_old_context_does_not_hide_current_apply_confirmation(rows,policy):
    applied=store.since('today')+timedelta(hours=1)
    policy([version(1,'ent-1'),version(2,'ent-2')],
           [{'id':2,'to_version':2,'applied_at':applied.isoformat(),'applied_by':'admin','note':'activate'}])
    rows.extend([row(version='core-0.1.0+ent-2',decided_at=applied+timedelta(minutes=1),policy_apply_id=2),
                 row(version='core-0.1.0+ent-1',decided_at=applied+timedelta(minutes=2),policy_apply_id=1)])
    state=store.policy_state()
    assert state['verification_status']=='MATCH'
    assert state['observed_version']=='core-0.1.0+ent-2'
    assert state['latest_decision_version']=='core-0.1.0+ent-1'


def test_apply_id_wins_over_second_precision_decision_timestamp(rows,policy):
    applied=store.since('today')+timedelta(hours=1,microseconds=500000)
    policy([version(2,'ent-2')],
           [{'id':2,'to_version':2,'applied_at':applied.isoformat(),'applied_by':'admin','note':'activate'}])
    rows.append(row(version='core-0.1.0+ent-2',decided_at=applied.replace(microsecond=0),policy_apply_id=2))
    assert store.policy_state()['verification_status']=='MATCH'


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
    v = store.create_version(DEMO, note="등록된 외부 추가", by="admin@sample.test")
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
    # 11-07 버전 비교(P-1): 바뀐 줄은 직전 버전의 적용 값과 바뀐 하위 키를 같이
    assert "rival.test" not in s["rows"][0]["before"]["deny"] and s["rows"][0]["changed_parts"] == ["deny"]


def test_first_version_compares_with_core_defaults(rows, policy):
    # 첫 버전의 '이전 값' = Core만 있을 때의 적용 값
    from console import policy_check
    policy([version(1, "ent-1", **demo_policy())], [])
    core = policy_check.effective({"policy": {}})
    changed = [r for r in store.version_settings(1)["rows"] if r["changed"]]
    assert changed and all(r["before"] == (core.get(r["key"]) or {}).get("value") for r in changed)


def test_settings_all_lists_every_core_setting(rows, policy):
    policy([version(1, "ent-1", **demo_policy())], [])
    every = {r["key"]: r for r in store.version_settings(1, show_all=True)["rows"]}
    core_keys = {k for k in policy_check.core()["policy"] if k not in ("bundle_version", "enterprise_version")
                 and not k.startswith("_")}
    assert set(every) == core_keys
    assert (every["tool_policy"]["source"], every["tool_policy"]["changed"]) == ("회사", True)   # 첫 버전은 Core 대비
    assert (every["secret_policy"]["source"], every["secret_policy"]["status"]) == ("Core", "설정 안 됨")


def test_unset_settings_listed_even_in_changed_only_view(rows, policy):
    # 리뷰 P-1: '설정 안 됨'은 기본 보기(바뀐 것만)에선 숨어서 보호 공백이 안 보였다 → 따로 목록 + 영향 규칙
    policy([version(1, "ent-1", **demo_policy())], [])
    s = store.version_settings(1)
    unset = {u["key"]: u["rules"] for u in s["unset"]}
    assert unset["secret_policy"] == ["AUTH-HB-090"] and unset["limits"] == ["AUTH-HB-040", "TRJ-060"]
    every = {r["key"]: r for r in store.version_settings(1, show_all=True)["rows"]}
    assert every["secret_policy"]["rules"] == ["AUTH-HB-090"]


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


def test_settings_grouped_changed_company_core_unset(rows, policy):
    # 적용안 목업: 이 버전에서 변경 → 회사 설정 → Core 기본값 → 설정 안 됨, 묶음 안은 규칙 순서(labels.SETTING)
    p1 = demo_policy()
    dest = {**p1["destination_policy"], "value": {**p1["destination_policy"]["value"], "deny": ["rival.test"]}}
    policy([version(1, "ent-1", **p1), version(2, "ent-2", **demo_policy(destination_policy=dest))], [])
    rows_ = store.version_settings(2, show_all=True)["rows"]
    ranks = [list(store.SETTING_GROUPS).index(r["group"]) for r in rows_]
    assert ranks == sorted(ranks) and rows_[0]["group"] == "changed" and rows_[0]["key"] == "destination_policy"
    company = [r["key"] for r in rows_ if r["group"] == "company"]
    order = list(labels.SETTING)
    assert company and company == sorted(company, key=order.index)
    assert all(r["status"] != "적용" for r in rows_ if r["group"] == "unset")
    assert all(r["status"] == "적용" and r["source"] == "Core" for r in rows_ if r["group"] == "core")


def test_setting_summary_keys_skip_memo_keys(rows, policy):
    # 접힌 한 줄 = 최상위 키 이름. '_'로 시작하는 메모 키는 뺀다. 객체가 아니면 None
    policy([version(1, "ent-1", **demo_policy())], [])
    every = {r["key"]: r for r in store.version_settings(1, show_all=True)["rows"]}
    assert every["external_content_controls"]["keys"] == ["sources"]   # _comment 빠짐
    assert every["secret_policy"]["keys"] is None and every["required_evidence"]["keys"] is None   # 값 없음 · 목록


def test_version_list_names_changed_settings(rows, policy):
    p1 = demo_policy()
    dest = {**p1["destination_policy"], "value": {**p1["destination_policy"]["value"], "deny": ["rival.test"]}}
    policy([version(1, "ent-1", **p1), version(2, "ent-2", **demo_policy(destination_policy=dest))], [])
    # 11-25: 버전 표 메모 줄에 '바뀐 설정 N' 대신 이름 (직전 버전 대비, changed_count와 같은 기준)
    assert store.list_versions()[0]["changed_keys"] == ["destination_policy"]


def test_version_settings_can_compare_against_given_version(rows, policy):
    p1 = demo_policy()
    dest = {**p1["destination_policy"], "value": {**p1["destination_policy"]["value"], "deny": ["rival.test"]}}
    policy([version(1, "ent-1", **p1), version(2, "ent-2", **p1), version(3, "ent-3", **demo_policy(destination_policy=dest))], [])
    # 11-25: 버전 표 펼침 = '적용하면 지금과 달라지는 것' → 직전 버전이 아니라 적용 중 버전과 비교
    assert store.version_settings(3)["previous"] == 2
    got = store.version_settings(3, against=1)
    assert got["previous"] == 1 and [r["key"] for r in got["rows"]] == ["destination_policy"]
    assert store.version_settings(3, against=0)["previous"] is None   # 0 = Core만 있을 때


def test_protection_summary_without_company_settings(rows, policy):
    # 11-25: 정책이 없어도 기본 정책(Core)만으로 동작하는 보호가 있다 → 지금 적용 중 카드의 3칸
    policy([], [])
    s = store.protection_summary()
    assert s["company_count"] == 0 and s["blocks_set"] == []
    # 승인 요청 칸 = 차단 규칙(금지선) 5개를 뺀 나머지. Core만으로 11개가 돈다 (금지 자원·목적지는 목록이 비어 차단 칸 몫)
    assert s["total"] == len(labels.RULE) - len(labels.BLOCK_RULES) == 14
    assert s["core_rules"] == s["running"] == 11
    assert [k for k, _ in s["blocks"]] == list(labels.BLOCK_SETTINGS)
    # 11-25 PD 규칙 확인: 권한 변경(HB-060)·비밀정보(HB-090)는 걸려도 승인 요청이라 금지선이 아니다
    assert "privilege_policy" not in labels.BLOCK_SETTINGS and "secret_policy" not in labels.BLOCK_SETTINGS


def test_protection_summary_counts_company_block_lines(rows, policy):
    from factory import apply
    tool = {"status": "AVAILABLE", "source": "enterprise", "value": {"deny": ["x/*"]}}
    policy([version(1, "ent-1", tool_policy=tool)], [apply(1, 1, 1)])
    s = store.protection_summary()
    # 도구 설정은 금지선(차단 칸)이라 승인 요청 칸 숫자는 그대로
    assert s["company_count"] == 1 and s["blocks_set"] == ["tool_policy"]
    assert s["running"] == s["core_rules"]


def test_protection_summary_counts_approval_rules_turned_on(rows, policy):
    from factory import apply
    priv = {"status": "AVAILABLE", "source": "enterprise", "value": {"allowed_access_changes": []}}
    policy([version(1, "ent-1", privilege_policy=priv)], [apply(1, 1, 1)])
    s = store.protection_summary()   # 권한 확대 통제(HB-060, 승인 요청)가 켜진다
    assert s["running"] == s["core_rules"] + 1 and s["blocks_set"] == []


def test_block_rules_are_the_deny_rules_of_block_settings():
    # PD policy/rules/auth/hb_010~050 첫 줄 '후보: DENY'. 금지선 설정 5개와 짝
    # (목적지 설정은 비밀정보 HB-090도 쓰므로 '설정에 붙은 규칙 전부'가 아니라 짝만 본다)
    assert all(any(r in labels.SETTING_RULES[k] for k in labels.BLOCK_SETTINGS) for r in labels.BLOCK_RULES)
    assert all(any(r in labels.BLOCK_RULES for r in labels.SETTING_RULES[k]) for k in labels.BLOCK_SETTINGS)
