"""ISSUE-09 (TC-129, WCAG 2.4.7): 도넛 조각·범례에 키보드 포커스가 보여야 한다. 마우스 클릭에는 안 보이게 focus-visible만."""

import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "console" / "static" / "app.css").read_text()


def rule(selector: str) -> str:
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    return m.group(1) if m else ""


def test_focused_slice_is_thicker():
    assert "stroke-width" in rule(".ui-donut .ring circle[data-i]:focus-visible")


def test_ring_and_legend_show_outline_on_keyboard_focus():
    for sel in (".ui-donut .ring:has(circle:focus-visible)", "a.ui-donut-li:focus-visible"):
        assert "outline:2px solid var(--link)" in rule(sel), sel
