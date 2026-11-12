"""Regression tests for reserved sessions, missing state and bounded supply wait.

RDS cases use the same opt-in isolated-schema fixture as the Runtime tests.
"""
import copy
import io
import json
import uuid
import urllib.error

import pytest

from test_postgres_runtime import database, supplied, request, prepare, callback, OWNER
from runtime_api.postgres_store import PostgresEvaluationStore, owner_key
from runtime_api.postgres_engine import PostgresEvaluationEngine
from runtime_api.postgres_db import RuntimeDB
from runtime_api.postgres_jobs import DurableSupplier
from runtime_api.session_lifecycle import SessionStateError
from runtime_api.catalogue_supply import CatalogueSupplier
from runtime_api.state_codec import SnapshotError
from capability_supply.errors import CataloguePending, CatalogueUnavailable


def test_initial_failure_followed_by_bound_call_initializes_same_session(database, supplied):
    store = PostgresEvaluationStore(database)
    first, _ = store.receive(request())
    epoch = PostgresEvaluationEngine(database).epoch_for(first)
    store.fail_evaluation(first.evaluation_id, 'METADATA_WAIT_TIMEOUT', retryable=True)
    body = request(session=first.session_id, call='after-initial-failure', epoch=epoch)
    assert PostgresEvaluationEngine(database).continuity_problem(owner_key(first), {'state_epoch': epoch}) is None
    _, engine, later = prepare(database, supplied, body)
    row = database.row('runtime_sessions', owner_key(first), key_column='session_key')
    assert row['generation'] == epoch and row['lifecycle'] == 'ACTIVE' and row['initialized_at'] is not None
    assert later.d1_context['trajectory_index'] == 0
    assert store.get(first.evaluation_id).failure['code'] == 'METADATA_WAIT_TIMEOUT'
    assert store.receive(first.request)[1] is False  # terminal failure never rerun


def test_initialization_still_rejects_wrong_epoch(database):
    store = PostgresEvaluationStore(database)
    rec, _ = store.receive(request())
    assert PostgresEvaluationEngine(database).continuity_problem(owner_key(rec), {'state_epoch': 'wrong'}) == 'SESSION_CONTINUITY_LOST'


def test_active_payload_missing_is_not_reinitialized(database, supplied):
    store, engine, record = prepare(database, supplied)
    with database.atomic(owner_key(record)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} SET payload=NULL WHERE session_key=%s', (owner_key(record),))
    assert engine.continuity_problem(owner_key(record), {'state_epoch': engine.epoch_for(record)}) == 'SESSION_STATE_MISSING'
    assert engine.continuity_problem(owner_key(record), {'session_start': True}) == 'SESSION_STATE_MISSING'
    assert database.row('runtime_sessions', owner_key(record), key_column='session_key')['payload'] is None


def test_fake_initializing_with_completed_pre_is_rejected(database, supplied):
    _, engine, record = prepare(database, supplied)
    with database.atomic(owner_key(record)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} '
                     "SET payload=NULL,state_version=0,lifecycle='INITIALIZING',initialized_at=NULL WHERE session_key=%s",
                     (owner_key(record),))
    assert engine.continuity_problem(owner_key(record), {'state_epoch': engine.epoch_for(record)}) == 'SESSION_STATE_INCONSISTENT'


def test_unknown_continuation_creates_refusal_not_new_state(database):
    store = PostgresEvaluationStore(database)
    rec, _ = store.receive(request(epoch='unknown-generation'))
    assert rec.status == 'FAILED' and rec.failure['code'] == 'SESSION_STATE_MISSING'
    row = database.row('runtime_sessions', owner_key(rec), key_column='session_key')
    assert row['lifecycle'] == 'CLOSED' and row['payload'] is None
    assert store.receive(rec.request)[0] == rec


def test_closed_session_rejects_new_call_but_retains_ack(database, supplied):
    store, engine, record = prepare(database, supplied)
    ack = engine.apply_result(store, record.evaluation_id, callback(record))
    engine.close_session(owner_key(record))
    assert engine.continuity_problem(owner_key(record), {'state_epoch': engine.epoch_for(record)}) == 'SESSION_CLOSED'
    assert engine.apply_result(store, record.evaluation_id, callback(record)) == ack


def test_snapshot_incompatibility_is_distinct_from_db_unavailability(database, supplied):
    _, engine, record = prepare(database, supplied)
    row = database.row('runtime_sessions', owner_key(record), key_column='session_key')
    row['payload']['build_id'] = 'another-build'
    with database.atomic(owner_key(record)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_sessions")} SET payload=%s WHERE session_key=%s',
                     (database.json(row['payload']), owner_key(record)))
    assert engine.continuity_problem(owner_key(record), {'state_epoch': engine.epoch_for(record)}) == 'STATE_SNAPSHOT_UNSUPPORTED'


@pytest.mark.parametrize('http,code,cause,path,pending', [
    (428,'METADATA_REQUIRED','METADATA_NOT_AVAILABLE','/v1/capability-profiles/catalogues/active',True),
    (410,'CATALOGUE_REVOKED',None,'/v1/capability-profiles/catalogues/active',False),
    (428,'METADATA_REQUIRED','CATALOGUE_REVOKED','/v1/capability-profiles/catalogues/active',False),
    (404,'CATALOGUE_NOT_FOUND',None,'/v1/capability-profiles/catalogues/cat-fixture',False),
    (428,'METADATA_REQUIRED','METADATA_NOT_AVAILABLE','/v1/capability-profiles/catalogues/cat-fixture',False),
])
def test_only_explicit_p9_preparation_is_retryable(monkeypatch,http,code,cause,path,pending):
    import capability_supply.catalogue_v11 as transport
    body={'error':{'code':code,'cause_code':cause}}
    def fail(*args,**kwargs):
        raise urllib.error.HTTPError('http://fixture'+path,http,'fixture',{},io.BytesIO(json.dumps(body).encode()))
    monkeypatch.setattr(transport.urllib.request,'urlopen',fail)
    with pytest.raises(CatalogueUnavailable) as raised:
        transport._get_json('http://fixture'+path,timeout=1,what='fixture')
    assert isinstance(raised.value,CataloguePending) is pending


def test_metadata_wait_timeout_preserves_initializing_and_is_bounded(database):
    store = PostgresEvaluationStore(database, metadata_max_attempts=2)
    rec,_=store.receive(request())
    store.begin_profile_supply(rec.evaluation_id)
    store.defer_metadata(rec.evaluation_id)
    assert store.get(rec.evaluation_id).status=='RESOLVING_PROFILE'
    store.defer_metadata(rec.evaluation_id)
    assert store.get(rec.evaluation_id).failure == {'code':'METADATA_WAIT_TIMEOUT','retryable':True}
    assert database.row('runtime_sessions',owner_key(rec),key_column='session_key')['lifecycle']=='INITIALIZING'
    assert store.receive(rec.request)[0].status=='FAILED'


def test_metadata_wait_survives_worker_recreation_then_completes(database,tools,monkeypatch):
    import catalogue_v11_synthetic as syn
    from profiler.classifier import classify_tools
    from profiler.loader import default_config
    import runtime_api.catalogue_supply as supply
    normalized=syn.normalized(tools)
    cores=classify_tools(normalized,default_config(),server=syn.SERVER_ID)
    cat=syn.build(normalized,{c['tool']:c for c in cores})
    store=PostgresEvaluationStore(database)
    rec,_=store.receive(request())
    phase={'ready':False,'p9':0}
    def active(*args,**kwargs):
        phase['p9']+=1
        if not phase['ready']: raise CataloguePending('fixture preparation')
        return {**copy.deepcopy(cat['active']),'identity':OWNER,'source_connection_id':'fixture-connection'}
    monkeypatch.setattr(supply,'get_active',active)
    monkeypatch.setattr('capability_supply.catalogue_v11.get_catalogue',
        lambda *a,**kw:{**copy.deepcopy(cat['p8']),'identity':OWNER,'source_connection_id':'fixture-connection'})
    def new_worker():
        s=PostgresEvaluationStore(database)
        e=PostgresEvaluationEngine(database)
        supplier=CatalogueSupplier('http://fixture',synchronous=True)
        supplier.on_profile_ready=e.on_profile_ready
        return DurableSupplier(database,supplier,s,e)
    new_worker()._job(rec.evaluation_id)
    row=database.row('runtime_evaluations',rec.evaluation_id)
    assert row['status']=='RESOLVING_PROFILE' and row['supply_wait_attempts']==1
    deadline=row['supply_deadline_at']
    phase['ready']=True
    new_worker()._job(rec.evaluation_id)
    assert phase['p9']==1  # an early competing Task must respect persisted backoff
    with database.atomic(owner_key(rec)) as conn:
        conn.execute(f'UPDATE {database.table("runtime_evaluations")} '
                     "SET supply_next_attempt_at=clock_timestamp()-interval '1 second' WHERE evaluation_id=%s",
                     (rec.evaluation_id,))
    new_worker()._job(rec.evaluation_id)
    assert store.get(rec.evaluation_id).status=='PEI_READY'
    assert database.row('runtime_evaluations',rec.evaluation_id)['supply_deadline_at']==deadline
    assert phase['p9']==2


def test_migration_002_backfills_without_erasing_state(database):
    db=RuntimeDB(database.settings,schema='ctrlai_runtime_test_'+uuid.uuid4().hex)
    try:
        db.migrate(target=1)
        with db.connection() as conn:
            for key,payload,version in [('pristine',None,0),('active',{'fixture':'keep'},2),('inconsistent',None,1)]:
                conn.execute(f'INSERT INTO {db.table("runtime_sessions")} '
                             '(session_key,company_id,user_id,device_id,session_id,generation,payload,state_version) '
                             'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                             (key,'fixture','u','d',key,'original-generation',None if payload is None else db.json(payload),version))
        assert db.migrate() is True
        assert db.migrate() is False
        rows={k:db.row('runtime_sessions',k,key_column='session_key') for k in ('pristine','active','inconsistent')}
        assert rows['pristine']['lifecycle']=='INITIALIZING'
        assert rows['active']['lifecycle']=='ACTIVE' and rows['active']['payload']=={'fixture':'keep'}
        assert rows['inconsistent']['lifecycle']=='ACTIVE' and rows['inconsistent']['payload'] is None
        assert all(r['generation']=='original-generation' for r in rows.values())
    finally:
        with db.connection() as conn: conn.execute(f'DROP SCHEMA {db.schema} CASCADE')


def test_first_state_and_active_flag_roll_back_together(database,supplied,monkeypatch):
    import runtime_api.postgres_engine as module
    store=PostgresEvaluationStore(database)
    rec,_=store.receive(request())
    store.begin_profile_supply(rec.evaluation_id)
    catalogue,accepted=supplied
    store.complete_profile_supply(rec.evaluation_id,copy.deepcopy(catalogue),
        dict(catalogue_id=accepted.catalogue_id,snapshot_id=accepted.snapshot_id,
             supply_mode='catalogue-1.1',profile_schema_version='1.1'),profile_refs=copy.deepcopy(accepted.refs))
    original=module.dump_evaluator
    def fail_after_pei(*args): raise SnapshotError('injected before first snapshot commit')
    monkeypatch.setattr(module,'dump_evaluator',fail_after_pei)
    with pytest.raises(SnapshotError): PostgresEvaluationEngine(database).on_profile_ready(store,rec.evaluation_id)
    row=database.row('runtime_sessions',owner_key(rec),key_column='session_key')
    assert row['lifecycle']=='INITIALIZING' and row['payload'] is None and row['state_version']==0
    assert row['initialized_at'] is None and store.get(rec.evaluation_id).status=='PROFILE_READY'
    monkeypatch.setattr(module,'dump_evaluator',original)
    PostgresEvaluationEngine(database).on_profile_ready(store,rec.evaluation_id)
    assert store.get(rec.evaluation_id).status=='PEI_READY'
    assert database.row('runtime_sessions',owner_key(rec),key_column='session_key')['lifecycle']=='ACTIVE'
