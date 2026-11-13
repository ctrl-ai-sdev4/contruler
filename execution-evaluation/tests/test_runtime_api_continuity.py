"""Session continuity across restarts (2026-11-05, restart protection).

The engine's session state is process memory. Before this change, a PRE for a
session whose state was lost (server restarted) was evaluated at a fresh S(0).
Now every PRE declares `context.continuity` -- `{"session_start": true}` or
`{"state_epoch": E}` -- and the engine refuses, BEFORE any PEI / Decision, a
declaration that contradicts the state it holds (engine.py SESSION CONTINUITY).

Pinned here (TestClient, synthetic 1.1 catalogue mock, synthetic ALLOW source;
the real process restart is exercised by the kit's restart_harness.py):
  * the epoch is drawn per registry object: a new engine is a new generation,
    never the PID or the clock, and no API clears sessions while keeping it;
  * a session start is received with the epoch; the next PRE with that epoch
    continues at S(1); a second start for a live session is refused
    (SESSION_CONTINUITY_REQUIRED) and leaves the session untouched;
  * an epoch the server never issued, the old generation's epoch, and the
    current epoch for a never-started session are refused
    (SESSION_CONTINUITY_LOST); nothing is created, evaluated or decided;
  * the refusal is taken again under the session lock (a stale receipt-time
    check cannot let a session start through);
  * a callback for a pre-restart evaluation finds nothing and creates nothing;
  * WITHOUT the persistent registry a forgotten session cannot be told from
    a new one (documented gap, asserted as such); WITH it, the session start
    is refused and a brand-new session still works; a registry that cannot be
    appended refuses the session (SESSION_REGISTRY_UNAVAILABLE), a malformed
    registry stops start-up; /readyz reports ENABLED / DISABLED.
"""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from runtime_api import EvaluationStore, create_app
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.control import ControlCoordinator, SyntheticDecisionSource
from runtime_api.engine import (SESSION_CONTINUITY_LOST, SESSION_CONTINUITY_REQUIRED,
                                SESSION_REGISTRY_UNAVAILABLE, EvaluationEngine,
                                SessionRegistry)

from test_runtime_api_catalogue_v11 import ENDPOINT, catalogues, cores, tools  # noqa: F401
from test_runtime_api_control import (CONTROL_TOKEN, ENFORCEMENT, PEI_TOKEN, RESULT_TOKEN,  # noqa: F401
                                      H, mock, pytestmark)

START = {"session_start": True}


class C(H):
    """H with an engine of our choosing (a registry, or a 'restarted' one)."""

    def __init__(self, url, *, engine=None, store=None):
        self.store = store if store is not None else EvaluationStore()
        self.engine = engine if engine is not None else EvaluationEngine()
        self.supplier = CatalogueSupplier(url, timeout=10.0, synchronous=True, catalogue_ttl=300.0)
        self.source = SyntheticDecisionSource(lambda d1: "ALLOW")
        self.control = ControlCoordinator(self.source, enforcement_path=ENFORCEMENT)
        self.client = TestClient(create_app(self.store, supplier=self.supplier, engine=self.engine,
                                            pei_auth_token=PEI_TOKEN, result_auth_token=RESULT_TOKEN,
                                            control=self.control, control_auth_token=CONTROL_TOKEN),
                                 raise_server_exceptions=True)

    def epoch_of(self, session):
        return {"state_epoch": self._epochs[session]}

    def result(self, eid, session, call_id, execution="EXECUTED", result="Labels: INBOX"):
        body = {"request_id": f"cb-{session}-{call_id}", "session_id": session, "call_id": call_id,
                "execution": execution, "result": result}
        return self.client.post(f"{ENDPOINT}/{eid}/result", content=json.dumps(body).encode(),
                                headers={"Content-Type": "application/json",
                                         "Authorization": f"Bearer {RESULT_TOKEN}"})

    def trajectory(self, eid):
        pei = self.read(eid, "pei").json()["policy_evaluation_input"]
        fields = {f["field"]: f.get("value") for f in pei["fields"]}
        return [(t["index"], t["tool"], t["execution"]) for t in fields.get("state.trajectory") or []]


def _refused(h, r, code, *, retryable=False):
    """A continuity refusal: FAILED at receipt with the code, no PEI, control FAILED (never ALLOW)."""
    body = r.json()
    assert r.status_code == 202 and body["status"] == "FAILED", body
    assert body["failure"] == {"code": code, "retryable": retryable}
    eid = body["evaluation_id"]
    assert h.status(eid)["failure"] == {"code": code, "retryable": retryable}
    pei = h.read(eid, "pei")
    assert pei.status_code == 409 and pei.json()["error"]["code"] == "EVALUATION_FAILED"
    c = h.control_read(eid).json()
    assert c["control_status"] == "FAILED" and c["result"] is None and c["failure"]["code"] == code
    return eid


# ------------------------------------------------------------------ the epoch

def test_the_epoch_is_drawn_per_registry_object_not_from_pid_or_clock():
    a, b = EvaluationEngine(), EvaluationEngine()
    assert len(a.state_epoch) == 32 and all(c in "0123456789abcdef" for c in a.state_epoch)
    assert a.state_epoch != b.state_epoch            # same process, same instant, same PID
    assert str(os.getpid()) not in a.state_epoch
    assert not any(name in ("reset", "clear", "clear_sessions", "evict") for name in dir(a)), \
        "no API empties the session registry while keeping its epoch"


def test_readyz_reports_the_registry_state(mock, tmp_path):
    assert C(mock.url).client.get("/readyz").json()["dependencies"]["session_registry"] == "DISABLED"
    with_registry = C(mock.url, engine=EvaluationEngine(session_registry=SessionRegistry(tmp_path / "reg")))
    assert with_registry.client.get("/readyz").json()["dependencies"]["session_registry"] == "ENABLED"
    assert "state_epoch" not in json.dumps(with_registry.client.get("/readyz").json())


# ------------------------------------------------------------------ normal path

def test_a_session_start_is_received_with_the_epoch_and_the_next_pre_continues_at_s1(mock):
    h = C(mock.url)
    r1 = h.pre("s", "c1").json()
    assert r1["status"] == "PEI_READY" and r1["state_epoch"] == h.engine.state_epoch
    assert "failure" not in r1
    assert set(r1) == {"request_id", "evaluation_id", "session_id", "call_id", "status", "status_url",
                       "state_epoch"}
    assert h.result(r1["evaluation_id"], "s", "c1").json()["next_state_index"] == 1
    r2 = h.pre("s", "c2", continuity=h.epoch_of("s")).json()
    assert r2["status"] == "PEI_READY" and r2["state_epoch"] == r1["state_epoch"]
    assert h.trajectory(r2["evaluation_id"]) == [(0, "list_gmail_labels", "EXECUTED")]


def test_continuity_is_part_of_the_idempotent_body(mock):
    h = C(mock.url)
    r1 = h.pre("s", "c1").json()
    again = h.pre("s", "c1")                          # the Harness replays the bytes it first sent
    assert again.json()["evaluation_id"] == r1["evaluation_id"]
    other = h.pre("s", "c1", continuity=h.epoch_of("s"), request_id="req-s-c1")
    assert other.status_code == 409 and other.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


# ------------------------------------------------------------------ refusals

def test_a_second_session_start_for_a_live_session_is_refused_and_the_session_is_untouched(mock):
    h = C(mock.url)
    r1 = h.pre("s", "c1").json()
    h.result(r1["evaluation_id"], "s", "c1")
    _refused(h, h.pre("s", "c2", continuity=START), SESSION_CONTINUITY_REQUIRED)
    assert h.engine.session_count() == 1
    r3 = h.pre("s", "c3", continuity=h.epoch_of("s")).json()      # S(1), as if c2 never happened
    assert r3["status"] == "PEI_READY"
    assert h.trajectory(r3["evaluation_id"]) == [(0, "list_gmail_labels", "EXECUTED")]


def test_a_second_session_start_is_refused_even_while_the_first_call_is_pending(mock):
    h = C(mock.url)
    h.pre("s", "c1")
    # Continuity is checked before SESSION_BUSY: the caller's claim is wrong first.
    _refused(h, h.pre("s", "c2", continuity=START), SESSION_CONTINUITY_REQUIRED)


def test_an_epoch_this_server_never_issued_is_refused(mock):
    h = C(mock.url)
    h.pre("s", "c1")
    _refused(h, h.pre("s", "c2", continuity={"state_epoch": "f" * 32}), SESSION_CONTINUITY_LOST)


def test_the_current_epoch_for_a_never_started_session_creates_nothing(mock):
    h = C(mock.url)
    h.pre("other", "c1")
    _refused(h, h.pre("never-started", "c1", continuity={"state_epoch": h.engine.state_epoch}),
             SESSION_CONTINUITY_LOST)
    assert h.engine.session_count() == 1            # only "other"


def test_the_refusal_is_taken_again_under_the_session_lock(mock, monkeypatch):
    """A receipt-time check that passed (stale) must not let the evaluation through."""
    h = C(mock.url)
    h.pre("s", "c1")
    monkeypatch.setattr(h.engine, "continuity_problem", lambda session_id, continuity: None)
    r = h.pre("s", "c2", continuity=START).json()
    assert r["status"] == "FAILED"                    # failed by on_profile_ready, not at receipt
    assert h.status(r["evaluation_id"])["failure"]["code"] == SESSION_CONTINUITY_REQUIRED
    pei = h.read(r["evaluation_id"], "pei")
    assert pei.status_code == 409 and pei.json()["error"]["code"] == "EVALUATION_FAILED"


# ------------------------------------------------------------------ a restarted server

def _restarted(h, registry=None):
    """What a process restart leaves: a new store and a new engine (new epoch), nothing else."""
    engine = EvaluationEngine(session_registry=registry) if registry is not None else EvaluationEngine()
    return C(h.mock_url, engine=engine)


def test_after_a_restart_the_old_epoch_is_refused_and_the_old_callback_finds_nothing(mock):
    before = C(mock.url)
    before.mock_url = mock.url
    r1 = before.pre("s", "c1").json()
    before.result(r1["evaluation_id"], "s", "c1")
    after = _restarted(before)
    assert after.engine.state_epoch != before.engine.state_epoch
    _refused(after, after.pre("s", "c2", continuity=before.epoch_of("s")), SESSION_CONTINUITY_LOST)
    assert after.engine.session_count() == 0        # not re-created at S(0)
    cb = after.result(r1["evaluation_id"], "s", "c1")
    assert cb.status_code == 404 and cb.json()["error"]["code"] == "EVALUATION_NOT_FOUND"
    assert after.engine.session_count() == 0        # a callback never creates session state
    ctl = after.control_read(r1["evaluation_id"])
    assert ctl.status_code == 404                     # the old ALLOW cannot be read again


def test_without_the_persistent_registry_a_forgotten_session_is_not_told_from_a_new_one(mock):
    """The documented gap: EV and its caller BOTH restarted, no registry -> the start is accepted."""
    before = C(mock.url)
    before.mock_url = mock.url
    before.pre("s", "c1")
    after = _restarted(before)
    assert after.client.get("/readyz").json()["dependencies"]["session_registry"] == "DISABLED"
    r = after.pre("s", "c2", continuity=START).json()
    assert r["status"] == "PEI_READY" and after.trajectory(r["evaluation_id"]) == []   # S(0): the gap


def test_with_the_persistent_registry_a_forgotten_session_start_is_refused(mock, tmp_path):
    path = tmp_path / "sessions.txt"
    before = C(mock.url, engine=EvaluationEngine(session_registry=SessionRegistry(path)))
    before.mock_url = mock.url
    r1 = before.pre("s", "c1").json()
    assert r1["status"] == "PEI_READY"
    lines = path.read_text().splitlines()
    assert len(lines) == 1 and lines[0].split(" ")[1] == before.engine.state_epoch
    assert "s" not in lines[0] or len(lines[0].split(" ")[0]) == 64   # the id is hashed, never written
    after = _restarted(before, SessionRegistry(path))
    assert after.engine.session_registry.loaded_lines == 1
    _refused(after, after.pre("s", "c2", continuity=START), SESSION_CONTINUITY_LOST)
    assert after.engine.session_count() == 0
    fresh = after.pre("brand-new", "c1").json()        # an explicitly new session still works
    assert fresh["status"] == "PEI_READY" and fresh["state_epoch"] == after.engine.state_epoch
    assert len(path.read_text().splitlines()) == 2
    # Within one generation nothing is forgotten: the registry does not refuse
    # its own sessions (c2 gets past continuity and meets the pending c1: BUSY).
    r2 = after.pre("brand-new", "c2", continuity=after.epoch_of("brand-new")).json()
    assert r2["status"] == "FAILED" and after.status(r2["evaluation_id"])["failure"]["code"] == "SESSION_BUSY"


def test_a_registry_that_cannot_be_appended_refuses_the_session(mock, tmp_path, monkeypatch):
    registry = SessionRegistry(tmp_path / "sessions.txt")

    def boom(session_id, epoch):
        raise OSError("disk gone")

    monkeypatch.setattr(registry, "register", boom)
    h = C(mock.url, engine=EvaluationEngine(session_registry=registry))
    _refused(h, h.pre("s", "c1"), SESSION_REGISTRY_UNAVAILABLE, retryable=True)
    assert h.engine.session_count() == 0


def test_a_malformed_registry_stops_start_up(tmp_path):
    path = tmp_path / "sessions.txt"
    path.write_text("not a registry line\n")
    with pytest.raises(ValueError):
        SessionRegistry(path)
    path.write_text("")
    assert SessionRegistry(path).loaded_lines == 0  # empty is fine
    assert SessionRegistry(None).state == "DISABLED" and SessionRegistry(None).known("x") is False
