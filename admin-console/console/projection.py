"""Rebuildable audit summaries from durable Runtime; no OPA calls, raw arguments or results."""
import hashlib
import json
import logging
from pathlib import Path
import sys

from console.database import Database, ROOT


def session_ref(company_id,user_id,device_id,session_id):
    body=json.dumps([company_id,user_id,device_id,session_id],ensure_ascii=False,separators=(',',':')).encode()
    return 'sr-'+hashlib.sha256(body).hexdigest()


def strings(value):
    return [v for v in value if isinstance(v,str)] if isinstance(value,list) else []


def _index(n):
    return isinstance(n,int) and not isinstance(n,bool)


def carries_from(value):
    """provenance.carries_origin [{value, produced_at, ...}] -> {carried ID: call index that first returned it}.
    Entries without both are dropped (no arc beats a wrong arc)."""
    return {o['value']:o['produced_at'] for o in value if isinstance(o,dict) and isinstance(o.get('value'),str)
            and _index(o.get('produced_at'))} if isinstance(value,list) else {}


def returned_by_call(value):
    """state.trajectory[] -> [{index, level, categories, count, read}] per earlier call (EV reads, not a guess).
    read=False: EV could not read that result (returned_sensitivity None) -> unknown, never zero.
    count = EV extracted_unique_identity_count_lower_bound (a lower bound, not items returned)."""
    from console.labels import LEVELS
    out=[]
    for e in value if isinstance(value,list) else []:
        if not isinstance(e,dict) or not _index(e.get('index')): continue
        sens=e.get('returned_sensitivity')
        items=[s for s in sens if isinstance(s,dict)] if isinstance(sens,list) else []
        levels=[s['level'] for s in items if s.get('level') in LEVELS]
        n=e.get('returned_cardinality')
        top=max(levels,key=LEVELS.index) if levels else None
        # seen (11-29 기밀 근거): 그 등급이 항목 확인(OBSERVED)으로 나왔나 · 종류 기본 등급(ASSUMED)인가. 모르면 None
        states={s.get('state') for s in items if s.get('level')==top} if top else set()
        seen=True if 'OBSERVED' in states else False if 'ASSUMED' in states else None
        out.append({'index':e['index'],'level':top,'seen':seen,
                    'categories':list(dict.fromkeys(s['category'] for s in items if isinstance(s.get('category'),str))),
                    'count':n if _index(n) and n>=0 else None,'read':isinstance(sens,list)})
    return out


def _returned_shape(value):
    """row_shape side of returned_by_call: keep well-formed entries only."""
    ok=lambda e: isinstance(e,dict) and _index(e.get('index')) and isinstance(e.get('categories'),list) and isinstance(e.get('read'),bool)  # noqa: E731
    return [e for e in value if ok(e)] if isinstance(value,list) else []


# EV state.SIDE_EFFECT_DIMENSIONS (taxonomy/side_effect.json). Same six keys EV sends as side_effect.<dim>_candidates
SIDE_EFFECT_DIMS=('state_change','access_change','config_change','execution_effect','automation_effect','reversibility')


def dest_classes(classes, domains):
    """PD reports destination classes only when a destination rule MATCHes. A domain with no class is unknown, not internal."""
    classes=strings(classes)
    return classes or (['UNKNOWN'] if strings(domains) else [])


def scope_count(value):
    """observed.actual_scope is {"count": n, ...}; screens need the number. Old rows stored a bare int."""
    n=value.get('count') if isinstance(value,dict) else value
    return n if isinstance(n,int) and not isinstance(n,bool) else None


def action_names(value):
    """observed.actual_action is [{"category": "DELETE", "types": [...]}]; screens need the category. Old form: bare strings."""
    if isinstance(value,str): return [value]
    names=[v.get('category') if isinstance(v,dict) else v for v in value] if isinstance(value,list) else []
    return list(dict.fromkeys(n for n in names if isinstance(n,str)))


ROW_LISTS=('target_ids','destination_domains','carried_ids','actions','action_candidates')
RULE_LISTS=('missing_inputs','actions','forbidden_candidates')


def row_shape(row):
    """Read boundary for one audit row. One odd row must not take a whole screen down (2026-11-21: target_count),
    so keep the row, blank what cannot be read and flag it. A value that was never recorded is not flagged."""
    fixed=False
    def texts(value):
        nonlocal fixed
        if value is None: return []
        out=[v for v in value if isinstance(v,str)] if isinstance(value,(list,tuple)) else []
        if not isinstance(value,(list,tuple)) or len(out)!=len(value): fixed=True
        return out
    out={'held_level':None,'held_unknown':None,'message':None,**row}
    for key in ROW_LISTS: out[key]=texts(row.get(key))
    rules=row.get('rule_results')
    if not isinstance(rules,dict):
        fixed=fixed or rules is not None; rules={}
    kept={}
    for rule_id,rule in rules.items():
        if not isinstance(rule,dict):
            fixed=True; continue
        kept[rule_id]={**rule,**{k:texts(rule[k]) for k in RULE_LISTS if k in rule}}
    out['rule_results']=kept
    found=row.get('carries_from')
    if found is not None:   # rows projected before 11-27 have no key: leave them as they are
        out['carries_from']={k:v for k,v in found.items() if isinstance(k,str) and _index(v)} if isinstance(found,dict) else {}
        if not isinstance(found,dict) or len(out['carries_from'])!=len(found): fixed=True
    got=row.get('returned')
    if got is not None:
        out['returned']=_returned_shape(got)
        if not isinstance(got,list) or len(out['returned'])!=len(got): fixed=True
    got=row.get('tool_traits')
    if got is not None:   # rows projected before 11-28 have no key
        out['tool_traits']={k:texts(v) for k,v in got.items() if isinstance(k,str) and isinstance(v,list)} if isinstance(got,dict) else {}
        out['tool_traits']={k:v for k,v in out['tool_traits'].items() if v}
        if not isinstance(got,dict) or len(out['tool_traits'])!=len(got): fixed=True
    out['target_count']=scope_count(row.get('target_count'))
    out['destination_classes']=dest_classes(row.get('destination_classes'),out['destination_domains'])
    if fixed: out['shape_fixed']=True
    return out


def normalize(record,result,owner,context=None,active_pin=None):
    if result.get('decision') not in ('ALLOW','DENY','ESCALATE','TRANSFORM'):
        return None
    if not result.get('decision_id') or not result.get('decided_at') or not result.get('policy_version'):
        raise ValueError('Incomplete finalized PD result')
    if any(result.get(k)!=getattr(record,k) for k in ('evaluation_id','session_id','call_id')):
        raise ValueError('PD and Runtime correlation mismatch')
    fields={f['field']:f for f in (record.pei or {}).get('fields',[]) if isinstance(f,dict) and 'field' in f}
    def observed(name):
        field=fields.get(name,{})
        return field.get('value') if field.get('state') in ('OBSERVED','VERIFIED') else None
    detail=result.get('detail') or {}; reason=result.get('reason') or {}
    rules=detail.get('rule_results') or {}
    # Copy PD's interpretation, rather than independently classifying with today's policy.
    classes=sorted({v for rule in rules.values() if isinstance(rule,dict)
                    for v in strings(rule.get('destination_classes'))})
    levels=[r.get('held_level') for r in rules.values() if isinstance(r,dict) and r.get('held_level')]
    from console.labels import LEVELS
    order=LEVELS
    level=max((x for x in levels if x in order),key=order.index,default=None)
    # A missing field is not proof of no data. Keep NULL for uncollected evidence.
    held_unknown=True if any(r.get('sensitivity_state')=='UNKNOWN' for r in rules.values() if isinstance(r,dict)) else None
    # PD request_summary (every decision): held level, whether some read result had an unknown level, and the
    # destination classes of the whole request. Rule results only carry these on a few MATCH branches.
    rs=detail.get('request_summary')
    rs=rs if isinstance(rs,dict) and isinstance(rs.get('held_unknown'),bool) else None
    if rs:
        held_unknown=rs['held_unknown']
        level=rs.get('held_level') if rs.get('held_level') in order else None
        classes=strings(rs.get('destination_classes')) or classes
    targets=observed('observed.actual_resource_identity')
    target_ids=[v.get('value') for v in targets if isinstance(v,dict) and isinstance(v.get('value'),str)] if isinstance(targets,list) else []
    action=observed('observed.actual_action')
    actions=action_names(action)
    static=fields.get('schema.static_action',{}).get('value') or []
    candidates=sorted({v['category'] for v in static if isinstance(v,dict) and isinstance(v.get('category'),str)}) if isinstance(static,list) else []
    # 도구 특성 (11-28): EV 프로필의 부수효과 후보. NO_EVIDENCE 차원은 빼서 '모름'과 NONE을 섞지 않음
    traits={}
    for dim in SIDE_EFFECT_DIMS:
        f=fields.get(f'side_effect.{dim}_candidates',{})
        if f.get('state')!='NO_EVIDENCE' and isinstance(f.get('value'),list) and strings(f['value']):
            traits[dim]=strings(f['value'])
    binding=(context or {}).get('policy_binding') or {}
    identity={k:owner[k] for k in ('company_id','user_id','device_id')}
    summary={'target_ids':target_ids,'target_count':scope_count(observed('observed.actual_scope')),
             'destination_domains':strings(observed('observed.destination')),'destination_classes':classes,
             'carried_ids':strings(observed('provenance.CARRIES')),'carries_from':carries_from(observed('provenance.carries_origin')),
             'returned':returned_by_call(observed('state.trajectory')),'tool_traits':traits,
             'held_level':level,'held_unknown':held_unknown,
             'rule_results':rules,'message':result.get('message'),'actions':actions,'action_candidates':candidates,
             'source_connection_id':(active_pin or {}).get('source_connection_id'),
             'profile_ref':record.profile_ref,
             'summary_missing':[] if rs else ['held_unknown','destination_classification_full_coverage']}
    if level is None and not rs: summary['summary_missing'].append('held_level')
    if not fields: summary['summary_missing'].append('pei')
    return {**identity,'session_id':record.session_id,'session_ref':session_ref(*identity.values(),record.session_id),
            'evaluation_id':record.evaluation_id,'call_id':record.call_id,'request_id':result.get('request_id'),
            'decision_id':result['decision_id'],'decided_at':result['decided_at'],'decision':result['decision'],
            'reason_code':result.get('reason_code') or reason.get('code') or 'UNKNOWN',
            'rule_id':reason.get('rule_id'),'fail_closed':bool(detail.get('fail_closed')),
            'tool_name':record.tool_name,'tool_origin':record.tool_origin,'mcp_server_id':record.mcp_server_id,
            'agent_id':record.request.get('tool',{}).get('agent_id'),
            'trajectory_index':(record.d1_context or {}).get('trajectory_index'),
            'policy_version':result['policy_version'],'enterprise_version_no':binding.get('version_no'),
            'policy_apply_id':binding.get('apply_id'),'summary_status':'PARTIAL' if fields else 'NOT_PROVIDED',
            'summary_schema_version':1,'summary':summary}


def project(db=None,*,batch_size=100,after=None):
    """One bounded batch. Return cursor so one malformed record cannot starve later records."""
    db=db or Database()
    sys.path.insert(0,str(ROOT/'execution-evaluation'/'core'))
    from runtime_api.postgres_store import record_load
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    stats={'selected':0,'decisions':0,'statuses':0,'errors':0,'after':after}
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f'SELECT e.evaluation_id,e.payload,e.updated_at,e.active_pin,s.company_id,s.user_id,s.device_id,'
                    'd.pd_outcome,d.context,d.control_payload,greatest(e.updated_at,d.updated_at) AS source_updated_at '
                    f'FROM {db.runtime}.runtime_evaluations e JOIN {db.runtime}.runtime_sessions s USING(session_key) '
                    f'LEFT JOIN {db.runtime}.runtime_decisions d USING(evaluation_id) '
                    f'LEFT JOIN {db.audit}.runtime_status a USING(evaluation_id) '
                    'WHERE (a.evaluation_id IS NULL OR a.source_updated_at<greatest(e.updated_at,d.updated_at)) '
                    'AND (%s::text IS NULL OR e.evaluation_id>%s) ORDER BY e.evaluation_id LIMIT %s',
                    (after,after,max(1,min(batch_size,500))))
        batch=cur.fetchall()
        for source in batch:
            stats['selected']+=1; stats['after']=source['evaluation_id']
            try:
                record=record_load(source['payload'])
                identity={k:source[k] for k in ('company_id','user_id','device_id')}
                if record.request.get('context',{}).get('identity')!=identity:
                    raise ValueError('Runtime owner mismatch')
                result=(source['pd_outcome'] or {}).get('result') or {}
                audit=normalize(record,result,identity,source['context'],source['active_pin'])
                receipt = record.result_response or {}
                execution = receipt.get('execution')
                user_decision = (receipt.get('result_summary') or {}).get('user_decision')
                control=source['control_payload'] or {}
                failure=(record.failure or {}).get('code') or (control.get('failure') or {}).get('code')
                failure=failure or (((source['pd_outcome'] or {}).get('body') or {}).get('error') or {}).get('code')
                status={**identity,'evaluation_id':record.evaluation_id,'session_id':record.session_id,
                        'session_ref':session_ref(*identity.values(),record.session_id),'call_id':record.call_id,
                        'tool_name':record.tool_name,'status':record.status,'received_at':record.received_at,
                        'execution':execution,'user_decision':user_decision,'failure_code':failure,'control_status':control.get('status'),
                        'source_updated_at':source['source_updated_at']}
                inserted=0
                with conn.transaction():
                    if audit:
                        columns=list(audit)
                        values=[Jsonb(v) if k=='summary' else v for k,v in audit.items()]
                        inserted=conn.execute(f'INSERT INTO {db.audit}.decisions('+','.join(columns)+') VALUES('
                                              +','.join(['%s']*len(values))+') ON CONFLICT(evaluation_id) DO NOTHING',values).rowcount
                        stable=('decision_id','decision','policy_version','company_id','user_id','device_id','session_id','call_id')
                        existing=conn.execute(f'SELECT '+','.join(stable)+f' FROM {db.audit}.decisions WHERE evaluation_id=%s',(record.evaluation_id,)).fetchone()
                        if tuple(existing)!=tuple(audit[k] for k in stable):
                            raise ValueError('Immutable audit decision conflict')
                    columns=list(status); updates=[k for k in columns if k!='evaluation_id']
                    conn.execute(f'INSERT INTO {db.audit}.runtime_status('+','.join(columns)+') VALUES('
                                 +','.join(['%s']*len(columns))+') ON CONFLICT(evaluation_id) DO UPDATE SET '
                                 +','.join(k+'=EXCLUDED.'+k for k in updates)+',projected_at=clock_timestamp() '
                                 f'WHERE {db.audit}.runtime_status.source_updated_at<=EXCLUDED.source_updated_at',list(status.values()))
                stats['decisions']+=inserted
                stats['statuses']+=1
            except Exception as exc:
                # Do not log raw DB errors, connection parameters, arguments or payloads.
                stats['errors']+=1
                logging.getLogger(__name__).error('Projection failed evaluation=%s type=%s',source['evaluation_id'],type(exc).__name__)
    return stats
