"""PostgreSQL adapter for the existing unsigned Profile contract; no DDL or updates."""
import copy
from datetime import timezone
import json

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .errors import RepositoryError
from .profiles import timestamp, validate_record
from .repository import AXES

COLUMNS = ("profile_id", "profile_version", "profile_schema_version", "mcp_server_id", "mcp_server_version",
           "tool_name", "tool_schema_hash", "action", "resource", "data", "scope", "side_effect",
           "privilege", "egress", "impact", "classifier_name", "classifier_version", "metadata_hash",
           "issued_at", "expires_at", "integrity_algorithm", "integrity_key_id", "integrity_signature",
           "core_result", "integrity_digest")
SELECT_COLUMNS = ", ".join(COLUMNS)
TABLE = "public.static_capability_profiles"


def iso_utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value is not None else None


def record_to_row(record):
    validate_record(record)
    p, integrity = record["profile"], record["integrity"]
    expected = {"profile_id", "profile_version", "profile_schema_version", "tool", "capability", "classifier",
                "metadata_hash", "issued_at", "expires_at", "core_result"}
    if "catalogue_id" in p:
        expected |= {"snapshot_id", "catalogue_id"}
    # Fail closed instead of silently discarding fields unsupported by this table.
    if (set(p) != expected or set(p["classifier"]) != {"name", "version"}
            or set(p["tool"]) - {"tool_origin", "agent_id", "agent_version", "mcp_server_id", "mcp_server_version", "tool_name", "tool_schema_hash"}
            or set(integrity) != ({"digest_algorithm", "profile_digest", "signature_status", "key_id", "signature"} if p["profile_schema_version"] == "1.1" else {"digest_algorithm", "profile_digest", "signature_status"})):
        raise ValueError("Unsupported Profile extension; lossless persistence is required.")
    row = {key: p[key] for key in ("profile_id", "profile_version", "profile_schema_version", "metadata_hash", "core_result")}
    row.update({key: p["tool"].get(key) for key in ("mcp_server_id", "mcp_server_version", "tool_name", "tool_schema_hash")})
    if "catalogue_id" in p:
        row.update({key: p[key] for key in ("snapshot_id", "catalogue_id")})
        row.update({key: p["tool"].get(key) for key in ("tool_origin", "agent_id", "agent_version")})
    row.update(p["capability"])
    row.update(classifier_name=p["classifier"]["name"], classifier_version=p["classifier"]["version"],
               issued_at=timestamp(p["issued_at"]),
               expires_at=timestamp(p["expires_at"]) if p["expires_at"] else None,
               integrity_algorithm=integrity["digest_algorithm"], integrity_key_id=None,
               integrity_signature=None, integrity_digest=integrity["profile_digest"])
    # Timestamps in the current producer are canonical UTC. Reject alternate spellings
    # that this TIMESTAMPTZ schema cannot reproduce exactly (digest includes the text).
    if row_to_record(row) != record:
        raise ValueError("Profile is not losslessly representable by the current DB schema.")
    return row


def row_to_record(row):
    if row["integrity_key_id"] is not None or row["integrity_signature"] is not None:
        raise ValueError("Signed rows are not supported by the current unsigned API contract.")
    tool = {key: row[key] for key in ("mcp_server_id", "tool_name", "tool_schema_hash")}
    if row["mcp_server_version"] is not None:
        tool["mcp_server_version"] = row["mcp_server_version"]
    if row.get("catalogue_id") is not None:
        tool["tool_origin"] = row["tool_origin"]
        if row["tool_origin"] == "HERMES_BUILTIN":
            tool.update(agent_id=row["agent_id"], agent_version=row["agent_version"])
    profile = {key: row[key] for key in ("profile_id", "profile_version", "profile_schema_version", "metadata_hash")}
    profile.update(tool=tool, capability={axis: copy.deepcopy(row[axis]) for axis in AXES},
                   classifier={"name": row["classifier_name"], "version": row["classifier_version"]},
                   issued_at=iso_utc(row["issued_at"]), expires_at=iso_utc(row["expires_at"]),
                   core_result=copy.deepcopy(row["core_result"]))
    if row.get("catalogue_id") is not None:
        profile.update(snapshot_id=row["snapshot_id"], catalogue_id=row["catalogue_id"])
    record = {"profile": profile, "integrity": {"digest_algorithm": row["integrity_algorithm"],
              "profile_digest": row["integrity_digest"], "signature_status": "NOT_CONFIGURED"}}
    if profile["profile_schema_version"] == "1.1":
        record["integrity"].update(key_id=row["integrity_key_id"], signature=row["integrity_signature"])
    validate_record(record)
    return record


def content_without_issuance(record):
    profile = copy.deepcopy(record["profile"])
    profile.pop("issued_at")
    return profile


class PostgresProfileRepository:
    def __init__(self, settings):
        self.settings = settings

    def _get(self, connection, server, tool):
        # Deterministic latest-issued version; expiration is checked by the service,
        # not hidden as MISS, just as with the previous repository.
        row = connection.execute(
            f"SELECT {SELECT_COLUMNS} FROM {TABLE} p WHERE mcp_server_id = %s AND tool_name = %s "
            "AND profile_schema_version = '1.0' AND (to_jsonb(p)->>'catalogue_id') IS NULL "
            "ORDER BY issued_at DESC, created_at DESC, profile_version DESC LIMIT 1",
            (server, tool)).fetchone()
        return row_to_record(row) if row is not None else None

    def get(self, identity):
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                return self._get(connection, identity.server, identity.tool)
        except Exception:
            raise RepositoryError("PostgreSQL Profile lookup failed; this is not a Profile MISS.") from None

    def save(self, record):
        try:
            row = record_to_row(record)
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                # Serialize competing first inserts across server processes.
                identity_key = json.dumps([row["mcp_server_id"], row["tool_name"]], ensure_ascii=True)
                connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (identity_key,))
                existing = self._get(connection, row["mcp_server_id"], row["tool_name"])
                if existing is not None:
                    if existing == record:
                        return existing
                    if (existing["profile"]["profile_version"] == row["profile_version"]
                            and content_without_issuance(existing) == content_without_issuance(record)):
                        # A competing MISS generated the same immutable content at a
                        # different time. Keep its original timestamp and digest.
                        return existing
                    raise ValueError("Refusing to replace the existing immutable Tool Profile.")
                values = [Jsonb(row[key]) if key in AXES or key == "core_result" else row[key] for key in COLUMNS]
                inserted = connection.execute(
                    f"INSERT INTO {TABLE} ({SELECT_COLUMNS}) VALUES ({', '.join(['%s'] * len(COLUMNS))}) "
                    f"ON CONFLICT (profile_id, profile_version) DO NOTHING RETURNING {SELECT_COLUMNS}", values).fetchone()
                if inserted is None:
                    # Never overwrite a conflicting immutable row, even if inserted
                    # by a client that doesn't follow the advisory-lock protocol.
                    old = connection.execute(f"SELECT {SELECT_COLUMNS} FROM {TABLE} WHERE profile_id = %s AND profile_version = %s",
                                             (row["profile_id"], row["profile_version"])).fetchone()
                    canonical = row_to_record(old)
                    if content_without_issuance(canonical) != content_without_issuance(record):
                        raise ValueError("Immutable version collision.")
                    return canonical
                return row_to_record(inserted)
        except Exception:
            raise RepositoryError("PostgreSQL Profile insert failed or an immutable record conflicts.") from None

    def check_ready(self):
        try:
            with self.settings.connect() as connection:
                if not connection.pgconn.ssl_in_use:
                    raise ValueError("SSL required")
                connection.execute(f"SELECT {SELECT_COLUMNS} FROM {TABLE} LIMIT 0")
                privileges = connection.execute(
                    "SELECT has_table_privilege(current_user, %s, 'SELECT'), "
                    "has_table_privilege(current_user, %s, 'INSERT')", (TABLE, TABLE)).fetchone()
                if not all(privileges):
                    raise ValueError("Repository privileges missing")
        except Exception:
            raise RepositoryError("PostgreSQL repository is not ready.") from None
