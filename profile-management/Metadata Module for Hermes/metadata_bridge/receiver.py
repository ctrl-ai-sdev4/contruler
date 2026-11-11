"""JSON-only reference receiver, not a classifier or production Capability Server."""
import threading
from pathlib import Path
from .contracts import digest, validate_event, delivery_source_key, delivery_event_key
from .storage import read, write
from .publisher import DeliveryError

class JsonReceiver:
    def __init__(self, directory, registrations=None, *, publishers=None):
        self.path = Path(directory) / "receiver.json"
        self.registrations = registrations or {}
        self.publishers = publishers
        self.lock = threading.RLock()

    def send(self, event):
        key = delivery_source_key(event)
        event_key = delivery_event_key(event)
        snapshot = validate_event(event)
        with self.lock:
            state = read(self.path, {"format_version": 1, "events": {}, "sources": {}, "snapshots": {}})
            identity = (event["publisher_id"], event["publisher_epoch"])
            if self.publishers is None:
                if self.registrations.get(key) != identity:
                    raise DeliveryError("PUBLISHER_NOT_REGISTERED", False)
            else:
                if self.publishers.get(identity[0]) != identity[1]:
                    raise DeliveryError("PUBLISHER_NOT_REGISTERED", False)
                owner = state.get("registrations", {}).get(key)
                if owner is None:
                    for record in state["events"].values():
                        if delivery_source_key(record["request"]) == key:
                            request = record["request"]
                            owner = [request["publisher_id"], request["publisher_epoch"]]
                            break
                if owner is not None and tuple(owner) != identity:
                    raise DeliveryError("SOURCE_OWNER_CONFLICT", False)
                state.setdefault("registrations", {})[key] = list(identity)
            fingerprint = digest(event)
            existing = state["events"].get(event_key)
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
            if event.get("delivery_schema_version") == "1.1":
                import uuid
                response.update(identity=dict(event["identity"]), publisher_id=event["publisher_id"],
                                publisher_epoch=event["publisher_epoch"],
                                source_connection_id=str(uuid.uuid5(uuid.NAMESPACE_URL, key)))
            state["events"][event_key] = {"fingerprint": fingerprint, "response": response, "request": event}
            write(self.path, state)
            return response
