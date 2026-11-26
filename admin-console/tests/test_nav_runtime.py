"""11-26: DB 모드 메뉴의 Runtime 상태도 다른 메뉴처럼 아이콘 + 지금 화면이면 진하게(on)."""

import re
from types import SimpleNamespace

from console.app import templates


def test_runtime_menu_has_icon_and_active_state():
    request = SimpleNamespace(url=SimpleNamespace(path="/runtime"))
    page = templates.get_template("base.html").render(request=request, user="a@b.test", db_mode=True,
                                                      active="runtime", company_id="c")
    link = re.search(r'<a href="/runtime"[^>]*>[\s\S]*?</a>', page).group(0)
    assert 'class="on"' in link and "<svg" in link and "Runtime 상태" in link
