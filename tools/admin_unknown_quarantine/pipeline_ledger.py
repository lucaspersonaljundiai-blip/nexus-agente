"""Durable action admission for the explicit administrative pipeline.

No schema/authority creation on import or execution. INTENT commits BEFORE every
external/local mutation. An unacknowledged step cannot be replayed by a new
process. Revocation/expiry are checked before INTENT and again before the call.
"""
import hashlib,json,re
from datetime import datetime
from transaction_guard import require_transactional

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
_MINT=object()

class ActionPermit:
    def __init__(self,mint,ledger,step,request_digest):
        if mint is not _MINT:raise PermissionError('Owner-ledger issued action required')
        self.ledger,self.step,self.request_digest=ledger,step,request_digest;self.used=False
    def execute(self,request_digest,send):
        if self.used or request_digest!=self.request_digest:raise PermissionError('Action changed or repeated')
        self.used=True
        return self.ledger.perform(self.step,request_digest,send)

class PipelineLedger:
    def __init__(self,*,connect,owner,runtime_role,pipeline_id,plan,implementation_sha256,execute=False):
        if execute is not True:raise PermissionError('Pipeline execution disabled')
        if not re.fullmatch('[0-9a-f]{64}',pipeline_id):raise PermissionError('Exact pipeline ID required')
        self.connect,self.owner,self.role=connect,owner,runtime_role
        self.id,self.plan,self.code=pipeline_id,plan,implementation_sha256
        if plan.get('emergency_order') and plan.get('stop_authority_id')==pipeline_id:raise PermissionError('STOP authority must be distinct')
    def _grant(self,cur,*,emergency=False):
        cur.execute('SELECT current_user,session_user')
        if cur.fetchone()!=(self.owner,self.owner):raise PermissionError('Pipeline owner mismatch')
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise PermissionError('Transaction isolation mismatch')
        for table in ('authorities','attempts','audit'):
            cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') FROM pg_class c WHERE c.oid=%s::regclass",(self.role,self.role,'nexus_admin_recovery_v1.'+table))
            if cur.fetchone()!=(True,False,False):raise PermissionError('Pipeline custody expanded')
        authority=self.plan['stop_authority_id'] if emergency else self.id
        action='STOP_ONLY' if emergency else 'RECOVER_AND_START_DISTINCT_CONTEXT'
        cur.execute('SELECT payload,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE authority_id=%s AND purpose=%s FOR SHARE',(authority,action))
        row=cur.fetchone()
        if row is None or row[2] is not False or row[0]!={'action':action,'plan':self.plan,'implementation_sha256':self.code}:raise PermissionError('Exact pipeline authority absent')
        if emergency and row[1]<datetime.fromisoformat(self.plan['cleanup_until']):raise PermissionError('STOP authority does not cover approved cleanup horizon')
        cur.execute('SELECT clock_timestamp()')
        if cur.fetchone()[0]>=row[1]:raise PermissionError('Pipeline authority expired')
    def permit(self,step,request_digest):
        if self.plan['step_digests'].get(step)!=request_digest:raise PermissionError('Unapproved step payload')
        return ActionPermit(_MINT,self,step,request_digest)
    def perform(self,step,request_digest,call):
        if self.plan['step_digests'].get(step)!=request_digest:raise PermissionError('Unapproved step')
        c=self.connect();require_transactional(c,idle=True)
        emergency=step in self.plan.get('emergency_order',[])
        authority=self.plan['stop_authority_id'] if emergency else self.id
        purpose='STOP_ONLY' if emergency else 'RECOVER_AND_START_DISTINCT_CONTEXT'
        try:
            with c.cursor() as cur:
                self._grant(cur,emergency=emergency)
                if not emergency and self.plan.get('emergency_order'):self._grant(cur,emergency=True)
                # One row lock serializes all action admissions for this plan.
                cur.execute('SELECT authority_id FROM nexus_admin_recovery_v1.authorities WHERE authority_id=%s AND purpose=%s FOR UPDATE NOWAIT',(self.id,'RECOVER_AND_START_DISTINCT_CONTEXT'))
                if cur.fetchone()!=(self.id,):raise PermissionError('Parent serialization row absent')
                if not emergency and self.plan.get('emergency_order'):
                    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_admin_recovery_v1.attempts WHERE authority_id=%s AND purpose=%s)',(self.plan['stop_authority_id'],'STOP_ONLY'))
                    if cur.fetchone()!=(True,):raise PermissionError('STOP admitted; forward continuation forbidden')
                index=(len(self.plan['order'])+self.plan['emergency_order'].index(step) if emergency else self.plan['order'].index(step))
                cur.execute('SELECT phase FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose=%s ORDER BY ordinal',(self.id,'RECOVER_AND_START_DISTINCT_CONTEXT'))
                acknowledged=[r[0] for r in cur.fetchall()]
                if not emergency and acknowledged!=self.plan['order'][:index]:raise PermissionError('Earlier action not acknowledged')
                cur.execute('INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,ordinal,request_sha256,consumed_at) VALUES(%s,%s,%s,%s,%s,clock_timestamp())',(authority,purpose,step,index,request_digest))
                self._grant(cur,emergency=emergency)
            c.commit() # Any uncertainty here stops before send; never replay.
            with c.cursor() as cur:
                self._grant(cur,emergency=emergency)
                # _grant holds the parent SHARE lock through the callback.
                # STOP admission takes parent FOR UPDATE, so this final check
                # closes the committed-INTENT-to-send gap without a new lease.
                if not emergency and self.plan.get('emergency_order'):
                    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_admin_recovery_v1.attempts WHERE authority_id=%s AND purpose=%s)',(self.plan['stop_authority_id'],'STOP_ONLY'))
                    if cur.fetchone()!=(True,):raise PermissionError('STOP admitted before send')
                value=call() # Bounded trusted implementation, not request callback.
                receipt=digest(value)
                self._grant(cur,emergency=emergency)
                cur.execute('INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,ordinal,payload_sha256,recorded_at) VALUES(%s,%s,%s,%s,%s,clock_timestamp())',(authority,purpose,step,index,receipt))
            c.commit()
            return value
        except BaseException:
            # Does not undo a committed INTENT or an external effect.
            try:c.rollback()
            except Exception:pass
            raise
        finally:c.close()
