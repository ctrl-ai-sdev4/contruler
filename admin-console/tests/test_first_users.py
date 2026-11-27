"""Overview '먼저 볼 직원' 요약 줄 (11-27 목업 최종안 4단계): 확인 필요가 많은 직원부터 5명, 시간 칸 막대는 모든 줄 같은 눈금.
직원 값은 DB 기록에만 있어 파일 모드에서는 카드가 없다. 펼친 흐름은 5단계."""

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
    for period, n in (("24h", 8), ("7d", 7), ("30d", 10)):
        got = store.users_first(period)
        assert len(got["axis"]) == n == len(got["rows"][0]["cells"]) and not any(c["later"] for c in got["rows"][0]["cells"])
    assert sum(c["n"] for c in store.users_first("7d")["rows"][0]["cells"]) == 2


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
    first = re.search(r'<a class="pf-row" href="([^"]+)">([\s\S]*?)</a>', page)
    assert first.group(1) == "/sessions?flag=all&range=today&user_id=emp-a"
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", first.group(2))).strip()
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
