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


# ---- 2. Decisions 1200px 이하: 규칙 줄은 ID+태그만, 세션은 앞·뒤를 남기고 가운데 생략, 조건 필터 한 줄 줄이기
from test_app import client, login  # noqa: E402,F401  (client는 fixture)

CSS = (STATIC / "app.css").read_text()


def narrow_css() -> str:
    return "".join(re.findall(r"@media \(max-width:1200px\)\{(.*?)\}\n(?! )", CSS, re.S))   # 블록 끝 = 들여쓰지 않은 다음 줄


def test_rule_name_is_its_own_span_hidden_when_narrow(client):
    login(client)
    page = client.get("/decisions?range=30d").text
    assert re.search(r'<span class="rid"[^>]*>AUTH-HB-020<span class="rname"> · [^<]+</span></span>', page)
    assert re.search(r"\.rname\{display:none\}", narrow_css())


def test_session_id_split_head_tail(client):
    login(client)
    page = client.get("/decisions?range=30d").text
    # 앞 10자 + (화면에서 숨겨 '…'로) 가운데 + 끝 5자. 이어 붙이면 원래 ID
    links = re.findall(r'<a class="ses" [^>]*title="([^"]+)"><span class="h">([^<]*)</span><span class="m">([^<]*)</span><span class="t">([^<]+)</span></a>', page)
    assert links
    for full, head, mid, tail in links:
        assert head + mid + tail == full and len(head) == 10 and len(tail) == 5
    assert '.dc-table .ses .m+.t::before{content:"…"}' in CSS


def test_filters_fold_search_into_condition_rows_when_narrow():
    css = narrow_css()
    assert ".dc-filters .f-row{display:contents}" in css
    assert re.search(r"\.dc-filters \.srch\{[^}]*order:1", css)


def test_hidden_tool_column_takes_no_width_when_narrow():
    # 날짜 줄 colspan=6 때문에 display:none이면 빈 칸이 남아 이유 칸 폭을 반으로 나눠 가짐
    css = narrow_css()
    assert ".dc-table .c-tool{display:none}" not in css
    assert re.search(r"\.dc-table \.c-tool\{[^}]*width:0[^}]*visibility:hidden", css)


# ---- 3. Reports 내보내기 패널: 바꿀 수 없는 값은 글자로, 다른 형식 목록은 접어서 900px 화면에 들어오게
def panel(client) -> str:
    login(client)
    return client.get("/reports?range=7d").text.split('<aside class="card rp-ex"')[1].split("</aside>")[0]


def test_export_facts_are_plain_text(client):
    p = panel(client)
    assert 'class="rp-fi"' not in p and 'class="v' not in p
    assert re.search(r'<dl class="rp-kv">\s*<dt>종류</dt><dd>CONTRULER 운영 보고서</dd>\s*<dt>기간</dt><dd>최근 7일</dd>\s*<dt>문서 번호</dt><dd>RPT-[^<]+<small>\(자동\)</small></dd>', p)


def test_other_formats_fold(client):
    p = panel(client)
    assert re.search(r'<details class="rp-fmt-wrap howto"><summary>다른 형식으로 받기</summary>\s*<div class="rp-fmt">', p)


def test_no_field_boxes_left_anywhere():
    tpl = STATIC.parent / "templates"
    assert not [p.name for p in tpl.glob("*.html") if 'class="rp-fi"' in p.read_text()]


# ---- 4. Users: 관리자 배지는 연한 바탕+글자, 계정/관리 작업 기록 전환은 머리줄 오른쪽
def test_admin_role_badge_not_filled():
    rule = re.search(r"\.us-role\.admin\{([^}]*)\}", CSS).group(1)
    assert "var(--pri)" not in rule and "var(--info-bg)" in rule


def test_users_view_switch_in_header(client):
    login(client)
    page = client.get("/users").text
    head = page.split('<header class="top">')[1].split("</header>")[0]
    assert '<nav class="seg us-tabs" aria-label="보기">' in head
    assert page.count('class="seg us-tabs"') == 1


# ---- 5. 판정 상세: 맨 위 줄 고정(닫기 버튼이 내용을 가리지 않게) · 문장 안 코드값은 따로 고정폭 한 줄
CODE = re.compile(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b|\b[a-z]+_[a-z_]+\b|\blimits\b")


def test_modal_top_row_sticks_on_card():
    rule = re.search(r"\.m-top\{([^}]*)\}", CSS).group(1)
    assert "position:sticky" in rule and "background:var(--card)" in rule


def test_rule_reason_code_on_own_line(client):
    login(client)
    page = client.get("/decisions?range=30d&decision=DENY").text   # 걸린 규칙이 있는 판정
    sel = re.search(r'selected=([^"&]+)"', page).group(1)
    detail = client.get("/decisions?range=30d&decision=DENY&selected=" + sel).text
    whys = re.findall(r'<span class="rk-why">([^<]*)</span>', detail)
    assert whys and not any(CODE.search(w) for w in whys)
    codes = re.findall(r'<code class="rk-code" title="([^"]+)">([^<]+)</code>', detail)
    assert codes and all(t == c for t, c in codes)


def test_unset_settings_as_code(client):
    login(client)
    page = client.get("/policy/rules?range=7d").text
    whys = re.findall(r'<span class="pr-why[^"]*">(.*?)</span>\s*(?:<|$)', page, re.S)
    assert not any(CODE.search(re.sub(r"<code[^>]*>.*?</code>", "", w)) for w in whys)
    assert re.search(r'정책에 <code class="pr-code" title="[^"]+">[a-z_, ]+</code> 설정이 없어', page)
