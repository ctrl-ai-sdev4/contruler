from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("CONSOLE_SECRET", "test-only-secret-" + "x" * 32)   # console.app을 불러오기 전에 (서명 키 필수)

from console import store  # noqa: E402


@pytest.fixture()
def rows(monkeypatch):
    """store가 읽는 판정 행을 이 목록으로 바꾼다. 테스트가 목록에 행을 넣는다.
    실제 읽기처럼 store._clean을 거친다 (빈 값 맞추기 · session_key)."""
    data: list[dict] = []
    monkeypatch.setattr(store, "_rows", lambda: tuple(store._clean(data)))
    return data


@pytest.fixture()
def policy(tmp_path, monkeypatch):
    """versions·applies 목록을 받아 임시 폴더에 쓴다. store는 그 폴더를 읽는다."""
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)

    def write(versions, applies):
        (tmp_path / "policy_versions.json").write_text(json.dumps(versions, ensure_ascii=False))
        (tmp_path / "policy_applies.json").write_text(json.dumps(applies, ensure_ascii=False))
    return write


@pytest.fixture(autouse=True)
def _login_attempts():
    """로그인 실패 기록은 프로세스 메모리에 남으므로 테스트마다 비운다."""
    from console import auth
    auth.reset()
    yield
    auth.reset()
