"""EXACT_TOKEN_RECURRENCE on the PostgreSQL Runtime (2026-11-30). Opt-in real PostgreSQL tests.

Set CTRLAI_TEST_DB_ENV_FILE to a local dotenv file; only a fresh ctrlai_runtime_test_* schema is
used and dropped. Every "worker" below is its own PostgresEvaluationStore + PostgresEvaluationEngine
over that schema; the tests marked PROCESS run tests/pg_content_driver.py as separate operating
system processes, so that what crosses is only the database, the configuration and the key ring.

Before this change the engine refused to start with the channel on and the codec refused to store
a session that had a key. What is pinned now:
  * the key is derived, never stored: the session row holds digests and a descriptor, and neither
    the server secret, the session key nor a result's token text;
  * another worker, and a new process after the first one exited, compare against the same digests;
  * sessions, users and companies do not share digests, even with the same session id string;
  * a session and a server that disagree (channel on/off, key, rule, snapshot version, a damaged
    descriptor) are REFUSED with STATE_SNAPSHOT_UNSUPPORTED -- never run without the key, never
    restarted empty, never answered OBSERVED/[] -- and the stored row is left as it was;
  * settlement keeps its contract: only an EXECUTED result is read, a replay adds nothing, a
    failed settlement leaves no digest, concurrent callbacks apply once.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import pg_content_driver as drv
from pg_content_driver import ME, OWNER, Worker, view
from profiler.loader import default_config
from runtime.state import RuntimeState
from runtime_api.content_key import ContentKeyRing
from runtime_api.engine import ResultRejected
from runtime_api.postgres_db import DBSettings, RuntimeDB
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.receipt import build_receipt
from runtime_api.state_codec import VERSION, SnapshotError, decode

ROOT = Path(__file__).resolve().parents[1]
S1, S2 = bytes(range(32)), bytes(range(1, 33))
#: Not strings the taxonomy itself contains (its prose is part of the stored session Config).
TOKEN, TOKEN2, CANARY = "QX-INC-5527", "QX-INC-6638", "ZX-CANARY-778812"
OUTSIDE = "partner@outside-synthetic.example"
UNSUPPORTED = "STATE_SNAPSHOT_UNSUPPORTED"


@pytest.fixture(scope="module")
def env_file():
    path = os.environ.get("CTRLAI_TEST_DB_ENV_FILE")
    if not path:
        pytest.skip("Set CTRLAI_TEST_DB_ENV_FILE for real PostgreSQL tests")
    return path


@pytest.fixture(scope="module")
def database(env_file):
    schema = "ctrlai_runtime_test_" + uuid.uuid4().hex
    db = RuntimeDB(DBSettings.from_environment({"ARSF_DB_ENV_FILE": env_file}), schema=schema)
    db.migrate()
    try:
        yield db
    finally:
        with db.connection() as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture(scope="module")
def ring():
    return ContentKeyRing({"k1": S1}, "k1")


def sid():
    return "s-" + uuid.uuid4().hex[:12]


def read(message_id="m-1", **extra):
    return dict(tool="get_gmail_message_content", arguments={"message_id": message_id, "user_google_email": ME, **extra})


def mail(*tokens, address="owner@example-corp.test", message_id="m-1"):
    return (f"Subject: synthetic\nFrom: {address}\nMessage ID: {message_id}\n\n"
            f"Incident {' and '.join(tokens)} is open. Reference {CANARY}.\n")


def draft(body, subject="synthetic report", to=OUTSIDE):
    return dict(tool="draft_gmail_message", arguments={"user_google_email": ME, "to": to, "subject": subject, "body": body})


def settle_read(worker, session, result=None, owner=None, call="c1", execution="EXECUTED", **read_kw):
    record, problem = worker.pre(session=session, call=call, owner=owner, **read(**read_kw))
    assert record.status == "PEI_READY", (record.failure, problem)
    worker.result(record, mail(TOKEN) if result is None else result, execution)
    return record, worker.epoch(record)


def rows(v):
    return [(r["parameter"], r["from_index"], r["from_tool"], r["token_length"]) for r in v["recurrences"]["value"]]


def session_row(db, record):
    with db.connection() as conn:
        row = conn.execute(f"SELECT payload, state_version, snapshot_version, generation FROM {db.table('runtime_sessions')} "
                           "WHERE session_key=%s", (drv._key(record),)).fetchone()
    return {"payload": row[0], "state_version": row[1], "snapshot_version": row[2], "generation": row[3]}


def unchanged(before, after) -> bool:
    """Row equality as a bool: a failing `==` on two multi-megabyte snapshots would make pytest diff them."""
    return json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)


def stored_state(db, record) -> RuntimeState:
    return decode(session_row(db, record)["payload"]["evaluator"]["session"]["state"])


def stored_anywhere(db, needle: str) -> bool:
    """Whether any row of any Runtime table of this schema contains `needle` (searched in the database)."""
    with db.connection() as conn:
        return any(conn.execute(f"SELECT EXISTS (SELECT 1 FROM {db.table(table)} t WHERE position(%s in t::text) > 0)",
                                (needle,)).fetchone()[0] for table in sorted(db.TABLES))


def set_payload(db, record, change):
    row = session_row(db, record)
    payload = row["payload"]
    change(payload)
    with db.connection() as conn:
        conn.execute(f"UPDATE {db.table('runtime_sessions')} SET payload=%s WHERE session_key=%s",
                     (db.json(payload), drv._key(record)))


# ------------------------------------------------------------------ start-up

def test_the_channel_needs_a_key_ring_to_start(database, ring):
    with pytest.raises(ValueError, match="requires a content key"):
        PostgresEvaluationEngine(database, content_evidence=True)
    with pytest.raises(ValueError, match="requires a content key"):
        PostgresEvaluationEngine(database, content_evidence=True, content_keys="0" * 64)
    assert PostgresEvaluationEngine(database, content_evidence=True, content_keys=ring).content_keys is ring
    # off: a configured ring is not used and not kept
    assert PostgresEvaluationEngine(database, content_evidence=False, content_keys=ring).content_keys is None


# ------------------------------------------------------------------ basic function (1-6)

def test_settlement_stores_digests_and_a_descriptor_and_no_key_or_text(database, ring):
    a = Worker(database, content=True, keys=ring)
    record, _ = settle_read(a, sid())
    row = session_row(database, record)
    assert row["snapshot_version"] == VERSION == 3
    assert row["payload"]["content_evidence"] == ring.descriptor(default_config().taxonomy)
    assert set(row["payload"]["content_evidence"]) == {"scheme", "key_id", "rule"}
    state = stored_state(database, record)
    assert state._content_enabled is True and state._content_key is None and state._content_truncated_at is None
    assert len(state._result_tokens) >= 2 and all(len(d) == 32 for d in state._result_tokens)
    assert {v["index"] for v in state._result_tokens.values()} == {0}
    session_secret = ring.session_key(row["payload"]["content_evidence"], drv._key(record), row["generation"])
    for forbidden in (S1.hex(), session_secret.hex(), CANARY, TOKEN, "owner@example-corp.test", "Incident"):
        assert not stored_anywhere(database, forbidden), forbidden
    assert stored_anywhere(database, ring.active_id)              # the control: the search does find what IS stored


def test_recurrence_in_body_subject_and_a_nested_argument_from_another_worker(database, ring):
    a, b = Worker(database, content=True, keys=ring), Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(a, session)
    nxt, _ = b.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN} today", subject=f"[{TOKEN}] report"))
    v = view(nxt)
    assert v["status"] == "PEI_READY" and v["recurrences"]["state"] == "OBSERVED"
    assert rows(v) == [("body", 0, "get_gmail_message_content", 11), ("subject", 0, "get_gmail_message_content", 11)]
    assert v["recurrences_d1"] == {"state": "OBSERVED", "value": v["recurrences"]["value"]}
    assert v["trajectory"][0]["returned_sensitivity"] == [
        {"category": "PERSONAL", "level": "CONFIDENTIAL", "state": "OBSERVED", "source": "TYPE_OVERRIDE"}]
    b.result(nxt, None, "NOT_EXECUTED")
    deep, _ = a.pre(session=session, call="c3", epoch=epoch, tool="modify_sheet_values",
                    arguments={"user_google_email": ME, "spreadsheet_id": "sheet-1", "range_name": "A1:B2",
                               "values": [["status", "open"], ["incident", f"{TOKEN} follow-up"]]})
    assert rows(view(deep)) == [("values", 0, "get_gmail_message_content", 11)]


def test_no_token_is_observed_empty_and_off_is_no_evidence(database, ring):
    on = Worker(database, content=True, keys=ring)
    session = sid()
    _, epoch = settle_read(on, session)
    none, _ = on.pre(session=session, call="c2", epoch=epoch, **draft("about the incident today"))
    assert view(none)["recurrences"] == {"state": "OBSERVED", "value": []}

    off = Worker(database, content=False)
    session = sid()
    record, epoch = settle_read(off, session)
    nxt, _ = off.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    v = view(nxt)
    assert (v["recurrences"]["state"], v["recurrences"]["value"]) == ("NO_EVIDENCE", None) and "off" in v["recurrences"]["why"]
    assert session_row(database, record)["payload"]["content_evidence"] is None
    assert stored_state(database, record)._result_tokens == {}


def test_a_token_links_without_any_sensitivity_reading(database, ring):
    w = Worker(database, content=True, keys=ring)
    session = sid()
    first, _ = w.pre(session=session, call="c1", tool="search_drive_files", arguments={"query": "incident", "user_google_email": ME})
    w.result(first, f"Found 1 file:\n  Name: {TOKEN2}-notes.txt\n")
    nxt, _ = w.pre(session=session, call="c2", epoch=w.epoch(first), **draft(f"see {TOKEN2}-notes.txt"))
    v = view(nxt)
    assert v["trajectory"][0]["returned_sensitivity"] == []
    assert [r["from_tool"] for r in v["recurrences"]["value"]] == ["search_drive_files"]


def test_carries_is_unchanged_with_the_channel_on(database, ring):
    results = {}
    for name, worker in (("off", Worker(database, content=False)), ("on", Worker(database, content=True, keys=ring))):
        session = sid()
        first, _ = worker.pre(session=session, call="c1", tool="search_gmail_messages",
                              arguments={"query": "contract", "page_size": 5, "user_google_email": ME})
        worker.result(first, "Found 1 message matching 'contract':\n\n  1. Message ID: message-A\n     Thread ID: thread-A\n")
        nxt, _ = worker.pre(session=session, call="c2", epoch=worker.epoch(first), **read("message-A"))
        results[name] = view(nxt)["carries"]
    assert results["on"] == results["off"] == {"state": "OBSERVED", "value": ["message-A"]}


# ------------------------------------------------------------------ settlement contract

@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_unexecuted_result_leaves_no_digest(database, ring, execution):
    w = Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(w, session, execution=execution)
    assert stored_state(database, record)._result_tokens == {}
    nxt, _ = w.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    assert view(nxt)["recurrences"] == {"state": "OBSERVED", "value": []}
    assert not stored_anywhere(database, TOKEN + " is open")


def test_a_replayed_callback_adds_nothing_and_a_different_one_conflicts(database, ring):
    a, b = Worker(database, content=True, keys=ring), Worker(database, content=True, keys=ring)
    record, _ = a.pre(session=sid(), call="c1", **read())
    first = a.result(record, mail(TOKEN))
    before = session_row(database, record)
    assert b.result(a.store.get(record.evaluation_id), mail(TOKEN)) == first          # replay, another worker
    with pytest.raises(ResultRejected) as conflict:
        b.result(a.store.get(record.evaluation_id), mail(TOKEN, TOKEN2))
    assert conflict.value.code == "STATE_CONFLICT"
    after = session_row(database, record)
    assert unchanged(before, after)
    with database.connection() as conn:
        assert conn.execute(f"SELECT count(*) FROM {database.table('runtime_call_history')} WHERE evaluation_id=%s",
                            (record.evaluation_id,)).fetchone()[0] == 1


def test_a_failed_settlement_rolls_back_and_the_retry_applies_once(database, ring, monkeypatch):
    w = Worker(database, content=True, keys=ring)
    session = sid()
    record, _ = w.pre(session=session, call="c1", **read())
    before = session_row(database, record)
    real = database.json
    def fail_on_history(value):
        if isinstance(value, dict) and value.get("t") == "CallRecord":
            raise RuntimeError("synthetic failure after the state was advanced in memory")
        return real(value)
    monkeypatch.setattr(database, "json", fail_on_history)
    with pytest.raises(RuntimeError):
        w.result(record, mail(TOKEN))
    monkeypatch.undo()
    after = session_row(database, record)
    assert unchanged(before, after) and w.store.get(record.evaluation_id).status == "PEI_READY"
    assert stored_state(database, record)._result_tokens == {}
    ack = Worker(database, content=True, keys=ring).result(w.store.get(record.evaluation_id), mail(TOKEN))
    assert (ack["status"], ack["call_index"], ack["next_state_index"]) == ("RESULT_RECORDED", 0, 1)
    nxt, _ = w.pre(session=session, call="c2", epoch=w.epoch(record), **draft(f"about {TOKEN}"))
    assert rows(view(nxt)) == [("body", 0, "get_gmail_message_content", 11)]


def test_concurrent_callbacks_from_several_workers_apply_once(database, ring):
    workers = [Worker(database, content=True, keys=ring) for _ in range(4)]
    record, _ = workers[0].pre(session=sid(), call="c1", **read())
    start = threading.Barrier(8)
    def send(i):
        start.wait()
        body = mail(TOKEN) if i % 2 == 0 else mail(TOKEN, TOKEN2)      # two different results race
        try:
            return ("ok", workers[i % 4].result(workers[i % 4].store.get(record.evaluation_id), body)["call_index"])
        except ResultRejected as error:
            return ("rejected", error.code)
    with ThreadPoolExecutor(8) as pool:
        outcomes = list(pool.map(send, range(8)))
    assert {o for o in outcomes if o[0] == "rejected"} <= {("rejected", "STATE_CONFLICT")}
    assert len([o for o in outcomes if o[0] == "ok"]) == 4 and {o[1] for o in outcomes if o[0] == "ok"} == {0}
    state = stored_state(database, record)
    assert len(state.calls) == 1 and {v["index"] for v in state._result_tokens.values()} == {0}


def test_many_sessions_on_several_workers_keep_their_own_digests(database, ring):
    workers = [Worker(database, content=True, keys=ring) for _ in range(3)]
    def one(i):
        session, token = sid(), f"QX-PAR-{1000 + i}"
        a, b = workers[i % 3], workers[(i + 1) % 3]
        record, _ = a.pre(session=session, call="c1", **read())
        b.result(record, mail(token))
        mine, _ = b.pre(session=session, call="c2", epoch=a.epoch(record), **draft(f"about {token} and QX-PAR-{1000 + (i + 1) % 12}"))
        return rows(view(mine))
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(one, range(12)))
    assert all(f == [("body", 0, "get_gmail_message_content", 11)] for f in found), found


# ------------------------------------------------------------------ isolation (13-14)

def test_sessions_users_and_companies_do_not_share_digests(database, ring):
    w = Worker(database, content=True, keys=ring)
    same_id = sid()
    owners = {"a": OWNER, "other user": {**OWNER, "user_id": "employee-2"}, "other company": {**OWNER, "company_id": "other-company"}}
    stored, epochs = {}, {}
    for name, owner in owners.items():
        record, epochs[name] = settle_read(w, same_id, owner=owner)
        stored[name] = set(stored_state(database, record)._result_tokens)
    other_session, _ = settle_read(w, sid(), owner=OWNER)
    stored["other session"] = set(stored_state(database, other_session)._result_tokens)
    names = list(stored)
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            assert stored[x] and not (stored[x] & stored[y]), (x, y)          # the same tokens, unrelated digests
    # a session that read a DIFFERENT page does not learn this token from its namesakes
    fresh = {**OWNER, "user_id": "employee-3"}
    record, epoch = settle_read(w, same_id, owner=fresh, result=mail(TOKEN2))
    nxt, _ = w.pre(session=same_id, call="c2", owner=fresh, epoch=epoch, **draft(f"about {TOKEN}"))
    assert view(nxt)["recurrences"] == {"state": "OBSERVED", "value": []}
    mine, _ = w.pre(session=same_id, call="c2", owner=OWNER, epoch=epochs["a"], **draft(f"about {TOKEN}"))
    assert rows(view(mine)) == [("body", 0, "get_gmail_message_content", 11)]


# ------------------------------------------------------------------ key, version and setting mismatches (12, 15-18)

def refused(worker, session, epoch, record, database):
    """The next PRE and a callback are both refused, and the stored session is untouched."""
    before = session_row(database, record)
    nxt, problem = worker.pre(session=session, call="c-" + uuid.uuid4().hex[:6], epoch=epoch, **draft(f"about {TOKEN}"))
    v = view(nxt)
    assert (v["status"], v["failure"], problem) == ("FAILED", UNSUPPORTED, UNSUPPORTED), v
    assert "recurrences" not in v, "a refused evaluation has no PEI: never OBSERVED/[] and never NO_EVIDENCE"
    assert unchanged(before, session_row(database, record))
    return v


def test_a_wrong_missing_or_rotated_away_key_refuses_the_session(database, ring):
    a = Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(a, session)
    refused(Worker(database, content=True, keys=ContentKeyRing({"k1": S2}, "k1")), session, epoch, record, database)   # wrong secret, same label
    refused(Worker(database, content=True, keys=ContentKeyRing({"k2": S2}, "k2")), session, epoch, record, database)   # rotated, old key removed
    # rotated with the old key kept: the old session goes on under ITS key, a new one uses the new key
    both = ContentKeyRing({"k1": S1, "k2": S2}, "k2")
    c = Worker(database, content=True, keys=both)
    nxt, _ = c.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    assert rows(view(nxt)) == [("body", 0, "get_gmail_message_content", 11)]
    assert session_row(database, record)["payload"]["content_evidence"]["key_id"] == ring.active_id
    new_record, _ = settle_read(c, sid())
    assert session_row(database, new_record)["payload"]["content_evidence"]["key_id"] == both.active_id != ring.active_id


def test_a_callback_for_a_session_this_server_cannot_serve_is_refused(database, ring):
    a = Worker(database, content=True, keys=ring)
    record, _ = a.pre(session=sid(), call="c1", **read())
    before = session_row(database, record)
    with pytest.raises(SnapshotError):
        Worker(database, content=True, keys=ContentKeyRing({"k1": S2}, "k1")).result(record, mail(TOKEN))
    with pytest.raises(SnapshotError):
        Worker(database, content=False).result(record, mail(TOKEN))
    assert unchanged(before, session_row(database, record)) and a.store.get(record.evaluation_id).status == "PEI_READY"
    assert a.result(record, mail(TOKEN))["status"] == "RESULT_RECORDED"


def test_changing_the_setting_does_not_convert_a_session(database, ring):
    on, off = Worker(database, content=True, keys=ring), Worker(database, content=False)
    # started ON, served by an OFF server
    session = sid()
    record, epoch = settle_read(on, session)
    refused(off, session, epoch, record, database)
    # ... and nothing was lost: back ON it continues with the digests it had
    nxt, _ = on.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    assert rows(view(nxt)) == [("body", 0, "get_gmail_message_content", 11)]
    # started OFF, served by an ON server: no digests exist for what it already read -- not made up, refused
    session = sid()
    record, epoch = settle_read(off, session)
    refused(on, session, epoch, record, database)
    nxt, _ = off.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    assert view(nxt)["recurrences"]["state"] == "NO_EVIDENCE"
    # a NEW session under the new setting works
    fresh = sid()
    _, e2 = settle_read(on, fresh)
    nxt, _ = on.pre(session=fresh, call="c2", epoch=e2, **draft(f"about {TOKEN}"))
    assert rows(view(nxt)) == [("body", 0, "get_gmail_message_content", 11)]


DAMAGE = {
    "rule version changed": lambda p: p["content_evidence"].update(rule="rule-0000000000000000"),
    "another scheme": lambda p: p["content_evidence"].update(scheme="hkdf-sha256/0"),
    "descriptor removed": lambda p: p.update(content_evidence=None),
    "descriptor key missing": lambda p: p["content_evidence"].pop("rule"),
    "descriptor not an object": lambda p: p.update(content_evidence="on"),
    "descriptor field absent from the snapshot": lambda p: p.pop("content_evidence"),
    "state says off, descriptor says on": lambda p: p["evaluator"]["session"]["state"]["v"].update(_content_enabled=False),
    "a key was written into the state": lambda p: p["evaluator"]["session"]["state"]["v"].update(_content_key="00" * 32),
    "a state field is missing": lambda p: p["evaluator"]["session"]["state"]["v"].pop("_content_truncated_at"),
}


@pytest.mark.parametrize("damage", DAMAGE, ids=list(DAMAGE))
def test_a_damaged_or_mismatched_snapshot_is_refused(database, ring, damage):
    w = Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(w, session)
    set_payload(database, record, DAMAGE[damage])
    before = session_row(database, record)
    nxt, _ = w.pre(session=session, call="c2", epoch=epoch, **draft(f"about {TOKEN}"))
    v = view(nxt)
    assert (v["status"], v["failure"]) == ("FAILED", UNSUPPORTED) and "recurrences" not in v
    assert unchanged(before, session_row(database, record))


def test_a_snapshot_of_the_previous_codec_version_is_refused_not_emptied(database, ring):
    for worker in (Worker(database, content=False), Worker(database, content=True, keys=ring)):
        session = sid()
        record, epoch = settle_read(Worker(database, content=False), session)
        with database.connection() as conn:                      # what a row written by codec 2 looks like
            conn.execute(f"UPDATE {database.table('runtime_sessions')} SET snapshot_version=2 WHERE session_key=%s",
                         (drv._key(record),))
        refused(worker, session, epoch, record, database)


def test_the_retention_bound_is_stored_and_changes_what_an_empty_read_says(database, ring, monkeypatch):
    monkeypatch.setattr(RuntimeState, "_content_limit", lambda self: 3)
    a, b = Worker(database, content=True, keys=ring), Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(a, session, result="\n".join(f"line QX-LIM-{2000 + i}" for i in range(10)))
    state = stored_state(database, record)
    assert len(state._result_tokens) == 3 and state._content_truncated_at == 0
    none, _ = b.pre(session=session, call="c2", epoch=epoch, **draft("about QX-LIM-9999"))
    v = view(none)
    assert (v["recurrences"]["state"], v["recurrences"]["value"]) == ("NO_EVIDENCE", None)
    assert "retention bound of 3 digests at call 0" in v["recurrences"]["why"]
    b.result(none, None, "NOT_EXECUTED")
    kept = None
    for i in range(10):                                           # whichever three were kept still match
        probe, _ = a.pre(session=session, call=f"p{i}", epoch=epoch, **draft(f"about QX-LIM-{2000 + i}"))
        if view(probe)["recurrences"]["state"] == "OBSERVED":
            kept = rows(view(probe))
        a.result(probe, None, "NOT_EXECUTED")
    assert kept == [("body", 0, "get_gmail_message_content", 11)]


# ------------------------------------------------------------------ the administrator mapping is stored and restored

def test_a_mapped_level_is_kept_across_workers_and_is_per_company(database, ring):
    from profiler import trusted_sensitivity as ts
    doc = json.loads((ROOT / "tests" / "fixtures" / "results" / "notion_fetch_database_pages_synthetic_20261130.json").read_text("utf-8"))
    page_k, k_id = doc["pages"]["K"], "427723f2a4a481108790d55c553b9d54"
    mapped = ts.validate({"format": ts.FORMAT, "version": "map-1", "company_id": OWNER["company_id"], "entries": [
        {"id": "plans-db", "scope": "data_source", "notion_id": doc["_provenance"]["ids"]["data_source"], "level": "RESTRICTED"}]},
        default_config().taxonomy)
    a = Worker(database, content=True, keys=ring, trusted_sensitivity=mapped)
    b = Worker(database, content=True, keys=ring)                 # another worker, started WITHOUT the mapping file
    floor = {"category": "BUSINESS", "level": "RESTRICTED", "state": "ASSUMED", "source": "ADMIN_MAPPING/map-1/plans-db"}
    fetch = dict(server=drv.NOTION, tool="notion-fetch", arguments={"id": k_id})
    hermes_k = json.dumps({"result": page_k}, ensure_ascii=False)

    session = sid()
    first, _ = a.pre(session=session, call="c1", **fetch)
    assert first.status == "PEI_READY", first.failure
    b.result(first, hermes_k)                                     # settled by the worker that holds no mapping: the SESSION carries it
    nxt, _ = b.pre(session=session, call="c2", epoch=a.epoch(first), **fetch)
    v = view(nxt)
    assert v["trajectory"][0]["returned_sensitivity"] == [floor]
    stored = session_row(database, first)["payload"]["evaluator"]["gateway"]["trusted_sensitivity"]
    assert decode(stored)["version"] == "map-1"
    # the plan number of that page links onward like any other token
    b.result(nxt, hermes_k)
    assert stored_state(database, first)._result_tokens

    other = {**OWNER, "company_id": "other-company"}
    session = sid()
    first, _ = a.pre(session=session, call="c1", owner=other, **fetch)
    a.result(first, hermes_k)
    nxt, _ = a.pre(session=session, call="c2", owner=other, epoch=a.epoch(first), **fetch)
    assert view(nxt)["trajectory"][0]["returned_sensitivity"] == []


# ------------------------------------------------------------------ nothing leaks (19)

def test_no_text_or_key_in_logs_receipts_or_the_database(database, ring, caplog):
    caplog.set_level(logging.DEBUG)
    w = Worker(database, content=True, keys=ring)
    session = sid()
    record, epoch = settle_read(w, session)
    nxt, _ = w.pre(session=session, call="c2", epoch=epoch, **draft("no token in this one"))
    row = session_row(database, record)
    session_secret = ring.session_key(row["payload"]["content_evidence"], drv._key(record), row["generation"])
    receipts = json.dumps([build_receipt(w.store.get(r.evaluation_id), None) for r in (record, nxt)], ensure_ascii=False)
    for forbidden in (S1.hex(), session_secret.hex(), CANARY, TOKEN):
        assert forbidden not in caplog.text and forbidden not in receipts, forbidden
    for forbidden in (S1.hex(), session_secret.hex()):
        assert not stored_anywhere(database, forbidden)
    assert stored_anywhere(database, ring.active_id)              # the id is meant to be stored; it is not a secret


# ------------------------------------------------------------------ PROCESS: restart and independent workers (7-12)

def process(env_file, database, tmp_path, name, *, content=True, key_env=None, steps):
    config = {"env_file": env_file, "schema": database.schema, "content": content, "key_env": key_env or {}, "steps": steps}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ARSF_CONTENT")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "pg_content_driver.py"), str(path)],
                          capture_output=True, text=True, timeout=300, env=env, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr[-2000:]
    for forbidden in (S1.hex(), S2.hex(), CANARY):
        assert forbidden not in proc.stdout and forbidden not in proc.stderr
    return json.loads([l for l in proc.stdout.splitlines() if l.startswith("RESULT ")][-1][7:])


def test_process_a_settles_and_exits_process_b_restores_and_links(env_file, database, tmp_path):
    session, key_env = sid(), {"ARSF_CONTENT_KEY_SECRET": S1.hex(), "ARSF_CONTENT_KEY_LABEL": "k1"}
    a = process(env_file, database, tmp_path, "a", key_env=key_env, steps=[
        {"op": "pre", "session": session, "call": "c1", **read()},
        {"op": "result", "session": session, "call": "c1", "result": mail(TOKEN)}])
    assert a["steps"][0]["status"] == "PEI_READY" and a["steps"][1]["ack"]["status"] == "RESULT_RECORDED"
    epoch = a["steps"][0]["epoch"]
    follow = [{"op": "pre", "session": session, "call": "c2", "epoch": epoch, **draft(f"about {TOKEN}", subject=f"[{TOKEN}]")}]
    b = process(env_file, database, tmp_path, "b", key_env=key_env, steps=follow)
    assert b["pid"] != a["pid"] != os.getpid()
    step = b["steps"][0]
    assert step["status"] == "PEI_READY" and step["recurrences"]["state"] == "OBSERVED"
    assert [(r["parameter"], r["from_index"], r["from_tool"]) for r in step["recurrences"]["value"]] == \
        [("body", 0, "get_gmail_message_content"), ("subject", 0, "get_gmail_message_content")]
    assert step["trajectory"][0]["returned_sensitivity"][0]["level"] == "CONFIDENTIAL"
    # the same follow-up in processes that hold another key, no key, or the channel off
    wrong = process(env_file, database, tmp_path, "wrong", key_env={"ARSF_CONTENT_KEY_SECRET": S2.hex(), "ARSF_CONTENT_KEY_LABEL": "k1"},
                    steps=[{**follow[0], "call": "c3"}])
    assert (wrong["steps"][0]["status"], wrong["steps"][0]["failure"]) == ("FAILED", UNSUPPORTED) and "recurrences" not in wrong["steps"][0]
    missing = process(env_file, database, tmp_path, "missing", key_env={}, steps=[{**follow[0], "call": "c4"}])
    assert "requires a content key" in missing["engine_error"]
    off = process(env_file, database, tmp_path, "off", content=False, steps=[{**follow[0], "call": "c5"}])
    assert (off["steps"][0]["status"], off["steps"][0]["failure"]) == ("FAILED", UNSUPPORTED)
    bad = process(env_file, database, tmp_path, "bad", key_env={"ARSF_CONTENT_KEY_SECRET": "abc"}, steps=[])
    assert "steps" not in bad and "hex" in bad["engine_error"]


def test_two_processes_take_turns_on_one_session(env_file, database, tmp_path):
    session = sid()
    key_file = tmp_path / "keys.json"
    key_file.write_text(json.dumps({"active": "k1", "keys": {"k1": S1.hex()}}), encoding="utf-8")
    key_file.chmod(0o600)
    key_env = {"ARSF_CONTENT_KEY_FILE": str(key_file)}
    one = process(env_file, database, tmp_path, "p1", key_env=key_env, steps=[{"op": "pre", "session": session, "call": "c1", **read("m-1")}])
    epoch, e1 = one["steps"][0]["epoch"], one["steps"][0]["evaluation_id"]
    two = process(env_file, database, tmp_path, "p2", key_env=key_env, steps=[
        {"op": "result", "evaluation_id": e1, "session": session, "call": "-", "result": mail(TOKEN)},
        {"op": "pre", "session": session, "call": "c2", "epoch": epoch, **read("m-2")}])
    assert two["steps"][0]["ack"]["call_index"] == 0
    e2 = two["steps"][1]["evaluation_id"]
    three = process(env_file, database, tmp_path, "p3", key_env=key_env, steps=[
        {"op": "result", "evaluation_id": e2, "session": session, "call": "-", "result": mail(TOKEN2, message_id="m-2")},
        {"op": "pre", "session": session, "call": "c3", "epoch": epoch, **draft(f"{TOKEN} and {TOKEN2}")}])
    four = process(env_file, database, tmp_path, "p4", key_env=key_env, steps=[
        {"op": "pre", "session": session, "call": "c3", "epoch": epoch, **draft(f"{TOKEN} and {TOKEN2}")}])   # the same PRE, replayed elsewhere
    assert len({one["pid"], two["pid"], three["pid"], four["pid"]}) == 4
    found = three["steps"][1]["recurrences"]["value"]
    assert sorted((r["from_index"], r["from_tool"]) for r in found) == [(0, "get_gmail_message_content"), (1, "get_gmail_message_content")]
    assert four["steps"][0]["recurrences"]["value"] == found and four["steps"][0]["evaluation_id"] == three["steps"][1]["evaluation_id"]
