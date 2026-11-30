"""The content-evidence key as a separable part of RuntimeState (2026-11-30).

A durable Runtime stores a trajectory without its key and hands the key back on restore. In
between, a state whose channel is ON and whose key is not attached must not answer anything:
not "off", not "nothing recurred". The retention bound is pinned here too, in memory mode.
"""
from __future__ import annotations

import pytest

from profiler.loader import default_config
from profiler.result import read_result
from runtime.state import EXECUTED, CallRecord, ContentKeyDetached, RuntimeState

KEY = bytes(range(32))


@pytest.fixture(scope="module")
def cfg():
    return default_config()


def state(cfg, on=True):
    return RuntimeState(data_source="SYNTHETIC", taxonomy=cfg.taxonomy, content_evidence=on)


def settle(s, cfg, text, arguments=None):
    result = read_result(text, cfg, arguments or {}, content_key=s.content_key)
    s.note_arguments(arguments or {}, cfg)
    s.advance(CallRecord(index=s.index, tool="t", server="srv", observation={"observed": {}},
                         result=result, execution=EXECUTED))


def test_off_has_no_key_and_refuses_one(cfg):
    s = state(cfg, on=False)
    assert s.content_key is None and s.detach_content_key() is None
    assert s.recurrences({"body": "INV-88214"}, cfg) == [] and s._recurrences_field([]).state == "NO_EVIDENCE"
    with pytest.raises(ValueError, match="off"):
        s.adopt_content_key(KEY)


def test_a_detached_key_stops_every_read_instead_of_answering(cfg):
    s = state(cfg)
    settle(s, cfg, "ref INV-88214 open")
    assert [r["parameter"] for r in s.recurrences({"body": "INV-88214"}, cfg)] == ["body"]
    key = s.detach_content_key()
    assert isinstance(key, bytes) and len(key) == 32 and s._content_key is None and s._content_enabled
    for read in (lambda: s.content_key, lambda: s.recurrences({"body": "INV-88214"}, cfg),
                 lambda: s.note_arguments({"body": "x"}, cfg), lambda: s._recurrences_field([])):
        with pytest.raises(ContentKeyDetached):
            read()
    s.adopt_content_key(key)                                    # the same key back: the digests match again
    assert [r["parameter"] for r in s.recurrences({"body": "INV-88214"}, cfg)] == ["body"]


def test_adopting_a_key_is_only_sound_before_anything_was_digested(cfg):
    fresh = state(cfg)
    fresh.adopt_content_key(KEY)                                 # a new trajectory: the random key is replaced
    assert fresh.content_key == KEY
    used = state(cfg)
    settle(used, cfg, "ref INV-88214 open")
    with pytest.raises(ValueError, match="another content key"):
        used.adopt_content_key(KEY)
    for bad in (b"short", "0" * 32, None):
        with pytest.raises(ValueError):
            state(cfg).adopt_content_key(bad)


def test_the_same_key_gives_the_same_digests_in_another_object(cfg):
    a, b = state(cfg), state(cfg)
    a.adopt_content_key(KEY)
    b.adopt_content_key(KEY)
    settle(a, cfg, "ref INV-88214 open")
    settle(b, cfg, "ref INV-88214 open")
    assert set(a._result_tokens) == set(b._result_tokens) != set()
    c = state(cfg)                                               # its own random key
    settle(c, cfg, "ref INV-88214 open")
    assert not set(c._result_tokens) & set(a._result_tokens)


def test_the_retention_bound(cfg, monkeypatch):
    assert state(cfg)._content_limit() == cfg.taxonomy["runtime"]["content_evidence"]["retention"]["max_digests"] == 20000
    monkeypatch.setattr(RuntimeState, "_content_limit", lambda self: 4)
    s = state(cfg)
    settle(s, cfg, "a INV-00001 b INV-00002 c INV-00003")
    assert s._content_truncated_at is None and len(s._result_tokens) == 3
    assert s._recurrences_field([]).state == "OBSERVED"
    settle(s, cfg, "d INV-00004 e INV-00005 f INV-00006")
    assert len(s._result_tokens) == 4 and s._content_truncated_at == 1
    settle(s, cfg, "g INV-00007")
    assert len(s._result_tokens) == 4 and s._content_truncated_at == 1          # the FIRST call that lost digests
    empty = s._recurrences_field([])
    assert (empty.state, empty.value) == ("NO_EVIDENCE", None) and "retention bound of 4 digests at call 1" in empty.why
    rows = s.recurrences({"body": "INV-00001"}, cfg)
    assert len(rows) == 1 and s._recurrences_field(rows).state == "OBSERVED"    # what WAS kept is still evidence
    # a digest already held does not count against the bound again
    settle(s, cfg, "again INV-00001")
    assert len(s._result_tokens) == 4

    t = state(cfg)                                               # the earlier-argument set is bounded the same way
    settle(t, cfg, "x", {"body": "INV-10001 INV-10002 INV-10003 INV-10004 INV-10005"})
    assert len(t._argument_tokens) == 4 and t._content_truncated_at == 0
