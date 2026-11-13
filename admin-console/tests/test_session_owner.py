"""2-2 (11-13): Sessions에 직원·기기. 실제 기록에는 직원 ID만 있고 이름은 없어 ID 그대로 보인다.
파일 모드(직원 값 없음)는 지금 화면 그대로."""

import re

from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def flat(html: str) -> str:
    html = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def owned(user, device, sid):
    return row("ESCALATE", session_id=sid, session_ref=f"sr-{sid}", user_id=user, device_id=device)


def test_list_card_shows_employee(client, rows):
    login(client)
    rows.append(owned("emp-002", "dev-03", "s-a"))
    item = re.search(r'<a class="ss-item[\s\S]*?</a>', client.get("/sessions?flag=all").text).group(0)
    # 시간 줄은 그대로(세션 ID 폭 유지), 직원은 판정 줄 오른쪽 끝
    assert re.search(r'class="ss-t">[^<]*· 호출 1번</span>', item)
    assert re.search(r'<span class="ss-c">.*<span class="ss-who" title="직원 emp-002 · 기기 dev-03">emp-002</span></span>', item)


def test_detail_header_shows_employee_and_device(client, rows):
    login(client)
    rows.append(owned("emp-002", "dev-03", "s-a"))
    sub = re.search(r'<div class="ss-sub">([\s\S]*?)</div>', client.get("/sessions?flag=all&selected=sr-s-a").text).group(1)
    assert flat(sub).strip().startswith("emp-002 · dev-03 ·")


def test_search_finds_sessions_by_employee(client, rows):
    login(client)
    rows.extend([owned("emp-001", "dev-01", "s-a"), owned("emp-002", "dev-03", "s-b")])
    page = client.get("/sessions?flag=all&q=emp-002").text
    assert re.findall(r'<b class="ss-id">([^<]+)</b>', page) == ["s-b"]
    assert 'placeholder="세션 ID · 직원 · 목적지 · 대상 ID"' in page


def test_file_mode_shows_no_employee(client, rows):
    login(client)
    rows.append(row("ESCALATE", session_id="s-a"))
    page = client.get("/sessions?flag=all&selected=s-a").text
    assert "ss-who" not in page
    assert not flat(re.search(r'<div class="ss-sub">([\s\S]*?)</div>', page).group(1)).strip().startswith("None")
