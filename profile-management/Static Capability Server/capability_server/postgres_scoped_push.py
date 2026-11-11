"""Identity-scoped Push. Only PostgreSQL transactions own durable state/locks."""
import copy
import threading
import uuid
from contextlib import nullcontext

from psycopg import Error as PostgresError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .errors import RepositoryError, ServerError
from .identity import FIELDS, validate_identity
from .postgres_catalogue_repository import PostgresCatalogueRepository
from .push import PushError, PushStore
from .push_contract import source_key, validate_event
from .push_registration import RegistrationError

EMPTY_STATE = {"format_version": 1, "events": {}, "sources": {}, "snapshots": {}}


class PostgresScopedPushStore(PushStore):
    def __init__(self, settings, registrations, token):
        if not isinstance(token, str) or len(token) < 24:
            raise ValueError("Push token must have at least 24 characters")
        self.settings, self.token = settings, token
        self.registrations = registrations
        self.repository = PostgresCatalogueRepository(settings)
        self.check_ready()

    def close(self):
        pass

    def check_ready(self):
        self.repository.check_ready()
        try:
            with self.settings.connect() as connection:
                connection.execute("SELECT source_connection_id, company_id, user_id, device_id, publisher_id, publisher_epoch FROM public.metadata_source_connections LIMIT 0")
                connection.execute("SELECT source_connection_id, state FROM public.metadata_push_state_v2 LIMIT 0")
                connection.execute("SELECT source_connection_id, catalogue_id, status FROM public.metadata_connection_catalogues LIMIT 0")
        except (PostgresError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise RepositoryError("Scoped Push schema unavailable; apply migration 006 separately.") from None

    def apply(self, event, expected_type):
        try:
            if event.get("delivery_schema_version") != "1.1" or event.get("event_type") != expected_type:
                raise ValueError("Identity-scoped Push requires delivery schema 1.1")
            owner = validate_identity(event.get("identity"))
            validate_event(event)
            key = source_key(event["source"])
            self.registration_policy.check(copy.deepcopy(EMPTY_STATE), key, event)
        except RegistrationError as exc:
            raise PushError(exc.code, exc.status) from None
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            raise PushError("INVALID_IDENTITY_PUSH") from None
        source = event["source"]
        source_id = source.get("mcp_server_id") or source.get("agent_id")
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                connection.execute("""INSERT INTO public.metadata_source_connections
                    (source_connection_id, company_id, user_id, device_id, tool_origin, source_id, publisher_id, publisher_epoch)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (company_id,user_id,device_id,tool_origin,source_id) DO NOTHING""",
                    (uuid.uuid4(), *(owner[k] for k in FIELDS), source["tool_origin"], source_id,
                     event["publisher_id"], event["publisher_epoch"]))
                row = connection.execute("""SELECT * FROM public.metadata_source_connections
                    WHERE company_id=%s AND user_id=%s AND device_id=%s AND tool_origin=%s AND source_id=%s
                    FOR UPDATE""", (*(owner[k] for k in FIELDS), source["tool_origin"], source_id)).fetchone()
                if row["publisher_id"] != event["publisher_id"]:
                    raise PushError("SOURCE_OWNER_CONFLICT", 409)
                if row["publisher_epoch"] != event["publisher_epoch"]:
                    raise PushError("EPOCH_CONFLICT", 409)
                cid = str(row["source_connection_id"])
                connection.execute("""INSERT INTO public.metadata_push_state_v2(source_connection_id,state)
                    VALUES (%s,%s) ON CONFLICT DO NOTHING""", (cid, Jsonb(EMPTY_STATE)))
                # A connection row lock serializes registration, state and bindings;
                # unrelated employees do not contend on one global JSON state row.
                worker = _ConnectionPush(self, connection, cid, owner)
                return worker.apply(event, expected_type)
        except ServerError:
            raise
        except (PostgresError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise RepositoryError("Scoped Push transaction failed; all changes rolled back.") from None

    def state_for_identity(self, owner, source_connection_id=None):
        from .scoped_repository import owner_filter
        where, params = owner_filter(owner, source_connection_id)
        try:
            with self.settings.connect() as connection:
                connection.row_factory = dict_row
                rows = connection.execute("""SELECT x.source_connection_id, s.state
                    FROM public.metadata_source_connections x JOIN public.metadata_push_state_v2 s USING(source_connection_id)
                    WHERE """ + where, params).fetchall()
                return {"identity": owner, "connections": {str(r["source_connection_id"]): r["state"] for r in rows}}
        except (PostgresError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise RepositoryError("Scoped Push state lookup failed.") from None


class _ConnectionPush(PushStore):
    identity_scoped = True

    def __init__(self, store, connection, cid, owner):
        self.store, self.connection, self.cid, self.identity = store, connection, cid, owner
        self.registrations = store.registrations
        self.lock = threading.RLock()

    def transaction(self):
        return nullcontext()

    def state(self):
        row = self.connection.execute("SELECT state FROM public.metadata_push_state_v2 WHERE source_connection_id=%s FOR UPDATE", (self.cid,)).fetchone()
        return copy.deepcopy(row["state"])

    def persist(self, state, key, event):
        current = state["sources"][key]
        self.connection.execute("UPDATE public.metadata_connection_catalogues SET status='INACTIVE' WHERE source_connection_id=%s AND status='ACTIVE'", (self.cid,))
        response = state["events"][event["event_id"]]["response"]
        if current.get("available"):
            snapshot = state["snapshots"][current["snapshot_id"]]
            saved = self.store.repository.save_catalogue(snapshot["catalogue"], connection=self.connection, activate=False)
            if saved["status"] == "REVOKED":
                raise PushError("CATALOGUE_REVOKED", 409)
            if saved["status"] not in {"READY", "ACTIVE", "INACTIVE"}:
                raise PushError("CATALOGUE_NOT_READY", 409)
            # Content is immutable and reusable; ACTIVE belongs to the connection.
            self.connection.execute("""INSERT INTO public.metadata_connection_catalogues
                (source_connection_id,catalogue_id,status,activated_at) VALUES (%s,%s,'ACTIVE',CURRENT_TIMESTAMP)
                ON CONFLICT(source_connection_id,catalogue_id) DO UPDATE
                SET status='ACTIVE', activated_at=CURRENT_TIMESTAMP""", (self.cid, saved["catalogue_id"]))
            response.update(snapshot_id=saved["snapshot_id"], metadata_hash=saved["metadata_hash"], catalogue_id=saved["catalogue_id"])
        response.update(identity=copy.deepcopy(self.identity), source_connection_id=self.cid,
                        publisher_id=event["publisher_id"], publisher_epoch=event["publisher_epoch"],
                        storage_backend="postgres-push-scoped")
        self.connection.execute("UPDATE public.metadata_push_state_v2 SET state=%s, updated_at=CURRENT_TIMESTAMP WHERE source_connection_id=%s", (Jsonb(state), self.cid))
        self.connection.execute("UPDATE public.metadata_source_connections SET updated_at=CURRENT_TIMESTAMP WHERE source_connection_id=%s", (self.cid,))
