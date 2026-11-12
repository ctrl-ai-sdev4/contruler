"""머리줄 패턴 (11-08): 왼쪽 = 제목 + 한 줄 설명, 오른쪽 = 보기 전환 · 기간 · 버튼."""

import re

import pytest
from test_app import client, login  # noqa: F401  (client는 fixture)

SUBTITLES = {
    "/decisions": ("Decisions", "도구 호출마다 내린 판정과 그 근거"),
    "/decisions/flow": ("Decisions", "기밀 데이터를 가진 채 밖으로 보내려 한 호출"),
    "/policy": ("Policy", "회사 정책(Enterprise) 버전 · 적용은 배포 때 반영"),
    "/policy/rules": ("Policy", "판정 기록 기반 규칙별 운영 지표"),
    "/reports": ("Reports", "판정 기록으로 만든 운영 보고서와 감사 근거"),
    "/users": ("Users", "Console에 들어올 수 있는 우리 팀 계정"),
}


def head(page: str) -> tuple[str, str]:
    t = page.split('<div class="hd-t">')[1].split("</div>")[0]
    h1 = re.search(r"<h1>(.*?)</h1>", t, re.S).group(1).strip()
    sub = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t.split("</h1>")[1])).strip()
    return h1, sub


@pytest.mark.parametrize("path", SUBTITLES)
def test_title_and_subtitle(client, path):
    login(client)
    assert head(client.get(path).text) == SUBTITLES[path]


def test_overview_status_sits_in_subtitle_not_actions(client):
    login(client)
    page = client.get("/").text
    h1, sub = head(page)
    assert h1 == "Overview" and "최근 판정 버전 확인됨" in sub and "갱신" in sub
    right = page.split('<div class="right">')[1].split("</header>")[0]
    assert "최근 판정 버전 확인됨" not in right


def test_sessions_subtitle_counts(client):
    login(client)
    h1, sub = head(client.get("/sessions").text)
    assert h1 == "Sessions" and "세션" in sub and "확인 필요" in sub


def test_policy_page_says_rule_core_not_changed_here(client):
    login(client)
    assert "Rule·Core는 이 화면에서 변경하지 않아요" in client.get("/policy").text
