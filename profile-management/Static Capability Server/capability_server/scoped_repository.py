"""No unowned fallback, including immutable Catalogue/Profile pins."""
from psycopg import Error as PostgresError
from psycopg.rows import dict_row

from .catalogue import validate_catalogue
from .errors import CatalogueNotReady, CatalogueRevoked, RepositoryError, ServerError
from .identity import FIELDS
from .postgres_catalogue_repository import PostgresCatalogueRepository
from .postgres_repository import iso_utc


def owner_filter(owner, cid=None):
    where = " AND ".join("x." + k + "=%s" for k in FIELDS)
    params = tuple(owner[k] for k in FIELDS)
    if cid is not None:
        where += " AND x.source_connection_id=%s"
        params += (cid,)
    return where, params


class ScopedCatalogueRepository:
    def __init__(self, store, owner, cid=None):
        self.store, self.owner, self.cid = store, owner, cid
        self.content = PostgresCatalogueRepository(store.settings)
        self.last_connection_id = None

    def check_ready(self):
        self.store.check_ready()

    def _read(self, clause, params):
        where, owner_params = owner_filter(self.owner, self.cid)
        try:
            with self.store.settings.connect() as connection:
                connection.row_factory = dict_row
                row = connection.execute("""SELECT b.catalogue_id, b.status, b.activated_at, x.source_connection_id
                    FROM public.metadata_source_connections x
                    JOIN public.metadata_connection_catalogues b USING(source_connection_id)
                    WHERE """ + where + " AND " + clause + " ORDER BY b.activated_at DESC LIMIT 1",
                    owner_params + params).fetchone()
                if row is None:
                    return None
                cat = self.content._load(connection, row["catalogue_id"])
                if cat is None:
                    raise RepositoryError("Owned Catalogue content is missing.")
                if cat["status"] == "REVOKED":
                    raise CatalogueRevoked("Catalogue was revoked.")
                if cat["status"] not in {"READY", "ACTIVE", "INACTIVE"}:
                    raise CatalogueNotReady("Catalogue content is not published.")
                cat.update(status=row["status"], activated_at=iso_utc(row["activated_at"]),
                           source_connection_id=str(row["source_connection_id"]))
                validate_catalogue(cat)
                self.last_connection_id = cat["source_connection_id"]
                return cat
        except ServerError:
            raise
        except (PostgresError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise RepositoryError("Identity-scoped Catalogue lookup failed.") from None

    def get_active(self, origin, source_id):
        return self._read("x.tool_origin=%s AND x.source_id=%s AND b.status='ACTIVE'", (origin, source_id))

    def get_catalogue(self, catalogue_id):
        return self._read("b.catalogue_id=%s", (catalogue_id,))

    def get_version(self, profile_id, profile_version):
        cat = self._read("EXISTS (SELECT 1 FROM public.static_capability_profiles p WHERE p.catalogue_id=b.catalogue_id AND p.profile_id=%s AND p.profile_version=%s)", (profile_id, profile_version))
        if cat is None:
            return None
        return next((r for r in cat["profiles"] if (r["profile"]["profile_id"], r["profile"]["profile_version"]) == (profile_id, profile_version)), None)
