from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("CONSOLE_SECRET", "test-only-secret-" + "x" * 32)   # console.app을 불러오기 전에 (서명 키 필수)

from console import store  # noqa: E402


@pytest.fixture()
def rows(monkeypatch):
    """store가 읽는 판정 행을 이 목록으로 바꾼다. 테스트가 목록에 행을 넣는다.
    실제 읽기처럼 store._clean을 거친다 (빈 값 맞추기)."""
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


@pytest.fixture()
def answers(monkeypatch):
    """정책 도우미: assist_model.ask를 저장된 답으로 바꾼다 (테스트는 모델을 부르지 않는다).
    queue에 답(dict) 또는 예외를 넣으면 차례로 나온다. 받은 (system, user)는 calls에 쌓인다."""
    from console import assist_model
    queue, calls = [], []

    def ask(system, user):
        calls.append((system, user))
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(assist_model, "ask", ask)
    monkeypatch.setenv("CONSOLE_ASSIST_MODEL", "test-model")
    return queue, calls


@pytest.fixture(autouse=True)
def _login_attempts():
    """로그인 실패 기록은 프로세스 메모리에 남으므로 테스트마다 비운다."""
    from console import auth
    auth.reset()
    yield
    auth.reset()
