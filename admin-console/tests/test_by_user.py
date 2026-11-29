"""2-4 (11-13): Sessions [직원별] 보기 = 직원마다 세션·멈춘 호출·확인 필요 세션·기밀 가진 채 회사 밖 시도.
숫자 기준은 세션 목록과 같다 (확인 필요 = review.session_checks, 회사 밖 = held_sensitive_out). 파일 모드는 칩이 없다."""

import html
import re

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def call(user, device, sid, decision="ALLOW", **kw):
    return row(decision, session_id=sid, session_ref=f"sr-{user}-{sid}", user_id=user, device_id=device, **kw)


def data():
    return [
        call("emp-001", "dev-01", "s-1"), call("emp-001", "dev-02", "s-2"),                       # 2대, 확인 필요 없음
        call("emp-002", "dev-03", "s-3", "DENY", rule_id="AUTH-HB-050", reason_code="DESTINATION_DENYLISTED"),
        call("emp-002", "dev-03", "s-3", "ESCALATE", rule_id="TRJ-010", reason_code="HELD_DATA_MOVEMENT_CONTROLLED"),
        # 기밀 가진 채 회사 밖으로 보내려 한 허용 호출 → 확인 필요 세션
        call("emp-002", "dev-03", "s-4", held_level="CONFIDENTIAL", domains=["x.test"], classes=["EXTERNAL"]),
    ]


def test_summary_per_employee(rows):
    rows.extend(data())
    got = {u["user_id"]: u for u in store.users_summary("today")}
    a, b = got["emp-001"], got["emp-002"]
    assert (a["devices"], a["sessions"], a["stopped"], a["needs_review"], a["sensitive_out"]) == (2, 2, 0, 0, 0)
    # s-3(차단·승인 요청만)은 확인 필요 아님, s-4(기밀 → 등록 안 된 외부 허용)만 (11-29)
    assert (b["devices"], b["sessions"], b["stopped"], b["needs_review"], b["sensitive_out"]) == (1, 2, 2, 1, 1)
    assert (b["deny"], b["escalate"]) == (1, 1)
    assert [u["user_id"] for u in store.users_summary("today")] == ["emp-002", "emp-001"]   # 확인 필요 많은 순


def test_by_user_view_is_one_table(client, rows):
    login(client)
    rows.extend(data())
    page = html.unescape(client.get("/sessions?flag=by_user").text)
    assert re.search(r'class="chip on"[^>]*>직원별 <b>2</b>', page)
    rows_ = re.findall(r'<tr class="bu-row" data-href="([^"]+)"', page)
    assert rows_ == ["/sessions?flag=all&range=today&user_id=emp-002", "/sessions?flag=all&range=today&user_id=emp-001"]
    assert "ss-detail" not in page                      # 목록·상세 나눔 없이 표 하나


def test_by_user_chip_hidden_in_file_mode(client, rows):
    login(client)
    rows.append(row("ESCALATE", session_id="s-a"))
    page = client.get("/sessions?flag=all").text
    assert "직원별" not in page
    assert client.get("/sessions?flag=by_user").status_code == 200   # 주소로 와도 깨지지 않음 (빈 표)


def test_user_filter_is_exact(rows):
    """[직원별] 줄에서 넘어온 목록 = 그 직원만. 검색(q)은 부분 일치라 emp-01이 emp-010까지 잡는다."""
    rows.extend([call("emp-01", "dev-01", "s-1"), call("emp-010", "dev-02", "s-2")])
    assert [s["user_id"] for s in store.list_sessions("today", flag="all", user_id="emp-01")["items"]] == ["emp-01"]
    assert len(store.list_sessions("today", flag="all", q="emp-01")["items"]) == 2   # 검색은 그대로 부분 일치


def test_user_filter_page_keeps_employee(client, rows):
    login(client)
    rows.extend([call("emp-01", "dev-01", "s-1"), call("emp-010", "dev-02", "s-2")])
    page = html.unescape(client.get("/sessions?flag=all&user_id=emp-01").text)
    assert re.findall(r'class="ss-id">([^<]+)<', page) == ["s-1"]
    assert '<input type="hidden" name="user_id" value="emp-01">' in page   # 검색해도 직원 조건 유지
    assert re.search(r'href="\?flag=all">직원 emp-01 · 해제<', page)
