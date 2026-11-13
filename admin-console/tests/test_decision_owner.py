"""2-3 (11-13): Decisions에 직원. 표 세션 칸 · 직원 필터 · 판정 상세 · 검색 안내 · CSV.
파일 모드(직원 값 없음)는 화면에 아무것도 더하지 않고, CSV 열은 같게(빈 값)."""

import csv
import io
import re

from console import store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def owned(user, device, sid, **kw):
    return row("ESCALATE", session_id=sid, session_ref=f"sr-{sid}", user_id=user, device_id=device, **kw)


def test_session_cell_shows_employee(client, rows):
    login(client)
    rows.append(owned("emp-003", "dev-04", "s-a"))
    assert re.search(r'<span class="ses-n">#\d+ 호출 · <span class="ses-who" title="직원 emp-003 · 기기 dev-04">emp-003</span></span>',
                     client.get("/decisions?decision=all").text)


def test_filter_by_employee(client, rows):
    login(client)
    rows.extend([owned("emp-001", "dev-01", "s-a"), owned("emp-002", "dev-03", "s-b")])
    assert [r["session_id"] for r in store.list_decisions("today", decision=None, user_id="emp-002", n=50)["items"]] == ["s-b"]
    page = client.get("/decisions?decision=all&user_id=emp-002").text
    assert re.search(r'<select name="user_id"[^>]*aria-label="직원"', page)
    assert re.search(r'<option selected value="emp-002">', page)


def test_detail_shows_employee_and_device(client, rows):
    login(client)
    r = owned("emp-003", "dev-04", "s-a")
    rows.append(r)
    page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    assert re.search(r"<dt>직원 · 기기</dt><dd>emp-003 · dev-04</dd>", page)


def test_search_hint_names_employee(client, rows):
    login(client)
    assert 'placeholder="세션 ID · 직원 · 목적지 · 대상 ID"' in client.get("/decisions").text


def test_file_mode_adds_nothing_on_screen(client, rows):
    login(client)
    r = row("ESCALATE", session_id="s-a")
    rows.append(r)
    page = client.get(f"/decisions?decision=all&selected={r['decision_id']}").text
    assert "ses-who" not in page and 'name="user_id"' not in page and "직원 · 기기" not in page


def test_csv_owner_columns_only_in_db_mode(client, rows):
    """main 기준 (11-13 병합): 직원·기기 칸은 DB 모드 CSV에만. demo 파일 모드는 칸 없음."""
    login(client)
    rows.extend([owned("emp-003", "dev-04", "s-a"), row("ESCALATE", session_id="s-b")])
    got = list(csv.DictReader(io.StringIO(client.get("/decisions.csv?decision=all").text.lstrip("﻿"))))
    assert {g["session_id"] for g in got} == {"s-a", "s-b"} and "user_id" not in got[0]
