"""JSON-only reference receiver, not a classifier or production Capability Server."""
import threading
from pathlib import Path
from .contracts import digest, source_key, validate_event
from .storage import read, write
from .publisher import DeliveryError

class JsonReceiver:
    def __init__(self, directory, registrations):
        self.path = Path(directory) / "receiver.json"
        self.registrations = registrations
        self.lock = threading.RLock()

    def send(self, event):
        key = source_key(event["source"])
        if self.registrations.get(key) != (event["publisher_id"], event["publisher_epoch"]):
            raise DeliveryError("PUBLISHER_NOT_REGISTERED", False)
        snapshot = validate_event(event)
        with self.lock:
            state = read(self.path, {"format_version": 1, "events": {}, "sources": {}, "snapshots": {}})
            fingerprint = digest(event)
            existing = state["events"].get(event["event_id"])
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise DeliveryError("EVENT_ID_CONFLICT", False)
                return existing["response"]
            previous = state["sources"].get(key, {})
            if event["source_sequence"] <= previous.get("sequence", 0):
                raise DeliveryError("STALE_EVENT", False)
            source_state = dict(previous, sequence=event["source_sequence"], last_confirmed_at=event["collected_at"])
            result = "APPLIED"
            if snapshot is not None:
                metadata_hash = digest(snapshot)
                if previous.get("metadata_hash") == metadata_hash:
                    result = "NO_CHANGE"
                state["snapshots"][metadata_hash] = {"normalized": snapshot, "raw_metadata": event["raw_metadata"]}
                source_state.update(metadata_hash=metadata_hash, tool_count=len(snapshot["tools"]),
                                    status="CONNECTED", available=bool(snapshot["tools"]))
            else:
                source_state.update(status=event["status"], available=False)
            response = {"event_id": event["event_id"], "source": event["source"],
                        "source_sequence": event["source_sequence"], "result": result,
                        "metadata_hash": source_state.get("metadata_hash"), "tool_count": source_state.get("tool_count", 0)}
            state["sources"][key] = source_state
            state["events"][event["event_id"]] = {"fingerprint": fingerprint, "response": response, "request": event}
            write(self.path, state)
            return response
