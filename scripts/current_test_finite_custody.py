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

    def prepare_once(self,*,opens_at):
        if self.started:raise PermissionError('Private execution cannot restart')
        self.started=True
        with self.connect() as con,con.cursor() as cur:
            self._identity(cur)
            self.stage='quiet_existing_custody'
            # Admission gate first, then common authority/journal locks. No
            # concurrent request can hold an operation across initial custody.
            cur.execute('LOCK TABLE nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history,'+APPROVAL+' IN ACCESS EXCLUSIVE MODE NOWAIT')
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE state<>\'CLOSED\') AND NOT EXISTS(SELECT 1 FROM '+APPROVAL+')')
            if cur.fetchone()!=(True,):raise PermissionError('Existing custody or unresolved operation')
            self.journals.inspect_journals(cur)
            self.stage='authenticated_current_inputs'
            before=loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields,lock=True)
            now=before['now'];self.opens,self.closes=opens_at,opens_at+timedelta(minutes=5)
            if (type(opens_at) is not datetime or opens_at.tzinfo is None or not now+timedelta(minutes=3)<=opens_at<=now+timedelta(minutes=10)):
                raise PermissionError('Explicit future finite opening required')
            p,a=before['policy'],before['approved']
            if any(getattr(p,k) is not True for k in ('create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')) or p.paused or p.revoked:raise PermissionError('Existing WRITE action authority required')
            from rebind_current_test_scope import rebind_current_configuration
            scope_revision,self.scope_rebound=rebind_current_configuration(cur,cipher=self.cipher,index=self.index,before=before)
            self.stage='current_scope_and_policy'
            coordinator.verify_result(cur,cipher=self.cipher,index=self.index,fields=self.fields,before=before,receipt=dict(policy_revision=p.revision,scope_revision=scope_revision,expires_at=p.valid_until))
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
                replace_closed_window(cur,self.fields['clinic_id'],run_id=self.run_id,expected_opens_at=old[0],expected_closes_at=old[1],expected_run_id=old[2],starts_at=opens_at,actor_id=self.fields['operator_id'],approval_id='current-test-solo-five-minute-v1',reason='Explicit owner-authorized single-participant TEST',approval_expires_at=self.deadline,duration_seconds=300)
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

    def verify_current(self,cur):
        self._identity(cur);self._private(cur)
        if code_digest()!=self.hash:raise PermissionError('Custody implementation changed')
        from psycopg import sql
        cur.execute(sql.SQL('SELECT {} FROM '+APPROVAL+' WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR SHARE').format(sql.SQL(',').join(map(sql.Identifier,self.row))),(self.group,self.run_id,self.nonce))
        if cur.fetchone()!=tuple(self.row.values()):raise PermissionError('Private single-use approval changed')
        cur.execute('SELECT opens_at,closes_at,duration_seconds,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s FOR SHARE',(self.fields['clinic_id'],))
        if cur.fetchone()!=(self.opens,self.closes,300,self.run_id):raise PermissionError('Finite window changed')
        cur.execute('SELECT opens_at,closes_at,duration_seconds FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s',(self.fields['clinic_id'],self.run_id))
        if cur.fetchone()!=(self.opens,self.closes,300):raise PermissionError('Immutable run history changed')
        if self._authority_snapshot(cur)!=self.authority:raise PermissionError('Authenticated consent or custody changed')
        if self._catalog(cur)!=self.catalog:raise PermissionError('Runtime custody changed')
        self.journals.inspect_journals(cur)
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if not self.row['valid_from']<=now<min(self.closes,self.deadline):raise PermissionError('Finite private custody closed')
        return True

    def heartbeat(self):
        if not self.armed:raise PermissionError('Known committed custody required')
        return self.gate.attest_ready(self.nonce,self.verify_current)
