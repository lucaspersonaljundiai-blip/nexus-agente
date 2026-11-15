"""One five-minute current-TEST custody; no provider calls or token refresh.

Existing consent, credentials, policy, config and session are immutable inputs.
An existing scope may only adopt the immediate approved config replacement,
without extending expiry or changing eligibility. Tokens must cover the entire
finite run plus three minutes. A private
single-use approval and the existing admission fence retain ambiguous state.
No START is issued here. A stopped process cannot renew its 30-second heartbeat.
"""
from datetime import datetime,timedelta
from pathlib import Path
import hashlib,hmac,json,re,secrets,sys
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'private_maintenance'),str(Path(__file__).resolve().parents[1]/'private_maintenance/supplied')]
import apply_real_test_runtime_acl as common
import load_test_write_scope_inputs as loader
import run_test_write_scope_once as coordinator
from concrete_wiring import implementation_digest
from fenced_maintenance import FencedLiveChecks
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore,_session
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_oauth_pg_storage import _binding,_digest
from nexus_adaptacao.family_pilot_window import replace_closed_window
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence

APPROVAL='nexus_pilot_refresh_v1.private_approvals'


def code_digest():
    sources={p:hashlib.sha256((common.scope.ROOT/p).read_bytes()).hexdigest() for p in (
        'scripts/current_test_finite_custody.py','scripts/load_test_write_scope_inputs.py',
        'scripts/run_test_write_scope_once.py','scripts/inspect_next_pilot_scope_plan.py',
        'scripts/rebind_current_test_scope.py')}
    sources['runtime_and_private']=implementation_digest()
    return hashlib.sha256(json.dumps(sources,sort_keys=True).encode()).hexdigest()


class CurrentTestCustody:
    duration_seconds=300
    def __init__(self,*,connect,cipher,index,fields,target,digest_key,run_id,deployment_ref,owner=common.scope.OWNER):
        if (not callable(connect) or not re.fullmatch('[0-9]{10,15}',target) or type(digest_key) is not bytes or len(digest_key)<32
            or not re.fullmatch('[A-Za-z0-9_-]{16,128}',run_id) or not re.fullmatch('[0-9a-f]{40}',deployment_ref)):
            raise PermissionError('Exact explicitly bounded custody required')
        self.connect,self.cipher,self.index,self.fields,self.owner=connect,cipher,index,fields,owner
        self.run_id,self.deployment_ref=run_id,deployment_ref
        self.target_digest=hmac.new(digest_key,('family_contact\0'+fields['clinic_id']+'\0'+target).encode(),hashlib.sha256).hexdigest()
        self.store=PostgresOperatorLoginStore(lambda:None,cipher,index_key=index)
        self.vault=PostgresWriteCredentialVault(lambda:None,cipher,index_key=index,clock=lambda:datetime.now().astimezone())
        self.group=_binding(VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),index)
        self.write=self.vault._binding_fields(fields)
        self.nonce,self.claim=secrets.token_hex(32),secrets.token_hex(32)
        self.hash=code_digest();self.started=False;self.commit_attempted=False;self.armed=False;self.stage='private_identity'
        self.journals=FencedLiveChecks(connect=connect,clinic_id=fields['clinic_id'],private_user=owner,binding_check=lambda *a:None,changes_enabled=True,professional_id='profissional-piloto')
        self.gate=PostgresPilotRefreshFence(connect=connect,group_id=self.group,clinic_id=fields['clinic_id'],run_id=run_id,principal=owner,mode='maintenance',enabled=True)

    def _identity(self,cur):
        cur.execute('SELECT current_user,session_user')
        if cur.fetchone()!=(self.owner,self.owner):raise PermissionError('Private owner required')
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise PermissionError('READ COMMITTED required')
        cur.execute("SET LOCAL lock_timeout='1s'; SET LOCAL statement_timeout='5s'; SET LOCAL search_path=pg_catalog,public")

    def _catalog(self,cur):
        result=common.metadata(cur,self.relations)
        cur.execute('SET LOCAL search_path=pg_catalog,public')
        return result

    def _private(self,cur):
        cur.execute("SELECT c.relowner=current_user::regrole,has_table_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,REFERENCES') FROM pg_class c WHERE c.oid=%s::regclass",(APPROVAL,))
        if cur.fetchone()!=(True,False,False):raise PermissionError('Private approval custody expanded')

    def _authority_snapshot(self,cur):
        # Full authoritative rows, including encrypted identity/provenance and
        # revocation flags. No plaintext/token leaves this process.
        result=[]
        for table in ('nexus_operator_v1.principals','nexus_operator_v1.sessions',
            'nexus_google_write_policy_v1.policies','nexus_calendar_policy_v1.policies',
            'nexus_operator_pilot_scope_v1.scopes','nexus_approved_service_config_v1.heads',
            'nexus_approved_service_config_v1.revisions','nexus_google_write_oauth_v1.credentials',
            'nexus_google_write_oauth_v1.credential_locks','nexus_oauth_v1.tokens','nexus_oauth_v1.enrollment_locks'):
            cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY 1 FOR SHARE');result.append(cur.fetchall())
        cur.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s ORDER BY role FOR SHARE',(self.fields['clinic_id'],))
        result.append(cur.fetchall())
        if result[-1]!=[('PAI',self.target_digest,True)]:raise PermissionError('Exact sole consenting patient required')
        return result

    def _short_constraint(self,cur):
        # Same empty-table-only change as the separately reviewed short-custody
        # proposal. Historical rows are never rewritten or removed.
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+APPROVAL+')')
        if cur.fetchone()!=(True,):raise PermissionError('Existing private approval requires reconciliation')
        cur.execute("SELECT conname FROM pg_constraint WHERE conrelid=%s::regclass AND contype='c' AND pg_get_constraintdef(oid)='CHECK ((run_closes_at = (run_opens_at + ''02:00:00''::interval)))'",(APPROVAL,))
        rows=cur.fetchall()
        if len(rows)!=1:raise PermissionError('Exact historical duration constraint required')
        from psycopg import sql
        cur.execute(sql.SQL('ALTER TABLE '+APPROVAL+' DROP CONSTRAINT {}').format(sql.Identifier(rows[0][0])))
        cur.execute('ALTER TABLE '+APPROVAL+" ADD CONSTRAINT approved_finite_run_duration CHECK(run_closes_at-run_opens_at IN (INTERVAL '5 minutes',INTERVAL '2 hours'))")

    def _quiet_preparation(self,cur):
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE state<>\'CLOSED\') AND NOT EXISTS(SELECT 1 FROM '+APPROVAL+')')
        if cur.fetchone()!=(True,):raise PermissionError('Existing custody or unresolved operation')

    def _prepare_runtime_scope(self,cur):
        pass

    def prepare_once(self,*,opens_at):
        if self.started:raise PermissionError('Private execution cannot restart')
        self.started=True
        with self.connect() as con,con.cursor() as cur:
            self._identity(cur)
            self.stage='quiet_existing_custody'
            # Admission gate first, then common authority/journal locks. No
            # concurrent request can hold an operation across initial custody.
            cur.execute('LOCK TABLE nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history,'+APPROVAL+' IN ACCESS EXCLUSIVE MODE NOWAIT')
            self._quiet_preparation(cur)
            self.journals.inspect_journals(cur)
            self.stage='authenticated_current_inputs'
            before=loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields,lock=True,retained_closed_run=getattr(self,'previous_run_id',None),retained_closed_count=len(getattr(self,'retained_runs',(None,))))
            now=before['now'];self.opens,self.closes=opens_at,opens_at+timedelta(seconds=self.duration_seconds)
            if (type(opens_at) is not datetime or opens_at.tzinfo is None or not now+timedelta(minutes=3)<=opens_at<=now+timedelta(minutes=10)):
                raise PermissionError('Explicit future finite opening required')
            p,a=before['policy'],before['approved']
            if any(getattr(p,k) is not True for k in ('create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')) or p.paused or p.revoked:raise PermissionError('Existing WRITE action authority required')
            from rebind_current_test_scope import rebind_current_configuration
            scope_revision,self.scope_rebound=rebind_current_configuration(cur,cipher=self.cipher,index=self.index,before=before)
            self.stage='current_scope_and_policy'
            coordinator.verify_result(cur,cipher=self.cipher,index=self.index,fields=self.fields,before=before,receipt=dict(policy_revision=p.revision,scope_revision=scope_revision,expires_at=p.valid_until),retained_closed_run=getattr(self,'previous_run_id',None),retained_closed_count=len(getattr(self,'retained_runs',(None,))))
            self.deadline=min(before['session_expires_at'],p.valid_until,a.content.valid_until)
            if self.deadline<=self.closes+timedelta(seconds=180):raise PermissionError('Authority must cover full finite run')
            rules=a.content.scheduling_rules
            if (rules is None or rules.requires_human_approval is not False or rules.practitioner_active is not True
                or not any(c.start>self.closes+timedelta(minutes=rules.minimum_notice_minutes) for c in rules.candidates)):
                raise PermissionError('Explicit approved future fictional slots required')
            self.stage='fresh_operator_session'
            subject=self.store._index('subject',['https://accounts.google.com',self.fields['google_account']])
            cur.execute('SELECT session_hash,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions WHERE subject_hash=%s AND revoked=false AND expires_at>clock_timestamp()',(subject,))
            sessions=cur.fetchall()
            if len(sessions)!=1 or not now-timedelta(minutes=5)<=_session(self.store._open('operator-session',bytes(sessions[0][0]),sessions[0][1:])).authenticated_at<=now:raise PermissionError('Fresh existing operator login required')
            checks=common.scope.inspect(cur,self.cipher,self.index,self.fields)['checks']
            self.stage='current_read_write_bindings'
            if not all(checks[k] for k in ('read_credential_binding_verified','read_enrollment_unlocked','read_policy_binding_verified','read_policy_current_and_enabled','write_enrollment_unlocked')):raise PermissionError('Existing READ/WRITE binding required')
            rh=_digest(self.index,'calendar-read-policy-binding',list(self.fields.values()))
            cur.execute("SELECT CASE WHEN valid_until='infinity'::timestamptz THEN %s::timestamptz ELSE valid_until END FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s",(self.deadline,rh))
            if cur.fetchone()[0]<=self.closes+timedelta(seconds=180):raise PermissionError('READ policy margin required')
            cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(self.group,))
            read=self.store._open('tokens',self.group,cur.fetchone())
            cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(self.write,))
            write,_,expiry=self.vault._decode_fields(self.fields,cur.fetchone())
            if min(datetime.fromisoformat(read['expires_at']),expiry)<=self.closes+timedelta(seconds=180):raise PermissionError('Already fresh tokens must cover full run; no refresh in custody')
            self.stage='private_duration_constraint'
            del read,write
            self.authority=self._authority_snapshot(cur)
            self.relations=common.targets((common.scope.ROOT/common.scope.ACL_PATH).read_text())
            self._prepare_runtime_scope(cur)
            self.catalog=self._catalog(cur)
            self._private(cur);self._short_constraint(cur)
            self.stage='closed_window_and_retained_history'
            cur.execute('SELECT opens_at,closes_at,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s FOR UPDATE',(self.fields['clinic_id'],))
            old=cur.fetchone()
            if old is None:
                # A genuinely new TEST target has no earlier projection to
                # replace. Missing projection with retained history/fence is
                # NOT first use and requires independent reconciliation.
                cur.execute('SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE clinic_id=%s OR group_id=%s)',(self.fields['clinic_id'],self.fields['clinic_id'],self.group))
                if cur.fetchone()!=(True,):raise PermissionError('Missing current projection with retained history requires reconciliation')
                cur.execute('INSERT INTO public.nexus_family_pilot_window_history(run_id,clinic_id,opens_at,closes_at,duration_seconds,source_created_at,previous_run_id,actor_id,approval_id,reason,recorded_at) VALUES(%s,%s,%s,%s,300,%s,NULL,%s,%s,%s,%s)',(self.run_id,self.fields['clinic_id'],self.opens,self.closes,now,self.fields['operator_id'],'current-test-solo-five-minute-v1','Explicit owner-authorized first single-participant TEST',now))
                cur.execute('INSERT INTO public.nexus_family_pilot_window(clinic_id,opens_at,closes_at,created_at,duration_seconds,active_run_id) VALUES(%s,%s,%s,%s,300,%s) ON CONFLICT(clinic_id) DO NOTHING RETURNING active_run_id',(self.fields['clinic_id'],self.opens,self.closes,now,self.run_id))
                if cur.fetchone()!=(self.run_id,):raise PermissionError('Initial window CAS failed')
                cur.execute('SELECT clock_timestamp()');fresh=cur.fetchone()[0]
                if not now<=fresh<min(self.opens,self.deadline):raise PermissionError('Initial window preparation elapsed')
            else:
                replace_closed_window(cur,self.fields['clinic_id'],run_id=self.run_id,expected_opens_at=old[0],expected_closes_at=old[1],expected_run_id=old[2],starts_at=opens_at,actor_id=self.fields['operator_id'],approval_id='current-test-solo-five-minute-v1',reason='Explicit owner-authorized single-participant TEST',approval_expires_at=self.deadline,duration_seconds=self.duration_seconds)
            self.stage='private_consumed_approval'
            self.row=dict(group_id=self.group,run_id=self.run_id,custodian_nonce=self.nonce,reference='solo-five-minute-'+self.run_id,
                policy_binding_hash=_digest(self.index,'google-write-policy-binding-v1',list(before['fields'].values())),
                read_binding_hash=self.group,write_binding_hash=self.write,valid_from=now,approved_until=self.closes,
                run_opens_at=self.opens,run_closes_at=self.closes,read_authorized=True,write_authorized=True,revoked=False,
                source_ref=a.source_ref,config_revision=a.revision,config_digest=a.config_digest,approved_by=self.fields['operator_id'],
                code_hash=self.hash,deployment_ref=self.deployment_ref,minimum_policy_revision=p.revision,scope_revision=scope_revision,
                policy_ref=p.policy_ref,consent_ref=p.consent_ref,authority_valid_until=self.closes+timedelta(seconds=90),
                execution_claim_nonce=self.claim,execution_claimed_at=now)
            from psycopg import sql
            cur.execute(sql.SQL('INSERT INTO '+APPROVAL+' ({}) VALUES ({})').format(sql.SQL(',').join(map(sql.Identifier,self.row)),sql.SQL(',').join(sql.Placeholder() for _ in self.row)),tuple(self.row.values()))
            cur.execute('SELECT generation FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s FOR UPDATE',(self.group,))
            old_fence=cur.fetchone();self.generation=1 if old_fence is None else old_fence[0]+1
            self.stage='closed_fence_cas'
            cur.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized) VALUES(%s,%s,%s,%s,'RUNNING',%s,true,true) ON CONFLICT(group_id) DO UPDATE SET clinic_id=EXCLUDED.clinic_id,run_id=EXCLUDED.run_id,generation=EXCLUDED.generation,state='RUNNING',owner_nonce=NULL,maintenance_until=NULL,authority_until=EXCLUDED.authority_until,read_refresh_authorized=true,write_refresh_authorized=true,refresh_ready_until=NULL,custodian_nonce=NULL WHERE nexus_pilot_refresh_v1.fences.state='CLOSED'",(self.group,self.fields['clinic_id'],self.run_id,self.generation,self.closes))
            if cur.rowcount!=1:raise PermissionError('Closed fence CAS failed')
            self.commit_attempted=True
            self.stage='single_commit_attempt'
        # Any commit/readback ambiguity remains consumed; no restart/retry.
        self.stage='independent_postcommit_readback'
        with self.connect() as con,con.cursor() as cur:self.verify_current(cur)
        self.armed=True
        return dict(status='CURRENT_TEST_FINITE_CUSTODY_PREPARED',opens_at=self.opens.isoformat(),closes_at=self.closes.isoformat(),run_id=self.run_id,scope_config_pin_updated=self.scope_rebound,scope_expiry_unchanged=True,provider_called=False,pilot_started=False,retry_allowed=False)

    def _lock_live_occupancy(self,cur):
        self._identity(cur)
        from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
        read_occupancy_v3_in_transaction(cur,clinic_id=self.fields['clinic_id'],
            professional_id='profissional-piloto',enabled=True)

    def verify_current(self,cur):
        self._identity(cur);self._private(cur)
        self._lock_live_occupancy(cur)
        if code_digest()!=self.hash:raise PermissionError('Custody implementation changed')
        from psycopg import sql
        cur.execute(sql.SQL('SELECT {} FROM '+APPROVAL+' WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR SHARE').format(sql.SQL(',').join(map(sql.Identifier,self.row))),(self.group,self.run_id,self.nonce))
        if cur.fetchone()!=tuple(self.row.values()):raise PermissionError('Private single-use approval changed')
        cur.execute('SELECT opens_at,closes_at,duration_seconds,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s FOR SHARE',(self.fields['clinic_id'],))
        if cur.fetchone()!=(self.opens,self.closes,self.duration_seconds,self.run_id):raise PermissionError('Finite window changed')
        cur.execute('SELECT opens_at,closes_at,duration_seconds FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s',(self.fields['clinic_id'],self.run_id))
        if cur.fetchone()!=(self.opens,self.closes,self.duration_seconds):raise PermissionError('Immutable run history changed')
        if self._authority_snapshot(cur)!=self.authority:raise PermissionError('Authenticated consent or custody changed')
        if self._catalog(cur)!=self.catalog:raise PermissionError('Runtime custody changed')
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if not self.row['valid_from']<=now<min(self.closes,self.deadline):raise PermissionError('Finite private custody closed')
        return True

    def heartbeat(self):
        if not self.armed:raise PermissionError('Known committed custody required')
        return self.gate.attest_ready(self.nonce,self.verify_current,before_lock=self._lock_live_occupancy)

    def verify_retained_chain(self,cur,runs):
        if (type(runs) is not tuple or not 1<=len(runs)<=4
            or any(type(r) is not tuple or len(r)!=2 or not re.fullmatch('[A-Za-z0-9_-]{16,128}',r[0]) or not re.fullmatch('[0-9a-f]{40}',r[1]) for r in runs)
            or len({r[0] for r in runs})!=len(runs)):
            raise PermissionError('Exact bounded retained chain required')
        cur.execute('SELECT count(*) FROM '+APPROVAL)
        if cur.fetchone()!=(len(runs),):raise PermissionError('Unexpected retained approval')
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        for position,(run,ref) in enumerate(runs):
            duration=600 if position==3 else 300
            cur.execute('''SELECT a.group_id,a.read_binding_hash,a.write_binding_hash,a.deployment_ref,
                a.execution_claim_nonce,a.execution_claimed_at,a.approved_until,a.run_opens_at,a.run_closes_at,
                a.authority_valid_until,a.read_authorized,a.write_authorized,a.revoked,
                h.opens_at,h.closes_at,h.duration_seconds
                FROM '''+APPROVAL+''' a JOIN public.nexus_family_pilot_window_history h
                ON h.run_id=a.run_id AND h.clinic_id=%s WHERE a.group_id=%s AND a.run_id=%s''',
                (self.fields['clinic_id'],self.group,run))
            r=cur.fetchone()
            if (r is None or any(bytes(r[i])!=v for i,v in ((0,self.group),(1,self.group),(2,self.write)))
                or r[3]!=ref or type(r[4]) is not str or not re.fullmatch('[0-9a-f]{64}',r[4])
                or r[5] is None or not r[5]<r[8] or r[6]!=r[8]
                or r[8]-r[7]!=timedelta(seconds=duration) or not r[9]<=now
                or r[10:13]!=(True,True,False) or r[13:]!=(r[7],r[8],duration)):
                raise PermissionError('Retained claim/history is not known expired')

    def close_expired_unused_once(self,*,expected_opens_at,expected_closes_at,expected_deployment_ref,retained_runs=None):
        """Privileged reconciliation only: no new window, approval or provider.

        Requires exact retained evidence, an expired claim and heartbeat, and
        completely empty execution journals. Unknown/used runs are refused.
        The approval and immutable window history remain byte-for-byte intact.
        """
        if self.started:raise PermissionError('Reconciliation cannot restart')
        self.started=True;self.stage='expired_unused_reconciliation'
        with self.connect() as con,con.cursor() as cur:
            self._identity(cur)
            tables=('nexus_pilot_refresh_v1.fences','nexus_pilot_refresh_v1.operations',
                'public.nexus_family_pilot_window','public.nexus_family_pilot_window_history',APPROVAL,
                'public.trinity_test_booking_claim','public.nexus_family_calendar_writes',
                'morpheus_changes_v1.operations','morpheus_changes_v1.bookings')
            cur.execute('LOCK TABLE '+','.join(tables)+' IN ACCESS EXCLUSIVE MODE NOWAIT')
            self._private(cur)
            if retained_runs is None:
                cur.execute('SELECT count(*) FROM '+APPROVAL)
                if cur.fetchone()!=(1,):raise PermissionError('Exact single retained approval required')
            else:
                self.verify_retained_chain(cur,retained_runs)
                if retained_runs[-1]!=(self.run_id,expected_deployment_ref):raise PermissionError('Exact closing predecessor required')
            cur.execute('SELECT row_to_json(a)::text FROM '+APPROVAL+' a ORDER BY 1')
            approval_before=cur.fetchall()
            cur.execute('SELECT row_to_json(h)::text FROM public.nexus_family_pilot_window_history h ORDER BY 1')
            history_before=cur.fetchall()
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            cur.execute('''SELECT f.generation,f.state,f.owner_nonce,f.maintenance_until,
                f.authority_until,f.refresh_ready_until,f.custodian_nonce,
                a.run_opens_at,a.run_closes_at,a.authority_valid_until,a.deployment_ref,
                a.execution_claim_nonce,a.execution_claimed_at,a.read_binding_hash,a.write_binding_hash,
                a.read_authorized,a.write_authorized,a.revoked,a.code_hash,
                w.opens_at,w.closes_at,w.duration_seconds,w.active_run_id,
                h.opens_at,h.closes_at,h.duration_seconds
                FROM nexus_pilot_refresh_v1.fences f
                JOIN '''+APPROVAL+''' a ON (a.group_id,a.run_id,a.custodian_nonce)=(f.group_id,f.run_id,f.custodian_nonce)
                JOIN public.nexus_family_pilot_window w ON (w.clinic_id,w.active_run_id)=(f.clinic_id,f.run_id)
                JOIN public.nexus_family_pilot_window_history h ON (h.clinic_id,h.run_id)=(f.clinic_id,f.run_id)
                WHERE f.group_id=%s AND f.clinic_id=%s AND f.run_id=%s''',
                (self.group,self.fields['clinic_id'],self.run_id))
            row=cur.fetchone()
            if (row is None or row[1:4]!=('RUNNING',None,None)
                or type(row[0]) is not int or row[0]<1
                or (row[7],row[8],row[10])!=(expected_opens_at,expected_closes_at,expected_deployment_ref)
                or row[4]!=expected_closes_at or row[5] is None or not row[5]<=row[4]<=now
                or not row[9]<=now or row[8]-row[7]!=timedelta(seconds=self.duration_seconds)
                or not re.fullmatch('[0-9a-f]{40}',expected_deployment_ref)
                or any(type(row[i]) is not str or not re.fullmatch('[0-9a-f]{64}',row[i]) for i in (6,11,18))
                or row[12] is None or not row[12]<row[8]
                or bytes(row[13])!=self.group or bytes(row[14])!=self.write
                or row[15:18]!=(True,True,False)
                or row[19:23]!=(expected_opens_at,expected_closes_at,self.duration_seconds,self.run_id)
                or row[23:26]!=(expected_opens_at,expected_closes_at,self.duration_seconds)):
                raise PermissionError('Exact expired unused custody evidence required')
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations)')
            if cur.fetchone()!=(True,):raise PermissionError('Unresolved operation retained')
            for table,column in (('public.trinity_test_booking_claim','clinic_id'),
                ('public.nexus_family_calendar_writes','clinic_id'),
                ('morpheus_changes_v1.operations','clinic'),('morpheus_changes_v1.bookings','clinic')):
                cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE '+column+'=%s)',(self.fields['clinic_id'],))
                if cur.fetchone()!=(True,):raise PermissionError('Used run requires effect reconciliation')
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='CLOSED',generation=generation+1,owner_nonce=%s,maintenance_until=%s,refresh_ready_until=NULL,custodian_nonce=NULL,read_refresh_authorized=false,write_refresh_authorized=false WHERE group_id=%s AND clinic_id=%s AND run_id=%s AND generation=%s AND state='RUNNING' AND custodian_nonce=%s AND authority_until=%s RETURNING generation",(self.claim,now,self.group,self.fields['clinic_id'],self.run_id,row[0],row[6],expected_closes_at))
            if cur.fetchone()!=(row[0]+1,):raise PermissionError('Expired closure CAS failed')
            cur.execute('SELECT row_to_json(a)::text FROM '+APPROVAL+' a ORDER BY 1')
            if cur.fetchall()!=approval_before:raise PermissionError('Consumed approval changed')
            cur.execute('SELECT row_to_json(h)::text FROM public.nexus_family_pilot_window_history h ORDER BY 1')
            if cur.fetchall()!=history_before:raise PermissionError('Retained history changed')
            self.commit_attempted=True;self.stage='closure_commit_attempt'
        self.stage='closure_independent_readback'
        with self.connect() as con,con.cursor() as cur:
            self._identity(cur)
            cur.execute('SELECT state,generation,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until,custodian_nonce,owner_nonce,maintenance_until FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s AND run_id=%s',(self.group,self.fields['clinic_id'],self.run_id))
            if cur.fetchone()!=('CLOSED',row[0]+1,expected_closes_at,False,False,None,None,self.claim,now):raise PermissionError('Closure outcome uncertain; do not retry')
            cur.execute('SELECT row_to_json(a)::text FROM '+APPROVAL+' a ORDER BY 1')
            if cur.fetchall()!=approval_before:raise PermissionError('Approval readback changed')
            cur.execute('SELECT row_to_json(h)::text FROM public.nexus_family_pilot_window_history h ORDER BY 1')
            if cur.fetchall()!=history_before:raise PermissionError('History readback changed')
        return dict(status='CURRENT_TEST_EXPIRED_UNUSED_CLOSED',provider_called=False,pilot_started=False,
            approval_retained=True,history_retained=True,new_run_authorized=False,retry_allowed=False)


class NextCurrentTestCustody(CurrentTestCustody):
    """Separate explicit five-minute approval following known unused closure.

    Never reuses the predecessor's approval, claim, run identifier or generation.
    Only the seven existing exact-run RLS expressions adopt the new identifier;
    roles, commands, other predicates and all grants remain unchanged.
    """
    def __init__(self,*,previous_run_id,previous_deployment_ref,retained_runs=None,**kwargs):
        super().__init__(**kwargs)
        if (not re.fullmatch('[A-Za-z0-9_-]{16,128}',previous_run_id)
            or previous_run_id==self.run_id or not re.fullmatch('[0-9a-f]{40}',previous_deployment_ref)):
            raise PermissionError('Distinct exact predecessor required')
        self.previous_run_id=previous_run_id;self.previous_deployment_ref=previous_deployment_ref
        self.retained_runs=retained_runs if retained_runs is not None else ((previous_run_id,previous_deployment_ref),)
        if type(self.retained_runs) is not tuple or self.retained_runs[-1]!=(previous_run_id,previous_deployment_ref):raise PermissionError('Exact retained chain required')

    def _quiet_preparation(self,cur):
        self._private(cur)
        self.verify_retained_chain(cur,self.retained_runs)
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations)')
        if cur.fetchone()!=(True,):raise PermissionError('Pending predecessor operation')
        cur.execute('''SELECT f.state,f.generation,f.owner_nonce,f.maintenance_until,
            f.authority_until,f.refresh_ready_until,f.custodian_nonce,f.read_refresh_authorized,f.write_refresh_authorized,
            a.run_opens_at,a.run_closes_at,a.authority_valid_until,a.deployment_ref,a.execution_claim_nonce,a.execution_claimed_at,
            a.read_binding_hash,a.write_binding_hash,w.opens_at,w.closes_at,w.duration_seconds,w.active_run_id,
            h.opens_at,h.closes_at,h.duration_seconds,clock_timestamp()
            FROM nexus_pilot_refresh_v1.fences f JOIN '''+APPROVAL+''' a ON (a.group_id,a.run_id)=(f.group_id,f.run_id)
            JOIN public.nexus_family_pilot_window w ON (w.clinic_id,w.active_run_id)=(f.clinic_id,f.run_id)
            JOIN public.nexus_family_pilot_window_history h ON (h.clinic_id,h.run_id)=(f.clinic_id,f.run_id)
            WHERE f.group_id=%s AND f.clinic_id=%s AND f.run_id=%s''',(self.group,self.fields['clinic_id'],self.previous_run_id))
        r=cur.fetchone()
        previous_duration=600 if len(self.retained_runs)==4 else 300
        if (r is None or r[0]!='CLOSED' or r[1]!=2*len(self.retained_runs) or r[2] is None or r[3] is None
            or not r[3]<=r[24] or r[4]!=r[10] or not r[11]<=r[24]
            or r[5:9]!=(None,None,False,False) or r[12]!=self.previous_deployment_ref
            or r[13] is None or r[14] is None or not r[14]<r[10]
            or bytes(r[15])!=self.group or bytes(r[16])!=self.write
            or r[17:21]!=(r[9],r[10],previous_duration,self.previous_run_id)
            or r[21:24]!=(r[9],r[10],previous_duration) or r[10]-r[9]!=timedelta(seconds=previous_duration)):
            raise PermissionError('Known closed unused predecessor required')
        for table,column in (('public.trinity_test_booking_claim','clinic_id'),('public.nexus_family_calendar_writes','clinic_id'),('morpheus_changes_v1.operations','clinic'),('morpheus_changes_v1.bookings','clinic')):
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE '+column+'=%s)',(self.fields['clinic_id'],))
            if cur.fetchone()!=(True,):raise PermissionError('Predecessor effects require reconciliation')
        self._retained_predecessor=self._predecessor_evidence(cur)

    def _predecessor_evidence(self,cur):
        runs=[r[0] for r in self.retained_runs]
        cur.execute('SELECT row_to_json(a)::text FROM '+APPROVAL+' a WHERE group_id=%s AND run_id=ANY(%s) ORDER BY run_id',(self.group,runs))
        a=cur.fetchall()
        cur.execute('SELECT row_to_json(h)::text FROM public.nexus_family_pilot_window_history h WHERE clinic_id=%s AND run_id=ANY(%s) ORDER BY run_id',(self.fields['clinic_id'],runs))
        h=cur.fetchall()
        if len(a)!=len(runs) or len(h)!=len(runs):raise PermissionError('Retained predecessor evidence missing')
        return a,h

    def _short_constraint(self,cur):
        cur.execute("SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=%s::regclass AND conname='approved_finite_run_duration'",(APPROVAL,))
        if cur.fetchone()!=('approved_finite_run_duration',"CHECK (((run_closes_at - run_opens_at) = ANY (ARRAY['00:05:00'::interval, '02:00:00'::interval])))"):
            raise PermissionError('Existing finite duration constraint required')

    def _prepare_runtime_scope(self,cur):
        from psycopg import sql
        targets={('nexus_pilot_refresh_v1','fences'):('pilot_runtime_fence_read','pilot_runtime_fence_lock'),
            ('nexus_pilot_refresh_v1','operations'):('pilot_runtime_lease_select','pilot_runtime_lease_delete','pilot_runtime_lease_insert'),
            ('public','nexus_family_pilot_window_history'):('pilot_runtime_history_read',),
            ('public','nexus_family_cancel_confirmations'):('pilot_runtime_cancel_run',)}
        old=sql.Literal(self.previous_run_id).as_string();new=sql.Literal(self.run_id).as_string()
        for (schema,table),names in targets.items():
            cur.execute('''SELECT p.polname,p.polcmd,p.polpermissive,
                p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')],
                pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid),
                c.relrowsecurity,c.relowner=current_user::regrole
                FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=%s AND c.relname=%s ORDER BY p.polname''',(schema,table))
            rows=cur.fetchall()
            if {r[0] for r in rows}!=set(names) or any(r[2:4]!=(True,True) or r[6:]!=(True,True) for r in rows):
                raise PermissionError('Exact existing runtime policies required')
            for row in rows:
                expressions=[]
                for label,expression in zip(('USING','WITH CHECK'),row[4:6]):
                    if expression is not None:
                        if expression.count(old)!=1 or new in expression:raise PermissionError('Exact predecessor policy pin required')
                        expressions.append(sql.SQL(label+' ('+expression.replace(old,new)+')'))
                if not expressions:raise PermissionError('Missing predecessor policy predicate')
                cur.execute(sql.SQL('ALTER POLICY {} ON {} {}').format(sql.Identifier(row[0]),sql.Identifier(schema,table),sql.SQL(' ').join(expressions)))
            cur.execute('''SELECT p.polname,p.polcmd,p.polpermissive,
                p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')],
                pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid),
                c.relrowsecurity,c.relowner=current_user::regrole
                FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=%s AND c.relname=%s ORDER BY p.polname''',(schema,table))
            expected=[r[:4]+tuple(e.replace(old,new) if e is not None else None for e in r[4:6])+r[6:] for r in rows]
            if cur.fetchall()!=expected:raise PermissionError('Runtime policy pin CAS verification failed')

    def verify_current(self,cur):
        super().verify_current(cur)
        if self._predecessor_evidence(cur)!=self._retained_predecessor:raise PermissionError('Consumed predecessor changed')
        return True


class FourthTenMinuteCustody(NextCurrentTestCustody):
    """Exact fourth TEST profile, only after three five-minute runs closed."""
    duration_seconds=600

    def _quiet_preparation(self,cur):
        if len(self.retained_runs)!=3:raise PermissionError('Exactly three retained predecessors required')
        super()._quiet_preparation(cur)

    def _short_constraint(self,cur):
        super()._short_constraint(cur)
        from psycopg import sql
        expected=(
            ('public.nexus_family_pilot_window','finite_duration_only',"CHECK (((duration_seconds = ANY (ARRAY[300, 7200])) AND (closes_at = (opens_at + ((duration_seconds)::double precision * '00:00:01'::interval)))))", "CHECK (duration_seconds IN (300,600,7200) AND closes_at=opens_at+duration_seconds*INTERVAL '1 second')"),
            ('public.nexus_family_pilot_window_history','nexus_family_pilot_window_history_duration_seconds_check','CHECK ((duration_seconds = ANY (ARRAY[300, 7200])))','CHECK (duration_seconds IN (300,600,7200))'),
            (APPROVAL,'approved_finite_run_duration',"CHECK (((run_closes_at - run_opens_at) = ANY (ARRAY['00:05:00'::interval, '02:00:00'::interval])))","CHECK (run_closes_at-run_opens_at IN (INTERVAL '5 minutes',INTERVAL '10 minutes',INTERVAL '2 hours'))"))
        for table,name,before,after in expected:
            cur.execute('SELECT pg_get_constraintdef(oid),convalidated FROM pg_constraint WHERE conrelid=%s::regclass AND conname=%s',(table,name))
            if cur.fetchone()!=(before,True):raise PermissionError('Exact unmigrated finite constraints required')
        for table,name,before,after in expected:
            cur.execute(sql.SQL('ALTER TABLE {} DROP CONSTRAINT {}, ADD CONSTRAINT {} '+after).format(sql.Identifier(*table.split('.')),sql.Identifier(name),sql.Identifier(name)))


class FourthExpiredTenMinuteCustody(CurrentTestCustody):
    """Reconcile only an expired unused ten-minute claim; never opens a run."""
    duration_seconds=600


class FifthTenMinuteCustody(NextCurrentTestCustody):
    """New exact ten-minute run after three short and one ten-minute closure."""
    duration_seconds=600

    def _quiet_preparation(self,cur):
        if len(self.retained_runs)!=4:raise PermissionError('Exactly four retained predecessors required')
        super()._quiet_preparation(cur)

    def _short_constraint(self,cur):
        expected=(
            ('public.nexus_family_pilot_window','finite_duration_only',"CHECK (((duration_seconds = ANY (ARRAY[300, 600, 7200])) AND (closes_at = (opens_at + ((duration_seconds)::double precision * '00:00:01'::interval)))))"),
            ('public.nexus_family_pilot_window_history','nexus_family_pilot_window_history_duration_seconds_check','CHECK ((duration_seconds = ANY (ARRAY[300, 600, 7200])))'),
            (APPROVAL,'approved_finite_run_duration',"CHECK (((run_closes_at - run_opens_at) = ANY (ARRAY['00:05:00'::interval, '00:10:00'::interval, '02:00:00'::interval])))"))
        for table,name,definition in expected:
            cur.execute('SELECT pg_get_constraintdef(oid),convalidated FROM pg_constraint WHERE conrelid=%s::regclass AND conname=%s',(table,name))
            if cur.fetchone()!=(definition,True):raise PermissionError('Exact existing ten-minute constraints required')
