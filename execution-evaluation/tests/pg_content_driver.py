"""Runtime driver for the PostgreSQL content-evidence tests (2026-11-30). Not a test module.

Runs PRE evaluations and result settlements against a real PostgreSQL Runtime schema with the
product's own PostgresEvaluationStore / PostgresEvaluationEngine -- the objects the Runtime API
serves -- with no HTTP layer and no profile server (the P1 result is handed in, as
tests/test_postgres_runtime.py does).

Imported by tests/test_postgres_content_evidence.py, and ALSO run as a separate process:

    python -B tests/pg_content_driver.py <config.json>      -> one line "RESULT <json>"

so that "another worker" and "after a restart" are real process boundaries: nothing but the
database, the configuration and the key ring is shared between two invocations.

config.json: {"env_file", "schema", "content": true|false, "key_env": {..ARSF_CONTENT_KEY_*..},
              "steps": [{"op": "pre", ...} | {"op": "result", ...}], "exit_before_commit_of"?: n}
The DB password and the key file are read from the paths given; nothing secret is printed.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(ROOT / "core"), str(ROOT / "tests")]

import catalogue_v11_synthetic as syn                                           # noqa: E402
from capability_supply.catalogue_v11 import accept_active, accept_catalogue      # noqa: E402
from evaluation import load_metadata                                             # noqa: E402
from profiler.classifier import classify_tools                                   # noqa: E402
from profiler.loader import default_config                                       # noqa: E402
from runtime.supplied import SPS_CATALOGUE_1_1, supplied_catalogue               # noqa: E402
from runtime_api.content_key import keyring_from_environment                     # noqa: E402
from runtime_api.d1 import build_d1                                              # noqa: E402
from runtime_api.postgres_db import DBSettings, RuntimeDB                        # noqa: E402
from runtime_api.postgres_engine import PostgresEvaluationEngine                 # noqa: E402
from runtime_api.postgres_store import PostgresEvaluationStore                   # noqa: E402
from runtime_api.state_codec import SnapshotError                                # noqa: E402

OWNER = {"company_id": "test-company", "user_id": "employee-1", "device_id": "device-1"}
ME = "agent@example-corp.test"
NOTION = "notion"
_SUPPLIED = {}


def supplied(server=None):
    """(SuppliedCatalogue, accepted) for one source: the repository's google_workspace example
    metadata, or -- for "notion" -- the structure copy of the Notion tools the local SPS held."""
    server = server or syn.SERVER_ID
    if server not in _SUPPLIED:
        if server == NOTION:
            raw = json.loads((ROOT / "tests" / "fixtures" / "call_contracts" /
                              "notion_sps_local_20261129_structure_tools.json").read_text("utf-8"))["tools"]
        else:
            raw = load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")
        tools = syn.normalized(raw)
        cores = classify_tools(tools, default_config(), server=server)
        cat = syn.build(tools, {c["tool"]: c for c in cores}, server=server)
        active = accept_active(cat["active"], mcp_server_id=server)
        accepted = accept_catalogue(active, cat["p8"], mcp_server_id=server)
        _SUPPLIED[server] = (supplied_catalogue(accepted.entries, accepted.tools, source=SPS_CATALOGUE_1_1,
                                                server=server, refs=accepted.refs), accepted)
    return _SUPPLIED[server]


class Worker:
    """One Runtime worker: its own store and engine objects over a shared database."""

    def __init__(self, db, *, content=False, keys=None, **engine_kwargs):
        self.db = db
        self.store = PostgresEvaluationStore(db)
        self.engine = PostgresEvaluationEngine(db, content_evidence=content, content_keys=keys, **engine_kwargs)

    def pre(self, *, session, call, tool, arguments, owner=None, epoch=None, server=None):
        server = server or syn.SERVER_ID
        body = {"request_id": f"request-{session}-{call}", "session_id": session, "call_id": call,
                "tool": {"origin": "mcp", "mcp_server_id": server, "tool_name": tool},
                "arguments": arguments,
                "context": {"identity": owner or OWNER, "data_source": "SYNTHETIC",
                            "continuity": {"state_epoch": epoch} if epoch else {"session_start": True}}}
        record, _ = self.store.receive(body)
        # The order the Runtime API and its durable job follow (app.receive, postgres_jobs._job):
        # the receipt-time check first, then supply and evaluation; a snapshot this server cannot
        # serve fails the evaluation with STATE_SNAPSHOT_UNSUPPORTED.
        problem = self.engine.continuity_problem(_key(record), body["context"]["continuity"])
        if problem is not None:
            self.store.fail_evaluation(record.evaluation_id, problem)
        elif self.store.begin_profile_supply(record.evaluation_id):
            catalogue, accepted = supplied(server)
            self.store.complete_profile_supply(
                record.evaluation_id, copy.deepcopy(catalogue),
                {"catalogue_id": accepted.catalogue_id, "snapshot_id": accepted.snapshot_id,
                 "supply_mode": "catalogue-1.1", "profile_schema_version": "1.1"},
                profile_refs=copy.deepcopy(accepted.refs))
            try:
                self.engine.on_profile_ready(self.store, record.evaluation_id)
            except SnapshotError as error:
                self.store.fail_evaluation(record.evaluation_id, getattr(error, "code", "STATE_SNAPSHOT_UNSUPPORTED"))
        return self.store.get(record.evaluation_id), problem

    def result(self, record, result, execution="EXECUTED", request_id=None):
        callback = {"request_id": request_id or f"result-{record.session_id}-{record.call_id}",
                    "session_id": record.session_id, "call_id": record.call_id,
                    "execution": execution, "result": result}
        return self.engine.apply_result(self.store, record.evaluation_id, callback)

    def epoch(self, record):
        return self.engine.epoch_for(record)


def _key(record):
    from runtime_api.postgres_store import owner_key
    return owner_key(record)


def fields(record):
    pei = record.pei["policy_evaluation_input"] if "policy_evaluation_input" in (record.pei or {}) else record.pei
    return {f["field"]: f for f in pei["fields"]}


def view(record):
    """What a test compares: status, failure code, and the three evidence fields of the PEI and D1."""
    out = {"evaluation_id": record.evaluation_id, "status": record.status,
           "failure": (record.failure or {}).get("code") if isinstance(record.failure, dict) else record.failure}
    if record.status != "PEI_READY" and record.pei is None:
        return out
    f = fields(record)
    rec, car = f["provenance.recurrences"], f["provenance.CARRIES"]
    d1 = build_d1(record)["policy_evaluation_input"]["evidence_view"]
    out.update({
        "recurrences": {k: rec.get(k) for k in ("state", "value", "why") if k in rec},
        "recurrences_d1": {k: d1["provenance"]["recurrences"].get(k) for k in ("state", "value")},
        "carries": {k: car.get(k) for k in ("state", "value")},
        "trajectory": [{k: t.get(k) for k in ("index", "tool", "execution", "returned_sensitivity")}
                       for t in f["state.trajectory"]["value"] or []]})
    return out


def run(config):
    """Execute config['steps'] in this process; returns the per-step outputs."""
    db = RuntimeDB(DBSettings.from_environment({"ARSF_DB_ENV_FILE": config["env_file"]}), schema=config["schema"])
    try:  # what stops a server from starting: a bad key ring, or the channel on without one
        keys = keyring_from_environment(config.get("key_env") or {}) if config.get("content") else None
        worker = Worker(db, content=bool(config.get("content")), keys=keys)
    except ValueError as error:
        return {"engine_error": str(error)}
    records, out = {}, []
    for step in config["steps"]:
        try:
            if step["op"] == "pre":
                record, problem = worker.pre(session=step["session"], call=step["call"], tool=step["tool"],
                                             arguments=step["arguments"], owner=step.get("owner"),
                                             epoch=step.get("epoch"), server=step.get("server"))
                records[(step["session"], step["call"])] = record
                entry = {**view(record), "continuity_problem": problem}
                if record.status == "PEI_READY":
                    entry["epoch"] = worker.epoch(record)
                out.append(entry)
            elif step["op"] == "result":
                record = records.get((step["session"], step["call"])) or worker.store.get(step["evaluation_id"])
                ack = worker.result(record, step.get("result"), step.get("execution", "EXECUTED"),
                                    request_id=step.get("request_id"))
                out.append({"ack": {k: ack.get(k) for k in ("status", "execution", "call_index", "next_state_index")}})
            else:
                raise ValueError("unknown op")
        except Exception as error:  # reported, never hidden: the caller asserts on it
            out.append({"error": type(error).__name__, "code": getattr(error, "code", None),
                        "message": str(error)[:200]})
    return {"pid": os.getpid(), "key_ids": keys.key_ids if keys else None, "steps": out}


if __name__ == "__main__":
    print("RESULT " + json.dumps(run(json.loads(Path(sys.argv[1]).read_text("utf-8"))), ensure_ascii=False))
