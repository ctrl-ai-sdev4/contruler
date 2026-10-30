"""Whole-snapshot classification and validation, outside persistence transactions."""
import copy
from datetime import datetime, timezone
from enum import Enum

from .errors import ClassificationError, InvalidMetadata
from .models import ToolIdentity
from .profiles import CATALOGUE_PROFILE_SCHEMA_VERSION, build_catalogue_record, digest, validate_record


class CatalogueStatus(str, Enum):
    CLASSIFYING = 'CLASSIFYING'
    READY = 'READY'
    ACTIVE = 'ACTIVE'
    FAILED = 'FAILED'
    REVOKED = 'REVOKED'
    INACTIVE = 'INACTIVE'


def source_key(source: dict) -> tuple[str, str]:
    return source['tool_origin'], source.get('agent_id') or source.get('mcp_server_id')


def prepare_catalogue(snapshot, classifier) -> dict:
    try:
        results = classifier.classify_corpus(snapshot.tools)
        info = copy.deepcopy(classifier.last_classifier_info)
        expected = {(source_key(snapshot.source)[1], t['name']) for t in snapshot.tools}
        if len(results) != len(snapshot.tools) or set(results) != expected or not info:
            raise ValueError('Incomplete classifier output')
        binding = {'source': snapshot.source, 'metadata_hash': snapshot.metadata_hash,
                   'classifier': info, 'normalizer_version': snapshot.normalizer_version,
                   'profile_schema_version': CATALOGUE_PROFILE_SCHEMA_VERSION}
        version = digest(binding)
        catalogue_id = 'cat-' + version[7:]
        profiles = [build_catalogue_record(results[(source_key(snapshot.source)[1], t['name'])],
                                           t, snapshot, catalogue_id, info) for t in snapshot.tools]
        catalogue = {'catalogue_id': catalogue_id, 'catalogue_version': version,
                     'snapshot_id': snapshot.snapshot_id, 'normalizer_version': snapshot.normalizer_version,
                     'snapshot_schema_version': snapshot.snapshot_schema_version, 'source': copy.deepcopy(snapshot.source),
                     'metadata_hash': snapshot.metadata_hash, 'classifier_name': info['name'],
                     'classifier_version': info['version'], 'profile_schema_version': CATALOGUE_PROFILE_SCHEMA_VERSION,
                     'status': CatalogueStatus.READY.value,
                     'created_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                     'activated_at': None, 'tool_count': len(snapshot.tools), 'profile_count': len(profiles),
                     'metadata': copy.deepcopy(snapshot.normalized_metadata),
                     'raw_metadata': copy.deepcopy(snapshot.raw_metadata),
                     'profiles': profiles}
        validate_catalogue(catalogue)
        return catalogue
    except (KeyError, ValueError, TypeError) as exc:
        raise ClassificationError('Full-snapshot classification or profile binding failed.') from exc


def validate_catalogue(catalogue: dict) -> None:
    metadata = catalogue['metadata']
    tools, records = metadata['tools'], catalogue['profiles']
    if not tools or len(tools) != len(records) or len(records) != catalogue['profile_count'] or len(tools) != catalogue['tool_count']:
        raise ValueError('Catalogue is incomplete')
    if digest(metadata) != catalogue['metadata_hash'] or metadata['source'] != catalogue['source']:
        raise ValueError('Snapshot hash/source mismatch')
    if catalogue['profile_schema_version'] != CATALOGUE_PROFILE_SCHEMA_VERSION:
        raise ValueError('Catalogue runtime requires Profile Schema 1.1')
    if set(metadata) != {'snapshot_schema_version', 'source', 'tools'}:
        raise ValueError('Normalized snapshot has unsupported fields')
    if metadata['snapshot_schema_version'] != catalogue['snapshot_schema_version']:
        raise ValueError('Snapshot schema version mismatch')
    from .models import nonempty_string
    if not nonempty_string(catalogue['normalizer_version']):
        raise ValueError('Normalizer version is required')
    snapshot_id = 'snap-' + digest({'metadata_hash': catalogue['metadata_hash'],
                                  'normalizer_version': catalogue['normalizer_version']})[7:]
    if catalogue['snapshot_id'] != snapshot_id:
        raise ValueError('Snapshot identity mismatch')
    if tools != sorted(tools, key=lambda t: t['name']):
        raise ValueError('Normalized tools must be sorted by name')
    if records != sorted(records, key=lambda r: r['profile']['tool']['tool_name']):
        raise ValueError('Profiles must be sorted by tool name')
    by_name = {t['name']: t for t in tools}
    if len(by_name) != len(tools):
        raise ValueError('Duplicate metadata identity')
    identities = set()
    from .profiles import schema_hash
    for record in records:
        validate_record(record)
        p = record['profile']
        identity = ToolIdentity.from_dict(p['tool'])
        if identity.key in identities or identity.key[:2] != source_key(catalogue['source']):
            raise ValueError('Duplicate or foreign profile identity')
        identities.add(identity.key)
        if identity.tool not in by_name or identity.schema_hash != schema_hash(by_name[identity.tool]):
            raise ValueError('Tool schema binding mismatch')
        for field in ('snapshot_id', 'catalogue_id', 'metadata_hash', 'profile_schema_version'):
            if p[field] != catalogue[field]:
                raise ValueError('Profile catalogue binding mismatch')
        if p['classifier'] != {'name': catalogue['classifier_name'], 'version': catalogue['classifier_version']}:
            raise ValueError('Classifier binding mismatch')
        for field in ('mcp_server_version', 'agent_version'):
            if p['tool'].get(field) != catalogue['source'].get(field):
                raise ValueError('Source version binding mismatch')
    binding = {'source': catalogue['source'], 'metadata_hash': catalogue['metadata_hash'],
               'classifier': {'name': catalogue['classifier_name'], 'version': catalogue['classifier_version']},
               'normalizer_version': catalogue['normalizer_version'],
               'profile_schema_version': catalogue['profile_schema_version']}
    if catalogue['catalogue_version'] != digest(binding) or catalogue['catalogue_id'] != 'cat-' + digest(binding)[7:]:
        raise ValueError('Catalogue identity mismatch')


class CatalogueImporter:
    def __init__(self, repository):
        self.repository = repository

    def import_local(self, path, origin, source_id, source_version=None):
        from .classifier import StaticClassifier
        from .metadata_normalizer import load_snapshot
        snapshot = load_snapshot(path, origin, source_id, source_version)
        # Classifier configuration participates in the idempotency key. Reclassifying
        # offline is safe; only one immutable catalogue is committed under the lock.
        catalogue = prepare_catalogue(snapshot, StaticClassifier(source_id))
        return self.repository.save_catalogue(catalogue)
