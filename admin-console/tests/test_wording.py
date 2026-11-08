"""리뷰 3단계 문구 (11-09 용어표): 과장 · 방어적 말투 · 개발 용어 · 조사."""

from __future__ import annotations

import re

from test_app import client, login  # noqa: F401  (client = fixture)


def flat(client, path: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(path).text))


def test_a_claims_only_what_connected_agents_show(client):
    # A1·A2: 어댑터를 거치지 않은 호출은 볼 수 없으니 '모든 호출'이라고 하지 않는다
    login(client)
    home, report = flat(client, "/"), flat(client, "/reports?range=30d")
    assert "모든 호출이 실행 전에" not in home and "연결된 에이전트의 호출은 모두 실행 전에 판정돼요" in home
    assert re.search(r"연결된 에이전트의 도구 호출 [\d,]+건 ?을 모두 실행 전에 판정했고", report)
