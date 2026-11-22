"""11-08 3차 critique: 차트 색 · Decisions 1024px · Reports 패널 · Users · 상세 모달."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "console" / "static"
TOKENS = (STATIC / "tokens.css").read_text()
APP_CSS = (STATIC / "app.css").read_text()


def _hex(name: str, css: str = TOKENS) -> str:
    return re.search(r"--" + name + r":(#[0-9A-Fa-f]{6})", css).group(1).upper()


# ---- 1. 11-12 A안 "남색·민트 교차": 판정 색은 한 단계 선명하게 (차단·승인 요청·변환 색약 검사 통과),
#      행동 도넛 = 로고 민트와 파랑을 번갈아 (조각끼리 구별), 규칙 종류 = 로고 남색 단계
def test_chart_colors_follow_severity_palette():
    want = {"c-deny": "#E8453C", "c-esc": "#EE9A00", "c-allow": "#2E9E6B", "c-tf": "#3478C6",
            "c-auth": "#1B3A6B", "c-trj": "#3A67A8", "c-inv": "#7E9FCC", "c-unc": "#C3D3E8",
            "c-r1": "#0A9381",
            "c-u1": "#7D899C", "c-u2": "#B3BCC9", "c-u3": "#D5DBE4"}
    assert {n: _hex(n) for n in want} == want


# 큰 숫자는 링크 파랑을 빌리지 않고 로고 민트 계열 전용 토큰 (11-12)
def test_hero_number_has_its_own_color():
    assert _hex("em") == "#0A9381"
    assert re.search(r"\.ov-lead \.em\{[^}]*color:var\(--em\)", APP_CSS)
    assert _hex("link") == "#2F64B0" and _hex("bg") == "#F2F5F9"


def test_badge_text_and_backgrounds():
    want = {"deny-ink": "#B42318", "deny-bg": "#FDECEA", "deny-line": "#F2BDB9", "deny-soft": "#FEF5F4",
            "esc-ink": "#875A00", "esc-bg": "#FEF3D9", "allow-ink": "#1D7A4F", "allow-bg": "#E3F4EA",
            "tf-ink": "#1F5FA8", "tf-bg": "#E7F0FB"}
    assert {n: _hex(n) for n in want} == want
    assert _hex("esc-line", APP_CSS) == "#F5D38F" and _hex("esc-soft", APP_CSS) == "#FFF9EC"


def test_report_paper_uses_same_badge_colors():
    paper = re.search(r"\.rp-paper\{(.*?)\}", APP_CSS, re.S).group(1)
    assert _hex("deny-ink", paper) == "#B42318" and _hex("deny-bg", paper) == "#FDECEA"
    assert _hex("esc-ink", paper) == "#875A00" and _hex("esc-bg", paper) == "#FEF3D9"
    assert _hex("allow-ink", paper) == "#1D7A4F" and _hex("link", paper) == "#2F64B0"


def test_dark_badge_text():
    dark = TOKENS.split("data-theme=dark", 1)[1]
    want = {"deny-ink": "#EE7B76", "esc-ink": "#E9C463", "allow-ink": "#7FCB9D", "tf-ink": "#8BB8E6",
            "em": "#4FD8C2", "c-u1": "#8E99AA", "c-u2": "#5E6878", "c-u3": "#3C4452", "c-auth": "#5B7DB8"}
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
    assert re.search(r'<dl class="rp-kv">\s*<dt>종류</dt><dd>CONTRULER 운영 보고서</dd>\s*<dt>기간</dt><dd>\d\d/\d\d – \d\d/\d\d · 7일</dd>\s*<dt>문서 번호</dt><dd>RPT-[^<]+<small>\(자동\)</small></dd>', p)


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


# ---- 11-12 색 정돈: 빨강·주황은 판정(차단·승인 요청)에만. 데이터 등급·'먼저 볼 칸'은 남색, 모름은 회색
def _rule(sel: str) -> str:
    m = re.search(re.escape(sel) + r"\{([^}]*)\}", APP_CSS)
    assert m, sel
    return m.group(1)


def test_data_level_and_focus_marks_do_not_use_verdict_colors():
    for sel in (".lv.hi", ".lv.unk", ".v3 .tag.unk", ".fl-chip.hi", ".fl-chip.mid", ".fl-cell.hi", ".fl-cell.mid", ".fl-sp.hot", ".fl-warn"):
        body = _rule(sel)
        assert "--deny-" not in body and "--esc-" not in body, sel
    assert "--held-ink" in _rule(".lv.hi") and "--held-ink" in _rule(".fl-cell.hi") and "--held-ink" in _rule(".fl-sp.hot")


def test_selection_and_held_tokens():
    assert _hex("info-bg") == "#EBF0F7"
    assert (_hex("held-bg"), _hex("held-ink")) == ("#E6ECF5", "#1B3A6B")
    dark = TOKENS.split("data-theme=dark", 1)[1]
    assert _hex("held-ink", dark) == "#A9C1E8"
    assert "--sel-ring" not in _rule(".us-info")


def test_unused_color_tokens_removed():
    for name in ("blue-bg2", "blue-line", "allow-line", "c-unk", "sel", "tf", "c-r2", "c-r3", "c-r4", "c-r5"):
        assert not re.search(r"--" + name + r":", TOKENS + APP_CSS), name


def test_flow_lead_cards_match_verdict_names():
    # 허용 카드에 차단 색(빨강), 차단 카드에 회색이 붙어 이름과 색이 어긋났음 → 허용 = 남색(먼저 볼 것), 나머지는 판정 색
    flow = (STATIC.parent / "templates" / "decisions_flow.html").read_text()
    assert '("ALLOW", "허용", "먼저 확인", "k-held")' in flow and '("DENY", "차단", "실행 전 멈춤", "k-deny")' in flow
    assert "--held-ink" in _rule(".k-held")
