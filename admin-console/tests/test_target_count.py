"""ISSUE-20: EV의 observed.actual_scope는 {"count": n, ...} 객체다. Console은 숫자 count만 쓴다."""

from __future__ import annotations

from factory import escalate, row
from test_app import client, login  # noqa: F401  (client = fixture)

from console.projection import scope_count

SCOPE = {"count": 1, "boundary": None, "cardinality": "SINGLE"}


def test_scope_count_takes_number_from_object():
    assert scope_count(SCOPE) == 1
    assert scope_count({"count": 150, "cardinality": "MULTIPLE"}) == 150
    assert scope_count(3) == 3                      # 예전 행 (숫자로 저장된 것)
    assert scope_count(None) is None
    assert scope_count({"boundary": None}) is None  # count 없음 = 모름
    assert scope_count({"count": "1"}) is None      # 숫자 아님 = 모름
    assert scope_count(True) is None                # bool은 숫자로 치지 않음


def test_object_scope_does_not_break_lists(client, rows):
    # 2026-11-21 AWS: target_count 객체 1건 때문에 판정 목록·CSV 전체가 500이었다
    login(client)
    rows += [row(target_count=SCOPE), escalate(target_count={"count": 150}, actions=[],
                                               action_candidates=["UPDATE", "DELETE"])]
    assert client.get("/decisions?range=7d").status_code == 200
    assert client.get("/decisions?decision=stopped").status_code == 200
    assert client.get("/decisions.csv?range=7d").status_code == 200
    assert client.get("/sessions?range=7d").status_code == 200
    assert "대상 150건" in client.get("/decisions?decision=stopped").text
