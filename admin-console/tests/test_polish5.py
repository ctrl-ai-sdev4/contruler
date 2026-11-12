"""11-12 화면 손질: 하위 메뉴 간격 · 기본 = 전체 · 규칙 상태 접기 · 보고서 A4 · 보고서 빨강 · 세모 화살표."""

import re
from pathlib import Path

from test_app import client, login  # noqa: F401  (client는 fixture)

ROOT = Path(__file__).resolve().parent.parent / "console"
APP_CSS = (ROOT / "static" / "app.css").read_text()


def flat(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


# ---- 1. 사이드바 하위 메뉴(Decision List · Data Flow)가 붙어 보임 → 항목 사이 띄움
def test_sidebar_sub_items_have_gap():
    # 하위 메뉴끼리, 묶음 이름(Decisions · Policy)과 첫 하위 메뉴 사이 모두 같은 간격 (11-12)
    rules = {sel.strip(): body for sels, body in re.findall(r"([^{}]+)\{([^}]*)\}", APP_CSS) for sel in sels.split(",")}
    gaps = {sel: re.search(r"margin-top:(\d+)px", rules[sel]).group(1) for sel in ("nav.side a.sub+a.sub", "nav.side summary+a.sub")}
    assert len(set(gaps.values())) == 1


# ---- 2. Decisions · Sessions 기본 = 전체 (차단·승인 요청 / 확인 필요는 눌러서)
def test_decisions_default_is_all(client):
    login(client)
    page = client.get("/decisions").text
    assert re.search(r'class="chip on"[^>]*>전체', page)
    assert not re.search(r'class="chip on"[^>]*>차단·승인 요청', page)
    assert re.search(r'class="chip on"[^>]*>차단·승인 요청', client.get("/decisions?decision=stopped").text)


def test_sessions_default_is_all(client):
    login(client)
    page = client.get("/sessions").text
    assert re.search(r'class="chip on"[^>]*>전체', page)
    assert re.search(r'class="chip on"[^>]*>확인 필요', client.get("/sessions?flag=needs_review").text)


# ---- 3. 규칙 상태: 배지는 늘 보이고, 이유·링크는 접어서 행 높이를 같게
def test_rule_status_reason_folded(client, rows):
    from factory import row
    login(client)
    rows += [row(rule_results={"TRJ-020": {"status": "INDETERMINATE"}}) for _ in range(6)]
    page = client.get("/policy/rules").text
    folds = re.findall(r'<details class="pr-more">\s*<summary>(.*?)</summary>(.*?)</details>', page, re.S)
    assert folds, "이유가 접혀 있어야 함"
    for summary, body in folds:
        assert 'class="pr-st' in summary and "pr-why" not in summary
        assert "pr-why" in body
    assert "pr-why" not in re.sub(r'<details class="pr-more">.*?</details>', "", page, flags=re.S).split("<tbody>")[1].split("</tbody>")[0] \
        .replace('pr-why muted', '')


# ---- 4. 보고서 종이 = A4 비율 (높이 %는 부모가 auto라 무시됐음)
def test_report_paper_is_a4():
    paper = APP_CSS.split("\n.rp-paper{")[1].split("}\n")[0]   # 주석 안 a{…}가 있어 [^}]로는 못 자름
    assert "min-height:calc(min(794px,100cqw) * 1.414)" in paper   # aspect-ratio는 내용이 길 때 안 늘어나 겹침
    assert re.search(r"\.rp-pages\{container-type:inline-size", APP_CSS)


# ---- 5. 보고서 빨강 = 위험 지표가 늘 때만. 판정한 호출 증감은 중립, 줄어도 초록 없음
def test_report_red_only_for_risk(client, rows):
    from factory import deny, row
    from datetime import datetime, timedelta, timezone
    def at(days):   # 화면은 실제 지금 기준 7일이라 고정 시각(test_reports.NOW)을 쓰면 날이 지나면 범위 밖
        return {"decided_at": datetime.now(timezone.utc) - timedelta(days=days)}
    login(client)
    rows += [row(**at(1)) for _ in range(5)] + [deny(**at(1)) for _ in range(3)] + [row(**at(8))]
    page = client.get("/reports?range=7d").text
    kpis = page.split("<h3>핵심 지표</h3>")[1].split("</table>")[0]
    trs = {flat(tr).split()[0]: tr for tr in re.findall(r"<tr>.*?</tr>", kpis, re.S)[1:]}
    assert 'class="up"' not in trs["판정한"] and 'class="dn"' not in trs["판정한"]   # 8건 vs 1건, 늘었어도 중립
    assert 'class="up"' in trs["멈춘"]   # 3건 vs 0건
    assert ".rp-t .dn{" not in APP_CSS


# ---- 6. 화살표: 운영 보고서만 세모 (링크 = SVG 채운 세모, 문장 = ▶ + 텍스트 표시 문자). 다른 화면은 → 그대로
TRI = "\u25b6\ufe0e"


def test_report_arrows_are_triangles():
    rep = re.sub(r"\{#.*?#\}", "", (ROOT / "templates" / "reports.html").read_text(), flags=re.S)
    assert "→" not in rep and "▸" not in rep
    assert rep.count('class="rp-tri"') == 2 and rep.count(TRI) == 3
    assert re.search(r"\.rp-tri\{[^}]*fill:currentColor", APP_CSS)


# ---- 7. 표지 = 실제 보고서 배치 (11-12): 로고 왼쪽 위 · 제목 왼쪽 정렬 · 기간 표 아래 · 배경에 큰 로고 옅게
# 11-12 B안: 제목은 로고와 표 사이 세로 가운데, 배경 로고는 표 위에서 끝남, 문서 번호는 오른쪽 위 한 곳
def test_cover_layout_like_real_report(client):
    login(client)
    cover = client.get("/reports?range=7d").text.split('<div class="rp-cv">')[1].split("</article>")[0]
    top = cover.split('<div class="rp-cv-top">')[1].split('<div class="rp-cv-mid">')[0]
    assert "rp-cv-brand" in top and "rp-docno" in top
    assert 'class="rp-cv-wm"' in cover and "rp-toc" not in cover
    meta = cover.split('<div class="rp-cv-meta">')[1]
    assert "문서 번호" not in meta and "기간" in meta   # 오른쪽 위와 겹치지 않게
    mid = re.search(r"\.rp-cv-mid\{([^}]*)\}", APP_CSS).group(1)
    assert "text-align:center" not in mid and "margin-top:auto" in mid
    assert "margin-top:auto" in re.search(r"\.rp-cv-meta\{([^}]*)\}", APP_CSS).group(1)
    # 인쇄(A4)에는 좁은 화면 배치가 걸리지 않음 (문서 번호가 로고 밑으로 내려가던 것)
    assert re.search(r"@media screen and \(max-width:760px\)\{\.rp-cv\{", APP_CSS)
    wm = re.search(r"\.rp-cv-wm\{([^}]*)\}", APP_CSS).group(1)
    assert "position:absolute" in wm and "opacity:.05" in wm
