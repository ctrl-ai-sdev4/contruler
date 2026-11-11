"""11-08 3차 critique: 차트 색 · Decisions 1024px · Reports 패널 · Users · 상세 모달."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "console" / "static"
TOKENS = (STATIC / "tokens.css").read_text()
APP_CSS = (STATIC / "app.css").read_text()


def _hex(name: str, css: str = TOKENS) -> str:
    return re.search(r"--" + name + r":(#[0-9A-Fa-f]{6})", css).group(1).upper()


# ---- 1. 판정 색 = SIEM 심각도 막대 (11-11 사용자 레퍼런스에서 픽셀로 뽑은 값). 채도 0.145 제한은 11-11에 뺐다.
#      판정 색과 겹치지 않게: 규칙 종류 = 슬레이트 블루 단계, 행동 도넛 = 청록 단계(로고 민트 계열). 두 차트는 서로 다른 계열
def test_chart_colors_follow_severity_palette():
    want = {"c-deny": "#D3514B", "c-esc": "#E2B442", "c-allow": "#67B687", "c-tf": "#5B9BD5",
            "c-auth": "#34506E", "c-trj": "#5A7896", "c-inv": "#8AA2BB", "c-unc": "#C3D0DD",
            "c-r1": "#1F7A73", "c-r2": "#3E9C92", "c-r3": "#7CC0B7", "c-r4": "#B5DDD7", "c-r5": "#DDF0ED"}
    assert {n: _hex(n) for n in want} == want


def test_badge_text_and_backgrounds():
    want = {"deny-ink": "#C0392F", "deny-bg": "#FCE9E7", "deny-line": "#F2BDB9", "deny-soft": "#FEF5F4",
            "esc-ink": "#86600A", "esc-bg": "#FCF2D6", "allow-ink": "#237A4B", "allow-bg": "#E4F4EA",
            "tf-ink": "#2F6FAE", "tf-bg": "#E6F0FA"}
    assert {n: _hex(n) for n in want} == want
    assert _hex("esc-line", APP_CSS) == "#F2DB9C" and _hex("esc-soft", APP_CSS) == "#FEFAEC"


def test_report_paper_uses_same_badge_colors():
    paper = re.search(r"\.rp-paper\{(.*?)\}", APP_CSS, re.S).group(1)
    assert _hex("deny-ink", paper) == "#C0392F" and _hex("deny-bg", paper) == "#FCE9E7"
    assert _hex("esc-ink", paper) == "#86600A" and _hex("esc-bg", paper) == "#FCF2D6"
    assert _hex("allow-ink", paper) == "#237A4B"


def test_dark_badge_text():
    dark = TOKENS.split("data-theme=dark", 1)[1]
    want = {"deny-ink": "#EE7B76", "esc-ink": "#E9C463", "allow-ink": "#7FCB9D", "tf-ink": "#8BB8E6",
            "c-r4": "#1E5A55", "c-r5": "#16423F"}
    assert {n: _hex(n, dark) for n in want} == want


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


# ---- 11-11 머리줄 고정: 모든 폭에서 위에 붙음. 이미 붙어 있던 목록·상세 머리·보고서 패널은 머리줄 높이만큼 아래에 붙음
def test_header_sticks_and_other_sticky_parts_sit_below_it():
    head = re.search(r"(?m)^header\.top\{(.*?)\}", APP_CSS).group(1)
    assert "position:sticky" in head and "top:0" in head and "z-index:45" in head
    assert re.search(r"\.v3 \.card\.ss-list\{position:sticky;top:calc\(var\(--hd-h\) \+ 20px\)", APP_CSS)
    assert re.search(r"\.ss-head\{position:sticky;top:var\(--hd-h\)", APP_CSS)
    assert re.search(r"\.rp-ex\{position:sticky;top:calc\(var\(--hd-h\) \+ 20px\)", APP_CSS)


def test_header_not_sticky_on_mobile():
    """모바일(≤760px)은 머리줄이 세 줄로 접혀 높아서 고정하지 않음 (11-11 사용자 결정)."""
    assert re.search(r"@media \(max-width:760px\)\{header\.top\{position:static\}\}", APP_CSS)


def test_no_overscroll_bounce_where_header_sticks():
    """머리줄이 붙는 폭에서 위로 세게 올려도 머리줄 위로 흰 틈이 안 보이게 튕김을 끔. 모바일은 당겨서 새로고침 유지."""
    assert re.search(r"@media \(min-width:761px\)\{html\{overscroll-behavior-y:none\}\}", APP_CSS)
