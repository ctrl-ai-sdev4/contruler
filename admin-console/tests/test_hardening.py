"""감사(audit) 지적 수정: 로그인 시도 제한, 깨진 판정 줄, 반복 계산 정리."""

from __future__ import annotations

import json

from factory import deny, escalate, row
from test_app import EMAIL, PASSWORD, client  # noqa: F401  (같은 로그인 fixture)
from test_mock_rows import run

from console import auth, store


# ---------- 1. 로그인 시도 제한 ----------

def _try(client, password):
    return client.post("/login", data={"email": EMAIL, "password": password, "next": "/"}, follow_redirects=False)


def test_login_locks_ip_after_failures_without_hashing(client, monkeypatch):
    auth.reset()
    for _ in range(auth.LOCK_AFTER):
        assert _try(client, "wrong").status_code == 401
    calls = []
    monkeypatch.setattr(auth, "hash_password", lambda *a: calls.append(a) or "x")
    r = _try(client, PASSWORD)   # 맞는 비밀번호여도 막힘
    assert r.status_code == 429 and "로그인 시도가 너무 많습니다" in r.text
    assert calls == []           # 막힌 동안은 scrypt를 돌리지 않음 (CPU·메모리 보호)
    auth.reset()


def test_lock_expires_and_success_clears(monkeypatch):
    auth.reset()
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    for _ in range(auth.LOCK_AFTER - 1):
        auth.failed("1.2.3.4")
    assert not auth.locked("1.2.3.4")
    auth.cleared("1.2.3.4")                 # 성공하면 지운다
    for _ in range(auth.LOCK_AFTER):
        auth.failed("1.2.3.4")
    assert auth.locked("1.2.3.4") and not auth.locked("5.6.7.8")   # 다른 IP는 그대로
    now[0] += auth.LOCK_WINDOW + 1
    assert not auth.locked("1.2.3.4")       # 15분 지나면 풀림
    auth.reset()


def test_failure_table_drops_expired_entries(monkeypatch):
    auth.reset()
    now = [0.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(auth, "PRUNE_AT", 3)
    for ip in ("a", "b", "c"):
        auth.failed(ip)
    now[0] += auth.LOCK_WINDOW + 1
    auth.failed("d")                        # 넘치면 지난 기록을 버린다 (계속 커지지 않게)
    assert set(auth._failures) == {"d"}
    auth.reset()


# ---------- 2. 깨진 판정 줄 ----------

def test_broken_middle_line_is_skipped_and_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    rows = run(days=1)[:2]
    # PD가 줄을 쓰다 죽고 다시 켜져 다음 줄을 붙인 모양
    text = json.dumps(rows[0]) + "\n" + '{"decision_id": "dec-x", "deci' + json.dumps(rows[1]) + "\n" + "[1]\n"
    (tmp_path / "decisions.jsonl").write_text(text)
    assert len(store._rows()) == 1
    assert store.unreadable_lines() == 2
    assert store.overview("30d")["unreadable"] == 2


def test_overview_shows_unreadable_lines(client, monkeypatch):
    from test_app import login
    login(client)
    monkeypatch.setattr(store, "unreadable_lines", lambda: 3)
    assert "기록 3줄을 읽지 못함" in client.get("/").text


# ---------- 3·4·6. 같은 결과, 덜 훑기 ----------

def test_flows_use_only_session_rows(rows, monkeypatch):
    rows += [row(session_id="s", trajectory_index=0, tool_name="read", target_ids=["d1"]),
             escalate(session_id="s", trajectory_index=1, carried_ids=["d1"], domains=["x.test"], classes=["EXTERNAL"])]
    rows += [row(session_id=f"other-{i}") for i in range(50)]
    calls = []
    real = store._rows
    monkeypatch.setattr(store, "_rows", lambda: calls.append(1) or real())
    s = store.get_session("s")
    assert s["flows"][0]["source"]["tool_name"] == "read"
    assert len(calls) == 1   # 세션 행을 한 번만 모은다 (호출마다 전체를 다시 훑지 않음)


def test_overview_sensitive_outbound_uses_same_rule_as_report(rows):
    rows += [deny(held_level="CONFIDENTIAL", domains=["x.test"], classes=["EXTERNAL"]),
             escalate(held_level="CONFIDENTIAL", domains=["p.test"], classes=["TRUSTED_EXTERNAL"])]   # 등록된 외부는 아님
    assert store.overview("today")["sensitive_outbound"]["total"] == 1
