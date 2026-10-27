"""Explicit Legacy 1.0 / Catalogue 1.1 negotiation and exact immutable pins."""
from .catalogue import source_key, validate_catalogue
from .errors import (CatalogueNotFound, CatalogueNotReady, CatalogueRevoked, CatalogueToolNotFound,
                     MetadataRequired, ProfileValidationError, SnapshotMismatch, UnsupportedProfileSchema)
from .models import ToolIdentity, ToolOrigin
from .profiles import CATALOGUE_PROFILE_SCHEMA_VERSION, LEGACY_PROFILE_SCHEMA_VERSION, bind_request, require_current
from .service import CapabilityService


class CatalogueService(CapabilityService):
    def __init__(self, repository, legacy_service=None):
        import threading
        self.repository = repository
        self.legacy_service = legacy_service
        self._resolve_lock = threading.RLock()

    @staticmethod
    def _legacy_mode(request):
        return (not request.catalogue_id and not request.snapshot_id
                and CATALOGUE_PROFILE_SCHEMA_VERSION not in request.supported_versions
                and LEGACY_PROFILE_SCHEMA_VERSION in request.supported_versions)

    @staticmethod
    def _usable(catalogue):
        if catalogue is None:
            raise CatalogueNotFound('Catalogue does not exist.')
        if catalogue['status'] == 'REVOKED':
            raise CatalogueRevoked('Catalogue was revoked and cannot be used.')
        if catalogue['status'] not in {'ACTIVE', 'INACTIVE'}:
            raise CatalogueNotReady('Catalogue is not a complete published version.')
        if catalogue['profile_schema_version'] != CATALOGUE_PROFILE_SCHEMA_VERSION:
            raise UnsupportedProfileSchema('Catalogue requires Profile Schema 1.1.')
        try:
            validate_catalogue(catalogue)
        except (KeyError, TypeError, ValueError):
            raise ProfileValidationError('Catalogue content or binding validation failed.') from None
        return catalogue

    def _resolve(self, request, context):
        if self._legacy_mode(request):
            if self.legacy_service is None or request.tool.origin != ToolOrigin.MCP:
                raise UnsupportedProfileSchema('Legacy 1.0 is available only for configured MCP sources.')
            return self.legacy_service._resolve(request, context)
        if CATALOGUE_PROFILE_SCHEMA_VERSION not in request.supported_versions:
            raise UnsupportedProfileSchema('Catalogue mode requires Profile Schema 1.1 support.')
        identity = request.tool
        if request.catalogue_id:
            catalogue = self._once(context, ('pin', request.catalogue_id),
                                   lambda: self.repository.get_catalogue(request.catalogue_id))
            catalogue = self._usable(catalogue)
        elif context.get('batch_catalogue') is not None:
            catalogue = context['batch_catalogue']
        else:
            catalogue = self._once(context, ('active', identity.origin.value, identity.source_id),
                                   lambda: self.repository.get_active(identity.origin.value, identity.source_id))
            if catalogue is None:
                raise MetadataRequired('No validated ACTIVE 1.1 catalogue exists for this source.')
            catalogue = self._usable(catalogue)
        if context.get('batch'):
            context['batch_catalogue'] = catalogue
        if source_key(catalogue['source']) != identity.key[:2]:
            raise SnapshotMismatch('Tool source differs from the selected Catalogue source.')
        if request.snapshot_id is not None and request.snapshot_id != catalogue['snapshot_id']:
            raise SnapshotMismatch('Requested Snapshot differs from the selected Catalogue.')
        record = next((r for r in catalogue['profiles'] if ToolIdentity.from_dict(r['profile']['tool']).key == identity.key), None)
        if record is None:
            raise CatalogueToolNotFound('Tool is absent from the selected complete Snapshot.')
        bind_request(identity, record['profile']['tool'])
        require_current(record)
        return {'request_id': request.request_id, 'status': 'PROFILE_FOUND', 'source': 'repository',
                'catalogue_id': catalogue['catalogue_id'], 'snapshot_id': catalogue['snapshot_id'], **record}

    def batch_resolve(self, request):
        if self._legacy_mode(request):
            if self.legacy_service is None:
                raise UnsupportedProfileSchema('Legacy MCP 1.0 is not configured.')
            return self.legacy_service.batch_resolve(request)
        if CATALOGUE_PROFILE_SCHEMA_VERSION not in request.supported_versions:
            raise UnsupportedProfileSchema('Catalogue mode requires Profile Schema 1.1 support.')
        context = {'batch': True}
        if request.catalogue_id:
            catalogue = self._usable(self.repository.get_catalogue(request.catalogue_id))
            context[('pin', request.catalogue_id)] = catalogue
            context['batch_catalogue'] = catalogue
        return self._batch_results(request, context)

    def catalogue(self, catalogue_id):
        catalogue = self._usable(self.repository.get_catalogue(catalogue_id))
        snapshot = {'snapshot_id': catalogue['snapshot_id'], 'normalizer_version': catalogue['normalizer_version'],
                    'metadata_hash': catalogue['metadata_hash'], **catalogue['metadata']}
        header = {key: value for key, value in catalogue.items() if key not in {'metadata', 'raw_metadata', 'profiles'}}
        return {'status': 'CATALOGUE_FOUND', 'catalogue': header, 'snapshot': snapshot, 'profiles': catalogue['profiles']}

    def active(self, source):
        allowed = {'tool_origin','mcp_server_id','mcp_server_version','agent_id','agent_version'}
        if source.keys() - allowed:
            from .errors import InvalidToolIdentity
            raise InvalidToolIdentity('Unsupported source query fields.')
        identity = ToolIdentity.from_dict({**source, 'tool_name': '__source_lookup__'})
        catalogue = self.repository.get_active(identity.origin.value, identity.source_id)
        if catalogue is None:
            raise MetadataRequired('No validated ACTIVE 1.1 catalogue exists for this source.')
        catalogue = self._usable(catalogue)
        bind_request(identity, catalogue['source'])
        return {key: catalogue[key] for key in ('catalogue_id', 'catalogue_version', 'snapshot_id', 'metadata_hash',
                'normalizer_version', 'snapshot_schema_version', 'classifier_name', 'classifier_version',
                'profile_schema_version', 'tool_count', 'profile_count', 'status', 'activated_at', 'source')} | {
                'tool_origin': catalogue['source']['tool_origin'], 'active': True}

    def version(self, profile_id, profile_version):
        record = self.repository.get_version(profile_id, profile_version)
        if record is None:
            from .errors import ToolNotFound
            raise ToolNotFound('Profile version does not exist.')
        return {'status': 'PROFILE_FOUND', **record}

    def readiness(self):
        from .classifier import StaticClassifier
        from .errors import ServerError
        dependencies = {}
        for name, check in (("repository", self.repository.check_ready),
                            ("metadata_storage", self.repository.check_ready),
                            ("classifier", StaticClassifier("readiness").check_ready)):
            try:
                check()
                dependencies[name] = "READY"
            except ServerError as exc:
                dependencies[name] = exc.cause_code or exc.code
        ready = all(v == "READY" for v in dependencies.values())
        return (200 if ready else 503), {"status": "READY" if ready else "NOT_READY", "dependencies": dependencies}
