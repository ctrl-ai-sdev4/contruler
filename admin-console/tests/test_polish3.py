"""11-08 2차 critique P2: 빨강 줄이기 · 설명문 접기 · Reports 중복 정리."""

import re
from pathlib import Path

from test_app import client, login  # noqa: F401  (client는 fixture)

CSS = (Path(__file__).resolve().parent.parent / "console" / "static" / "app.css").read_text()


def head_right(page: str) -> str:
    return page.split('<header class="top">')[1].split("</header>")[0]


# ---- 4. 빨강은 판정 배지 · 기밀 태그에만
def test_external_label_is_not_red():
    ext = re.search(r"\.dc\.ext\{([^}]*)\}", CSS).group(1)
    assert "deny" not in ext and "var(--ink2)" in ext


def test_flow_empty_cells_are_quiet(client):
    login(client)
    page = client.get("/decisions/flow?range=30d").text
    cells = re.findall(r'<div class="fl-cell empty-cell[^"]*">.*?</div>', page)
    assert cells and all('class="fl-cell empty-cell"' in c and "없음" not in c for c in cells)


def test_rule_state_card_with_zero_has_grey_dot(client):
    login(client)
    page = client.get("/policy/rules?range=7d").text
    spike = re.search(r'<a class="pr-card k-deny[^"]*"', page).group(0)   # 시연 데이터: 급증 0
    assert "k-zero" in spike


# ---- 5. 설명문은 '읽는 법'으로 접기 (문구는 그대로)
def test_notes_fold_under_reading_guide(client):
    login(client)
    # Overview 도넛 읽는 법은 11-27 카드와 함께 빠짐
    for path, cls in [("/decisions/flow?range=30d", "fl-foot"), ("/sessions", "ss-hint")]:
        page = client.get(path).text
        assert re.search(r'<details class="howto"><summary>읽는 법</summary>\s*<p class="' + cls, page), path


# ---- 6. Reports: 기간 = 머리줄, PDF = 옆 패널(넣을 쪽 아래) 한 번씩
def test_reports_period_in_header_and_pdf_in_panel_once(client):
    login(client)
    for kind in ("report", "audit"):
        page = client.get(f"/reports?type={kind}").text
        assert 'aria-label="기간"' in head_right(page), kind
        assert 'aria-label="보고서 기간"' not in page, kind
        assert "btn primary" not in head_right(page), kind
