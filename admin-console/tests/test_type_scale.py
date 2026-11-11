"""글자 크기·모서리는 tokens.css의 단계만 쓴다 (11-08 critique: 크기 22종·모서리 9종이 흩어져 있었음)."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "console" / "static"
APP = (STATIC / "app.css").read_text()
TOKENS = (STATIC / "tokens.css").read_text()

FS = ["--fs-cap", "--fs-meta", "--fs-body", "--fs-title", "--fs-h", "--fs-num", "--fs-hero"]
RADII = ["--r-mark", "--r-ctl", "--r-card", "--r-pill"]


def test_tokens_define_scale():
    for name in FS + RADII:
        assert f"{name}:" in TOKENS, name


def test_app_css_has_no_raw_font_size():
    assert re.findall(r"font-size:\s*[\d.]+px", APP) == []


def test_app_css_has_no_raw_radius():
    # 0 과 원(50%)만 숫자로 허용
    raw = [m for m in re.findall(r"border-radius:([^;}]*)", APP) if re.search(r"[\d.]+px", m)]
    assert raw == []


def test_hover_defined_once_in_tokens():
    assert "--hover:" not in APP


def test_sans_font_is_os_default():
    """11-10: 같이 넣은 Pretendard 대신 OS 기본 글씨체."""
    assert "Pretendard" not in TOKENS


def test_one_font_everywhere():
    """11-10: ID·코드도 본문과 같은 글씨 (고정폭이 섞여 들쑥날쑥해 보임)."""
    assert "--font-mono:var(--font-sans)" in TOKENS
