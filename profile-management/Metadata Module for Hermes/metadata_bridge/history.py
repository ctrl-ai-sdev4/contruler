"""Archive only verified completed deliveries; never restore publisher checkpoints."""
import gzip
import hashlib
import os
import tempfile
from pathlib import Path

from .contracts import source_key, validate_event
from .storage import encode


def _sync_directory(directory):
    if os.name != "nt":
        descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def validate_ack(event, reply):
    if any(reply.get(k) != event[k] for k in ("event_id", "source", "source_sequence")):
        raise ValueError("Response binding mismatch")
    if event.get("delivery_schema_version") == "1.1":
        from .identity import connection_id
        if any(reply.get(k) != event[k] for k in ("identity", "publisher_id", "publisher_epoch")):
            raise ValueError("Owner acknowledgement mismatch")
        if connection_id(reply.get("source_connection_id")) is None:
            raise ValueError("Missing source connection acknowledgement")
    if reply.get("result") not in {"APPLIED", "NO_CHANGE"}:
        raise ValueError("Response is not a completed acknowledgement")


def _completed_group(row):
    if row.get("state") != "ACKNOWLEDGED":
        return None
    try:
        event = row["request"]
        validate_event(event)
        validate_ack(event, row["response"])
        if event["event_type"] not in {"TOOL_SNAPSHOT", "SOURCE_STATUS"}:
            return None
        return source_key(event["source"]), event["event_type"]
    except (KeyError, TypeError, ValueError, AttributeError):
        # A local label alone is insufficient permission to discard a request.
        return None


def _write_verified_archive(directory, rows):
    raw = encode({"archive_format_version": 1, "events": rows}).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / ("ack-" + digest + ".json.gz")
    if target.is_symlink():
        raise ValueError("Archive target must not be a symlink")
    if target.exists():
        if gzip.decompress(target.read_bytes()) != raw:
            raise ValueError("Existing archive verification failed")
        _sync_directory(directory)
        _sync_directory(directory.parent)
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(gzip.compress(raw, mtime=0))
            stream.flush()
            os.fsync(stream.fileno())
        if gzip.decompress(temporary.read_bytes()) != raw:
            raise ValueError("Archive verification failed")
        os.replace(temporary, target)
        # Both the file name and a newly created archive directory must be
        # durable before the active file can shrink.
        _sync_directory(directory)
        _sync_directory(directory.parent)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def archive_completed(path, state, *, keep_latest=True):
    """Caller holds Bridge.lock and the storage directory's single owner.

    Content-addressed archives make a crash between archive and active-file
    replacement retryable. Archives contain completed rows, not restorable
    sequence checkpoints. No archive is automatically deleted.
    """
    groups = [_completed_group(row) for row in state["events"]]
    latest = {}
    if keep_latest:
        for index, group in enumerate(groups):
            if group is not None:
                previous = latest.get(group)
                if previous is None or state["events"][index]["request"]["source_sequence"] >= state["events"][previous]["request"]["source_sequence"]:
                    latest[group] = index
    retained = set(latest.values())
    removed = [row for index, row in enumerate(state["events"]) if groups[index] is not None and index not in retained]
    if not removed:
        return state
    _write_verified_archive(Path(path).parent / "ack-history", removed)
    # Preserve every non-events field verbatim, especially identity and sources.
    return {**state, "events": [row for index, row in enumerate(state["events"]) if groups[index] is None or index in retained]}
