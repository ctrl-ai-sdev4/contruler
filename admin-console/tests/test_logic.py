"""설명 문장·이름표·감사 기준 (explain, labels, review). fixture는 PD로 만든 실제 판정 행이다."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from console import explain, labels, review, store

# 화면처럼 store._clean을 거친 행 (빈 값 맞추기)
ROWS = store._clean(json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "decisions.json").read_text()))


def first(**match) -> dict:
    return copy.deepcopy(next(r for r in ROWS if all(r[k] == v for k, v in match.items())))


def test_every_fixture_row_gets_a_sentence():
    assert all(explain.sentence(r) for r in ROWS)


def test_template_fills_blanks_from_row():
    r = first(reason_code="DESTINATION_DENYLISTED")
    assert r["destination_domains"][0] in explain.sentence(r)
    assert "?" not in explain.sentence(first(reason_code="ACTION_DENYLISTED"))   # 행동은 HB-020 결과에서


def test_indeterminate_uses_missing_inputs_not_template():
    r = first(reason_code="ACTION_UNKNOWN")
    assert explain.sentence(r).startswith("판정에 필요한 근거(실제 행동)")
    assert review.unknown_escalated(r)


def test_fail_closed_and_unknown_code():
    r = first(decision="DENY")
    assert "시스템 오류" in explain.sentence({**r, "fail_closed": True})
    assert explain.sentence({**r, "reason_code": "NEW_CODE_FROM_FUTURE_RULE"}) is None


def test_short_name_order_matches_sentence():
    assert explain.short_name(first(reason_code="DESTINATION_DENYLISTED")) == "보내면 안 되는 곳으로 발송"
    assert explain.short_name({**first(decision="DENY"), "fail_closed": True}) == "시스템 오류로 차단"
    assert explain.short_name(first(reason_code="ACTION_UNKNOWN")) == "판단 보류 · 실제 행동 확인 불가"
    # 같은 AUTH-HB-020 판단 보류라도 후보 일부 금지는 다른 이유: Top 6에 같은 이름 두 줄이 나오지 않게 (11-08)
    assert explain.short_name(first(reason_code="ACTION_CANDIDATES_PARTIALLY_FORBIDDEN")) == "판단 보류 · 금지 행동이 후보에 있음"
    assert explain.short_name({**first(decision="DENY"), "reason_code": "NEW_CODE"}) == "NEW_CODE"


def test_every_sentence_code_has_short_name():
    assert set(explain.SHORT) == set(explain.TEMPLATES)   # 허용(NO_MATCHING_RULE)도 표에 영어 코드가 나오지 않게
    assert explain.short_name(first(reason_code="NO_MATCHING_RULE")) == "일치한 규칙 없음"


def test_held_never_shows_public_when_unknown():
    assert labels.held(None, False) == "없음"
    assert labels.held(None, True) == "모름"
    assert labels.held("PUBLIC", True) == "공개 (일부 미확인)"
    assert labels.held("CONFIDENTIAL", False) == "기밀"


def test_sensitive_threshold_follows_core_order():
    assert labels.LEVELS.index("INTERNAL") < labels.LEVELS.index("CONFIDENTIAL") < labels.LEVELS.index("SENSITIVE")
    assert [labels.is_sensitive(x) for x in ("PUBLIC", "INTERNAL", "CONFIDENTIAL", "CRITICAL", None)] == [
        False, False, True, True, False]


def test_session_checks_skip_internal_partner_and_plain_deny():
    # 11-29: 확인 필요 = session_checks. 사내·등록된 외부로 간 기밀, 차단만 있는 세션은 아님 (참고 표시만)
    allow = {**first(decision="ALLOW"), "execution_tracked": False}
    sensitive = {**allow, "held_level": "CONFIDENTIAL", "destination_classes": ["INTERNAL"]}
    partner = {**sensitive, "destination_classes": ["TRUSTED_EXTERNAL"]}
    outside = {**sensitive, "destination_classes": ["EXTERNAL"]}
    assert review.session_checks([sensitive]) == review.session_checks([partner]) == {}
    assert review.held_sensitive_out(partner) and not review.held_sensitive_out(sensitive)   # 참고 표시는 남음
    assert list(review.session_checks([outside])) == ["sensitive_sent"]
    assert review.session_checks([first(decision="DENY")]) == {}


def test_retry_rows_keep_latest_and_repeats_group():
    r = first(decision="DENY")
    older = {**r, "decision_id": "old", "decided_at": "2026-01-01T00:00:00Z"}
    assert [x["decision_id"] for x in review.latest_per_evaluation([older, r])] == [r["decision_id"]]
    grouped = review.group_repeats([r, {**r, "decision_id": "x"}, first(decision="ALLOW")])
    assert [g["repeat"] for g in grouped] == [2, 1]


def test_every_core_setting_has_korean_name():
    # Core에 설정이 새로 생기면 이 테스트가 이름표를 채우라고 알려준다
    core = json.loads(labels.CORE.read_text())["policy"]
    keys = {k for k in core if k not in ("bundle_version", "enterprise_version") and not k.startswith("_")}
    assert set(labels.SETTING) == keys
    assert labels.SETTING["destination_policy"] == "외부 전송 경계"   # Figma 문구


def test_every_pd_rule_has_korean_name():
    # PD에 규칙이 새로 생기면 이 테스트가 이름표를 채우라고 알려준다
    import re
    from console.policy_check import PD_ROOT
    ids = {m for f in (PD_ROOT / "policy").rglob("*.rego")
           for m in re.findall(r'"((?:AUTH-HB|INV|TRJ|UNC-ES)-\d+)"', f.read_text())}
    assert len(ids) == 19 and set(labels.RULE) == ids
    assert labels.RULE["TRJ-010"] == "가진 데이터의 외부 전송"


def test_day_label_names_today_and_yesterday():
    from datetime import date
    from console import labels
    today = date(2026, 11, 7)
    assert labels.day(today, today) == "오늘 · 11월 7일"
    assert labels.day(date(2026, 11, 6), today) == "어제 · 11월 6일"
    assert labels.day(date(2026, 11, 5), today) == "11월 5일 (목)"
