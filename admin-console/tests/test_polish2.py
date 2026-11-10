"""11-08 2차 critique P1: Reports 다크 링크 대비 · Overview hero 숫자 · 1024px Decisions 표."""

import re
from pathlib import Path

from test_app import client, login  # noqa: F401  (client는 fixture)

CSS = (Path(__file__).resolve().parent.parent / "console" / "static" / "app.css").read_text()


def rule(selector: str) -> str:
    m = re.search(re.escape(selector) + r"\{([^}]*)\}", CSS)
    return m.group(1) if m else ""


def test_report_paper_keeps_light_link_color_in_dark():
    # 종이는 다크에서도 흰 바탕: 링크는 a{color:var(--blue)}라 --blue까지 라이트 값으로 (다크 #7AA7FF는 2.2:1)
    paper = rule(".rp-paper")
    assert "--blue:#2563EB" in paper and "--link:#2563EB" in paper


def test_overview_hero_number_uses_hero_size():
    assert "var(--fs-hero)" in rule(".ov-lead .em")


def test_decisions_rule_line_carries_tool_for_narrow_screens(client):
    # 1200px 이하에서 도구 칸을 숨기고 규칙 줄 끝에 도구 이름을 보여준다 (넓은 화면에서는 CSS로 숨김)
    login(client)
    page = client.get("/decisions").text
    assert re.search(r'<span class="rtool">\w+</span>', page)
    assert 'class="w-tool c-tool"' in page
