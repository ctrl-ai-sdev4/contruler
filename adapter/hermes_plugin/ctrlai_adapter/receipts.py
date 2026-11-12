"""Local call receipts of the guard loop (2026-11-12).

With the Plugin setting `ctrlai_receipt_dir`, every call the guard loop SETTLES (result
callback ACKED, not required, or permanently failed) appends ONE JSON line to
`<dir>/<session file>.jsonl`: the Hermes session and call ids, the Registry name and the
source the PRE named, the ARSF request / evaluation ids, the control outcome and the
Decision / directive this Adapter received, Handler entries and exits, the POST status,
the execution it reported and the ACK (call_index / next_state_index).

Never written: arguments, the Tool's result, tokens, the ARSF URL. A session file name is
the session id reduced to [A-Za-z0-9._-] plus a short hash of the original id.

Writing happens on one daemon thread fed by a bounded queue, never under the guard loop's
lock and never on the Tool path: a full queue or an I/O error drops the receipt (counted),
it never blocks or fails a call. `adapter/tools/ctrlai_receipt.py` reads these files and
joins them with ARSF's per-evaluation receipts.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import threading
import time

RECEIPT_SCHEMA_VERSION = "1.0"
_SAFE = re.compile(r"[^A-Za-z0-9._-]")
_MAX_QUEUE = 1024


class ReceiptConfigError(ValueError):
    """`ctrlai_receipt_dir` is not a usable absolute directory path."""


def session_file_name(session_id) -> str:
    text = session_id if isinstance(session_id, str) and session_id else "no-session"
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:10]
    return f"{_SAFE.sub('_', text)[:80]}-{digest}.jsonl"


def resolve_dir(value) -> str:
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise ReceiptConfigError("ctrlai_receipt_dir: a directory path")
    path = os.path.expandvars(os.path.expanduser(value.strip()))
    if not os.path.isabs(path):
        raise ReceiptConfigError("ctrlai_receipt_dir: an absolute path (or ~/...)")
    if os.path.exists(path) and not os.path.isdir(path):
        raise ReceiptConfigError("ctrlai_receipt_dir: exists and is not a directory")
    return os.path.normpath(path)


def _tool_of(intake):
    """The `tool` object of the PRE this call sent (from the stored request bytes)."""
    payload = getattr(intake, "payload", None)
    if payload is None:
        return None
    try:
        tool = json.loads(payload).get("tool")
    except Exception:
        return None
    if not isinstance(tool, dict):
        return None
    return {k: tool[k] for k in ("origin", "tool_name", "mcp_server_id", "agent_id") if k in tool}


def snapshot(record) -> dict:
    """A receipt line for one settled LinkRecord (called under the LinkTable lock: no I/O)."""
    intake = record.intake
    return {
        "receipt_schema_version": RECEIPT_SCHEMA_VERSION,
        "kind": "adapter_call",
        "hermes_session_id": record.session_id,
        "call_id": record.call_id,
        "registry_name": record.registry_name,
        "tool": _tool_of(intake),
        "request_id": record.request_id,
        "evaluation_id": record.evaluation_id,
        "intake_outcome": record.intake_outcome,
        "receipt_status": record.receipt_status,
        "control": {"outcome": record.control_outcome,
                    "decision": getattr(intake, "control_decision", None),
                    "directive": getattr(intake, "control_directive", None),
                    "decision_id": getattr(intake, "control_decision_id", None)},
        "permitted": record.permitted,
        "handler": {"entries": record.entries, "exits": record.exits, "exit_kind": record.exit_kind},
        "post": {"received": record.post_received, "status": record.post_status,
                 "error_type": record.post_error_type},
        "execution": record.execution,
        "execution_basis": record.execution_basis,
        "result_delivered": record.result_delivered,
        "settlement": {"callback_state": record.callback_state, "callback_reason": record.callback_reason,
                       "attempts": record.callback_attempts, "ack": record.ack},
        "anomalies": list(record.anomalies),
    }


class ReceiptLog:
    """Bounded queue + one writer thread. `submit()` never blocks and never raises."""

    def __init__(self, directory: str):
        self.directory = resolve_dir(directory)
        self._queue: queue.Queue = queue.Queue(maxsize=_MAX_QUEUE)
        self.counts = {"queued": 0, "written": 0, "dropped": 0, "write_errors": 0}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ctrlai-receipts", daemon=True)
        self._thread.start()

    def submit(self, line: dict) -> None:
        try:
            line = dict(line)
            line["written_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._queue.put_nowait(line)
            self.counts["queued"] += 1
        except Exception:
            self.counts["dropped"] += 1

    def submit_record(self, record) -> None:
        """LinkTable.receipt_sink: snapshot (no I/O) + enqueue."""
        try:
            self.submit(snapshot(record))
        except Exception:
            self.counts["dropped"] += 1

    def _write(self, line: dict) -> None:
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        path = os.path.join(self.directory, session_file_name(line.get("hermes_session_id")))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (json.dumps(line, ensure_ascii=False, sort_keys=True, default=str) + "\n").encode("utf-8"))
        finally:
            os.close(fd)

    def _run(self) -> None:
        while not (self._stop.is_set() and self._queue.empty()):
            try:
                line = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._write(line)
                self.counts["written"] += 1
            except Exception:
                self.counts["write_errors"] += 1
            finally:
                self._queue.task_done()

    def flush(self, timeout: float = 2.0) -> bool:
        end = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.01)
        return not self._queue.unfinished_tasks

    def close(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._thread.join(timeout)
