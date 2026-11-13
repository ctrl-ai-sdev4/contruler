"""Select a company policy once, before the durable PD context checkpoint.

DB/validation failure is an unavailable evaluation, never a silent Core-only fallback.
Retries use the policy_data already persisted by DecisionPersistence.
"""
import hashlib
import json
import os
from pathlib import Path


def select_policy(service,db,conn,identity):
    mode=os.environ.get('ARSF_POLICY_BACKEND','file')
    if mode=='file':
        return json.loads(Path(service._policy_path).read_text(encoding='utf-8')), None
    if mode!='postgres':
        raise ValueError('Invalid ARSF_POLICY_BACKEND')
    from adapter import config
    # RuntimeDB validates schema names; tests use corresponding isolated schemas.
    schema=db.schema.replace('ctrlai_runtime','policy',1)
    company_id=(identity or {}).get('company_id')
    if not company_id:
        raise ValueError('Company identity is required for DB policies')
    row=conn.execute(f'SELECT a.id,v.version_no,v.config,v.sha256,v.core_version '
                     f'FROM {schema}.policy_applies a JOIN {schema}.enterprise_versions v '
                     'ON (v.company_id,v.version_no)=(a.company_id,a.to_version) '
                     'WHERE a.company_id=%s ORDER BY a.id DESC LIMIT 1',(company_id,)).fetchone()
    if row is None:
        return config.merge(service.core,None), {'company_id':company_id,'apply_id':None,'version_no':None}
    apply_id,no,enterprise,digest,core_version=row
    encoded=json.dumps(enterprise,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if digest!='sha256:'+hashlib.sha256(encoded).hexdigest() or core_version!=service.core['policy']['bundle_version']:
        raise ValueError('Enterprise policy integrity or Core version mismatch')
    if enterprise.get('policy',{}).get('enterprise_version')!=f'ent-{no}':
        raise ValueError('Enterprise policy version mismatch')
    config.inspect_policy(service.core,enterprise)
    policy=config.merge(service.core,enterprise)
    return policy,{'company_id':company_id,'apply_id':apply_id,'version_no':no,'sha256':digest}
