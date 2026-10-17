import threading

from .classifier import StaticClassifier
from .errors import ClassificationError, ServerError, ToolNotFound, UnsupportedProfileSchema
from .metadata import SnapshotMetadataProvider
from .profiles import PROFILE_SCHEMA_VERSION, bind_request, build_record, require_current, schema_hash
from .repository import JsonProfileRepository


class CapabilityService:
    def __init__(self, repository, metadata, classifier, server_id, server_version=None):
        self.repository = repository
        self.metadata = metadata
        self.classifier = classifier
        self.server_id = server_id
        self.server_version = server_version
        self._resolve_lock = threading.RLock()

    def resolve(self, request):
        if PROFILE_SCHEMA_VERSION not in request.supported_versions:
            raise UnsupportedProfileSchema("This server provides profile schema version 1.0.")
        identity = request.tool
        if identity.server != self.server_id:
            raise ToolNotFound("No profile source is configured for the requested MCP server.")
        with self._resolve_lock:
            record = self.repository.get(identity)
            source = "repository"
            if record is None:
                tools = self.metadata.load()
                metadata_tool = next((t for t in tools if t["name"] == identity.tool), None)
                if metadata_tool is None:
                    raise ToolNotFound("The requested tool is not present in the metadata snapshot.")
                binding = {"tool_schema_hash": schema_hash(metadata_tool), "mcp_server_version": self.server_version}
                bind_request(identity, binding)
                results = self.classifier.classify_corpus(tools)
                try:
                    original = results[(identity.server, identity.tool)]
                    if not self.classifier.last_classifier_info:
                        raise ValueError("Core classifier provenance was not recorded.")
                    record = build_record(original, metadata_tool, tools, self.classifier.last_classifier_info, self.server_version)
                except (KeyError, ValueError, TypeError) as exc:
                    raise ClassificationError("Core output or classifier provenance is incomplete.") from exc
                saved = self.repository.save(record)
                if saved is not None:
                    record = saved
                source = "generated"
            bind_request(identity, record["profile"]["tool"])
            require_current(record)
            return {"request_id": request.request_id, "status": "PROFILE_FOUND", **record, "source": source}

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
        repository = JsonProfileRepository(settings.repository_path)
    else:
        from .db_config import DatabaseSettings
        from .postgres_repository import PostgresProfileRepository
        repository = PostgresProfileRepository(DatabaseSettings.load())
    return CapabilityService(repository,
                             SnapshotMetadataProvider(settings.metadata_path, settings.server_id),
                             StaticClassifier(settings.server_id), settings.server_id,
                             settings.mcp_server_version)
