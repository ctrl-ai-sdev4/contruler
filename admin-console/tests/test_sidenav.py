"""사이드바 (11-11): PC에서도 ☰로 열고 닫기, Decisions·Policy 아래 하위 메뉴 (> 로 펼침)."""

import re

import pytest
from test_app import client, login  # noqa: F401  (client는 fixture)


def side(page: str) -> str:
    return page.split('<nav class="side"')[1].split("</nav>")[0]


def sub(nav: str, key: str) -> tuple[bool, list[tuple[str, str, bool]]]:
    """하위 메뉴 묶음 하나 → (펼침 여부, [(href, 글자, 현재 화면)])."""
    blk = nav.split(f'data-sub="{key}"')[1].split("</details>")[0]
    opened = blk.split(">")[0].strip().endswith("open")
    items = [(h, t.strip(), "aria-current=\"page\"" in a)
             for a, h, t in re.findall(r'(<a class="sub[^>]*href="([^"]+)"[^>]*>)([^<]+)</a>', blk)]
    return opened, items


def test_sub_items_listed_under_decisions_and_policy(client):
    login(client)
    nav = side(client.get("/").text)
    assert [(h, t) for h, t, _ in sub(nav, "decisions")[1]] == [("/decisions", "Decision List"), ("/decisions/flow", "Data Flow")]
    assert [(h, t) for h, t, _ in sub(nav, "policy")[1]] == [("/policy", "Settings &amp; Versions"), ("/policy/rules", "Rule Status")]


@pytest.mark.parametrize("path,key,cur", [
    ("/decisions", "decisions", "/decisions"),
    ("/decisions/flow", "decisions", "/decisions/flow"),
    ("/policy", "policy", "/policy"),
    ("/policy/rules", "policy", "/policy/rules"),
])
def test_current_group_open_and_item_marked(client, path, key, cur):
    login(client)
    nav = side(client.get(path).text)
    opened, items = sub(nav, key)
    assert opened and [h for h, _, on in items if on] == [cur]
    other = "policy" if key == "decisions" else "decisions"
    assert not sub(nav, other)[0]


def test_header_starts_with_menu_and_logo_mark(client):
    # 머리줄 = ☰ + 로고 마크 | 화면 이름. 사이드바는 본문 위에 덮는 서랍 (11-11)
    login(client)
    page = client.get("/decisions").text
    header = page.split('<header class="top">')[1].split("</header>")[0]
    corner = header.split('<div class="hd-brand">')[1].split("</div>")[0]
    assert 'id="menu"' in corner and 'class="logo"' in corner and 'aria-label="CONTRULER' in corner
    assert header.index('class="hd-brand"') < header.index("<h1>")
    assert '<span class="wordmark">CONTRULER</span>' in corner   # 이름이 화면에 보이게 (11-11)
    nav = side(page)
    assert 'class="logo"' not in nav and "Sample Co." in nav   # 회사 이름은 계정 칸으로


def test_drawer_state_not_remembered(client):
    # 서랍은 늘 닫힌 채로 시작: 이전 'PC 접힘 기억' 코드가 남지 않게
    login(client)
    page = client.get("/").text
    assert "localStorage.getItem(\"nav-closed\")" not in page and "nav-closed" not in page
