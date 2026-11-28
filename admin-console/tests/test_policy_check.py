"""정책 초안 검증: PD가 배포 때 쓰는 adapter.config 검사를 그대로 부른다 (방법 A, 11-04)."""

from __future__ import annotations

import json

import pytest

from console import policy_check
from console.policy_check import PolicyError

DEMO = (policy_check.PD_ROOT / "data" / "enterprise.demo-1.json").read_bytes()


def test_pd_demo_config_passes_and_gets_our_version_name():
    config, report = policy_check.check(DEMO, enterprise_version="ent-5")
    assert config["policy"]["enterprise_version"] == "ent-5"   # 이름은 Console이 정한다
    assert report["enterprise_version"] == "ent-5" and isinstance(report["warnings"], list)


@pytest.mark.parametrize("raw, message", [
    (b'{"policy": {"tool_policy": {}, "tool_policy": {}}}', "중복 JSON 키"),
    (b'{"policy": {"limits": NaN}}', "유효하지 않은 JSON 숫자"),
    (json.dumps({"policy": {"no_such_setting": {}}}).encode(), "no_such_setting"),   # PD 스키마가 먼저 거름
    (b"\xff\xfe not utf-8", "UTF-8"),
    (b"[1, 2]", "JSON 객체"),
])
def test_rejected_with_pd_message(raw, message):
    with pytest.raises(PolicyError, match=message):
        policy_check.check(raw, enterprise_version="ent-5")


def test_size_limit():
    with pytest.raises(PolicyError, match="KB"):
        policy_check.check(b" " * (policy_check.MAX_BYTES + 1), enterprise_version="ent-5")


def test_core_is_read_once_and_callers_cannot_change_it(monkeypatch):
    from console import labels
    assert labels.CORE == policy_check.CORE   # 경로는 한 곳에서만 정한다
    pd = policy_check._pd_config()
    calls = []
    real_load = pd.load
    monkeypatch.setattr(pd, "load", lambda path: calls.append(path) or real_load(path))
    policy_check._core_file.cache_clear()
    first = policy_check.core()
    first["policy"].clear()   # 받은 쪽이 바꿔도
    assert policy_check.core()["policy"] and len(calls) == 1   # 다음 호출은 원본 그대로, 파일은 한 번만 읽음


@pytest.fixture()
def floor_core(monkeypatch):
    """PD ADR-065 Core (보안 조건 대응 · 고영향 기준 · 외부 내용 통제 floor). Console 쪽 PD 복사본이 따라오기 전에도 시험한다."""
    core = policy_check.core()
    for key in ("invariant_response", "high_impact_definition", "external_content_controls"):
        core["policy"][key]["floor"] = True
    monkeypatch.setattr(policy_check, "_core_file", lambda: core)
    return core


def _upload(**settings) -> bytes:
    return json.dumps({"policy": {k: {"status": "AVAILABLE", "source": "enterprise", "value": v}
                                  for k, v in settings.items()}}).encode()


def test_floor_setting_cannot_be_changed(floor_core):
    # PD는 floor 칸의 기업 값을 소리 없이 버린다 → 저장된 것처럼 보이지 않게 올릴 때 막는다
    with pytest.raises(PolicyError, match="고영향 작업 정의.*잠근 항목"):
        policy_check.check(_upload(high_impact_definition={"any_of": []}), enterprise_version="ent-t")
    with pytest.raises(PolicyError, match="외부 내용 기반 변경.*잠근 항목"):
        policy_check.check(_upload(external_content_controls={"sources": ["gmail/*"]}), enterprise_version="ent-t")


def test_floor_setting_same_as_core_or_new_keys_pass(floor_core):
    same = floor_core["policy"]["external_content_controls"]["value"]   # AWS v58처럼 Core 값 그대로 적은 경우
    policy_check.check(_upload(external_content_controls=same), enterprise_version="ent-t")
    # Core에 없는 키(설정 안 된 불변식의 기본 대응)를 더 엄격하게 더하는 건 된다
    policy_check.check(_upload(invariant_response={"*": {"on_violated": "DENY"}}), enterprise_version="ent-t")
