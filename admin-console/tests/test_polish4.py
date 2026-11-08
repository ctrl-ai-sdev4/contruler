"""11-08 3차 critique: 차트 색 채도 · Decisions 1024px · Reports 패널 · Users · 상세 모달."""

import math
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "console" / "static"
TOKENS = (STATIC / "tokens.css").read_text()


def chroma(hex_: str) -> float:
    """OKLCH 채도 (C)."""
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(int(hex_[i:i + 2], 16)) for i in (1, 3, 5))
    l, m, s = ((0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3),
               (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3),
               (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3))
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return math.hypot(a, bb)


# ---- 1. 차트 색(판정 4색 + 규칙 종류 4색)은 채도 0.145 이하: 규칙 종류·Top 6 막대·추세선이 튀지 않게
def test_chart_colors_are_calm():
    names = ["allow", "deny", "esc", "tf", "auth", "trj", "inv", "unc"]
    found = {n: re.search(r"--c-" + n + r":(#[0-9A-Fa-f]{6})", TOKENS).group(1) for n in names}
    loud = {n: round(chroma(c), 3) for n, c in found.items() if chroma(c) > 0.146}
    assert not loud, loud
