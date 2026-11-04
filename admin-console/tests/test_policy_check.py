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
