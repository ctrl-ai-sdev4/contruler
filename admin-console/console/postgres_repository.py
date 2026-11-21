"""Tenant-scoped Console reads and immutable Enterprise policy ledger."""
from datetime import datetime
import hashlib
import json

from console import policy_check
from console.database import Database, QueryLimitExceeded, company
from console.projection import dest_classes, scope_count


class ApplyConflict(policy_check.PolicyError):
    pass


def canonical_hash(config):
    data=json.dumps(config,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return 'sha256:'+hashlib.sha256(data).hexdigest()


class Repository:
    def __init__(self, db=None, company_id=None):
        self.db=db or Database()
        self.company=company_id if company_id is not None else company()
        if not self.company:
            raise ValueError('company_id is required')

    def rows(self, *, start=None, end=None, session=None, decision_id=None):
        from psycopg.rows import dict_row
        where=['d.company_id=%s']; params=[self.company]
        for condition,value in (('d.decided_at>=%s',start),('d.decided_at<%s',end),
                                ('d.session_ref=%s',session),('d.decision_id=%s',decision_id)):
            if value is not None:
                where.append(condition); params.append(value)
        # Explicit bound, never silently truncate reports. SQL filters run first.
        with self.db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f'SELECT d.*,s.execution,s.user_decision,s.status AS runtime_status,s.failure_code FROM {self.db.audit}.decisions d '
                        f'LEFT JOIN {self.db.audit}.runtime_status s USING(evaluation_id,company_id) '
                        'WHERE '+' AND '.join(where)+' ORDER BY d.decided_at DESC,d.decision_id DESC LIMIT 100001',params)
            rows=cur.fetchall()
        if len(rows)>100000:
            raise QueryLimitExceeded('조회 범위가 100,000건을 넘습니다. 집계 조회의 SQL 분리 또는 조회 범위 제한이 필요합니다.')
        return tuple({**s,**r,'target_count':scope_count(s.get('target_count')),
                      'destination_classes':dest_classes(s.get('destination_classes'),s.get('destination_domains'))}
                     for r in rows for s in [r.pop('summary')])

    def policy_rows(self, name):
        from psycopg.rows import dict_row
        tables={'policy_versions.json':'enterprise_versions','policy_applies.json':'policy_applies'}
        table=tables[name]
        order='version_no' if table=='enterprise_versions' else 'id'
        with self.db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f'SELECT * FROM {self.db.policy}.{table} WHERE company_id=%s ORDER BY {order}',(self.company,))
            return [{k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in row.items()} for row in cur.fetchall()]

    def create_version(self,raw,*,note,by):
        from psycopg.types.json import Jsonb
        if len(note)>500:
            raise policy_check.PolicyError('메모는 500자까지입니다')
        with self.db.connect() as conn, conn.transaction():
            self._lock(conn)
            no=conn.execute(f'SELECT coalesce(max(version_no),0)+1 FROM {self.db.policy}.enterprise_versions WHERE company_id=%s',(self.company,)).fetchone()[0]
            config,report=policy_check.check(raw,enterprise_version=f'ent-{no}')
            digest=canonical_hash(config)
            validation={'warnings':report['warnings'],'changes':[c['path'] for c in report['changes']]}
            conn.execute(f'INSERT INTO {self.db.policy}.enterprise_versions '
                         '(company_id,version_no,config,sha256,core_version,validation,note,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                         (self.company,no,Jsonb(config),digest,report['bundle_version'],Jsonb(validation),note,by))
        return {'version_no':no}

    def _lock(self,conn):
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(self.db.policy+':'+self.company,))

    def apply(self,no,*,expected_apply_id,note,by):
        if not note.strip() or len(note)>500:
            raise policy_check.PolicyError('적용·되돌리기 이유를 1~500자로 입력하세요')
        with self.db.connect() as conn, conn.transaction():
            self._lock(conn)
            current=conn.execute(f'SELECT id FROM {self.db.policy}.policy_applies WHERE company_id=%s ORDER BY id DESC LIMIT 1',(self.company,)).fetchone()
            if (current[0] if current else 0)!=expected_apply_id:
                raise ApplyConflict('다른 관리자가 정책을 변경했습니다. 새로고침 후 확인하세요')
            row=conn.execute(f'SELECT config,sha256,core_version FROM {self.db.policy}.enterprise_versions WHERE company_id=%s AND version_no=%s',(self.company,no)).fetchone()
            if not row:
                raise policy_check.PolicyError('정책 버전을 찾을 수 없습니다')
            config,digest,core=row
            checked,_=policy_check.check(json.dumps(config,ensure_ascii=False).encode(),enterprise_version=f'ent-{no}')
            if canonical_hash(checked)!=digest or core!=policy_check.core()['policy']['bundle_version']:
                raise policy_check.PolicyError('정책 해시 또는 Core 버전이 다릅니다. 다시 검증해 등록하세요')
            return conn.execute(f'INSERT INTO {self.db.policy}.policy_applies(company_id,to_version,applied_by,note) VALUES(%s,%s,%s,%s) RETURNING id',
                                (self.company,no,by,note.strip())).fetchone()[0]

    def statuses(self,*,limit=100):
        from psycopg.rows import dict_row
        with self.db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f'SELECT * FROM {self.db.audit}.runtime_status WHERE company_id=%s '
                        'ORDER BY received_at DESC,evaluation_id LIMIT %s',(self.company,max(1,min(limit,200))))
            return cur.fetchall()

    def _undecided(self,select,tail,*,start=None,end=None,session=None):
        """Finished calls with no PD decision. NULL execution is skipped (in-progress calls look the same),
        except a FAILED evaluation, which is finished even when no execution report ever arrives."""
        from psycopg.rows import dict_row
        where=['s.company_id=%s',"(s.execution IN ('NOT_EXECUTED','EXECUTION_UNKNOWN') OR s.status='FAILED')",'d.evaluation_id IS NULL']
        params=[self.company]
        for condition,value in (('s.received_at>=%s',start),('s.received_at<%s',end),('s.session_ref=%s',session)):
            if value is not None:
                where.append(condition); params.append(value)
        with self.db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f'SELECT {select} FROM {self.db.audit}.runtime_status s '
                        f'LEFT JOIN {self.db.audit}.decisions d USING(evaluation_id,company_id) '
                        'WHERE '+' AND '.join(where)+' '+tail,params)
            return cur.fetchall()

    def undecided(self,*,start=None,end=None):
        kind="CASE WHEN s.status='FAILED' THEN 'FAILED' ELSE s.execution END"
        rows=self._undecided(f'{kind} AS kind,count(*) AS n','GROUP BY 1',start=start,end=end)
        return {r['kind']:r['n'] for r in rows}

    CALL='s.session_ref,s.session_id,s.user_id,s.device_id,s.call_id,s.tool_name,s.received_at,s.execution,s.status,s.failure_code'

    def undecided_calls(self,*,start=None,end=None,session=None):
        # Same explicit bound as rows(): never silently truncate.
        rows=self._undecided(self.CALL,'ORDER BY s.received_at LIMIT 100001',start=start,end=end,session=session)
        if len(rows)>100000:
            raise QueryLimitExceeded('조회 범위가 100,000건을 넘습니다. 조회 범위를 줄여 주세요.')
        return rows

    def health(self):
        with self.db.connect() as conn:
            count,partial,stamp=conn.execute(f"SELECT count(*),count(*) FILTER(WHERE summary_status<>'AVAILABLE'),max(projected_at) FROM {self.db.audit}.decisions WHERE company_id=%s",(self.company,)).fetchone()
            pending_row=conn.execute(f'SELECT pending FROM {self.db.audit}.projection_backlog WHERE company_id=%s',(self.company,)).fetchone()
            pending=pending_row[0] if pending_row else 0
        return {'count':count,'partial':partial,'projected_at':stamp,'pending':pending}
