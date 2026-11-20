"""목데이터: PD 실제 판정 행을 세션째 여러 날에 다시 놓는다 (tools/make_mock_rows.py)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from console import store
from tools.make_mock_rows import generate

NOW = datetime(2026, 11, 6, 3, 0, tzinfo=timezone.utc)
TEMPLATES = json.loads(store.FIXTURE.read_text())


def run(**kw):
    return generate(TEMPLATES, days=kw.pop("days", 30), seed=kw.pop("seed", 1), now=NOW, **kw)


def test_same_seed_same_rows():
    assert run() == run()
    assert run() != run(seed=2)


def test_rows_stay_inside_window_and_not_in_future():
    times = [store._parse(r["decided_at"]) for r in run(days=7)]
    assert min(times) >= NOW - timedelta(days=7) and max(times) <= NOW


def test_every_day_has_sessions():
    days = {store._parse(r["decided_at"]).astimezone(store.KST).date() for r in run(days=30)}
    assert len(days) >= 30


def test_today_has_sessions_even_right_after_midnight():
    # 01:30 KST에 만들어도 기본 기간 '오늘'(KST 0시부터)이 비지 않아야 한다
    early = datetime(2026, 11, 5, 16, 30, tzinfo=timezone.utc)
    rows = generate(TEMPLATES, days=30, seed=1, now=early)
    midnight = early.astimezone(store.KST).replace(hour=0, minute=0)
    today = [r for r in rows if midnight <= store._parse(r["decided_at"]) <= early]
    assert len({r["session_id"] for r in today}) >= 10


def test_session_keeps_call_order_and_is_marked_mock():
    rows = run(days=3)
    by_session: dict[str, list[dict]] = {}
    for r in rows:
        by_session.setdefault(r["session_id"], []).append(r)
    for sid, calls in by_session.items():
        assert sid.startswith("mock-")
        calls.sort(key=lambda r: r["decided_at"])
        assert [c["trajectory_index"] for c in calls] == sorted(c["trajectory_index"] for c in calls)
    assert len({r["decision_id"] for r in rows}) == len(rows)


def test_rows_keep_pd_shape():
    keys = set(TEMPLATES[0])
    # user_decision은 PD가 아니라 Runtime 칸 (일부 ESCALATE fixture에만 있음)
    assert all(set(r) - {"user_decision"} == keys for r in run(days=2))


def test_store_reads_jsonl_in_data_dir_without_shifting(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    rows = run(days=2)
    (tmp_path / "decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = store._rows()
    assert len(got) == len(rows)
    assert min(r["decided_at"] for r in got) == min(store._parse(r["decided_at"]) for r in rows)


def test_store_sees_new_lines_after_file_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    path = tmp_path / "decisions.jsonl"
    rows = run(days=1)
    path.write_text(json.dumps(rows[0]) + "\n")
    assert len(store._rows()) == 1
    with path.open("a") as f:   # PD가 DECISION_AUDIT_PATH에 한 줄 붙이는 것과 같다
        f.write(json.dumps(rows[1]) + "\n")
    assert len(store._rows()) == 2
