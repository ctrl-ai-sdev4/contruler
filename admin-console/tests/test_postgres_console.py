"""Real PostgreSQL integration tests, only random *_test_* schemas."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime,timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import uuid

import pytest

from console import database,policy_check,review,store
from console.postgres_repository import Repository,ApplyConflict
from console.projection import project,session_ref

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'execution-evaluation'/'core'))
from runtime_api.postgres_db import DBSettings,RuntimeDB
from runtime_api.postgres_store import PostgresEvaluationStore,record_dump


@pytest.fixture(scope='module')
def db():
    path=os.environ.get('CTRLAI_TEST_DB_ENV_FILE')
    if not path: pytest.skip('CTRLAI_TEST_DB_ENV_FILE required')
    settings=DBSettings.from_environment({'ARSF_DB_ENV_FILE':path})
    suffix=uuid.uuid4().hex
    runtime=RuntimeDB(settings,schema='ctrlai_runtime_test_'+suffix)
    db=database.Database(settings,audit='audit_test_'+suffix,policy='policy_test_'+suffix,runtime=runtime.schema)
    runtime.migrate(); assert db.migrate(); assert not db.migrate(); db.check()
    db.runtime_db=runtime
    yield db
    with settings.connect() as conn:
        # Validated random test schemas only. No production tables are removed.
        for schema in (db.audit,db.policy,db.runtime):
            assert '_test_'+suffix in schema
            conn.execute(f'DROP SCHEMA {schema} CASCADE')


def seed(db,company='company-a',user='emp-a',device='pc-a',session='same-session',call=None,execution=None,decided=True,failed=None):
    call=call or uuid.uuid4().hex
    owner={'company_id':company,'user_id':user,'device_id':device}
    body={'request_id':'req-'+call,'session_id':session,'call_id':call,
          'tool':{'origin':'mcp','mcp_server_id':'test-mcp','tool_name':'test-tool'},
          'arguments':{'secret_test_marker':'NEVER_IN_AUDIT'},
          'context':{'identity':owner,'continuity':{'session_start':True}}}
    s=PostgresEvaluationStore(db.runtime_db)
    r,_=s.receive(body)
    r=replace(r,status='PEI_READY',pei={'fields':[{'field':'provenance.CARRIES','state':'OBSERVED','value':[]}]},
              d1_context={'trajectory_index':0},
              result_response={'execution':execution} if execution else None)
    if failed:   # 판정 자체가 실패해 실행 결과가 오지 않은 호출 (예: STATE_SNAPSHOT_UNSUPPORTED)
        r=replace(r,status='FAILED',failure={'code':failed,'retryable':False})
    with db.runtime_db.connection() as conn:
        s.write(r,conn)
    result={'decision_id':'dec-'+uuid.uuid4().hex,'evaluation_id':r.evaluation_id,'session_id':r.session_id,
            'call_id':r.call_id,'request_id':r.request_id,'decided_at':datetime.now(timezone.utc).isoformat(),
            'decision':'ALLOW','reason_code':'NO_MATCHING_RULE','policy_version':'core-0.1.0',
            'detail':{'rule_results':{},'fail_closed':False}}
    if not decided:
        return r,None
    with db.runtime_db.connection() as conn:
        conn.execute(f'INSERT INTO {db.runtime}.runtime_decisions(evaluation_id,session_key,pei_hash,context,policy_data,build_id,pd_outcome) '
                     'VALUES(%s,%s,%s,%s,%s,%s,%s)',(r.evaluation_id,
                     __import__('runtime_api.postgres_store',fromlist=['owner_key']).owner_key(r),r.body_hash,
                     db.runtime_db.json({}),db.runtime_db.json({}),db.runtime_db.build_id,
                     db.runtime_db.json({'status':202,'body':{},'result':result})))
    return r,result


def test_project_idempotency_isolation_and_execution(db):
    first,_=seed(db)
    second,_=seed(db,user='emp-b',device='pc-b',execution='NOT_EXECUTED')
    seed(db,company='company-b')
    stats=project(db); assert stats['errors']==0 and stats['decisions']==3
    assert project(db)['selected']==0
    a=Repository(db,'company-a'); b=Repository(db,'company-b')
    rows=a.rows(); assert len(rows)==2 and len(b.rows())==1
    assert len({r['session_ref'] for r in rows})==2
    assert a.rows(decision_id=b.rows()[0]['decision_id'])==()
    assert a.rows(session=b.rows()[0]['session_ref'])==()
    assert 'NEVER_IN_AUDIT' not in json.dumps(rows,default=str)
    assert all(r['held_unknown'] is None and r['summary_status']=='PARTIAL' for r in rows)
    r=next(r for r in rows if r['evaluation_id']==second.evaluation_id)
    assert r['decision']=='ALLOW' and r['execution']=='NOT_EXECUTED'
    assert next(r for r in rows if r['evaluation_id']==first.evaluation_id)['execution'] is None
    # A later callback updates the separate status projection, never the immutable Decision.
    r=replace(first,result_response={'execution':'EXECUTED', 'result_summary':{'user_decision':'ALLOW'}})
    with db.runtime_db.connection() as conn: PostgresEvaluationStore(db.runtime_db).write(r,conn)
    assert project(db)['decisions']==0
    joined=next(r for r in a.rows() if r['evaluation_id']==first.evaluation_id)
    assert joined['execution']=='EXECUTED' and joined['user_decision']=='ALLOW'
    assert next(r for r in a.statuses() if r['evaluation_id']==first.evaluation_id)['user_decision']=='ALLOW'


def test_undecided_counts_only_finished_calls_without_decision(db):
    for execution in ('NOT_EXECUTED','NOT_EXECUTED','EXECUTION_UNKNOWN',None,'EXECUTED'):
        seed(db,company='undecided-a',execution=execution,decided=False)
    seed(db,company='undecided-a',execution='NOT_EXECUTED')       # 판정 있음
    seed(db,company='undecided-b',execution='NOT_EXECUTED',decided=False)
    seed(db,company='undecided-a',decided=False,failed='STATE_SNAPSHOT_UNSUPPORTED')   # ISSUE-18: 끝난 실패는 포함
    assert project(db)['errors']==0
    a=Repository(db,'undecided-a')
    assert a.undecided()=={'NOT_EXECUTED':2,'EXECUTION_UNKNOWN':1,'FAILED':1}
    assert a.undecided(start=datetime(2999,1,1,tzinfo=timezone.utc))=={}
    assert a.undecided(end=datetime(2000,1,1,tzinfo=timezone.utc))=={}
    calls=a.undecided_calls(session=session_ref('undecided-a','emp-a','pc-a','same-session'))
    assert sorted(str(c['execution']) for c in calls)==['EXECUTION_UNKNOWN','NOT_EXECUTED','NOT_EXECUTED','None']
    failed=[c for c in calls if c['status']=='FAILED']
    assert len(failed)==1 and failed[0]['failure_code']=='STATE_SNAPSHOT_UNSUPPORTED' and failed[0]['execution'] is None
    assert a.undecided_calls(session='other')==[]
    every=a.undecided_calls()
    assert len(every)==4 and {c['session_ref'] for c in every}=={session_ref('undecided-a','emp-a','pc-a','same-session')}
    assert {c['user_id'] for c in every}=={'emp-a'}
    assert a.undecided_calls(start=datetime(2999,1,1,tzinfo=timezone.utc))==[]


def test_policy_concurrency_rollback_and_immutability(db):
    a,b=Repository(db,'policy-a'),Repository(db,'policy-b')
    raw=b'{"policy":{}}'
    with ThreadPoolExecutor(max_workers=2) as pool:
        versions=list(pool.map(lambda _: a.create_version(raw,note='test',by='admin'),range(2)))
    assert {v['version_no'] for v in versions}=={1,2}
    assert b.policy_rows('policy_versions.json')==[]
    applied=a.apply(1,expected_apply_id=0,note='activate',by='admin')
    with pytest.raises(ApplyConflict): a.apply(2,expected_apply_id=0,note='stale',by='admin')
    next_id=a.apply(2,expected_apply_id=applied,note='new',by='admin')
    a.apply(1,expected_apply_id=next_id,note='rollback',by='admin')
    assert [r['to_version'] for r in a.policy_rows('policy_applies.json')]==[1,2,1]
    with pytest.raises(policy_check.PolicyError): b.apply(1,expected_apply_id=0,note='foreign',by='admin')
    with pytest.raises(database.DatabaseUnavailable):
        with db.connect() as conn: conn.execute(f"UPDATE {db.policy}.enterprise_versions SET note='overwrite' WHERE company_id='policy-a'")


def test_pending_decision_keeps_policy_when_apply_changes(db,monkeypatch,tmp_path):
    sys.path.insert(0,str(ROOT/'policy-decision'))
    from service import Outcome
    from runtime_api.postgres_decisions import DecisionPersistence
    from runtime_api.owner_identity import session_key
    monkeypatch.setenv('ARSF_POLICY_BACKEND','postgres')
    repo=Repository(db,'freeze-company')
    repo.create_version(b'{"policy":{}}',note='v1',by='admin')
    apply1=repo.apply(1,expected_apply_id=0,note='v1',by='admin')
    owner=dict(company_id='freeze-company',user_id='emp',device_id='pc')
    s=PostgresEvaluationStore(db.runtime_db)
    body={'request_id':'req-freeze','session_id':'freeze','call_id':'call-freeze',
          'tool':{'origin':'mcp','mcp_server_id':'mcp','tool_name':'read'},'arguments':{},
          'context':{'identity':owner,'continuity':{'session_start':True}}}
    record,_=s.receive(body)
    d1={'policy_evaluation_input':{'identity':owner}}
    ids={k:getattr(record,k) for k in ('evaluation_id','session_id','call_id','request_id')}
    core=policy_check.core()
    path=tmp_path/'policy.json'; path.write_text(json.dumps(core),encoding='utf-8')
    service=SimpleNamespace(_policy_path=path,core=core,history=SimpleNamespace(_by_session=OrderedDict(),available=True),
                            _evaluations=OrderedDict(),_results=OrderedDict(),
                            _decision_context=ContextVar('test_ctx',default=None),
                            _decision_policy_path=ContextVar('test_policy',default=None))
    seen=[]
    def evaluate(*_):
        seen.append(json.loads(service._decision_policy_path.get().read_text(encoding='utf-8')))
        if len(seen)==1: raise RuntimeError('simulated interruption before PD')
        return Outcome(202,{'status':'ACCEPTED'},{**ids,'decision_id':'freeze-decision',
                       'decided_at':datetime.now(timezone.utc).isoformat(),
                       'decision':'ALLOW','policy_version':'core-0.1.0+ent-1'})
    service._evaluate_memory=evaluate
    persistence=DecisionPersistence(db.runtime_db)
    with pytest.raises(RuntimeError): persistence.evaluate(service,d1,ids,'digest')
    repo.create_version(b'{"policy":{}}',note='v2',by='admin')
    repo.apply(2,expected_apply_id=apply1,note='v2',by='admin')
    outcome=persistence.evaluate(service,d1,ids,'digest')
    assert seen[0]==seen[1] and seen[1]['policy']['enterprise_version']=='ent-1'
    assert outcome.result['decision']=='ALLOW'
    row=db.runtime_db.row('runtime_decisions',record.evaluation_id)
    assert row['context']['policy_binding']['apply_id']==apply1
    assert row['context']['policy_binding']['version_no']==1
    # Confirm a NEW context selects v2; the saved old one remains v1.
    from runtime_api.postgres_policy import select_policy
    with db.runtime_db.connection() as conn:
        policy,binding=select_policy(service,db.runtime_db,conn,owner)
    assert policy['policy']['enterprise_version']=='ent-2' and binding['version_no']==2


def test_owner_scope_in_memory_grouping():
    from factory import row
    a=row(session_id='same',evaluation_id='same-eval',company_id='a',user_id='u1',device_id='d1')
    b={**a,'user_id':'u2','device_id':'d2'}
    assert len(review.latest_per_evaluation([a,b]))==2
    assert len(review.group_repeats([a,b]))==2


def test_db_pages_exports_and_apply_csrf(db,monkeypatch):
    import re
    from fastapi.testclient import TestClient
    from console import auth,postgres_repository
    # Importing the application does not run a migration or activate a policy.
    monkeypatch.setenv('CONSOLE_BACKEND','demo')
    from console.app import app
    monkeypatch.setenv('CONSOLE_BACKEND','postgres')
    monkeypatch.setenv('CONSOLE_COMPANY_ID','ui-company')
    monkeypatch.setenv('CONSOLE_POLICY_APPLY_ENABLED','1')
    monkeypatch.setenv('CONSOLE_EMAIL','db-admin@example.test')
    monkeypatch.setenv('CONSOLE_PASSWORD_HASH',auth.hash_password('test-password'))
    monkeypatch.setattr(postgres_repository,'Database',lambda:db)
    first,_=seed(db,company='ui-company',user='u1',device='d1')
    seed(db,company='ui-company',user='u2',device='d2')
    _,foreign=seed(db,company='foreign-ui-company')
    assert project(db)['errors']==0
    client=TestClient(app,base_url='https://testserver')
    client.post('/login',data={'email':'db-admin@example.test','password':'test-password'})
    for path in ('/','/decisions?decision=','/sessions?flag=all','/runtime','/reports?range=7d','/policy/rules','/policy'):
        response=client.get(path)
        assert response.status_code==200,(path,response.text[:300])
        assert foreign['decision_id'] not in response.text
        assert 'Sample Co.' not in response.text
    response=client.get('/decisions.csv?decision=&company_id=foreign-ui-company')
    assert 'ui-company' in response.text and 'foreign-ui-company' not in response.text
    ref=session_ref('ui-company','u1','d1',first.session_id)
    exported=client.get('/sessions/'+ref+'.json')
    assert exported.status_code==200 and exported.json()['user_id']=='u1'
    assert client.get('/sessions/'+first.session_id+'.json').status_code==404
    assert client.get('/decisions/'+foreign['decision_id']).status_code==404
    page=client.get('/policy')
    csrf=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
    assert client.post('/policy/apply',data={'version_no':1,'expected_apply_id':0,'note':'test'}).status_code==403
    uploaded=client.post('/policy/versions',data={'csrf':csrf,'note':'test draft'},files={'file':('policy.json',b'{"policy":{}}','application/json')})
    assert uploaded.status_code==200
    repo=Repository(db,'ui-company')
    assert repo.policy_rows('policy_applies.json')==[]
    response=client.post('/policy/apply',data={'version_no':1,'expected_apply_id':0,'note':'test apply','csrf':csrf})
    assert response.status_code==200 and len(repo.policy_rows('policy_applies.json'))==1
    assert client.post('/policy/apply',data={'version_no':1,'expected_apply_id':0,'note':'stale','csrf':csrf}).status_code==409


def test_database_failure_never_returns_demo(monkeypatch):
    from fastapi.testclient import TestClient
    from console.app import app
    from console import auth,postgres_repository
    monkeypatch.setenv('CONSOLE_BACKEND','postgres')
    monkeypatch.setenv('CONSOLE_COMPANY_ID','isolated-company')
    monkeypatch.setenv('CONSOLE_EMAIL','admin@example.test')
    monkeypatch.setenv('CONSOLE_PASSWORD_HASH',auth.hash_password('test-password'))
    def unavailable(*_,**__): raise database.DatabaseUnavailable()
    monkeypatch.setattr(postgres_repository,'Database',lambda:SimpleNamespace())
    monkeypatch.setattr(postgres_repository.Repository,'rows',unavailable)
    client=TestClient(app,base_url='https://testserver')
    client.post('/login',data={'email':'admin@example.test','password':'test-password'})
    response=client.get('/')
    assert response.status_code==503 and '샘플 데이터로 대체하지 않습니다' in response.text


@pytest.mark.skipif(not os.environ.get('CTRLAI_TEST_OPA_URL'),reason='CTRLAI_TEST_OPA_URL required')
def test_db_policy_reaches_real_http_opa_and_replays(db,monkeypatch):
    sys.path.insert(0,str(ROOT/'policy-decision'))
    from service import DecisionService,Settings
    from runtime_api.postgres_decisions import DecisionPersistence
    import opa_http
    url=os.environ['CTRLAI_TEST_OPA_URL']
    before=opa_http.request(url,'/v1/data/policy')
    monkeypatch.setenv('ARSF_POLICY_BACKEND','postgres')
    company_id='real-opa-company'
    repo=Repository(db,company_id)
    config={'policy':{'tool_policy':{'status':'AVAILABLE','source':'enterprise','version':'test',
              'value':{'deny':['*/*'],'allow':[],'allow_enforced':False}}}}
    repo.create_version(json.dumps(config).encode(),note='test-only deny',by='test')
    repo.apply(1,expected_apply_id=0,note='test-only apply',by='test')
    body=json.loads((ROOT/'policy-decision'/'docs/contract/examples/d1_send_external.json').read_text(encoding='utf-8'))
    pei=body['policy_evaluation_input']
    owner={'company_id':company_id,'user_id':'test','device_id':'test'}
    request={'request_id':'http-opa-test','session_id':'http-opa-session','call_id':'http-opa-call',
             'tool':{'origin':'mcp',**pei['tool']},'arguments':{},
             'context':{'identity':owner,'continuity':{'session_start':True}}}
    record,_=PostgresEvaluationStore(db.runtime_db).receive(request)
    body['request_id']=record.request_id
    for key in ('evaluation_id','session_id','call_id'): pei[key]=getattr(record,key)
    pei['identity']=owner
    service=DecisionService(Settings(opa_url=url),persistence=DecisionPersistence(db.runtime_db))
    try:
        assert service.readiness()[0]
        first=service.evaluate(body)
        assert first.result and first.result['decision']=='DENY', first.body
        assert first.result['reason_code']=='TOOL_DENYLISTED'
        assert first.result['policy_version']=='core-0.1.0+ent-1'
        assert service.evaluate(body).result['decision_id']==first.result['decision_id']
        assert db.runtime_db.row('runtime_decisions',record.evaluation_id)['context']['policy_binding']['version_no']==1
    finally:
        service.close()
    assert opa_http.request(url,'/v1/data/policy')==before
