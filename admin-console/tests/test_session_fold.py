"""세션 목록 접기 (11-29): 상세 머리의 버튼으로 왼쪽 목록을 숨겨 상세가 전체 폭을 쓴다. 상태는 브라우저에 기억."""

import re
from pathlib import Path

from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)

CSS = (Path(__file__).resolve().parents[1] / "console" / "static" / "app.css").read_text()


def page(client, rows):
    rows.append({**row(), "session_id": "s-a", "trajectory_index": 0})
    return client.get("/sessions?flag=all&selected=s-a").text


def test_fold_button_controls_list(client, rows):
    login(client)
    p = page(client, rows)
    assert re.search(r'<section class="card ss-list" id="ss-list"', p)
    head = re.search(r'<header class="ss-head">[\s\S]*?</header>', p).group(0)
    btn = re.search(r'<button[^>]*class="btn ss-fold"[^>]*>([^<]*)</button>', head)
    assert btn and btn.group(1) == "목록 접기"
    assert 'aria-controls="ss-list"' in btn.group(0) and 'aria-expanded="true"' in btn.group(0)


def test_fold_state_is_remembered_safely(client, rows):
    login(client)
    p = page(client, rows)
    # 그리기 전에 접힌 상태를 붙여 깜빡임 없음. 저장소가 막힌 브라우저에서도 페이지가 깨지지 않게 try
    early = re.search(r'<div class="ss" id="ss">\s*<script>([\s\S]*?)</script>', p)
    assert early and "localStorage" in early.group(1) and "try" in early.group(1)


def test_folded_layout_hides_list_and_widens_detail():
    assert re.search(r"\.ss\.fold\{[^}]*grid-template-columns:minmax\(0,1fr\)", CSS)
    assert re.search(r"\.ss\.fold \.ss-list\{display:none\}", CSS)
