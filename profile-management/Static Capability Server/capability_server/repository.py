import json
import os
import tempfile
import threading
from pathlib import Path

from .errors import RepositoryError
from .models import ToolIdentity

AXES = {"action", "resource", "data", "scope", "side_effect", "egress", "privilege", "impact"}


def validate_profile(profile):
    """Validate the original Core shape without deriving or altering any value."""
    if not isinstance(profile, dict):
        raise ValueError("A profile must be a Core classification object.")
    for key in ("server", "tool"):
        if not isinstance(profile.get(key), str) or not profile[key].strip():
            raise ValueError(f"Profile is missing {key}.")
    for key in ("static_profile", "detail", "fill_state"):
        if not isinstance(profile.get(key), dict) or set(profile[key]) != AXES:
            raise ValueError(f"Profile must preserve all eight Core axes in {key}.")
    for axis, detail in profile["detail"].items():
        if not isinstance(detail, dict) or not {"value", "resolution", "fill_state", "ignorance", "belief"} <= detail.keys():
            raise ValueError(f"Profile is missing belief detail for {axis}.")
        if detail["value"] != profile["static_profile"][axis] or detail["fill_state"] != profile["fill_state"][axis]:
            raise ValueError("Original Core profile forms disagree.")
        if not isinstance(detail["belief"], dict):
            raise ValueError("Core belief must be an object.")
        mass = detail["ignorance"]
        if isinstance(mass, bool) or not isinstance(mass, (int, float)) or not 0 <= mass <= 1:
            raise ValueError("Invalid ignorance mass.")
        for row in detail["belief"].values():
            if not isinstance(row, dict) or not {"bel", "pl", "ignorance", "sources"} <= row.keys():
                raise ValueError("Incomplete belief evidence.")
            for field in ("bel", "pl", "ignorance"):
                number = row[field]
                if isinstance(number, bool) or not isinstance(number, (int, float)) or not 0 <= number <= 1:
                    raise ValueError("Invalid belief mass.")
            if row["bel"] > row["pl"] or not isinstance(row["sources"], list):
                raise ValueError("Invalid belief interval or evidence sources.")
    for key, kind in (("possible", dict), ("relationships", dict), ("runtime_profile", dict), ("unmapped_scopes", list)):
        if not isinstance(profile.get(key), kind):
            raise ValueError(f"Profile is missing Core field {key}.")


class JsonProfileRepository:
    """A single process owns this JSON repository. Stored records are immutable."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def _read(self):
        from .profiles import validate_record
        try:
            try:
                raw = self.path.read_text(encoding="utf-8-sig")
            except FileNotFoundError:
                return []
            doc = json.loads(raw)
            if not isinstance(doc, dict) or type(doc.get("format_version")) is not int:
                raise ValueError("Invalid repository format.")
            if doc["format_version"] == 1 and doc.get("profiles") == []:
                return []
            if doc["format_version"] != 2:
                raise ValueError("Legacy repository: run python -B scripts/migrate_repository.py before use.")
            records = doc.get("profiles")
            if not isinstance(records, list):
                raise ValueError("profiles must be an array.")
            seen = set()
            for record in records:
                validate_record(record)
                tool = record["profile"]["tool"]
                key = (tool["mcp_server_id"], tool["tool_name"])
                if key in seen:
                    raise ValueError("Duplicate identity in repository.")
                seen.add(key)
            return records
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError("Could not read a valid profile repository; inspect the server log.") from exc

    def get(self, identity: ToolIdentity):
        with self._lock:
            return next((record for record in self._read()
                         if (record["profile"]["tool"]["mcp_server_id"], record["profile"]["tool"]["tool_name"])
                         == (identity.server, identity.tool)), None)

    def save(self, record):
        from .profiles import validate_record
        with self._lock:
            temporary = None
            try:
                validate_record(record)
                records = self._read()
                tool = record["profile"]["tool"]
                key = (tool["mcp_server_id"], tool["tool_name"])
                for existing in records:
                    other = existing["profile"]["tool"]
                    if (other["mcp_server_id"], other["tool_name"]) == key:
                        if existing == record:
                            return
                        raise ValueError("Refusing to overwrite an existing immutable Profile record.")
                records.append(record)
                payload = json.dumps({"format_version": 2, "profiles": records},
                                     ensure_ascii=False, indent=2, allow_nan=False) + "\n"
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=self.path.parent,
                                                 prefix=self.path.name + ".", suffix=".tmp", delete=False) as handle:
                    temporary = Path(handle.name)
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            except RepositoryError:
                raise
            except Exception as exc:
                raise RepositoryError("Could not save the generated profile.") from exc
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass

    def check_ready(self):
        with self._lock:
            self._read()
            probe_dir = self.path.parent
            while not probe_dir.exists():
                probe_dir = probe_dir.parent
            try:
                if self.path.exists() and not os.access(self.path, os.W_OK):
                    raise PermissionError("Repository is read-only.")
                # Probe write access without creating or changing the Profile JSON.
                with tempfile.TemporaryFile(dir=probe_dir) as handle:
                    handle.write(b"readiness")
                    handle.flush()
            except OSError as exc:
                raise RepositoryError("Repository is not writable.") from exc
