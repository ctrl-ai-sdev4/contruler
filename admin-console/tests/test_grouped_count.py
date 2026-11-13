"""D-6 (11-13): 머리줄 'N건'과 보이는 줄 수가 달라 헷갈림 → 묶였을 때 줄 수를 머리줄에 같이 쓴다.
묶음(×N)은 불러온 줄 안에서만 만들어지므로, 더 보기가 남아 있으면 '불러온 X건'으로 범위를 밝힌다."""

import re

from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def head(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.search(r'<div class="t-head">([\s\S]*?)</div>\s*</div>', html).group(1)))


def same(n, **kw):
    """같은 세션·도구·사유로 이어진 판정 n건 (한 줄로 묶임)."""
    return [row("ESCALATE", reason_code="ACTION_UNKNOWN", rule_id="AUTH-HB-020", session_id="s-a", **kw) for _ in range(n)]


def test_grouped_rows_show_line_count(client, rows):
    login(client)
    rows.extend(same(2) + [row("ESCALATE", session_id=f"s-{i}") for i in range(3)])
    h = head(client.get("/decisions?decision=all").text)
    assert "5건" in h and "4줄로 묶음" in h and "불러온" not in h


def test_no_grouping_no_line_count(client, rows):
    login(client)
    rows.extend(row("ESCALATE", session_id=f"s-{i}") for i in range(3))
    assert "줄로 묶음" not in head(client.get("/decisions?decision=all").text)


def test_partial_page_names_loaded_range(client, rows):
    login(client)
    rows.extend([row("ESCALATE", session_id=f"s-{i}") for i in range(4)] + same(3))   # 7건, 묶이는 3건이 최신
    h = head(client.get("/decisions?decision=all&n=5").text)                           # 앞 5건만 불러옴
    assert "7건" in h and "불러온 5건을 3줄로 묶음" in h


def test_grouping_note_explains_rule(client, rows):
    login(client)
    rows.extend(same(2))
    page = client.get("/decisions?decision=all").text
    assert re.search(r'class="t-grp" title="[^"]*같은 세션·도구·사유', page)
