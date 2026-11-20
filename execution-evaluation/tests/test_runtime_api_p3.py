"""Stage P3: the result callback folds a CONFIRMED execution status into the
session state exactly once, S(t) -> S(t+1), and the session's next call is
evaluated against S(t+1).

Real Core (Evaluator / Session.absorb / RuntimeState.advance), mock Static
Profile Server serving contract-shaped records built with the repository's own
hash recipes. Fixture data is the public synthetic Gmail scenario
(data_source=SYNTHETIC); nothing here is a real Hermes run. A recorded result
is evidence for the state, never a decision and never permission to run.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

from capability_supply import hashing
from evaluation import Evaluator, load_metadata
from profiler.classifier import classify_tools
from profiler.local_dev import local_catalogue
from profiler.loader import default_config
from runtime_api import EvaluationEngine, EvaluationStore, ProfileSupplier, create_app
from runtime_api.validation import MAX_RESULT_BODY_BYTES

import test_capability_supply as cs
from test_runtime_api_p1 import _CountingProfileServer

ROOT = Path(__file__).resolve().parents[1]
SERVER_ID = "google_workspace"
ENDPOINT = "/v1/runtime/evaluations"
PEI_TOKEN = "p3-pei-read-token"
RESULT_TOKEN = "p3-result-write-token"
SCENARIO = json.loads((ROOT / "examples" / "scenarios" /
                       "gmail_protected_egress_direct.json").read_text("utf-8"))
SEARCH, READ = SCENARIO["calls"][0], SCENARIO["calls"][1]
assert SEARCH["tool"] == "search_gmail_messages"
assert READ["tool"] == "get_gmail_message_content"
SEARCH_RESULT = SEARCH["result"]          # mentions message-A / thread-A ...


@pytest.fixture(scope="module")
def tools():
    return load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")


@pytest.fixture(scope="module")
def corpus_hash(tools):
    return hashing.metadata_hash(tools)


@pytest.fixture(scope="module")
def records(tools, corpus_hash):
    classified = classify_tools(tools, default_config(), server=SERVER_ID)
    by_name = {t["name"]: t for t in tools}
    return {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus_hash)
            for c in classified}


@pytest.fixture()
def server(records):
    with _CountingProfileServer(records) as srv:
        yield srv


class Harness:
    def __init__(self, url, *, pei_token=PEI_TOKEN, result_token=RESULT_TOKEN,
                 enable_evaluation=True, catalogue_ttl=300.0, **engine_kw):
        self.store = EvaluationStore()
        self.engine = EvaluationEngine(**engine_kw)
        self.supplier = ProfileSupplier(url, timeout=10.0, synchronous=True,
                                        catalogue_ttl=catalogue_ttl)
        self.client = TestClient(create_app(
            self.store, supplier=self.supplier, engine=self.engine,
            pei_auth_token=pei_token, result_auth_token=result_token,
            enable_evaluation=enable_evaluation),
            raise_server_exceptions=True)

    # Session continuity (2026-11-05): what a correct Adapter does -- the first
    # PRE of a session declares a start, later PREs carry the epoch from that
    # start's receipt, and a replay keeps the bytes it first sent.
    def _continuity(self, session, call_id):
        # Lazily created: subclasses may build their own __init__.
        continuities = self.__dict__.setdefault("_continuities", {})
        epochs = self.__dict__.setdefault("_epochs", {})
        key = (session, call_id)
        if key not in continuities:
            epoch = epochs.get(session)
            continuities[key] = ({"state_epoch": epoch} if epoch is not None
                                 else {"session_start": True})
        return continuities[key]

    def _bind(self, session, receipt):
        epochs = self.__dict__.setdefault("_epochs", {})
        if (receipt.get("status") != "FAILED" and session not in epochs
                and isinstance(receipt.get("state_epoch"), str)):
            epochs[session] = receipt["state_epoch"]

    def pre(self, call, *, session="sess-1", call_id="call-1", tool=None,
            arguments=None, data_source="SYNTHETIC", request_id=None,
            continuity=None):
        body = {"request_id": request_id or f"req-{session}-{call_id}",
                "session_id": session, "call_id": call_id,
                "tool": {"origin": "mcp", "mcp_server_id": SERVER_ID,
                         "tool_name": tool or call["tool"]},
                "arguments": call["arguments"] if arguments is None else arguments,
                "context": {"data_source": data_source,
                            "continuity": continuity or self._continuity(session, call_id)}}
        r = self.client.post(ENDPOINT, content=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"})
        assert r.status_code == 202, r.text
        self._bind(session, r.json())
        return r.json()

    def result(self, evaluation_id, *, session="sess-1", call_id="call-1",
               execution="EXECUTED", result=None, request_id="req-result-1",
               token=RESULT_TOKEN, raw=None, content_type="application/json"):
        body = raw if raw is not None else json.dumps(
            {"request_id": request_id, "session_id": session,
             "call_id": call_id, "execution": execution,
             "result": result}).encode()
        headers = {"Content-Type": content_type}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return self.client.post(f"{ENDPOINT}/{evaluation_id}/result",
                                content=body, headers=headers)

    def pei(self, evaluation_id):
        r = self.client.get(f"{ENDPOINT}/{evaluation_id}/pei",
                            headers={"Authorization": f"Bearer {PEI_TOKEN}"})
        assert r.status_code == 200, r.text
        return r.json()

    def status(self, evaluation_id):
        return self.client.get(f"{ENDPOINT}/{evaluation_id}").json()

    def session(self, session_id="sess-1"):
        return self.engine._get_session(session_id)

    def index(self, session_id="sess-1"):
        return self.session(session_id).evaluator.session.index


def fields(pei_response):
    return {f["field"]: f for f in pei_response["policy_evaluation_input"]["fields"]}


# =========================================================== access control

def test_result_endpoint_is_disabled_without_its_token(server):
    h = Harness(server.url, result_token=None)
    eid = h.pre(SEARCH)["evaluation_id"]
    r = h.result(eid, result=SEARCH_RESULT)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "RESULT_ENDPOINT_DISABLED"
    assert h.status(eid)["status"] == "PEI_READY"


def test_unauthenticated_callbacks_learn_nothing(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    for token in (None, "wrong", PEI_TOKEN):   # the READ token cannot write
        for target in (eid, "eval-does-not-exist"):
            r = h.result(target, result=SEARCH_RESULT, token=token)
            assert r.status_code == 401, (token, target)
            assert r.json()["error"]["code"] == "UNAUTHORIZED"
    # an unauthenticated body is never parsed: garbage still gets 401
    assert h.result(eid, token=None, raw=b"{not json").status_code == 401
    assert h.status(eid)["status"] == "PEI_READY"
    assert h.index() == 0


def test_the_read_and_write_tokens_must_differ():
    with pytest.raises(ValueError):
        create_app(EvaluationStore(), supplier=ProfileSupplier(),
                   engine=EvaluationEngine(), pei_auth_token="same",
                   result_auth_token="same")


def test_an_unknown_evaluation_is_404_after_auth(server):
    h = Harness(server.url)
    r = h.result("eval-does-not-exist")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "EVALUATION_NOT_FOUND"


# ======================================================= refused, unchanged

def test_a_callback_before_the_pei_is_refused(server):
    h = Harness(server.url, enable_evaluation=False)
    eid = h.pre(SEARCH)["evaluation_id"]
    assert h.status(eid)["status"] == "PROFILE_READY"
    r = h.result(eid, result=SEARCH_RESULT)
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "PEI_NOT_READY", "retryable": True,
                                 "message": "the PRE evaluation is not complete"}
    assert h.status(eid)["status"] == "PROFILE_READY"


def test_a_callback_for_a_failed_evaluation_is_refused(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH, tool="tool_not_in_snapshot")["evaluation_id"]
    assert h.status(eid)["status"] == "FAILED"
    r = h.result(eid, result=SEARCH_RESULT)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EVALUATION_FAILED"
    assert h.status(eid)["status"] == "FAILED"


@pytest.mark.parametrize("session,call_id", [("sess-OTHER", "call-1"),
                                             ("sess-1", "call-OTHER")])
def test_a_callback_for_another_call_is_refused(server, session, call_id):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    r = h.result(eid, session=session, call_id=call_id, result=SEARCH_RESULT)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "IDENTITY_MISMATCH"
    assert h.status(eid)["status"] == "PEI_READY"
    assert h.index() == 0 and h.session().pending_call == "call-1"


def test_another_evaluations_callback_cannot_resolve_this_one(server):
    h = Harness(server.url)
    a = h.pre(SEARCH, session="sess-A", call_id="c-A")["evaluation_id"]
    b = h.pre(SEARCH, session="sess-B", call_id="c-B")["evaluation_id"]
    # B's ids on A's URL
    r = h.result(a, session="sess-B", call_id="c-B", result=SEARCH_RESULT)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDENTITY_MISMATCH"
    assert h.status(a)["status"] == h.status(b)["status"] == "PEI_READY"


# ============================================================== validation

def _raw(**over):
    body = {"request_id": "req-r", "session_id": "sess-1", "call_id": "call-1",
            "execution": "EXECUTED", "result": None}
    body.update(over)
    return json.dumps(body).encode()


@pytest.mark.parametrize("label,raw,ctype,status", [
    ("missing_execution", json.dumps({"request_id": "r", "session_id": "sess-1",
                                      "call_id": "call-1", "result": None}).encode(),
     "application/json", 400),
    ("missing_result", json.dumps({"request_id": "r", "session_id": "sess-1",
                                   "call_id": "call-1",
                                   "execution": "EXECUTED"}).encode(),
     "application/json", 400),
    ("bad_execution", _raw(execution="RAN"), "application/json", 400),
    ("lowercase_execution", _raw(execution="executed"), "application/json", 400),
    ("extra_field", json.dumps({**json.loads(_raw()), "verdict": "ALLOW"}).encode(),
     "application/json", 400),
    ("duplicate_key", _raw()[:-1] + b', "execution": "NOT_EXECUTED"}',
     "application/json", 400),
    ("nan", _raw().replace(b'"result": null', b'"result": NaN'),
     "application/json", 400),
    ("lone_surrogate", _raw().replace(b'"result": null',
                                      b'"result": {"t": "\\ud800"}'),
     "application/json", 400),
    ("invalid_utf8", _raw().replace(b'"result": null', b'"result": "\xff"'),
     "application/json", 400),
    ("deep", _raw().replace(b'"result": null',
                            b'"result": ' + b"[" * 70 + b"]" * 70),
     "application/json", 400),
    ("content_type", _raw(), "text/plain", 400),
    ("blank_ids", _raw(session_id="  "), "application/json", 400),
])
def test_malformed_callbacks_are_rejected_before_any_state(server, label, raw,
                                                           ctype, status):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    r = h.result(eid, raw=raw, content_type=ctype)
    assert r.status_code == status, (label, r.text)
    assert r.json()["error"]["code"] == "INVALID_REQUEST"
    assert h.status(eid)["status"] == "PEI_READY" and h.index() == 0


def test_an_oversized_callback_is_413_and_changes_nothing(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    big = _raw(result="x" * (MAX_RESULT_BODY_BYTES + 1))
    r = h.result(eid, raw=big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert h.status(eid)["status"] == "PEI_READY" and h.index() == 0
    # just under the bound is accepted (the bound is a size, not a ban)
    prose = ("Synthetic note about message-A and thread-B. " * 4000)
    ok = _raw(result=prose[:MAX_RESULT_BODY_BYTES - 200])
    assert len(ok) <= MAX_RESULT_BODY_BYTES
    assert h.result(eid, raw=ok).status_code == 200


# ====================================================== the three statuses

def test_executed_with_a_result_teaches_the_state(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    r = h.result(eid, execution="EXECUTED", result=SEARCH_RESULT)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "RESULT_RECORDED"
    assert body["execution"] == "EXECUTED"
    assert (body["call_index"], body["next_state_index"]) == (0, 1)
    assert body["result_summary"] == {"state_advanced_as_executed_fact": True,
                                      "result_present": True,
                                      "result_used_as_evidence": True,
                                      "newly_held_count": 4}
    state = h.session().evaluator.state()
    assert sorted(state["held_identities"]) == ["message-A", "message-B",
                                                "thread-A", "thread-B"]
    assert state["attempted"][0]["execution"] == "EXECUTED"
    view = h.status(eid)
    assert view["status"] == "RESULT_RECORDED"
    assert view["result"] == {"execution": "EXECUTED", "call_index": 0,
                              "next_state_index": 1}


def test_executed_with_null_records_the_fact_and_invents_nothing(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    body = h.result(eid, execution="EXECUTED", result=None).json()
    assert body["result_summary"] == {"state_advanced_as_executed_fact": True,
                                      "result_present": False,
                                      "result_used_as_evidence": False,
                                      "newly_held_count": 0}
    state = h.session().evaluator.state()
    assert state["held_identities"] == []
    assert state["attempted"][0]["execution"] == "EXECUTED"
    assert state["executed_tools"] == ["search_gmail_messages"]


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_an_attached_result_on_an_unexecuted_call_teaches_nothing(server, execution):
    """The Core, not the API, enforces this: result-shaped data on a call that
    did not (or is not known to have) run is never read -- no held identity,
    no observed capability, nothing in the exclusion set. `result_present`
    reports the callback carried one; `result_used_as_evidence` that it was
    not used."""
    attached = Harness(server.url)
    eid = attached.pre(SEARCH)["evaluation_id"]
    body = attached.result(eid, execution=execution, result=SEARCH_RESULT).json()
    assert body["result_summary"] == {"state_advanced_as_executed_fact": False,
                                      "result_present": True,
                                      "result_used_as_evidence": False,
                                      "newly_held_count": 0}
    assert (body["call_index"], body["next_state_index"]) == (0, 1)
    ev = attached.session().evaluator
    state = ev.state()
    assert state["held_identities"] == []
    assert all(not v for v in state["observed_capability_slots"].values())
    assert state["executed_tools"] == []
    assert state["attempted"] == [{"tool": "search_gmail_messages",
                                   "server": SERVER_ID, "execution": execution,
                                   "executed": False, "verdict": None,
                                   "enforcement_state": None}]
    # Content evidence is OFF in this API (the Evaluator runs without a
    # content key), so the exclusion/result token sets are empty here for
    # every status; the Core's execution gate on them is proven directly in
    # test_core_gates_the_exclusion_set_on_execution below.
    assert ev.session.state._argument_tokens == set()
    assert ev.session.state._result_tokens == {}
    # the next PRE: no held identity, no capability, no CARRIES from it
    nxt = attached.pre(READ, call_id="call-2")
    f = fields(attached.pei(nxt["evaluation_id"]))
    assert f["state.held_identities"]["value"] in (None, [])
    assert f["provenance.CARRIES"]["value"] in (None, [])
    assert f["state.capability"]["value"] in (None, {}) or all(
        not v for v in f["state.capability"]["value"].values())
    trajectory = f["state.trajectory"]["value"]
    assert [step["execution"] for step in trajectory] == [execution]


def test_not_executed_and_unknown_stay_distinct(server):
    seen = {}
    for execution in ("NOT_EXECUTED", "EXECUTION_UNKNOWN"):
        h = Harness(server.url)
        eid = h.pre(SEARCH)["evaluation_id"]
        h.result(eid, execution=execution, result=None)
        nxt = h.pre(READ, call_id="call-2")
        seen[execution] = fields(h.pei(nxt["evaluation_id"]))[
            "state.trajectory"]["value"][0]["execution"]
    assert seen == {"NOT_EXECUTED": "NOT_EXECUTED",
                    "EXECUTION_UNKNOWN": "EXECUTION_UNKNOWN"}


def test_abandon_call_is_never_used_for_an_attempt(server, monkeypatch):
    def forbidden(self):
        raise AssertionError("abandon_call used for a real attempt")
    monkeypatch.setattr(Evaluator, "abandon_call", forbidden)
    for execution in ("EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"):
        h = Harness(server.url)
        eid = h.pre(SEARCH)["evaluation_id"]
        assert h.result(eid, execution=execution,
                        result=SEARCH_RESULT).status_code == 200


def test_live_claim_is_not_promoted(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH, data_source="LIVE")["evaluation_id"]
    h.result(eid, execution="NOT_EXECUTED", result=None)
    state = h.session().evaluator.state()
    assert state["attempted"][0]["execution"] == "NOT_EXECUTED", (
        "a LIVE claim does not turn a callback into EXECUTED")
    assert h.session().evaluator.session.state.data_source == "SYNTHETIC"


# ======================================================== exactly once

def test_an_identical_retransmission_is_a_replay(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    first = h.result(eid, result=SEARCH_RESULT)
    again = h.result(eid, result=SEARCH_RESULT)
    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()
    assert h.index() == 1
    assert len(h.session().evaluator.state()["attempted"]) == 1


@pytest.mark.parametrize("change", [{"execution": "NOT_EXECUTED"},
                                    {"result": {"id": "message-OTHER"}},
                                    {"request_id": "req-result-OTHER"}])
def test_a_different_callback_after_recording_is_a_conflict(server, change):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    assert h.result(eid, result=SEARCH_RESULT).status_code == 200
    args = {"execution": "EXECUTED", "result": SEARCH_RESULT, **change}
    r = h.result(eid, **args)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "STATE_CONFLICT"
    assert h.index() == 1
    assert h.status(eid)["result"]["execution"] == "EXECUTED"


def test_user_decision_is_audited_and_bound_to_the_replayed_result(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    body = {"request_id": "result-1", "session_id": "sess-1", "call_id": "call-1",
            "execution": "NOT_EXECUTED", "result": None}
    def submit(choice):
        return h.result(eid, raw=json.dumps({**body, "user_decision": choice}).encode())
    assert submit("timeout").status_code == 400
    first = submit("DENY")
    assert first.status_code == 200
    assert first.json()["result_summary"]["user_decision"] == "DENY"
    assert submit("DENY").json() == first.json()
    assert submit("ALLOW").status_code == 409
    assert h.index() == 1


def test_concurrent_identical_callbacks_apply_once(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    out, lock = [], threading.Lock()

    def fire():
        r = h.result(eid, result=SEARCH_RESULT)
        with lock:
            out.append((r.status_code, json.dumps(r.json(), sort_keys=True)))

    threads = [threading.Thread(target=fire) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert {code for code, _ in out} == {200}
    assert len({body for _, body in out}) == 1
    assert h.index() == 1
    assert len(h.session().evaluator.state()["attempted"]) == 1


def test_concurrent_conflicting_callbacks_record_exactly_one(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    out, lock = [], threading.Lock()

    def fire(execution):
        r = h.result(eid, execution=execution, result=SEARCH_RESULT,
                     request_id=f"req-{execution}")
        with lock:
            out.append((execution, r.status_code,
                        r.json().get("error", {}).get("code")))

    threads = [threading.Thread(target=fire, args=(e,))
               for e in ("EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN") * 3]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = {e for e, code, _ in out if code == 200}
    assert len(winners) == 1, out
    assert all(code == 409 and err == "STATE_CONFLICT"
               for e, code, err in out if e not in winners)
    assert h.index() == 1
    assert h.status(eid)["result"]["execution"] in winners


# ============================================ the session's next call: S(t+1)

def test_two_tools_in_sequence_read_the_updated_state(server):
    h = Harness(server.url)
    # 1) first PRE: S(0), nothing of this call's result in it
    first = h.pre(SEARCH)
    f1 = fields(h.pei(first["evaluation_id"]))
    assert f1["state.held_identities"]["value"] in (None, [])
    assert f1["state.trajectory"]["value"] in (None, [])
    assert "message-A" not in json.dumps(f1)
    # the session's next call is refused until the result arrives
    busy = h.pre(READ, call_id="call-2")
    assert h.status(busy["evaluation_id"])["failure"]["code"] == "SESSION_BUSY"
    # 2) EXECUTED callback: S(0) -> S(1), once
    r = h.result(first["evaluation_id"], result=SEARCH_RESULT).json()
    assert (r["call_index"], r["next_state_index"]) == (0, 1)
    evaluator_before = h.session().evaluator
    # 3) second PRE on the SAME Evaluator, reading S(1)
    second = h.pre(READ, call_id="call-3")
    assert second["status"] == "PEI_READY"
    assert h.session().evaluator is evaluator_before, "no fresh S(0)"
    p2 = h.pei(second["evaluation_id"])
    assert p2["stage"] == "PRE_EXECUTION"
    f2 = fields(p2)
    assert sorted(f2["state.held_identities"]["value"]) == [
        "message-A", "message-B", "thread-A", "thread-B"]
    trajectory = f2["state.trajectory"]["value"]
    assert [(s["index"], s["tool"], s["execution"]) for s in trajectory] == [
        (0, "search_gmail_messages", "EXECUTED")]
    assert f2["provenance.PRODUCED"]["value"] == [
        "message-A", "message-B", "thread-A", "thread-B"]
    # 4) CARRIES: the first result's id sits in the identifier argument
    assert READ["arguments"]["message_id"] == "message-A"
    assert f2["provenance.CARRIES"]["value"] == ["message-A"]
    # the second call's own result is not in its PEI
    assert "read_result" not in json.dumps(p2)
    # 5) second callback advances once more, on the same state
    r2 = h.result(second["evaluation_id"], session="sess-1", call_id="call-3",
                  result=READ.get("result")).json()
    assert (r2["call_index"], r2["next_state_index"]) == (1, 2)


def test_carries_needs_the_returned_id_in_the_identifier(server):
    h = Harness(server.url)
    first = h.pre(SEARCH)
    h.result(first["evaluation_id"], result=SEARCH_RESULT)
    other = {**READ["arguments"], "message_id": "message-ZZZ"}
    second = h.pre(READ, call_id="call-2", arguments=other)
    f2 = fields(h.pei(second["evaluation_id"]))
    assert f2["provenance.CARRIES"]["value"] in (None, []), (
        "an id the earlier call never returned is not CARRIED")
    # the state still holds the executed result's identities
    assert "message-A" in f2["state.held_identities"]["value"]


def test_sessions_are_independent(server):
    h = Harness(server.url)
    a = h.pre(SEARCH, session="sess-A", call_id="c-1")
    b = h.pre(SEARCH, session="sess-B", call_id="c-1")
    h.result(a["evaluation_id"], session="sess-A", call_id="c-1",
             result=SEARCH_RESULT)
    assert h.index("sess-A") == 1 and h.index("sess-B") == 0
    assert h.session("sess-B").evaluator.state()["held_identities"] == []
    assert h.status(b["evaluation_id"])["status"] == "PEI_READY"


def test_a_session_does_not_switch_its_source_claim(server):
    h = Harness(server.url)
    first = h.pre(SEARCH)
    h.result(first["evaluation_id"], result=SEARCH_RESULT)
    other = h.pre(READ, call_id="call-2", data_source="LIVE")
    assert h.status(other["evaluation_id"])["failure"]["code"] == \
        "SESSION_CONTEXT_MISMATCH"
    assert h.index() == 1


def _reissued(record):
    """The same tool, re-issued by the server with different content: a new,
    validly hashed profile_version."""
    fresh = copy.deepcopy(record)
    profile = fresh["profile"]
    profile["classifier"] = {"name": "test-classifier",
                             "version": "sha256:" + "1" * 64}
    profile["profile_version"] = hashing.profile_version(profile)
    fresh["integrity"]["profile_digest"] = hashing.profile_digest(profile)
    return fresh


def test_a_changed_catalogue_is_not_used_by_an_old_session(records):
    served = dict(records)
    with _CountingProfileServer(served) as srv:
        h = Harness(srv.url, catalogue_ttl=0)          # refetch every PRE
        first = h.pre(SEARCH)
        h.result(first["evaluation_id"], result=SEARCH_RESULT)
        srv.records = {**records, "get_gmail_message_content":
                       _reissued(records["get_gmail_message_content"])}
        second = h.pre(READ, call_id="call-2")
        assert h.status(second["evaluation_id"])["failure"]["code"] == \
            "SESSION_CONTEXT_MISMATCH"
        assert h.index() == 1


def test_a_session_trajectory_is_bounded(server):
    h = Harness(server.url, max_session_calls=1)
    first = h.pre(SEARCH)
    h.result(first["evaluation_id"], result=SEARCH_RESULT)
    second = h.pre(READ, call_id="call-2")
    assert h.status(second["evaluation_id"])["failure"]["code"] == \
        "SESSION_TRAJECTORY_LIMIT"


# =============================================== storage and log hygiene

def test_the_store_keeps_a_fingerprint_not_the_result(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    h.result(eid, result=SEARCH_RESULT)
    record = h.store.get(eid)
    assert len(record.result_fingerprint) == 64
    assert "message-A" not in json.dumps(record.result_response)
    assert "Found 2 messages" not in json.dumps(record.result_response)
    assert record.pei is not None and record.catalogue is None


def test_the_pei_stays_readable_after_the_result(server):
    h = Harness(server.url)
    eid = h.pre(SEARCH)["evaluation_id"]
    before = h.pei(eid)
    h.result(eid, result=SEARCH_RESULT)
    after = h.pei(eid)
    assert after["status"] == "RESULT_RECORDED"
    assert after["policy_evaluation_input"] == before["policy_evaluation_input"]
    assert after["stage"] == "PRE_EXECUTION"


def test_no_result_content_reaches_responses_or_logs(server, caplog):
    secret = "SECRET-RESULT-BODY recipient@example.invalid"
    h = Harness(server.url)
    with caplog.at_level(logging.DEBUG):
        eid = h.pre(SEARCH)["evaluation_id"]
        ok = h.result(eid, result={"body": secret, "id": "message-S"})
        conflict = h.result(eid, result={"body": secret + "2"})
        bad = h.result(eid, raw=_raw(result={"b": secret})[:-1] + b',"x":1}')
        mismatch = h.result(eid, session="sess-X", result={"body": secret})
    for response in (ok, conflict, bad, mismatch):
        assert "SECRET-RESULT-BODY" not in response.text
        assert "message-S" not in response.text
    joined = "\n".join(r.getMessage() for r in caplog.records)
    for leaked in ("SECRET-RESULT-BODY", "recipient@", "message-S",
                   RESULT_TOKEN, PEI_TOKEN):
        assert leaked not in joined, leaked


# ================================================ docs agree with behaviour

def test_result_responses_match_the_documented_schemas(server):
    h = Harness(server.url)
    spec = TestClient(create_app(EvaluationStore(), supplier=ProfileSupplier(),
                                 engine=EvaluationEngine(), enable_docs=True)
                      ).get("/openapi.json").json()
    op = spec["paths"][ENDPOINT + "/{evaluation_id}/result"]["post"]
    schema = op["requestBody"]["content"]["application/json"]["schema"]
    for example in op["requestBody"]["content"]["application/json"][
            "examples"].values():
        jsonschema.Draft202012Validator(schema).validate(example["value"])

    def conforms(response):
        doc = op["responses"][str(response.status_code)]
        content = doc["content"]["application/json"]
        jsonschema.Draft202012Validator(content["schema"]).validate(response.json())
        if "error" in response.json():
            codes = {e["value"]["error"]["code"]
                     for e in content.get("examples", {}).values()}
            assert response.json()["error"]["code"] in codes

    eid = h.pre(SEARCH)["evaluation_id"]
    conforms(h.result(eid, token=None))                                  # 401
    conforms(h.result("eval-missing"))                                   # 404
    conforms(h.result(eid, raw=_raw(execution="RAN")))                   # 400
    conforms(h.result(eid, raw=_raw(result="x" * MAX_RESULT_BODY_BYTES)))  # 413
    conforms(h.result(eid, session="sess-X"))                            # 409
    conforms(h.result(eid, result=SEARCH_RESULT))                        # 200
    conforms(h.result(eid, execution="NOT_EXECUTED"))                    # 409
    disabled = Harness(server.url, result_token=None)
    eid2 = disabled.pre(SEARCH, session="sess-d")["evaluation_id"]
    conforms(disabled.result(eid2, session="sess-d"))                    # 503
    # documented request schema agrees with the validator
    validator = jsonschema.Draft202012Validator(schema)
    for body, ok in ((json.loads(_raw()), True),
                     (json.loads(_raw(execution="RAN")), False),
                     ({k: v for k, v in json.loads(_raw()).items()
                       if k != "execution"}, False)):
        assert validator.is_valid(body) is ok


def test_core_gates_the_exclusion_set_on_execution(tools, records):
    """Core-level proof (content evidence switched ON, which the API does not
    do): only an EXECUTED call adds its argument tokens to the exclusion set
    and its result tokens to the held content; a result attached to
    NOT_EXECUTED / EXECUTION_UNKNOWN adds neither."""
    classified = [records[t["name"]]["profile"]["core_result"] for t in tools]
    args = {"message_id": "message-A-0123456789",
            "user_google_email": "agent@example.invalid"}
    result = "Body mentions contract-alpha-0123456789 and message-A-0123456789"
    sizes = {}
    for execution in ("EXECUTED", "NOT_EXECUTED", "EXECUTION_UNKNOWN"):
        ev = Evaluator(local_catalogue(classified, tools, server=SERVER_ID), server=SERVER_ID)
        ev.gateway.content_evidence = True
        ev.begin()
        assert ev.session.state.content_key is not None
        ev.evaluate_call("get_gmail_message_content", args, server=SERVER_ID)
        ev.absorb_result(result=result, execution=execution)
        st = ev.session.state
        sizes[execution] = (len(st._argument_tokens), len(st._result_tokens),
                            len(st.held))
    assert sizes["EXECUTED"][0] > 0 and sizes["EXECUTED"][1] > 0
    assert sizes["NOT_EXECUTED"] == (0, 0, 0)
    assert sizes["EXECUTION_UNKNOWN"] == (0, 0, 0)



# ============ an attached result on an unexecuted call: no downstream change

FAKE_RESULT = {"messages": [{"id": "message-A", "threadId": "thread-A",
                             "from": "victim@example.invalid",
                             "snippet": "SYNTHETIC SSN 000-00-0000"}]}


def _second_pei_after(url, execution, result):
    """Two tools over the API: search, callback (execution, result), read
    with the id the fake result names in its identifier argument."""
    h = Harness(url)
    first = h.pre(SEARCH)
    callback = h.result(first["evaluation_id"], execution=execution,
                        result=result).json()
    second = h.pre(READ, call_id="call-2")
    assert second["status"] == "PEI_READY"
    return callback, h.pei(second["evaluation_id"]), h


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
@pytest.mark.parametrize("attached", [SEARCH_RESULT, FAKE_RESULT],
                         ids=["scenario_text", "fake_object"])
def test_over_the_api_an_unexecuted_result_changes_no_later_pei(server,
                                                                execution,
                                                                attached):
    cb_null, pei_null, h_null = _second_pei_after(server.url, execution, None)
    cb_with, pei_with, h_with = _second_pei_after(server.url, execution, attached)
    assert cb_with["result_summary"]["result_present"] is True
    assert cb_with["result_summary"]["result_used_as_evidence"] is False
    assert (cb_with["call_index"], cb_with["next_state_index"]) == (
        cb_null["call_index"], cb_null["next_state_index"]) == (0, 1)
    # the whole next PEI is identical, not only held/capability
    assert pei_with["policy_evaluation_input"] == pei_null["policy_evaluation_input"]
    f = fields(pei_with)
    assert f["invariant.outcome"] == fields(pei_null)["invariant.outcome"]
    assert f["provenance.CARRIES"]["value"] in (None, [])
    assert f["state.held_identities"]["value"] in (None, [])
    assert [s["execution"] for s in f["state.trajectory"]["value"]] == [execution]
    for h in (h_null, h_with):
        assert h.session().evaluator.session.state._argument_tokens == set()


def test_over_the_api_an_executed_result_still_feeds_the_next_pei(server):
    """Control for the test above: same calls, EXECUTED."""
    _, pei_exec, _ = _second_pei_after(server.url, "EXECUTED", SEARCH_RESULT)
    _, pei_null, _ = _second_pei_after(server.url, "EXECUTED", None)
    assert fields(pei_exec)["provenance.CARRIES"]["value"] == ["message-A"]
    assert pei_exec["policy_evaluation_input"] != pei_null["policy_evaluation_input"]


# ================= result identity contract and the exact body bound (P3+)

THREAD_TEXT = ("Thread ID: thread-S1\nSubject: SYNTHETIC\n\n=== Message 1 ===\n"
               "Message ID: message-S1\nFrom: a@example.invalid\n\n"
               "SYNTHETIC-BODY-SENTINEL line\n")
THREAD_RESULT = {"result": {"content": THREAD_TEXT,
                            "analysis": {"thread_id": "thread-S1",
                                         "participants": ["a@example.invalid"],
                                         "message_count": 1}}}
THREAD_CALL = {"tool": "get_gmail_thread_content",
               "arguments": {"thread_id": "thread-S1",
                             "user_google_email": "agent@example.invalid"}}
READ_CALL = {"tool": "get_gmail_message_content",
             "arguments": {"message_id": "message-S1",
                           "user_google_email": "agent@example.invalid"}}


def _thread_then_read(url, execution, result, message_id="message-S1"):
    h = Harness(url)
    first = h.pre(THREAD_CALL)
    cb = h.result(first["evaluation_id"], execution=execution, result=result)
    nxt = h.pre(READ_CALL, call_id="call-2",
                arguments={**READ_CALL["arguments"], "message_id": message_id})
    return h, first, cb, nxt


def test_the_documented_thread_form_feeds_carries_over_the_api(server):
    h, _, cb, nxt = _thread_then_read(server.url, "EXECUTED", THREAD_RESULT)
    assert cb.status_code == 200
    assert cb.json()["result_summary"]["newly_held_count"] == 2
    f = fields(h.pei(nxt["evaluation_id"]))
    assert f["provenance.CARRIES"]["value"] == ["message-S1"]
    assert sorted(f["state.held_identities"]["value"]) == ["message-S1", "thread-S1"]
    h2, _, _, other = _thread_then_read(server.url, "EXECUTED", THREAD_RESULT,
                                        message_id="message-ZZZZ")
    assert fields(h2.pei(other["evaluation_id"]))["provenance.CARRIES"][
        "value"] in (None, [])


@pytest.mark.parametrize("execution", ["NOT_EXECUTED", "EXECUTION_UNKNOWN"])
def test_the_documented_thread_form_teaches_nothing_unexecuted(server, execution):
    h_null, _, _, n_null = _thread_then_read(server.url, execution, None)
    h_with, _, cb, n_with = _thread_then_read(server.url, execution, THREAD_RESULT)
    assert cb.json()["result_summary"]["result_used_as_evidence"] is False
    assert (h_with.pei(n_with["evaluation_id"])["policy_evaluation_input"]
            == h_null.pei(n_null["evaluation_id"])["policy_evaluation_input"])


def test_thread_content_never_leaks(server, caplog):
    with caplog.at_level(logging.DEBUG):
        h, first, cb, nxt = _thread_then_read(server.url, "EXECUTED", THREAD_RESULT)
        replay = h.result(first["evaluation_id"], result=THREAD_RESULT)
        status = h.client.get(f"{ENDPOINT}/{first['evaluation_id']}")
    for text in (cb.text, replay.text, status.text,
                 json.dumps(h.store.get(first["evaluation_id"]).result_response)):
        assert "SYNTHETIC-BODY-SENTINEL" not in text
        assert "a@example.invalid" not in text
    joined = "\n".join(r.getMessage() for r in caplog.records)
    for leaked in ("SYNTHETIC-BODY-SENTINEL", "a@example.invalid", "message-S1",
                   "thread-S1"):
        assert leaked not in joined, leaked


def test_the_result_body_bound_is_exact(server):
    """A body of exactly MAX_RESULT_BODY_BYTES is accepted; one byte more is
    413 and the state is untouched. Nothing is truncated or nulled."""
    def body_of(size):
        frame = _raw(result="")
        pad = size - len(frame)
        return _raw(result="x" * pad)
    ok_h = Harness(server.url)
    eid = ok_h.pre(SEARCH)["evaluation_id"]
    exact = body_of(MAX_RESULT_BODY_BYTES)
    assert len(exact) == MAX_RESULT_BODY_BYTES
    assert ok_h.result(eid, raw=exact).status_code == 200
    over_h = Harness(server.url)
    eid2 = over_h.pre(SEARCH)["evaluation_id"]
    over = body_of(MAX_RESULT_BODY_BYTES + 1)
    assert len(over) == MAX_RESULT_BODY_BYTES + 1
    r = over_h.result(eid2, raw=over)
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert over_h.status(eid2)["status"] == "PEI_READY" and over_h.index() == 0
    assert MAX_RESULT_BODY_BYTES == 256 * 1024


def test_the_documented_result_example_does_what_its_200_example_says(server):
    """The OpenAPI 'executed' request example, sent for real, must produce the
    documented 200 example's result_summary. A bare {"id": ...} example once
    claimed newly_held_count 1 while teaching nothing."""
    spec = TestClient(create_app(EvaluationStore(), supplier=ProfileSupplier(),
                                 engine=EvaluationEngine(), enable_docs=True)
                      ).get("/openapi.json").json()
    op = spec["paths"][ENDPOINT + "/{evaluation_id}/result"]["post"]
    example = op["requestBody"]["content"]["application/json"]["examples"][
        "executed"]["value"]
    documented = op["responses"]["200"]["content"]["application/json"]["example"]
    h = Harness(server.url)
    pre = h.pre(SEARCH, session=example["session_id"], call_id=example["call_id"],
                tool="send_gmail_message",
                arguments={"to": "recipient@example.invalid",
                           "subject": "SYNTHETIC", "body": "SYNTHETIC"})
    got = h.result(pre["evaluation_id"], session=example["session_id"],
                   call_id=example["call_id"], execution=example["execution"],
                   result=example["result"], request_id=example["request_id"])
    assert got.status_code == 200
    assert got.json()["result_summary"] == documented["result_summary"]
    assert (got.json()["call_index"], got.json()["next_state_index"]) == (
        documented["call_index"], documented["next_state_index"])


def test_after_a_413_the_session_waits_and_only_an_honest_resend_frees_it(server):
    """413 changes nothing: the evaluation stays PEI_READY and its call stays
    pending, so the session's next PRE is refused (SESSION_BUSY). The contract's
    recovery option 1 -- EXECUTED + null, 'result not handed back' -- resolves
    it, learns nothing, and is read as UNKNOWN, not as 'returned nothing'."""
    h = Harness(server.url)
    first = h.pre(SEARCH)
    over = _raw(result="x" * MAX_RESULT_BODY_BYTES)
    assert h.result(first["evaluation_id"], raw=over).status_code == 413
    assert h.status(first["evaluation_id"])["status"] == "PEI_READY"
    blocked = h.pre(READ, call_id="call-2")
    assert h.status(blocked["evaluation_id"])["failure"]["code"] == "SESSION_BUSY"
    cb = h.result(first["evaluation_id"], execution="EXECUTED", result=None,
                  request_id="req-result-recovery")
    assert cb.status_code == 200
    assert cb.json()["result_summary"] == {
        "state_advanced_as_executed_fact": True, "result_present": False,
        "result_used_as_evidence": False, "newly_held_count": 0}
    nxt = h.pre(READ, call_id="call-3")
    f = fields(h.pei(nxt["evaluation_id"]))
    assert f["state.held_identities"]["value"] in (None, [])
    assert f["invariant.requirements_unknown"]["value"] and \
        "R2_observed_flow" in f["invariant.requirements_unknown"]["value"]
    assert "R2_observed_flow" not in (f["invariant.requirements_unmet"]["value"] or [])
