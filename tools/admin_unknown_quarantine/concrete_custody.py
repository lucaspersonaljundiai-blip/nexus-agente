"""LOCAL concrete DB custody bridge; no CLI/env loading or transport discovery.

Supply the existing configured PrivateRuntimeWiring and authenticated Render
connector bridge as trusted server-side dependencies, NEVER request JSON. The
bridge's fetch_service(id) returns the authenticated provider response plus the
local fetch interval; no signed receipt/PKI is required or invented. No method
starts/stops a service or calls Google. Production execution is not authorized.
"""
from datetime import datetime,timedelta,timezone
import hashlib,json,signal,threading
from pathlib import Path

def implementation_digest():
    root=Path(__file__).resolve().parent
    names=('quarantine_plan.py','transactional_adapter.py','concrete_custody.py','transaction_guard.py','historical_snapshot.py','authenticated_bridge.py','host_observation.py','close_entrypoint.py','verify_runtime62.py','runtime62-source-map.json','observation_wsgi.py','observation_gunicorn_conf.py')
    return digest({n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in names})

def stable(value):
    if isinstance(value,datetime):return {"timestamp":value.isoformat()}
    if isinstance(value,(bytes,bytearray,memoryview)):return {"bytes":bytes(value).hex()}
    if isinstance(value,(tuple,list)):return [stable(v) for v in value]
    if isinstance(value,dict):return {str(k):stable(v) for k,v in value.items()}
    require(value is None or type(value) in (str,int,bool))
    return value
from quarantine_plan import Observation,Fence,ASSERTIONS,EVIDENCE,digest,nonce,require
from transactional_adapter import AdministrativeCustody
from transaction_guard import require_transactional

def require_distinct_close_id(rid,grant):
    require(nonce(rid) and rid not in (grant['owner'],grant['custodian'],grant['old_claim']))

def require_current_close(now,deadline):
    require(type(now) is datetime and now.tzinfo is not None and type(deadline) is datetime and deadline.tzinfo is not None and now<deadline)

class ConcreteCustody(AdministrativeCustody):
    def __init__(self,*,wiring,render_reader,implementation_sha256,expected_owner,clock=None):
        # Real existing62 type is mandatory; tests must use isolated module doubles.
        from concrete_wiring import PrivateRuntimeWiring
        require(type(wiring) is PrivateRuntimeWiring)
        require(implementation_sha256==implementation_digest() and type(expected_owner) is str and bool(expected_owner))
        require(all(callable(getattr(render_reader,name,None)) for name in ('fetch_service','fetch_runtime_state','read_verified_archive')))
        require(expected_owner==wiring.kwargs['user'])
        self.wiring=wiring;self.render=render_reader;self.code=implementation_sha256
        self.owner=expected_owner;self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.grant=None;self.id=None;self.external=None;self.before=None
    def allows_historical_access_expiry(self):
        # Called only after exact grant/preimage revalidation in the adapter.
        require(self.grant is not None and self.id is not None)
        return self.grant[0].get('access_expiry_policy')=='historical_integrity_only'
    def _backend(self,method,*args):
        # Same main-thread one-shot timer discipline as runtime62 transports;
        # no retry and no process timer override. Never wait indefinitely in TX.
        require(threading.current_thread() is threading.main_thread())
        require(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0))
        old=signal.getsignal(signal.SIGALRM)
        def expired(*_):raise TimeoutError('bounded_authenticated_observation')
        signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,3)
        try:return getattr(self.render,method)(*args)
        finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old)
    def _identity(self,cur):
        cur.execute('SELECT current_user,session_user,current_database()')
        row=cur.fetchone();require(row is not None and row[:2]==(self.owner,self.owner))
        import common
        require(row[2]==common.migrate.DB)
        cur.execute('SHOW transaction_isolation');require(cur.fetchone()==('read committed',))
        # No role switching; verify new administrative relations not runtime-accessible.
        for table in ('authorities','attempts','audit'):
            cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),"
                "has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),"
                "has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') "
                "FROM pg_class c WHERE c.oid=%s::regclass",(common.migrate.ROLE,common.migrate.ROLE,'nexus_admin_recovery_v1.'+table))
            require(cur.fetchone()==(True,False,False))
    def _grant(self,cur,rid):
        self._identity(cur)
        cur.execute('SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities '
                    "WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' FOR SHARE",(rid,))
        row=cur.fetchone();require(row is not None and row[3] is False)
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        p=row[0];keys={'action','group','clinic','run','generation','owner','custodian','old_claim','preimage_sha256','implementation_sha256','render_owner','worker_service','web_service','read_evidence','archive_evidence'}
        require(type(p) is dict and (set(p)==keys or set(p)==keys|{'access_expiry_policy'}))
        if 'access_expiry_policy' in p:require(p['access_expiry_policy']=='historical_integrity_only')
        require(p['action']=='CLOSE_UNKNOWN_ONLY' and p['implementation_sha256']==self.code==implementation_digest() and type(row[1]) is str and row[1] and now<row[2])
        require(p['clinic']==self.wiring.reader.fields['clinic_id'])
        require(p['run']==self.wiring.run_id and p['custodian']==self.wiring.custodian_nonce and p['group']==self.wiring.read_hash.hex())
        require(all(nonce(p[k]) for k in ('owner','custodian','old_claim','preimage_sha256','read_evidence','archive_evidence')))
        require_distinct_close_id(rid,p)
        require(type(p['generation']) is int and p['generation']>0)
        require_current_close(now,row[2])
        return p,row[1],row[2]
    def _external(self,g):
        # Existing provider/owner-authenticated backend observations; no new
        # endpoint, signature system or automatic service mutation is introduced.
        # Process barriers are authenticated provider/backend observations.
        # Target DB writers/enrollment are serialized by actual EXCLUSIVE table
        # locks + existing occupancy lock and durable in-flight markers, not by
        # an invented external "all administrators stopped" boolean/lease.
        observations=[]
        for service in (g['worker_service'],g['web_service']):
            record=self._backend('fetch_service',service)
            require(type(record) is dict and set(record)=={'service','fetched_at','account_id','source'})
            require(record['source']=='authenticated_render_connector' and record['account_id']==g['render_owner'])
            when=record['fetched_at'];now=self.clock()
            require(type(when) is datetime and when.tzinfo is not None and when<=now<when+timedelta(seconds=30))
            data=record['service'];require(type(data) is dict and data.get('id')==service)
            if service==g['worker_service']:require(data.get('suspended')=='suspended')
            observations.append({'id':service,'suspended':data.get('suspended'),'at':when.isoformat(),'account':record['account_id']})
        state=self._backend('fetch_runtime_state',g['web_service'])
        require(type(state) is dict and state.get('source')=='authenticated_existing_backend')
        require(state.get('service_id')==g['web_service'] and state.get('code_sha')==__import__('quarantine_plan').CODE)
        require(state.get('supervisor_running') is False and state.get('supervisor_enabled') is False and state.get('refresh_enabled') is False
            and state.get('cancel_enabled') is False and state.get('reschedule_enabled') is False)
        # Fence/CREATE are checked on this adapter's owner cursor in _capture.
        # A process-only observation must not open a second locking DB snapshot.
        require(state.get('protocol_version')==1)
        when=state.get('observed_at');now=self.clock()
        require(type(when) is datetime and when.tzinfo is not None and when<=now<when+timedelta(seconds=30))
        observations.append(stable(state))
        return digest(observations)
    def authenticate_consume_and_exclude(self,rid):
        require(nonce(rid));conn=self.wiring.connect();require_transactional(conn,idle=True)
        commit_started=False
        try:
            with conn.cursor() as cur:
                grant=self._grant(cur,rid);g=grant[0]
                external=self._external(g)
                # Explicit approval record must attest admin/enrollment exclusion
                # via validated private archive, not merely provider suspension.
                self._evidence(g['archive_evidence'],'EXCLUSION_AND_PREIMAGE_ARCHIVE')
                cur.execute('INSERT INTO nexus_admin_recovery_v1.attempts '
                    '(authority_id,purpose,phase,group_id,run_id,generation,authority_preimage_sha256,implementation_sha256,consumed_at) '
                    "VALUES(%s,'CLOSE_UNKNOWN_ONLY','close',%s,%s,%s,%s,%s,clock_timestamp()) RETURNING authority_id",
                    (rid,bytes.fromhex(g['group']),g['run'],g['generation'],g['preimage_sha256'],self.code))
                require(cur.fetchone()==(rid,) and cur.fetchone() is None)
                require(self._grant(cur,rid)==grant)
                cur.execute('SELECT clock_timestamp()');require_current_close(cur.fetchone()[0],grant[2])
            commit_started=True;conn.commit()
            self.grant=grant;self.id=rid;self.external=external
        except BaseException:
            if not commit_started:conn.rollback()
            raise
        finally:conn.close()
    def _evidence(self,record,kind):
        # Trusted backend archive reader verifies exact immutable bytes/content;
        # this method never treats a caller hash as authenticated provenance.
        result=self._backend('read_verified_archive',record)
        require(type(result) is dict and result.get('kind')==kind and result.get('sha256')==record)
        require(result.get('group')==self.wiring.read_hash.hex() and result.get('run')==self.wiring.run_id)
        return result
    def connect_private(self):
        require(self.grant is not None);return self.wiring.connect()
    def lock_scope(self,cur):
        cur.execute("SET LOCAL lock_timeout='2s'");cur.execute("SET LOCAL statement_timeout='5s'")
        self._identity(cur)
        from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
        fields=self.wiring.reader.fields
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(fields['clinic_id'],fields['professional_id']),))
        g=self.grant[0]
        # Same target only; no indiscriminate lock of all clinic histories/data.
        targets=(('nexus_pilot_refresh_v1.fences','group_id',self.wiring.read_hash),
                 ('nexus_oauth_v1.tokens','binding_hash',self.wiring.read_hash),
                 ('nexus_google_write_oauth_v1.credentials','binding_hash',self.wiring.write_hash),
                 ('nexus_google_write_policy_v1.policies','binding_hash',self.wiring.policy_hash))
        for table,column,value in targets:
            cur.execute('SELECT 1 FROM '+table+' WHERE '+column+'=%s FOR UPDATE NOWAIT',(value,))
            require(cur.fetchone()==(1,) and cur.fetchone() is None)
        cur.execute('SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR UPDATE NOWAIT',(self.wiring.read_hash,g['run'],g['custodian']))
        require(cur.fetchone()==(1,) and cur.fetchone() is None)
        for table in ('authorities','attempts'):
            cur.execute('SELECT 1 FROM nexus_admin_recovery_v1.'+table+" WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY'"+(" AND phase='close'" if table=='attempts' else '')+' FOR UPDATE NOWAIT',(self.id,))
            require(cur.fetchone()==(1,) and cur.fetchone() is None)
        # Existing authenticated principal/scope/config/read-policy keys.
        store=self.wiring.kwargs['store'];d=self.wiring.kwargs['deps'];payload=self.wiring.kwargs['payload']
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
        scope_fields=dict(fields,service_id='consulta-piloto')
        sh=store._index('operator-pilot-scope-v1',[scope_fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')])
        ch=store._index('approved-service-config-v1',[scope_fields[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')])
        rh=_digest(d.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')])
        for table,column,value in (('nexus_operator_v1.principals','subject_hash',subject),('nexus_operator_pilot_scope_v1.scopes','binding_hash',sh),('nexus_approved_service_config_v1.heads','binding_hash',ch),('nexus_calendar_policy_v1.policies','binding_hash',rh)):
            cur.execute('SELECT 1 FROM '+table+' WHERE '+column+'=%s FOR UPDATE NOWAIT',(value,))
            require(cur.fetchone()==(1,) and cur.fetchone() is None)
        cur.execute('SELECT 1 FROM nexus_approved_service_config_v1.revisions r JOIN nexus_approved_service_config_v1.heads h ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s FOR SHARE OF r NOWAIT',(ch,))
        require(cur.fetchone()==(1,) and cur.fetchone() is None)
        cur.execute('SELECT 1 FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s FOR SHARE NOWAIT',(g['clinic'],g['run']))
        require(cur.fetchone()==(1,) and cur.fetchone() is None)

    def _capture(self,cur):
        g=self.grant[0]
        cur.execute('SELECT generation,state,owner_nonce,custodian_nonce,maintenance_until,authority_until,refresh_ready_until,lock_anchor '
            'FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s AND run_id=%s',
            (self.wiring.read_hash,g['clinic'],g['run']))
        row=cur.fetchone();require(row is not None)
        f=Fence(self.wiring.read_hash,g['clinic'],g['run'],row[0],row[2],row[3],row[4],row[5],row[1],row[6],row[7])
        from historical_snapshot import read_snapshot
        s=read_snapshot(self.wiring,cur,g['owner'])
        self.wiring.live_check.inspect_journals(cur)
        cur.execute('SELECT execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals '
            'WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',(f.group,f.run,f.custodian));claim=cur.fetchone();require(claim==(g['old_claim'],))
        for table,column,value in (('nexus_pilot_refresh_v1.operations','group_id',f.group),('nexus_oauth_v1.enrollment_locks','binding_hash',self.wiring.read_hash),('nexus_google_write_oauth_v1.credential_locks','binding_hash',self.wiring.write_hash)):
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE '+column+'=%s)',(value,));require(cur.fetchone()==(True,))
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(self.wiring.write_hash,))
        write_envelope=cur.fetchone();require(write_envelope is not None)
        cur.execute('SELECT to_jsonb(h) FROM public.nexus_family_pilot_window_history h WHERE clinic_id=%s ORDER BY run_id',(f.clinic,))
        history=cur.fetchall()
        cur.execute('SELECT to_jsonb(a) FROM nexus_pilot_refresh_v1.private_approvals a WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',(f.group,f.run,f.custodian))
        approval_full=cur.fetchall();require(len(approval_full)==1)
        cur.execute("SELECT to_jsonb(q) FROM nexus_admin_recovery_v1.attempts q WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'",(self.id,))
        attempt_full=cur.fetchall();require(len(attempt_full)==1)
        # Private preimage digest covers exact decrypted validated records by their
        # protected ciphertext/metadata, never plaintext credential tokens.
        material={'fence':stable((f.generation,f.state,f.owner,f.custodian,f.maintenance_until,f.authority_until,f.readiness)),
            'policy':stable(s.policy.values()),'scope':stable(s.scope_row),'config':stable(s.config_row),'claim':claim[0],
            'read_envelope_ref':s.read_envelope_ref,'write_envelope_sha256':digest(stable(write_envelope)),
            'custody':stable(s.custody),'read_policy':stable(s.read_policy),'history':stable(history),'old_approval':stable(approval_full),'new_attempt':stable(attempt_full),
            'read_identity':stable(s.read.identity),'write_identity':stable(s.write.identity),'read_expiry':s.read.expires_at.isoformat(),'write_expiry':s.write.expires_at.isoformat()}
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        return f,s,claim[0],material,now
    def observe_locked(self,cur):
        f,s,claim,material,now=self._capture(cur)
        require(f.state=='UNKNOWN');self.before=material
        g=self.grant[0];read=self._evidence(g['read_evidence'],'HISTORICAL_REAL_READ_QUALIFIED')
        require(read.get('meaning')=='READ_24H_SUCCESS_NOT_AVAILABILITY_NOT_WRITE')
        evidence=tuple((kind,digest({'kind':kind,'material':material,'external':self.external,'reference':g['read_evidence'] if kind=='read_real_result' else g['archive_evidence']})) for kind in sorted(EVIDENCE))
        self.evidence=dict(evidence)
        return Observation(f,now,claim,self.wiring.read_hash,self.wiring.write_hash,self.wiring.policy_hash,s.policy.revision,s.policy.create_authorized,s.read.expires_at,s.write.expires_at,ASSERTIONS,read['meaning'],evidence),now
    def verify_authorized_preimage(self,cur,o,rid):
        require(rid==self.id and self._grant(cur,rid)==self.grant)
        g=self.grant[0];f=o.fence
        require((f.group.hex(),f.clinic,f.run,f.generation,f.owner,f.custodian,o.execution_claim)==tuple(g[k] for k in ('group','clinic','run','generation','owner','custodian','old_claim')))
        approved_preimage={k:v for k,v in self.before.items() if k!='new_attempt'}
        require(digest(approved_preimage)==g['preimage_sha256'])
        self.external=self._external(g)
    def verify_precommit(self,cur,o,rid):
        require(self._grant(cur,rid)==self.grant);self._external(self.grant[0])
        f,s,claim,material,now=self._capture(cur)
        require(f==__import__('dataclasses').replace(o.fence,state='CLOSED') and claim==o.execution_claim)
        # Normalize only the deliberate CLOSED transition for full preimage check.
        material['fence']=self.before['fence'];require(material==self.before)
        require(o.observed_at<=now<o.observed_at+timedelta(seconds=30))
        cur.execute("SELECT group_id,clinic_id,run_id,generation,owner_nonce,custodian_nonce,historical_outcome,operational,evidence FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'",(rid,))
        require(cur.fetchone()==(o.fence.group,o.fence.clinic,o.fence.run,o.fence.generation,o.fence.owner,o.fence.custodian,'INDETERMINATE_NOT_REPLAYED',False,self.evidence) and cur.fetchone() is None)
        cur.execute('SELECT clock_timestamp()');finished=cur.fetchone()[0]
        require_current_close(finished,self.grant[2])
        require(o.observed_at<=finished<o.observed_at+timedelta(seconds=30))
    def verify_independent_readback(self,rid,o,expected_fence):
        conn=self.wiring.connect();require_transactional(conn,idle=True)
        try:
            with conn.cursor() as cur:
                self._identity(cur);f,s,claim,material,now=self._capture(cur)
                require(f==expected_fence and claim==o.execution_claim)
                material['fence']=self.before['fence'];require(material==self.before)
                cur.execute("SELECT group_id,clinic_id,run_id,generation,owner_nonce,custodian_nonce,historical_outcome,operational,evidence FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'",(rid,))
                require(cur.fetchone()==(o.fence.group,o.fence.clinic,o.fence.run,o.fence.generation,o.fence.owner,o.fence.custodian,'INDETERMINATE_NOT_REPLAYED',False,self.evidence) and cur.fetchone() is None)
                self._external(self.grant[0])
        finally:conn.rollback();conn.close()
