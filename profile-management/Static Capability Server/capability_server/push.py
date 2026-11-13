"""Authenticated Push protocol with pluggable transactional persistence."""
import copy
from contextlib import nullcontext
import hmac
import threading
from pathlib import Path
from .push_contract import validate_event, source_key, digest
from .push_storage import read, write
from .errors import ServerError, ToolNotFound, UnsupportedProfileSchema
from .classifier import StaticClassifier
from .profiles import build_record, bind_request, require_current
from .push_registration import SourceRegistrations, RegistrationError

class PushError(ServerError):
    def __init__(self, code, status=422):
        super().__init__(code)
        self.code, self.status = code, status

class PushStore:
    def __init__(self, path, registrations, token):
        if not isinstance(token, str) or len(token) < 24:
            raise ValueError("Push token must have at least 24 characters")
        self.path, self.registrations, self.token = Path(path), registrations, token
        self.lock = threading.RLock()
        # OS owner lock is held for the server lifetime.
        from .push_owner import OwnerLock
        self.owner = OwnerLock(self.path.parent)

    def close(self):
        self.owner.close()

    @property
    def registrations(self):
        return self.registration_policy.config

    @registrations.setter
    def registrations(self, config):
        self.registration_policy = SourceRegistrations(config)

    def authenticate(self, header):
        if not isinstance(header, str) or not hmac.compare_digest(header, "Bearer " + self.token):
            raise PushError("PUSH_UNAUTHORIZED", 401)

    def state(self):
        return read(self.path, {"format_version": 1, "events": {}, "sources": {}, "snapshots": {}})

    def transaction(self):
        return nullcontext()

    def persist(self, state, key, event):
        write(self.path, state)

    def apply(self, event, expected_type):
        if isinstance(event, dict) and event.get('delivery_schema_version') == '1.1' and not getattr(self, 'identity_scoped', False):
            raise PushError('SCOPED_MODE_REQUIRED', 409)
        try:
            if event['event_type'] != expected_type:
                raise ValueError("Wrong endpoint")
            normalized = validate_event(event)
            key = source_key(event['source'])
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            raise PushError("INVALID_PUSH") from None
        with self.lock, self.transaction():
            state = self.state()
            try:
                self.registration_policy.check(state, key, event)
            except RegistrationError as exc:
                raise PushError(exc.code, exc.status) from None
            previous_event = state['events'].get(event['event_id'])
            if previous_event:
                if previous_event['fingerprint'] != digest(event):
                    raise PushError("EVENT_ID_CONFLICT", 409)
                return copy.deepcopy(previous_event['response'])
            previous = state['sources'].get(key, {})
            if event['source_sequence'] <= previous.get('sequence', 0):
                raise PushError("STALE_EVENT", 409)
            current = dict(previous, source=event['source'], sequence=event['source_sequence'], last_confirmed_at=event['collected_at'])
            result = 'APPLIED'
            if normalized is not None:
                metadata_hash = digest(normalized)
                source_id = event['source'].get('mcp_server_id') or event['source']['agent_id']
                classifier = StaticClassifier(source_id)
                # Classifier fingerprint is part of the classification identity.
                classifier.check_ready()
                version = classifier._fingerprint()
                snapshot_id = digest({'metadata': metadata_hash, 'classifier': version})
                if previous.get('snapshot_id') == snapshot_id:
                    result = 'NO_CHANGE'
                else:
                    tools = normalized['tools']
                    classifications = classifier.classify_corpus(tools) if tools else {}
                    records = []
                    if event['source']['tool_origin'] == 'MCP':
                        records = [build_record(classifications[(source_id,t['name'])], t, tools,
                                   classifier.last_classifier_info, event['source'].get('source_version')) for t in tools]
                    catalogue = None
                    if tools:
                        from .metadata_normalizer import normalize
                        from .catalogue import prepare_catalogue
                        from datetime import datetime, timezone
                        snapshot = normalize(event['raw_metadata'], event['source']['tool_origin'], source_id, event['source'].get('source_version'))
                        catalogue = prepare_catalogue(snapshot, StaticClassifier(source_id))
                        catalogue.update(status='ACTIVE', activated_at=datetime.now(timezone.utc).isoformat())
                    state['snapshots'][snapshot_id] = {'raw_metadata': event['raw_metadata'], 'normalized': normalized,
                        'classifications': list(classifications.values()), 'records': records, 'catalogue': catalogue}
                current.update(snapshot_id=snapshot_id, metadata_hash=metadata_hash, status='CONNECTED',
                               tool_count=len(normalized['tools']), available=bool(normalized['tools']))
            else:
                current.update(status=event['status'], available=False)
            response = {'event_id': event['event_id'], 'source': event['source'], 'source_sequence': event['source_sequence'],
                        'result': result, 'metadata_hash': current.get('metadata_hash'), 'tool_count': current.get('tool_count',0),
                        'storage_backend': 'json-push', 'snapshot_id': current.get('snapshot_id')}
            state['sources'][key] = current
            state['events'][event['event_id']] = {'fingerprint': digest(event), 'request': event, 'response': response}
            self.persist(state, key, event)
            return response

    def resolve(self, request):
        key = source_key({'tool_origin':'MCP','mcp_server_id':request.tool.server})
        with self.lock:
            state = self.state()
            current = state['sources'].get(key)
            if current is None:
                return None
            if not current.get('available'):
                raise PushError('SOURCE_UNAVAILABLE', 503)
            if '1.0' not in request.supported_versions:
                raise UnsupportedProfileSchema('Pushed MCP profiles use schema 1.0.')
            snapshot = state['snapshots'][current['snapshot_id']]
            record = next((r for r in snapshot['records'] if r['profile']['tool']['tool_name']==request.tool.tool),None)
            if record is None:
                raise ToolNotFound('Tool absent from latest complete Push snapshot.')
            bind_request(request.tool, record['profile']['tool'])
            require_current(record)
            return {'request_id':request.request_id, 'status':'PROFILE_FOUND', 'source':'repository', **copy.deepcopy(record)}

class PushAwareService:
    def __init__(self, legacy, push):
        self.legacy, self.push = legacy, push
    def readiness(self):
        status, body = self.legacy.readiness()
        body = copy.deepcopy(body)
        try:
            with self.push.lock:
                self.push.state()
            body.setdefault('dependencies', {})['push_storage'] = 'READY'
        except (OSError, ValueError, TypeError):
            status = 503
            body['status'] = 'NOT_READY'
            body.setdefault('dependencies', {})['push_storage'] = 'ERROR'
        return status, body
    def resolve(self, request):
        result = self.push.resolve(request)
        return result if result is not None else self.legacy.resolve(request)
    def batch_resolve(self, request):
        from .models import ResolveRequest, ToolIdentity
        results=[]
        for index, raw in enumerate(request.tools):
            try:
                item=self.resolve(ResolveRequest(request.request_id,ToolIdentity.from_dict(raw),request.supported_versions))
                results.append({'index':index,'tool':raw,'http_status':200,**item})
            except ServerError as exc:
                results.append({'index':index,'tool':raw,'http_status':exc.status,**exc.as_dict(request.request_id)})
        return {'request_id':request.request_id,'results':results}

class PushCatalogueRepository:
    """Read-through overlay: Push catalogue and event state share one atomic JSON commit."""
    def __init__(self, fallback, push):
        self.fallback, self.push = fallback, push
    def get_active(self, origin, source_id):
        key=source_key({'tool_origin':origin, 'agent_id' if origin=='HERMES_BUILTIN' else 'mcp_server_id':source_id})
        with self.push.lock:
            state=self.push.state()
            current=state['sources'].get(key)
            if current is None:return self.fallback.get_active(origin,source_id)
            if not current.get('available'):return None
            return copy.deepcopy(state['snapshots'][current['snapshot_id']].get('catalogue'))
    def get_catalogue(self, catalogue_id):
        with self.push.lock:
            for snapshot in self.push.state()['snapshots'].values():
                cat=snapshot.get('catalogue')
                if cat and cat['catalogue_id']==catalogue_id:return copy.deepcopy(cat)
        return self.fallback.get_catalogue(catalogue_id)
    def get_version(self, profile_id, profile_version):
        with self.push.lock:
            for snapshot in self.push.state()['snapshots'].values():
                for record in (snapshot.get('catalogue') or {}).get('profiles',[]):
                    p=record['profile']
                    if (p['profile_id'],p['profile_version'])==(profile_id,profile_version):return copy.deepcopy(record)
        return self.fallback.get_version(profile_id,profile_version)
    def check_ready(self):
        with self.push.lock:self.push.state()
        self.fallback.check_ready()
