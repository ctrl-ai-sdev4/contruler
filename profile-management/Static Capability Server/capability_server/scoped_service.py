"""Bind an immutable owner context to each HTTP lookup; never process-global."""
import copy

from .catalogue_service import CatalogueService
from .errors import InvalidRequest, ServerError
from .identity import connection_id, validate_identity
from .scoped_repository import ScopedCatalogueRepository


class IdentityCatalogueService:
    def __init__(self, store):
        self.store = store

    def for_identity(self, identity, source_connection_id=None):
        try:
            owner = validate_identity(identity)
            cid = connection_id(source_connection_id)
        except (ValueError, TypeError, AttributeError):
            raise InvalidRequest("Valid identity is required; source_connection_id is optional and must be a UUID.") from None
        return _BoundService(ScopedCatalogueRepository(self.store, owner, cid), owner)

    def readiness(self):
        from .classifier import StaticClassifier
        dependencies = {}
        for name, check in (("scoped_repository", self.store.check_ready), ("classifier", StaticClassifier("readiness").check_ready)):
            try:
                check()
                dependencies[name] = "READY"
            except ServerError:
                dependencies[name] = "ERROR"
        ready = all(v == "READY" for v in dependencies.values())
        return (200 if ready else 503), {"status": "READY" if ready else "NOT_READY", "dependencies": dependencies}


class _BoundService:
    def __init__(self, repository, identity):
        self.repository, self.identity = repository, identity
        self.service = CatalogueService(repository)  # No legacy service or fallback.

    def _reply(self, result):
        return dict(result, identity=copy.deepcopy(self.identity), source_connection_id=self.repository.last_connection_id)

    def resolve(self, request):
        return self._reply(self.service.resolve(request))

    def batch_resolve(self, request):
        return self._reply(self.service.batch_resolve(request))

    def active(self, source):
        return self._reply(self.service.active(source))

    def catalogue(self, catalogue_id):
        return self._reply(self.service.catalogue(catalogue_id))

    def version(self, profile_id, profile_version):
        return self._reply(self.service.version(profile_id, profile_version))
