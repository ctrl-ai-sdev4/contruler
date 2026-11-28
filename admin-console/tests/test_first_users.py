"""Overview '먼저 볼 직원' 요약 줄 (11-27 목업 최종안 4단계): 확인 필요가 많은 직원부터 5명, 시간 칸 막대는 모든 줄 같은 눈금.
직원 값은 DB 기록에만 있어 파일 모드에서는 카드가 없다. 줄을 누르면 기기 → 세션 → 멈춘 호출과 앞뒤 흐름 (11-27)."""

import html
import re
from datetime import timedelta

from console import store
from factory import deny, escalate, row
from test_app import client, login  # noqa: F401  (client는 fixture)

DAY = store.since("today")
NOW = DAY + timedelta(hours=14, minutes=30)   # KST 14:30


def at(hour, r):
    return {**r, "decided_at": DAY + timedelta(hours=hour, seconds=int(r["decision_id"][4:]) % 3000)}


def people():
    return ([deny(user_id="emp-a", device_id="d-1", session_id="s-a1", execution="EXECUTED"),         # 확인 필요 1 (통제 밖 실행)
             deny(user_id="emp-a", device_id="d-2", session_id="s-a2", execution="NOT_EXECUTED"),
             row(user_id="emp-a", device_id="d-1", session_id="s-a1", execution="EXECUTED")]
            + [escalate(user_id="emp-b", device_id="d-3", session_id="s-b", execution="NOT_EXECUTED") for _ in range(5)]
            + [row(user_id="emp-c", execution="EXECUTED")])                                           # 멈춘 호출 없음 → 줄 없음


def test_rows_are_ordered_by_needs_then_stopped(rows):
    rows += people()
    got = store.users_first("today", now=NOW)
    assert [(u["user_id"], u["needs"], u["stopped"], u["sessions"], u["calls"], u["devices"]) for u in got["rows"]] == [
        ("emp-a", 1, 2, 2, 3, 2), ("emp-b", 0, 5, 1, 5, 1)]
    assert (got["profiles"], got["needs_profiles"], got["needs"]) == (3, 1, 1)
    assert got["rest"] == {"profiles": 1, "stopped": 0, "needs_profiles": 0, "needs": 0}


def test_only_five_rows_and_rest_is_summed(rows):
    rows += [deny(user_id=f"emp-{i}", execution="NOT_EXECUTED") for i in range(7) for _ in range(i + 1)]
    got = store.users_first("today", now=NOW)
    assert [u["user_id"] for u in got["rows"]] == ["emp-6", "emp-5", "emp-4", "emp-3", "emp-2"]
    assert got["rest"] == {"profiles": 2, "stopped": 3, "needs_profiles": 0, "needs": 0}


def test_today_cells_are_off_hours_plus_work_hours(rows):
    rows += [at(10, deny(user_id="emp-a")), at(10, deny(user_id="emp-a")), at(10, escalate(user_id="emp-a")),
             at(14, escalate(user_id="emp-a")), at(3, deny(user_id="emp-a")), at(20, deny(user_id="emp-a")),
             at(10, row(user_id="emp-a"))]                       # 허용은 막대에 없음
    got = store.users_first("today", now=NOW)
    assert got["axis"] == ["업무 외", "09시", "10시", "11시", "12시", "13시", "지금", "15시", "16시", "17시"]
    cells = got["rows"][0]["cells"]
    assert [(c["n"], c["deny"]) for c in cells] == [(2, 2), (0, 0), (3, 2), (0, 0), (0, 0), (0, 0), (1, 0), (0, 0), (0, 0), (0, 0)]
    assert [c["now"] for c in cells].index(True) == 6 and [c["later"] for c in cells] == [False] * 7 + [True] * 3


def test_bar_height_is_one_square_root_scale_for_all_rows(rows):
    rows += [at(10, deny(user_id="emp-a")) for _ in range(100)] + [at(11, deny(user_id="emp-b"))] + [at(11, deny(user_id="emp-c")) for _ in range(25)]
    got = {u["user_id"]: max(c["h"] for c in u["cells"]) for u in store.users_first("today", now=NOW)["rows"]}
    assert got == {"emp-a": 30, "emp-c": 15, "emp-b": 6}     # 100 → 30px, 25 → 절반, 1 → 최소 6px (3px이면 안 보임)


def test_other_periods_use_at_most_ten_cells(rows):
    rows += [deny(user_id="emp-a"), deny(user_id="emp-a", days_ago=3)]
    for period, n in (("24h", 8), ("7d", 7), ("30d", 5)):
        got = store.users_first(period)
        assert len(got["axis"]) == n == len(got["rows"][0]["cells"]) and not any(c["later"] for c in got["rows"][0]["cells"])
    assert sum(c["n"] for c in store.users_first("7d")["rows"][0]["cells"]) == 2


def test_thirty_days_are_weekly_cells_counted_from_today(rows):
    """11-28 사용자: 30일은 일주일씩. 오늘 쪽부터 7일씩 끊어 마지막 칸이 온전한 한 주 (맨 앞 칸만 2일)."""
    rows += [deny(user_id="emp-a"), deny(user_id="emp-a", days_ago=6), deny(user_id="emp-a", days_ago=8)]
    got = store.users_first("30d")
    assert all(a.endswith("~") for a in got["axis"])
    assert [c["n"] for c in got["rows"][0]["cells"]][-2:] == [1, 2]


def test_needs_add_up_to_the_check_cards(rows):
    from test_check_cards import fill
    fill(rows)
    for i, r in enumerate(rows):
        r.setdefault("user_id", f"emp-x{i % 3}")
    got = store.users_first("today")
    cards = store.overview("today")["checks"]["kinds"]
    assert got["needs"] == sum(k["n"] for k in cards) == 5


def test_card_sits_between_kpis_and_checks(client, rows):
    login(client)
    rows += people()
    page = html.unescape(client.get("/").text)
    assert page.index("ov-kpis") < page.index("<h2>먼저 볼 직원</h2>") < page.index("<h2>지금 확인할 것</h2>")
    assert "시간대별 멈춘 호출" not in page and "ui-bars" not in page   # 11-27: 막대 차트 뺌 (시간 칸 막대가 대신)
    first = re.search(r'<details class="pf" open>\s*<summary>([\s\S]*?)</summary>', page)   # 첫 줄은 펼친 채
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", first.group(1))).strip()
    assert text.startswith("1 emp-a 세션 2 · 호출 3 · 기기 2") and text.endswith("멈춘 호출 2 확인 필요 1")
    assert "직원 3명 중 확인 필요 1명 · 1건" in re.sub(r"<[^>]+>", "", page)
    assert 'href="/sessions?flag=by_user&range=today">직원 3명 모두 보기 →' in page


def test_no_card_in_file_mode(client, rows):
    login(client)
    rows += [deny(), row()]
    assert "먼저 볼 직원" not in client.get("/").text


def test_off_hours_cell_keeps_its_name_when_it_is_now(rows):
    rows += [at(20, deny(user_id="emp-a"))]
    got = store.users_first("today", now=DAY + timedelta(hours=20, minutes=30))
    assert got["axis"][0] == "업무 외" and "지금" not in got["axis"]
    cells = got["rows"][0]["cells"]
    assert cells[0]["now"] and not any(c["later"] for c in cells)   # 18시 이후: 아직 오지 않은 업무 시간 칸 없음


def chain(user, dev, sid, decisions, **kw):
    """한 세션의 호출들 (decisions 순서 = 호출 순서)."""
    make = {"A": row, "D": deny, "E": escalate}
    return [make[d](user_id=user, device_id=dev, session_id=sid, trajectory_index=i, tool_name=f"tool-{i}", **kw)
            for i, d in enumerate(decisions)]


def test_open_row_lists_sessions_by_urgency_with_calls_around(rows):
    rows += (chain("emp-a", "d-1", "s-stop", "AAAAADAEAA", execution="NOT_EXECUTED")        # 멈춤만 2건: 확인 필요 아님
             + chain("emp-a", "d-2", "s-out", "AAADA", execution="EXECUTED")               # 통제 밖 실행: 맨 앞
             + chain("emp-a", "d-1", "s-esc", "AE", execution=None)
             + chain("emp-a", "d-1", "s-esc2", "E", execution=None)
             + chain("emp-a", "d-1", "s-fine", "AA", execution="EXECUTED"))                 # 멈춘 호출 없음 → 맨 뒤
    u = store.users_first("today", now=NOW)["rows"][0]
    o = u["open"]
    flows = [f for d in o["devices"] for f in d["flows"]]
    assert [(f["kind"], f["title"]) for f in flows] == [("out_of_control", "멈췄는데 실행된 호출 1건"), (None, "멈춘 호출 2건"), (None, "멈춘 호출 1건"),
                                                       (None, "멈춘 호출 1건")]   # 확인 필요 → 멈춘 호출 많은 순 → 최근 순, 4개까지
    assert [(d["device_id"], d["sessions"], len(d["flows"])) for d in o["devices"]] == [("d-2", 1, 1), ("d-1", 4, 3)]
    assert o["more"] == 1 and [f["session_ref"] for f in flows][2:] == ["s-esc2", "s-esc"]                  # s-fine은 5번째
    rows[:] = chain("emp-a", "d-1", "s-fine", "AA", execution="EXECUTED") + chain("emp-a", "d-1", "s-x", "D", execution="NOT_EXECUTED")
    fine = store.users_first("today", now=NOW)["rows"][0]["open"]["devices"][0]["flows"][-1]
    assert (fine["title"], fine["before"], [(n["no"], n["ring"]) for n in fine["nodes"]]) == ("멈춘 호출 없음", 0, [(0, False), (1, False)])   # 마지막 호출들, 테두리 없음
    out = o["devices"][0]["flows"][0]
    assert (out["calls"], out["before"], out["after"]) == (5, 1, 0)                        # 앞뒤 2개씩
    assert [(n["no"], n["decision"], n["ring"]) for n in out["nodes"]] == [(1, "ALLOW", False), (2, "ALLOW", False), (3, "DENY", True), (4, "ALLOW", False)]
    assert out["nodes"][2]["ex"] == "실행됨" and out["focus"].startswith("dec-")
    assert out["counts"] == [("허용", 4), ("차단", 1)]                                     # 0건 판정은 뺌, 허용·차단·승인 요청·변환 순
    stop = o["devices"][1]["flows"][0]
    assert (stop["before"], stop["after"], [n["no"] for n in stop["nodes"]]) == (5, 0, [5, 6, 7, 8, 9])   # 가운데 = 마지막 멈춘 호출


def test_open_row_without_execution_records_has_no_result_words(rows):
    rows += chain("emp-a", "d-1", "s-1", "AD")   # execution 칸 없음 = 실행 기록을 안 받는 모드
    flow = store.users_first("today", now=NOW)["rows"][0]["open"]["devices"][0]["flows"][0]
    assert [n["ex"] for n in flow["nodes"]] == [None, None]


def test_open_row_html(client, rows):
    login(client)
    rows += chain("emp-a", "d-1", "s-1", "AAD", execution="EXECUTED") + chain("emp-b", "d-9", "s-9", "E", execution=None)
    page = html.unescape(client.get("/").text)
    assert page.count('<details class="pf"') == 2 and page.count('<details class="pf" open>') == 1
    start = page.index('<details class="pf" open>')
    first = page[start:page.index("</details>", start)]
    words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", first))
    assert "기기 d-1 세션 1" in words and "통제 밖 실행 멈췄는데 실행된 호출 1건" in words and "호출 3개 · 허용 2 · 차단 1" in words
    legend = re.findall(r'<span><i style="[^"]+"></i>([^<]+)</span>', page[page.index("<h2>먼저 볼 직원</h2>"):start])
    assert legend == ["허용", "차단", "승인 요청", "변환"]   # 펼친 흐름의 동그라미 색까지 (막대는 차단·승인 요청만)
    assert re.search(r'<span class="pf-dot deny ring">3</span><code title="tool-2">tool-2</code><small class="pf-ex rv">실행됨</small>', first)
    assert ".fl-" not in open(store.FIXTURE.parent.parent / "console/templates/_first_users.html").read()   # 데이터 흐름 화면 클래스와 안 겹치게
    focus = [r for r in rows if r["session_id"] == "s-1"][-1]["decision_id"]
    ref = store._session_key(store._clean([rows[0]])[0])
    assert f'href="/sessions?flag=all&range=today&selected={ref}&focus={focus}">세션 보기 →' in first
    assert 'href="/sessions?flag=all&range=today&user_id=emp-a">emp-a 세션 1개 모두 보기 →' in first


def test_open_row_title_does_not_claim_sent_without_execution_records(rows):
    rows += [row(user_id="emp-a", device_id="d-1", session_id="s-1", domains=["gmail.com"], classes=["EXTERNAL"], held_level="CONFIDENTIAL")]
    flow = store.users_first("today", now=NOW)["rows"][0]["open"]["devices"][0]["flows"][0]
    assert flow["title"] == "기밀 정보가 포함된 채 외부로 나가려 해 허용된 요청 1건"   # '실제 나간'은 실행 기록이 있어야
