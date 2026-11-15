"""Latest branch UI must retain scoped PostgreSQL behavior."""
from datetime import datetime, timedelta, timezone
import pytest
from console import database, store
from factory import row


def test_custom_range_queries_database_with_both_bounds(monkeypatch):
    calls = []
    monkeypatch.setattr(database, "enabled", lambda: True)
    monkeypatch.setattr(store, "_db_rows", lambda **kw: calls.append(kw) or ())
    store._in_period("2026-01-01~2026-01-03")
    assert calls == [{"start": datetime(2026, 1, 1, tzinfo=store.KST),
                      "end": datetime(2026, 1, 4, tzinfo=store.KST)}]


def test_database_failure_does_not_display_demo_rows(monkeypatch):
    monkeypatch.setattr(database, "enabled", lambda: True)
    def failed(**kw):
        raise database.DatabaseUnavailable()
    monkeypatch.setattr(store, "_db_rows", failed)
    with pytest.raises(database.DatabaseUnavailable):
        store._in_period("2026-01-01~2026-01-03")


def test_scope_counts_same_session_id_for_different_owners(rows):
    rows += [row(session_id="same", session_ref="owner-a"),
             row(session_id="same", session_ref="owner-b"),
             row(session_id="same", session_ref="owner-a")]
    assert store.overview("today")["scope"]["sessions"] == 2


def test_report_preserves_unknown_held_data(rows):
    rows.append(row("DENY", held_unknown=None, summary_status="PARTIAL"))
    mix = store.overview("today")["held_mix"]
    assert mix["unknown"] == 1 and mix["none"] == 0
