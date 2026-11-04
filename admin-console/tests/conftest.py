from __future__ import annotations

import pytest

from console import store


@pytest.fixture()
def rows(monkeypatch):
    """store가 읽는 판정 행을 이 목록으로 바꾼다. 테스트가 목록에 행을 넣는다."""
    data: list[dict] = []
    monkeypatch.setattr(store, "_rows", lambda: tuple(data))
    return data
