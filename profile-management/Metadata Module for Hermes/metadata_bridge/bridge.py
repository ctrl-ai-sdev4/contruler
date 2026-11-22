import copy
import logging
import threading
import time
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path
from .storage import read, write, encode
from .contracts import normalize, source_key, validate_event
from .history import archive_completed, validate_ack

logger = logging.getLogger(__name__)

class Bridge:
    """Single process owner. Receipt means local persistence, not server completion."""
    def __init__(self, directory, publisher_id, publisher_epoch, max_events=10000, max_bytes=32*1024*1024, *, identity=None,
                 archive_after_bytes=8*1024*1024, archive_after_events=1000):
        from .identity import validate_identity
        self.identity = validate_identity(identity) if identity is not None else None
        self.path = Path(directory) / "outbox.json"
        self.publisher_id, self.epoch = publisher_id, publisher_epoch
        self.max_events, self.max_bytes = max_events, max_bytes
        if any(type(value) is not int or value <= 0 for value in
               (max_events, max_bytes, archive_after_bytes, archive_after_events)):
            raise ValueError("Outbox limits must be positive integers")
        self.archive_after_bytes = min(archive_after_bytes, max_bytes)
        self.archive_after_events = min(archive_after_events, max_events)
        self.archive_error = None
        self.lock = threading.RLock()
        self.delivery_lock = threading.Lock()
        if self.path.exists():
            stored = self._read()
            if stored.get("sources") and stored.get("identity") != self.identity:
                raise ValueError("Stored owner changed; preserve the old outbox and start an explicit new installation")
            for row in stored["events"]:
                if row["request"].get("identity") != self.identity:
                    raise ValueError("Stored event owner changed; explicit migration required")
                request = row["request"]
                if (request["publisher_id"], request["publisher_epoch"]) != (publisher_id, publisher_epoch):
                    raise ValueError("Stored publisher identity changed; explicit migration required")

    def _read(self):
        state = read(self.path, {"format_version": 1, "sources": {}, "events": []})
        if state.get("format_version") != 1:
            raise ValueError("Unknown outbox format")
        return state

    def _oversized(self, state):
        return len(state["events"]) > self.max_events or len(encode(state).encode("utf-8")) > self.max_bytes

    def _maintain(self, state):
        if (len(state["events"]) < self.archive_after_events and
                len(encode(state).encode("utf-8")) < self.archive_after_bytes):
            return state
        try:
            compacted = archive_completed(self.path, state)
            if self._oversized(compacted):
                # Latest ACK rows are diagnostic history, never pending work.
                # Archive them too if needed to fit a large new snapshot.
                compacted = archive_completed(self.path, compacted, keep_latest=False)
            self.archive_error = None
            return compacted
        except (OSError, ValueError, EOFError, zlib.error) as exc:
            self.archive_error = type(exc).__name__
            logger.warning("Outbox ACK history archive deferred (%s)", self.archive_error)
            return state

    def enqueue_snapshot(self, source, raw_metadata, *, snapshot_complete, collection_generation, trigger="SNAPSHOT_COLLECTED", collected_at=None):
        snapshot = normalize(raw_metadata, source)
        return self._enqueue(source, collection_generation, trigger, collected_at, {
            "event_type": "TOOL_SNAPSHOT", "snapshot_complete": snapshot_complete,
            "normalizer_version": "prototype-1", "declared_tool_count": len(snapshot["tools"]),
            "raw_metadata": raw_metadata})

    def enqueue_status(self, source, status, *, collection_generation, trigger="SOURCE_CHANGED", collected_at=None):
        return self._enqueue(source, collection_generation, trigger, collected_at, {"event_type": "SOURCE_STATUS", "status": status})

    def _enqueue(self, source, generation, trigger, collected_at, fields):
        with self.lock:
            state = self._read()
            key = source_key(source)
            previous = state["sources"].get(key, {"sequence": 0, "generation": -1, "epoch": self.epoch})
            if previous["epoch"] != self.epoch:
                raise ValueError("Epoch changed; explicit migration required")
            if type(generation) is not int or generation <= previous["generation"]:
                raise ValueError("Collection generation must increase for every source event")
            event = {"delivery_schema_version": "1.1" if self.identity is not None else "1.0", "event_id": str(uuid.uuid4()),
                     "publisher_id": self.publisher_id, "publisher_epoch": self.epoch,
                     "source_sequence": previous["sequence"]+1, "source": source,
                     "trigger": trigger, "collected_at": collected_at or datetime.now(timezone.utc).isoformat(), **fields}
            if self.identity is not None:
                event["identity"] = dict(self.identity)
                state["identity"] = dict(self.identity)
            event = copy.deepcopy(event)
            validate_event(event)
            state["sources"][key] = {"sequence": event["source_sequence"], "generation": generation, "epoch": self.epoch}
            state["events"].append({"request": event, "state": "QUEUED", "attempts": 0, "next_attempt": 0, "last_error": None})
            state = self._maintain(state)
            if self._oversized(state):
                raise ValueError("Outbox capacity exceeded; preserve pending/held records and inspect delivery/archive errors")
            write(self.path, state)
            return {"event_id": event["event_id"], "source_sequence": event["source_sequence"], "delivery_state": "QUEUED"}

    def inspect(self):
        with self.lock:
            return self._read()

    def deliver_once(self, publisher):
        """Serialize workers without holding the enqueue lock during network I/O."""
        with self.delivery_lock:
            with self.lock:
                heads, blocked = [], set()
                for row in self._read()["events"]:
                    key = source_key(row["request"]["source"])
                    if row["state"] in {"ACKNOWLEDGED", "STALE"}:
                        continue
                    if key in blocked:
                        continue
                    blocked.add(key)
                    if row["state"] != "HELD" and row["next_attempt"] <= time.time():
                        heads.append(copy.deepcopy(row))
            for row in heads:
                self._deliver_row(row, publisher)
            return len(heads)

    def _deliver_row(self, row, publisher):
        event = row["request"]
        row["attempts"] += 1
        try:
            reply = publisher.send(copy.deepcopy(event))
            validate_ack(event, reply)
            row.update(state="ACKNOWLEDGED", response=reply, last_error=None)
        except Exception as exc:
            self._record_failure(row, exc)
        with self.lock:
            state = self._read()
            current = next(r for r in state["events"] if r["request"]["event_id"] == event["event_id"])
            current.update(row)
            write(self.path, state)
            # Persist delivery completion before optional maintenance. A failure
            # to archive must never turn a valid ACK back into queued work.
            compacted = self._maintain(state)
            if compacted is not state:
                try:
                    write(self.path, compacted)
                except OSError as exc:
                    self.archive_error = type(exc).__name__
                    logger.warning("Outbox ACK history replacement deferred (%s)", self.archive_error)

    @staticmethod
    def _record_failure(row, exc):
        from .publisher import DeliveryError
        if isinstance(exc, DeliveryError) and exc.code == "STALE_EVENT":
            row.update(state="STALE", last_error=exc.code)
        elif isinstance(exc, DeliveryError) and not exc.retryable:
            row.update(state="HELD", last_error=exc.code)
        else:
            import random
            delay = getattr(exc, "retry_after", None)
            if delay is None:
                delay = random.uniform(0.5, 1.0)*min(60, 2**min(row["attempts"], 6))
            row.update(state="RETRY", last_error=type(exc).__name__, next_attempt=time.time()+delay)
