"""Catalogue 1.1 supply: a shared-cache entry close to the end of its usable
lifetime must not be handed to an evaluation that will only be checked later
(2026-11-23, PROFILE_EXPIRED availability defect).

Observed (soak and TS-022): the supplier reused a cached accepted catalogue
with 0.02-1.6 s of usable lifetime left, wrote that instant into the record's
`supply_valid_until`, and the evaluation-time currency check in
`EvaluationEngine.on_profile_ready` (0.85-2.4 s later) refused it with
PROFILE_EXPIRED -- a normal request blocked, fail-closed.

Everything runs through the real app, store, CatalogueSupplier and engine
against the in-process mock 1.1 Profile Server of test_runtime_api_catalogue_v11.
Time is a controlled wall clock shared by the supplier (`clock=`) and the
engine's currency check (`runtime_api.engine._wall_now`); the gap between
supply and evaluation is injected where it happens in production (between
PROFILE_READY and the P2 hand-off). No real waiting.

The defect tests (marked DEFECT below) fail on the code before the fix with
PROFILE_EXPIRED; the SAFETY tests pass before and after (the final currency
check and the pinning rules are unchanged).
"""

from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timezone

import pytest

import runtime_api.catalogue_supply as cs
import runtime_api.engine as engine_module
from runtime_api import EvaluationEngine, EvaluationStore, create_app
from runtime_api.catalogue_supply import CatalogueSupplier

from fastapi.testclient import TestClient
from test_runtime_api_catalogue_v11 import (  # noqa: F401 (fixtures)
    ME, PEI_TOKEN, RESULT_TOKEN, SEARCH_RESULT, H11, Mock11, catalogues, cid, cores, extra_corpus,
    no_local_classification, search, tools)
import catalogue_v11_synthetic as syn

TTL = 300.0
#: The margin under test: the module default after the fix; the code before
#: the fix has none (0 = reuse until the last instant).
MARGIN = getattr(cs, "DEFAULT_CATALOGUE_REUSE_MARGIN_SECONDS", 30.0)
#: Supply -> evaluation-check gap observed in the failures (0.85-2.4 s): 2 s.
GAP = 2.0


class Clock:
    """Controlled wall clock (epoch seconds), starting at the real time so the
    profile `expires_at` values the mock serves stay meaningful to the
    catalogue acceptance check (which uses the real time)."""
    def __init__(self):
        self.t = time.time()
        self._lock = threading.Lock()

    def __call__(self):
        with self._lock:
            return self.t

    def advance(self, seconds):
        with self._lock:
            self.t += seconds


class HX(H11):
    """H11 with a controlled clock and an injectable supply -> evaluation gap."""
    def __init__(self, url, clock, *, catalogue_ttl=TTL, timeout=10.0, **supplier_kw):
        self.clock = clock
        self.store, self.engine = EvaluationStore(), EvaluationEngine()
        self.supplier = CatalogueSupplier(url, timeout=timeout, synchronous=True,
                                          catalogue_ttl=catalogue_ttl, clock=clock, **supplier_kw)
        self.client = TestClient(create_app(self.store, supplier=self.supplier, engine=self.engine,
                                            pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN),
                                 raise_server_exceptions=True)
        self.gap = 0.0
        hand_off = self.supplier.on_profile_ready

        def delayed(store, evaluation_id):
            clock.advance(self.gap)      # PROFILE_READY ... queue/lock wait ... P2 check
            return hand_off(store, evaluation_id)
        self.supplier.on_profile_ready = delayed


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(engine_module, "_wall_now", c)
    return c


def failure(h, body):
    return h.status(body["evaluation_id"]).get("failure")


def supply(h, body):
    return h.status(body["evaluation_id"]).get("profile_supply") or {}


def with_expiry(catalogues, alias, expires_epoch):
    """A copy of the synthetic catalogues whose profiles carry `expires_at`."""
    cats = copy.deepcopy(catalogues)
    iso = datetime.fromtimestamp(expires_epoch, timezone.utc).isoformat().replace("+00:00", "Z")
    for entry in cats[alias]["p8"]["profiles"]:
        entry["profile"]["expires_at"] = iso
    return cats


# ------------------------------------------------------------- scenario 1

def test_s1_ample_lifetime_reuses_the_cached_catalogue(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s1-a").json()["status"] == "PEI_READY"
        clock.advance(100)                      # 200 s of usable lifetime left
        h.gap = GAP
        body = search(h, "s1-b").json()
        assert body["status"] == "PEI_READY"
        assert supply(h, body).get("reused") is True
        assert srv.counts["p8"] == {"cat-SYN-A": 1}


# ------------------------------------------------------------- scenario 2 (DEFECT)

def test_s2_DEFECT_an_entry_about_to_expire_is_not_handed_to_a_later_evaluation(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s2-a").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)                # 1 s left in the cache entry
        h.gap = GAP                             # the evaluation is checked 2 s later
        body = search(h, "s2-b").json()
        assert failure(h, body) is None, failure(h, body)
        assert body["status"] == "PEI_READY"
        # It was re-supplied from the server, not reused.
        assert "reused" not in supply(h, body)
        assert srv.counts["p8"] == {"cat-SYN-A": 2}


# ------------------------------------------------------------- scenario 3

def test_s3_an_expired_entry_is_never_used(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s3-a").json()["status"] == "PEI_READY"
        clock.advance(TTL + 1.0)
        h.gap = GAP
        body = search(h, "s3-b").json()
        assert body["status"] == "PEI_READY"
        assert "reused" not in supply(h, body)
        assert srv.counts["p8"] == {"cat-SYN-A": 2}


# ------------------------------------------------------------- scenario 4 (DEFECT + no extension)

def test_s4_DEFECT_a_fresh_answer_close_to_the_server_expiry_is_used_once_never_extended(catalogues, clock):
    """The server's profiles expire at t0+305 s. At t0+299 the cache entry
    (capped at t0+300 by the TTL) has 1 s left: one re-supply returns the SAME
    server expiry (6 s left). It is used as served -- the record's
    supply_valid_until is the server's expiry, not a new 300 s -- and the
    evaluation 2 s later succeeds."""
    expires = clock() + 305.0
    with Mock11(with_expiry(catalogues, "cat-SYN-A", expires)) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s4-a").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)
        h.gap = GAP
        valid_until_seen = []
        complete = h.store.complete_profile_supply

        def spy(*a, **kw):
            valid_until_seen.append(kw.get("valid_until"))
            return complete(*a, **kw)
        h.store.complete_profile_supply = spy
        body = search(h, "s4-b").json()
        assert failure(h, body) is None, failure(h, body)
        assert body["status"] == "PEI_READY"
        assert srv.counts["p8"] == {"cat-SYN-A": 2}            # exactly one re-supply
        assert valid_until_seen == [pytest.approx(expires, abs=1e-3)]   # the server's expiry, not extended


def test_s4_SAFETY_an_evaluation_after_the_server_expiry_is_still_refused(catalogues, clock):
    expires = clock() + 305.0
    with Mock11(with_expiry(catalogues, "cat-SYN-A", expires)) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s4s-a").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)
        h.gap = 8.0                             # checked at t0+307 > server expiry t0+305
        body = search(h, "s4s-b").json()
        assert failure(h, body) == {"code": "PROFILE_EXPIRED", "retryable": True}
        assert h.status(body["evaluation_id"])["status"] == "FAILED"


# ------------------------------------------------------------- scenario 5 (DEFECT + bounded re-supply)

def test_s5_DEFECT_repeated_identical_short_answers_complete_without_a_refetch_per_request(catalogues, clock):
    """After the re-supply in scenario 4 the server keeps answering with the same
    near expiry. Following requests inside that window complete, and they do
    not each trigger another catalogue fetch (the answer cannot get fresher)."""
    expires = clock() + 320.0
    with Mock11(with_expiry(catalogues, "cat-SYN-A", expires)) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s5-0").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)                # cache 1 s left, server expiry 21 s left
        h.gap = GAP
        results = []
        for i in range(1, 5):
            body = search(h, f"s5-{i}").json()
            results.append((body["status"], failure(h, body)))
            clock.advance(1.0)
        assert results == [("PEI_READY", None)] * 4
        assert srv.counts["p8"] == {"cat-SYN-A": 2}            # one re-supply for the window, not four


# ------------------------------------------------------------- scenario 6

def test_s6_SAFETY_a_delay_longer_than_the_remaining_lifetime_is_still_refused(catalogues, clock):
    """Reuse is judged at supply time; a later delay that outlasts the lifetime
    the record carries is still caught by the unchanged evaluation-time check."""
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s6-a").json()["status"] == "PEI_READY"
        clock.advance(TTL - 2 * MARGIN)         # 2x margin left: reused
        h.gap = 2 * MARGIN + 1.0                # but the evaluation waits longer than that
        body = search(h, "s6-b").json()
        assert supply(h, body).get("reused") is True
        assert failure(h, body) == {"code": "PROFILE_EXPIRED", "retryable": True}


def test_s6_a_slow_re_supply_counts_its_lifetime_from_when_it_was_sent(catalogues, clock):
    """The re-supply itself takes 5 s (slow P8). The new lifetime counts from
    when that fetch was SENT (conservative: the TTL bounds how long a server
    reissue can go unnoticed), and the request completes."""
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "s6b-a").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)

        def slow(alias):
            clock.advance(5.0)
            return 200, srv.catalogues[alias]["p8"]
        srv.p8_override = slow
        h.gap = GAP
        sent = clock()
        seen = []
        complete = h.store.complete_profile_supply
        h.store.complete_profile_supply = lambda *a, **kw: (seen.append(kw.get("valid_until")), complete(*a, **kw))[1]
        body = search(h, "s6b-b").json()
        assert body["status"] == "PEI_READY"
        assert srv.counts["p8"] == {"cat-SYN-A": 2}
        assert seen == [pytest.approx(sent + TTL, abs=1e-3)]


# =========================== behaviour of the fix (new; most fail before it) ===========================

def _fresh_then(h, clock, left, session):
    """Fetch once, then move the clock so that `left` seconds of the cache
    entry's lifetime remain, and run one more PRE with no gap."""
    assert search(h, session + "-0").json()["status"] == "PEI_READY"
    clock.advance(TTL - left)
    return search(h, session + "-1").json()


@pytest.mark.parametrize("left, refreshed", [(MARGIN + 0.5, False), (MARGIN, False), (MARGIN - 0.5, True)])
def test_margin_boundary_above_equal_below(catalogues, clock, left, refreshed):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        body = _fresh_then(h, clock, left, f"b{left}")
        assert body["status"] == "PEI_READY"
        assert srv.counts["p8"] == {"cat-SYN-A": 2 if refreshed else 1}
        assert (supply(h, body).get("reused") is True) is (not refreshed)


def test_margin_zero_restores_the_old_reuse_to_the_last_instant(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock, reuse_margin=0)
        assert search(h, "z-0").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)
        h.gap = GAP
        body = search(h, "z-1").json()
        assert failure(h, body) == {"code": "PROFILE_EXPIRED", "retryable": True}   # the documented opt-out


def test_a_short_ttl_caps_the_margin_at_half_the_ttl(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock, catalogue_ttl=20.0)     # margin 30 > TTL: effective 10
        assert h.supplier._margin() == 10.0
        assert search(h, "t-0").json()["status"] == "PEI_READY"
        clock.advance(9.0)                            # 11 s left >= 10: reused
        assert supply(h, search(h, "t-1").json()).get("reused") is True
        clock.advance(2.0)                            # 9 s left < 10: refreshed
        assert "reused" not in supply(h, search(h, "t-2").json())
        assert srv.counts["p8"] == {"cat-SYN-A": 2}


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "30"])
def test_an_invalid_margin_is_refused(value):
    with pytest.raises(ValueError, match="reuse_margin"):
        CatalogueSupplier("http://127.0.0.1:9", reuse_margin=value)


@pytest.mark.parametrize("raw", ["abc", "-5", "nan", "inf"])
def test_an_invalid_margin_in_the_environment_names_the_variable_not_the_value(raw):
    with pytest.raises(ValueError) as e:
        cs.reuse_margin_from_environment({cs.ENV_REUSE_MARGIN: raw})
    assert cs.ENV_REUSE_MARGIN in str(e.value) and raw not in str(e.value).replace(cs.ENV_REUSE_MARGIN, "")


def test_the_environment_sets_the_margin(catalogues):
    sup = cs.supplier_from_environment({"ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:9",
                                        cs.ENV_REUSE_MARGIN: "12.5"})
    assert sup.reuse_margin == 12.5
    assert cs.supplier_from_environment({"ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:9"}).reuse_margin == MARGIN


def _cold_failure(catalogues, clock, override):
    """The failure a request gets when NOTHING is cached and P8 answers `override`."""
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock, timeout=1.0)
        srv.p8_override = override
        return failure(h, search(h, "cold").json())


@pytest.mark.parametrize("override", [
    lambda alias: (503, {"error": {"code": "UNAVAILABLE", "message": "x", "retryable": True}}),
    lambda alias: (428, {"request_id": None, "status": "METADATA_REQUIRED",
                         "error": {"code": "METADATA_REQUIRED", "message": "x", "retryable": True}}),
    lambda alias: (time.sleep(1.5), (200, {}))[1],                      # P8 slower than the timeout
], ids=["503", "428", "timeout"])
def test_a_failed_refresh_fails_like_any_fetch_and_never_falls_back_to_the_short_entry(catalogues, clock, override):
    expected = _cold_failure(catalogues, clock, override)
    assert expected is not None
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock, timeout=1.0)
        assert search(h, "f-0").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)                                       # short, still valid
        srv.p8_override = override
        body = search(h, "f-1").json()
        assert failure(h, body) == expected                            # no quiet use of the short entry
        assert h.status(body["evaluation_id"])["status"] == "FAILED"


def test_a_refresh_with_malformed_expiry_fails_like_any_fetch(catalogues, clock):
    bad = copy.deepcopy(catalogues)
    for entry in bad["cat-SYN-A"]["p8"]["profiles"]:
        entry["profile"]["expires_at"] = "not-a-time"
    override = lambda alias: (200, bad[alias]["p8"])   # noqa: E731
    expected = _cold_failure(catalogues, clock, override)
    assert expected == {"code": "PROFILE_RESPONSE_INVALID", "retryable": False}
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        assert search(h, "m-0").json()["status"] == "PEI_READY"
        clock.advance(TTL - 1.0)
        srv.p8_override = override
        assert failure(h, search(h, "m-1").json()) == expected


def test_a_refresh_never_moves_an_existing_session_to_another_catalogue(catalogues, clock):
    """ACTIVE moved to B while the session's cache entry for A ran short: the
    next PRE of that session is refused SESSION_CATALOGUE_CHANGED exactly as
    without a refresh; its S(t) and pin are untouched."""
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        first = search(h, "p-s").json()
        assert first["status"] == "PEI_READY"
        assert h.result(first["evaluation_id"], "p-s", "c1", "EXECUTED", SEARCH_RESULT).status_code == 200
        index = h.engine._get_session("p-s").evaluator.session.index
        clock.advance(TTL - 1.0)
        srv.active_id = "cat-SYN-B"
        body = h.pre("p-s", "c2", "get_drive_file_content", {"file_id": "file-SYN-1", "user_google_email": ME}).json()
        assert failure(h, body) == {"code": "SESSION_CATALOGUE_CHANGED", "retryable": False}
        state = h.engine._get_session("p-s")
        assert state.evaluator.session.index == index
        assert state.catalogue_key[3] == cid(catalogues, "cat-SYN-A")


def test_a_session_continues_across_a_refresh_of_the_same_catalogue(catalogues, clock):
    with Mock11(catalogues) as srv:
        h = HX(srv.url, clock)
        first = search(h, "r-s").json()
        assert h.result(first["evaluation_id"], "r-s", "c1", "EXECUTED", SEARCH_RESULT).status_code == 200
        key_before = h.engine._get_session("r-s").catalogue_key
        clock.advance(TTL - 1.0)
        h.gap = GAP
        second = h.pre("r-s", "c2", "get_drive_file_content", {"file_id": "file-SYN-1", "user_google_email": ME}).json()
        assert second["status"] == "PEI_READY", failure(h, second)
        assert srv.counts["p8"] == {"cat-SYN-A": 2}
        ack = h.result(second["evaluation_id"], "r-s", "c2", "EXECUTED", "file body")
        assert ack.status_code == 200 and ack.json()["next_state_index"] == 2
        assert h.engine._get_session("r-s").catalogue_key == key_before   # same pin, not rebuilt


# ----------------------------------------------- supplier level: keys and concurrency

@pytest.fixture
def accepted(catalogues):
    """One real AcceptedCatalogue (through the real acceptance code) and its ACTIVE."""
    from capability_supply.catalogue_v11 import accept_active, fetch_accepted_catalogue, get_active
    with Mock11(catalogues) as srv:
        active = accept_active(get_active(srv.url, mcp_server_id=syn.SERVER_ID, tool_origin="MCP"),
                               mcp_server_id=syn.SERVER_ID, tool_origin="MCP")
        return active, fetch_accepted_catalogue(srv.url, active, mcp_server_id=syn.SERVER_ID, tool_origin="MCP")


class Fetcher:
    """Stands in for the P8 fetch (cs.fetch_accepted_catalogue) with a real delay."""
    def __init__(self, catalogue, delay=0.3, fail_first=0):
        self.catalogue, self.delay, self.fail_first = catalogue, delay, fail_first
        self.calls, self.lock = 0, threading.Lock()

    def __call__(self, *a, **kw):
        with self.lock:
            self.calls += 1
            n = self.calls
        time.sleep(self.delay)
        if n <= self.fail_first:
            from capability_supply.errors import ServerUnavailable
            raise ServerUnavailable("injected")
        return self.catalogue


def _short_entry(sup, owner, active, accepted_catalogue, clock, left=1.0):
    sup._store(owner, accepted_catalogue, clock() + TTL, "MCP")
    clock.advance(TTL - left)


def _race(sup, owner, active, n):
    out, errors = [], []
    barrier = threading.Barrier(n)

    def one():
        barrier.wait(5)
        try:
            out.append(sup._catalogue_for(owner, active, syn.SERVER_ID, "MCP", {})[2])
        except Exception as exc:  # noqa: BLE001 - asserted below
            errors.append(type(exc).__name__)
    threads = [threading.Thread(target=one) for _ in range(n)]
    [t.start() for t in threads]; [t.join(30) for t in threads]
    return sorted(out), errors


def test_concurrent_requests_for_one_short_key_fetch_once(accepted, clock, monkeypatch):
    active, cat = accepted
    fetch = Fetcher(cat)
    monkeypatch.setattr(cs, "fetch_accepted_catalogue", fetch)
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock)
    owner = (("c", "u", "d"), syn.SERVER_ID)
    _short_entry(sup, owner, active, cat, clock)
    how, errors = _race(sup, owner, active, 8)
    assert errors == [] and fetch.calls == 1
    assert how == ["cache"] * 7 + ["refresh"]
    assert sup._fetch_gates == {}                       # gate released and removed


def test_different_keys_refresh_in_parallel(accepted, clock, monkeypatch):
    active, cat = accepted
    fetch = Fetcher(cat, delay=0.5)
    monkeypatch.setattr(cs, "fetch_accepted_catalogue", fetch)
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock)
    owners = [((f"c{i}", "u", "d"), syn.SERVER_ID) for i in range(4)]
    for o in owners:
        sup._store(o, cat, clock() + TTL, "MCP")
    clock.advance(TTL - 1.0)
    t0 = time.monotonic()
    threads = [threading.Thread(target=sup._catalogue_for, args=(o, active, syn.SERVER_ID, "MCP", {})) for o in owners]
    [t.start() for t in threads]; [t.join(30) for t in threads]
    assert fetch.calls == 4
    assert time.monotonic() - t0 < 1.5                  # not serialised behind one another (4 x 0.5 s)


def test_a_failed_leader_releases_the_gate_and_one_waiter_fetches(accepted, clock, monkeypatch):
    active, cat = accepted
    fetch = Fetcher(cat, delay=0.3, fail_first=1)
    monkeypatch.setattr(cs, "fetch_accepted_catalogue", fetch)
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock)
    owner = (("c", "u", "d"), syn.SERVER_ID)
    _short_entry(sup, owner, active, cat, clock)
    how, errors = _race(sup, owner, active, 5)
    assert errors == ["ServerUnavailable"]              # the leader's own failure, reported as such
    assert fetch.calls == 2 and how == ["cache"] * 3 + ["refresh"]
    assert sup._fetch_gates == {}


def test_a_waiter_never_waits_longer_than_the_server_timeout(accepted, clock, monkeypatch):
    active, cat = accepted
    fetch = Fetcher(cat, delay=1.5)
    monkeypatch.setattr(cs, "fetch_accepted_catalogue", fetch)
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock, timeout=0.5)
    owner = (("c", "u", "d"), syn.SERVER_ID)
    _short_entry(sup, owner, active, cat, clock)
    leader = threading.Thread(target=sup._catalogue_for, args=(owner, active, syn.SERVER_ID, "MCP", {}))
    leader.start(); time.sleep(0.1)
    t0 = time.monotonic()
    how = sup._catalogue_for(owner, active, syn.SERVER_ID, "MCP", {})[2]
    waited = time.monotonic() - t0
    leader.join(10)
    assert how == "refresh" and fetch.calls == 2
    assert sup.supply_stats["gate_timeouts"] == 1
    assert waited < 0.5 + 1.5 + 0.5                     # gate timeout + its own fetch, bounded
    assert sup._fetch_gates == {}


def test_a_fetch_sent_earlier_never_replaces_a_longer_lived_entry(accepted, clock):
    active, cat = accepted
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock)
    owner = (("c", "u", "d"), syn.SERVER_ID)
    newer = clock() + TTL
    sup._store(owner, cat, newer, "MCP")
    sup._store(owner, cat, newer - 5.0, "MCP")          # sent 5 s earlier, finished later
    assert sup._entry(owner, active, "MCP")["valid_until"] == newer


def test_refreshing_one_owner_or_origin_leaves_the_others_untouched(accepted, clock, monkeypatch):
    active, cat = accepted
    monkeypatch.setattr(cs, "fetch_accepted_catalogue", Fetcher(cat, delay=0))
    sup = CatalogueSupplier("http://127.0.0.1:9", clock=clock)
    a, b = (("c1", "u1", "d1"), syn.SERVER_ID), (("c2", "u2", "d2"), syn.SERVER_ID)
    sup._store(a, cat, clock() + TTL, "MCP")
    clock.advance(10)
    sup._store(b, cat, clock() + TTL, "MCP")
    b_before = sup._entry(b, active, "MCP")
    clock.advance(TTL - 10 - 1.0)                       # a: 1 s left (refresh), b: 11 s left (also short)
    assert sup._catalogue_for(a, active, syn.SERVER_ID, "MCP", {})[2] == "refresh"
    assert sup._entry(b, active, "MCP") == b_before     # b's entry and lifetime unchanged by a's refresh
    assert sup._key(a, "x", "MCP") != sup._key(b, "x", "MCP") != sup._key(b, "x", "BUILTIN")
