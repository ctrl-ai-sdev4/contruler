import copy
import logging
import threading

from .classifier import StaticClassifier
from .errors import ClassificationError, ServerError, ToolNotFound, UnsupportedProfileSchema
from .metadata import SnapshotMetadataProvider
from .models import ResolveRequest, ToolIdentity
from .profiles import PROFILE_SCHEMA_VERSION, bind_request, build_record, require_current, schema_hash
from .repository import JsonProfileRepository


LOG = logging.getLogger(__name__)


class CapabilityService:
    def __init__(self, repository, metadata, classifier, server_id, server_version=None):
        self.repository = repository
        self.metadata = metadata
        self.classifier = classifier
        self.server_id = server_id
        self.server_version = server_version
        self._resolve_lock = threading.RLock()

    def resolve(self, request):
        return self._resolve(request, {})

    def _resolve(self, request, context):
        if PROFILE_SCHEMA_VERSION not in request.supported_versions:
            raise UnsupportedProfileSchema("This server provides profile schema version 1.0.")
        identity = request.tool
        if identity.server != self.server_id:
            raise ToolNotFound("No profile source is configured for the requested MCP server.")
        with self._resolve_lock:
            record = self.repository.get(identity)
            source = "repository"
            if record is None:
                tools = self._once(context, "metadata", self.metadata.load)
                metadata_tool = next((t for t in tools if t["name"] == identity.tool), None)
                if metadata_tool is None:
                    raise ToolNotFound("The requested tool is not present in the metadata snapshot.")
                binding = {"tool_schema_hash": schema_hash(metadata_tool), "mcp_server_version": self.server_version}
                bind_request(identity, binding)
                results, classifier_info = self._once(context, "classification", lambda: self._classify(tools))
                try:
                    original = results[(identity.server, identity.tool)]
                    if not classifier_info:
                        raise ValueError("Core classifier provenance was not recorded.")
                    record = build_record(original, metadata_tool, tools, classifier_info, self.server_version)
                except (KeyError, ValueError, TypeError) as exc:
                    raise ClassificationError("Core output or classifier provenance is incomplete.") from exc
                saved = self.repository.save(record)
                if saved is not None:
                    record = saved
                source = "generated"
            bind_request(identity, record["profile"]["tool"])
            require_current(record)
            return {"request_id": request.request_id, "status": "PROFILE_FOUND", **record, "source": source}

    @staticmethod
    def _once(context, key, operation):
        # Scope is one request, not a persistent cache: new batches observe new
        # metadata/config on MISS, and repository HIT semantics remain unchanged.
        if key not in context:
            try:
                context[key] = operation()
            except ServerError as exc:
                context[key] = exc
        value = context[key]
        if isinstance(value, ServerError):
            raise value
        return value

    def _classify(self, tools):
        results = self.classifier.classify_corpus(tools)
        return results, copy.deepcopy(self.classifier.last_classifier_info)

    def batch_resolve(self, request):
        if PROFILE_SCHEMA_VERSION not in request.supported_versions:
            raise UnsupportedProfileSchema("This server provides profile schema version 1.0.")
        return self._batch_results(request)

    def _batch_results(self, request, context=None):
        results = []
        context = {} if context is None else context
        # P1 and P2 share the same lock and persistence path. No overlapping
        # first-generation requests can replace an already-issued profile.
        with self._resolve_lock:
            for index, raw_tool in enumerate(request.tools):
                try:
                    identity = ToolIdentity.from_dict(raw_tool)
                    resolved = self._resolve(ResolveRequest(request.request_id, identity, request.supported_versions,
                                                            getattr(request, "snapshot_id", None), getattr(request, "catalogue_id", None)), context)
                    item = {"index": index, "tool": raw_tool, "http_status": 200, **resolved}
                except ServerError as exc:
                    item = {"index": index, "tool": raw_tool, "http_status": exc.status,
                            **exc.as_dict(request.request_id)}
                except Exception:
                    LOG.exception("Unexpected batch item failure at index %s", index)
                    item = {"index": index, "tool": raw_tool, "http_status": 500,
                            "request_id": request.request_id, "status": "INTERNAL_ERROR",
                            "error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error.", "retryable": False}}
                results.append(item)
        return {"request_id": request.request_id, "results": results}


    def readiness(self):
        dependencies = {}
        # A missing/corrupt source makes the service unable to resolve a miss,
        # even though cached requests can still succeed independently.
        with self._resolve_lock:
            for name, check in (("repository", self.repository.check_ready), ("metadata_snapshot", self.metadata.load),
                                ("classifier", self.classifier.check_ready)):
                try:
                    check()
                    dependencies[name] = "READY"
                except ServerError as exc:
                    dependencies[name] = exc.cause_code or exc.code
            ready = all(value == "READY" for value in dependencies.values())
        return (200 if ready else 503), {"status": "READY" if ready else "NOT_READY", "dependencies": dependencies}


def build_service(settings):
    if settings.repository_backend == "json-fixture":
        legacy_path = settings.legacy_repository_path if settings.catalogue_mode else settings.repository_path
        legacy_repository = JsonProfileRepository(legacy_path)
    else:
        from .db_config import DatabaseSettings
        from .postgres_repository import PostgresProfileRepository
        db_settings = DatabaseSettings.load()
        legacy_repository = PostgresProfileRepository(db_settings)
    legacy = CapabilityService(legacy_repository,
                               SnapshotMetadataProvider(settings.metadata_path, settings.server_id),
                               StaticClassifier(settings.server_id), settings.server_id,
                               settings.mcp_server_version)
    if not settings.catalogue_mode:
        return legacy
    from .catalogue_service import CatalogueService
    if settings.repository_backend == "json-fixture":
        from .catalogue_repository import JsonCatalogueRepository
        repository = JsonCatalogueRepository(settings.repository_path)
    else:
        from .postgres_catalogue_repository import PostgresCatalogueRepository
        repository = PostgresCatalogueRepository(db_settings)
    return CatalogueService(repository, legacy_service=legacy)
