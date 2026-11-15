"""One explicit pre-run READ/WRITE refresh pair with durable custody.

No new permission, policy expiry, enrollment reference, event, START or retry.
Both consumers are excluded until both rotated responses are durably retained,
validated, CAS-stored and reread. Any uncertainty retains the claims/locks.
"""
from datetime import datetime,timedelta
from pathlib import Path
import hashlib,hmac,http.client,json,secrets,ssl,sys
from urllib.parse import urlencode
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'private_maintenance'),str(Path(__file__).resolve().parents[1]/'private_maintenance/supplied')]
from refresh_existing_test_write import ExistingTestWriteRefresh,CLIENT,TABLE as PREVIOUS_WRITE
from private_calendar_probe_once import deadline,canonical
import load_test_write_scope_inputs as loader
import run_test_write_scope_once as coordinator
from rebind_current_test_scope import rebind_current_configuration
from current_test_finite_custody import CurrentTestCustody,common

TABLE='nexus_current_test_pair_refresh_v1.attempts'
DDL='''CREATE SCHEMA nexus_current_test_pair_refresh_v1;
REVOKE ALL ON SCHEMA nexus_current_test_pair_refresh_v1 FROM PUBLIC;
CREATE TABLE nexus_current_test_pair_refresh_v1.attempts(
 lane text PRIMARY KEY CHECK(lane IN ('read','write')),
 owner_hash bytea NOT NULL CHECK(octet_length(owner_hash)=32),
 run_id text NOT NULL, deployment_ref text NOT NULL,
 state text NOT NULL CHECK(state IN ('claimed','response_retained','stored','complete')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 response_key text,response_nonce bytea,response_ciphertext bytea);
REVOKE ALL ON nexus_current_test_pair_refresh_v1.attempts FROM PUBLIC;
CREATE FUNCTION nexus_current_test_pair_refresh_v1.retain() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'Preflight history is retained'; END IF;
 IF (NEW.lane,NEW.owner_hash,NEW.run_id,NEW.deployment_ref,NEW.created_at)
 IS DISTINCT FROM (OLD.lane,OLD.owner_hash,OLD.run_id,OLD.deployment_ref,OLD.created_at)
 OR NOT ((OLD.state='claimed' AND NEW.state='response_retained') OR
 (OLD.state='response_retained' AND NEW.state='stored') OR (OLD.state='stored' AND NEW.state='complete'))
 THEN RAISE EXCEPTION 'Preflight cannot repeat'; END IF;
 IF OLD.state<>'claimed' AND (NEW.response_key,NEW.response_nonce,NEW.response_ciphertext)
 IS DISTINCT FROM (OLD.response_key,OLD.response_nonce,OLD.response_ciphertext)
 THEN RAISE EXCEPTION 'Retained response is immutable'; END IF;
 RETURN NEW;
END;$$;
REVOKE ALL ON FUNCTION nexus_current_test_pair_refresh_v1.retain() FROM PUBLIC;
CREATE TRIGGER retain_attempt BEFORE UPDATE OR DELETE ON nexus_current_test_pair_refresh_v1.attempts FOR EACH ROW EXECUTE FUNCTION nexus_current_test_pair_refresh_v1.retain();
CREATE TRIGGER retain_attempt_truncate BEFORE TRUNCATE ON nexus_current_test_pair_refresh_v1.attempts FOR EACH STATEMENT EXECUTE FUNCTION nexus_current_test_pair_refresh_v1.retain();'''
READ_SCOPES={'https://www.googleapis.com/auth/calendar.events.readonly','openid'}
WRITE_SCOPES={'https://www.googleapis.com/auth/calendar.events','openid'}


def token(value):return type(value) is str and 32<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value)


def refresh_once(old,secret):
    scopes=old['granted_scopes']
    if type(scopes) is not list or len(scopes)!=2 or set(scopes) not in (READ_SCOPES,WRITE_SCOPES):raise PermissionError('Exact existing scopes required')
    con=None
    try:
        body=urlencode(dict(client_id=CLIENT,client_secret=secret,grant_type='refresh_token',refresh_token=old['refresh_token'],scope=' '.join(scopes))).encode('ascii')
        with deadline():
            con=http.client.HTTPSConnection('oauth2.googleapis.com',timeout=10,context=ssl.create_default_context());con.set_debuglevel(0)
            con.request('POST','/token',body=body,headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
            response=con.getresponse()
            if response.status!=200:raise PermissionError('Refresh unconfirmed')
            raw=response.read(65537)
            if len(raw)>65536:raise PermissionError('Refresh unconfirmed')
            from nexus_adaptacao.google_oauth_pg_storage import _unique_object
            return json.loads(raw,object_pairs_hook=_unique_object)
    finally:
        if con is not None:con.close()


def updated_credential(old,response,now):
    scopes=response.get('scope') if type(response) is dict else None
    if (type(response) is not dict or response.get('token_type','').lower()!='bearer'
        or type(response.get('expires_in')) is not int or not 1200<=response['expires_in']<=86400
        or not token(response.get('access_token')) or not token(response.get('refresh_token',old['refresh_token']))
        or ('scope' in response and (type(scopes) is not str or len(scopes.split())!=len(old['granted_scopes']) or set(scopes.split())!=set(old['granted_scopes'])))):
        raise PermissionError('Retained refresh response invalid')
    return dict(old,access_token=response['access_token'],refresh_token=response.get('refresh_token',old['refresh_token']),expires_at=(now+timedelta(seconds=response['expires_in'])).isoformat())


class RetainedClosedRefreshExclusion(ExistingTestWriteRefresh):
    def _exclusive(self,cur):
        self.custody._identity(cur)
        cur.execute('LOCK TABLE public.nexus_family_pilot_window,nexus_pilot_refresh_v1.private_approvals,nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,nexus_google_write_oauth_v1.credential_locks,nexus_oauth_v1.enrollment_locks,public.trinity_test_booking_claim,public.nexus_family_calendar_writes,morpheus_changes_v1.operations,morpheus_changes_v1.bookings IN SHARE ROW EXCLUSIVE MODE NOWAIT')
        self.custody.verify_retained_chain(cur,self.retained_runs)
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp()) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE state<>'CLOSED')")
        if cur.fetchone()!=(True,):raise PermissionError('Closed quiet custody required for second refresh round')
        cur.execute('SELECT generation,run_id FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s',(self.custody.group,self.fields['clinic_id']))
        if cur.fetchone()!=(2*len(self.retained_runs),self.retained_runs[-1][0]):raise PermissionError('Exact second closed generation required')
        for table,column in (('public.trinity_test_booking_claim','clinic_id'),('public.nexus_family_calendar_writes','clinic_id'),('morpheus_changes_v1.operations','clinic'),('morpheus_changes_v1.bookings','clinic')):
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE '+column+'=%s)',(self.fields['clinic_id'],))
            if cur.fetchone()!=(True,):raise PermissionError('Prior effect requires reconciliation')


class CurrentTestPairRefresh:
    def __init__(self,*,journal_round=1,retained_runs=None,**kwargs):
        if type(journal_round) is not int or journal_round not in (1,2,3,4):raise PermissionError('Explicit bounded refresh round required')
        self.journal_round=journal_round;self.retained_runs=retained_runs
        self.table='nexus_current_test_pair_refresh_v'+str(journal_round)+'.attempts'
        self.ddl=DDL.replace('nexus_current_test_pair_refresh_v1','nexus_current_test_pair_refresh_v'+str(journal_round))
        self.response_purpose='current-test-pair-response-v'+str(journal_round)
        if journal_round>1:
            from current_test_finite_custody import NextCurrentTestCustody
            if type(retained_runs) is not tuple or len(retained_runs)!=journal_round:raise PermissionError('Exact known expired prior runs required')
            self.custody=NextCurrentTestCustody(previous_run_id=retained_runs[-1][0],previous_deployment_ref=retained_runs[-1][1],retained_runs=retained_runs,**kwargs)
        else:
            if retained_runs is not None:raise PermissionError('Original refresh round cannot accept retained runs')
            self.custody=CurrentTestCustody(**kwargs)
        self.connect,self.cipher,self.fields,self.index,self.owner=(kwargs[k] for k in ('connect','cipher','fields','index','owner')) if 'owner' in kwargs else (kwargs['connect'],kwargs['cipher'],kwargs['fields'],kwargs['index'],common.scope.OWNER)
        self.store,self.vault=self.custody.store,self.custody.vault
        self.read,self.write=self.custody.group,self.custody.write
        self.check=ExistingTestWriteRefresh(connect=self.connect,cipher=self.cipher,index=self.index,fields=self.fields,owner=self.owner)
        if journal_round>1:
            self.check=RetainedClosedRefreshExclusion(connect=self.connect,cipher=self.cipher,index=self.index,fields=self.fields,owner=self.owner)
            self.check.custody=self.custody;self.check.retained_runs=retained_runs
        self.nonce=secrets.token_bytes(32);self.started=False;self.claim_attempted=False;self.calls=0
        self.states={'read':'claimed','write':'claimed'};self.sent_at={}
    def _authority(self,cur):
        result=[]
        for table in ('nexus_operator_v1.principals','nexus_operator_v1.sessions','nexus_google_write_policy_v1.policies',
            'nexus_calendar_policy_v1.policies','nexus_operator_pilot_scope_v1.scopes','nexus_approved_service_config_v1.heads','nexus_approved_service_config_v1.revisions'):
            cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY 1 FOR SHARE');result.append(cur.fetchall())
        cur.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s ORDER BY role FOR SHARE',(self.fields['clinic_id'],))
        contacts=cur.fetchall()
        if contacts!=[('PAI',self.custody.target_digest,True)]:raise PermissionError('Sole consenting requested patient required')
        result.append(contacts)
        if self.retained_runs:result.append(self.custody._predecessor_evidence(cur))
        return result
    def _rows(self,cur,*,locking=True):
        suffix=' FOR UPDATE' if locking else ''
        cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s'+suffix,(self.read,));read=cur.fetchone()
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s'+suffix,(self.write,));write=cur.fetchone()
        return dict(read=read,write=write)
    def _catalog(self,cur):
        result=common.metadata(cur,self.relations);cur.execute('SET LOCAL search_path=pg_catalog,public');return result
    def _guard(self,cur):
        self.check._exclusive(cur);self.custody._identity(cur);self.custody._private(cur)
        for table,before in getattr(self,'previous_pairs',{}).items():
            cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane FOR SHARE')
            if cur.fetchall()!=before:raise PermissionError('Previous pair evidence changed')
        if self._authority(cur)!=self.authority or self._catalog(cur)!=self.catalog or self._rows(cur)!=self.current:raise PermissionError('Preflight authority or credential changed')
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if not self.initial<=now<self.until-timedelta(minutes=2):raise PermissionError('Preflight authority margin elapsed')
        for table,binding in (('nexus_oauth_v1.enrollment_locks',self.read),('nexus_google_write_oauth_v1.credential_locks',self.write)):
            cur.execute('SELECT owner_hash FROM '+table+' WHERE binding_hash=%s FOR UPDATE',(binding,))
            if cur.fetchone()!=(self.nonce,):raise PermissionError('Owned exclusion lock changed')
        cur.execute('SELECT lane,owner_hash,run_id,deployment_ref,state FROM '+self.table+' ORDER BY lane FOR UPDATE')
        expected=[(lane,self.nonce,self.custody.run_id,self.custody.deployment_ref,self.states[lane]) for lane in ('read','write')]
        if cur.fetchall()!=expected:raise PermissionError('Single-use preflight changed')
        return now
    def execute_once(self,secret,*,transport=refresh_once):
        if self.started:raise PermissionError('No preflight repeat')
        self.started=True;stage='authenticated_snapshot'
        result=dict(status='REFUSED_BEFORE_CLAIM',provider_calls=0,pilot_started=False,retry_allowed=False)
        try:
            with self.connect() as con,con.cursor() as cur:
                self.check._exclusive(cur);self.custody._identity(cur);self.custody._private(cur)
                cur.execute('SELECT state FROM '+PREVIOUS_WRITE+' WHERE id=1')
                if cur.fetchone()!=('complete',):raise PermissionError('Previous WRITE attempt must be reconciled complete')
                self.previous_pairs={}
                for prior in range(1,self.journal_round):
                    table='nexus_current_test_pair_refresh_v'+str(prior)+'.attempts'
                    cur.execute('SELECT lane,state FROM '+table+' ORDER BY lane FOR SHARE')
                    if cur.fetchall()!=[('read','complete'),('write','complete')]:raise PermissionError('Every prior pair round must be known complete')
                    cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane FOR SHARE');self.previous_pairs[table]=cur.fetchall()
                before=loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields,lock=True,retained_closed_run=self.retained_runs[-1][0] if self.retained_runs else None,retained_closed_count=len(self.retained_runs) if self.retained_runs else 1)
                p,a=before['policy'],before['approved'];self.initial=before['now']
                if any(getattr(p,k) is not True for k in ('write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')) or p.paused or p.revoked:raise PermissionError('Existing enabled WRITE policy required')
                stage='immediate_current_config_scope_pin'
                revision,rebound=rebind_current_configuration(cur,cipher=self.cipher,index=self.index,before=before)
                coordinator.verify_result(cur,cipher=self.cipher,index=self.index,fields=self.fields,before=before,receipt=dict(policy_revision=p.revision,scope_revision=revision,expires_at=p.valid_until),retained_closed_run=self.retained_runs[-1][0] if self.retained_runs else None,retained_closed_count=len(self.retained_runs) if self.retained_runs else 1)
                self.until=min(before['session_expires_at'],p.valid_until,a.content.valid_until)
                if self.until<self.initial+timedelta(minutes=20):raise PermissionError('Current authority margin required')
                stage='fresh_operator_session'
                from nexus_adaptacao.google_operator_login_pg import _session
                subject=self.store._index('subject',['https://accounts.google.com',self.fields['google_account']])
                cur.execute('SELECT session_hash,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions WHERE subject_hash=%s AND revoked=false AND expires_at>clock_timestamp()',(subject,))
                sessions=cur.fetchall()
                if len(sessions)!=1 or not self.initial-timedelta(minutes=5)<=_session(self.store._open('operator-session',bytes(sessions[0][0]),sessions[0][1:])).authenticated_at<=self.initial:raise PermissionError('Fresh operator required')
                stage='current_read_write_binding_and_policy'
                inspection=common.scope.inspect(cur,self.cipher,self.index,self.fields)['checks']
                if not all(inspection[k] for k in ('read_credential_binding_verified','read_enrollment_unlocked','read_policy_binding_verified','read_policy_current_and_enabled','write_enrollment_unlocked')):raise PermissionError('Existing independent READ/WRITE binding required')
                self.current=self._rows(cur)
                stage='independent_pinned_client_credentials'
                read=self.store._open('tokens',self.read,self.current['read']);write,reference,_=self.vault._decode_fields(self.fields,self.current['write'])
                if write.get('oauth_client_id')!=CLIENT or hmac.compare_digest(read['refresh_token'],write['refresh_token']):raise PermissionError('Independent pinned-client refresh grants required')
                stage='preflight_refresh_needed'
                if min(datetime.fromisoformat(x['expires_at']) for x in (read,write))>self.initial+timedelta(minutes=30):raise PermissionError('No unnecessary preflight refresh')
                self.old=dict(read=read,write=write);self.reference=reference
                self.authority=self._authority(cur);self.relations=common.targets((common.scope.ROOT/common.scope.ACL_PATH).read_text());self.catalog=self._catalog(cur)
                stage='single_use_pair_claim'
                cur.execute(self.ddl)
                cur.execute("SELECT has_table_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR has_any_column_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,REFERENCES')",(self.table,self.table))
                if cur.fetchone()!=(False,):raise PermissionError('Private journal custody required')
                for lane in ('read','write'):cur.execute('INSERT INTO '+self.table+"(lane,owner_hash,run_id,deployment_ref,state) VALUES(%s,%s,%s,%s,'claimed')",(lane,self.nonce,self.custody.run_id,self.custody.deployment_ref))
                cur.execute('INSERT INTO nexus_oauth_v1.enrollment_locks VALUES(%s,%s)',(self.read,self.nonce))
                cur.execute('INSERT INTO nexus_google_write_oauth_v1.credential_locks VALUES(%s,%s)',(self.write,self.nonce))
                self.claim_attempted=True
            for lane in ('read','write'):
                stage=lane+'_single_provider_attempt'
                with self.connect() as con,con.cursor() as cur:
                    self.sent_at[lane]=self._guard(cur);self.calls+=1
                    response=transport(self.old[lane],secret)
                    envelope=self.cipher.seal(self.response_purpose,self.read+lane.encode(),canonical(response))
                    cur.execute('UPDATE '+self.table+" SET state='response_retained',response_key=%s,response_nonce=%s,response_ciphertext=%s WHERE lane=%s AND state='claimed'",(*envelope,lane))
                    if cur.rowcount!=1:raise PermissionError('Response retention failed')
                self.states[lane]='response_retained'
                stage=lane+'_retained_response_and_cas'
                with self.connect() as con,con.cursor() as cur:
                    now=self._guard(cur)
                    cur.execute('SELECT response_key,response_nonce,response_ciphertext FROM '+self.table+' WHERE lane=%s',(lane,))
                    retained=json.loads(self.cipher.open(self.response_purpose,self.read+lane.encode(),cur.fetchone()))
                    updated=updated_credential(self.old[lane],retained,self.sent_at[lane])
                    if hmac.compare_digest(updated['refresh_token'],self.old['write' if lane=='read' else 'read']['refresh_token']):raise PermissionError('Independent refresh grants must remain independent')
                    # Validate exact envelope shape, identity and scopes before CAS.
                    if lane=='read':
                        envelope=self.cipher.seal('tokens',self.read,canonical(updated));new=envelope
                        common.scope.read_credential(self.cipher,self.read,new,self.fields,now)
                        cur.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash',(*envelope,self.read,*self.current[lane]))
                        expected=self.read
                    else:
                        envelope=self.cipher.seal('google-write-credential-v1',self.write+self.reference,canonical(updated));new=(*self.current[lane][:2],*envelope)
                        self.vault._decode_fields(self.fields,new)
                        cur.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash',(*envelope,self.write,*self.current[lane]));expected=self.write
                    if cur.fetchone()!=(expected,):raise PermissionError('Credential CAS failed')
                    cur.execute('UPDATE '+self.table+" SET state='stored' WHERE lane=%s AND state='response_retained'",(lane,))
                    if cur.rowcount!=1:raise PermissionError('Stored receipt failed')
                self.current[lane]=new;self.states[lane]='stored';self.old[lane]=updated
            stage='known_stored_pair_and_owned_unlock'
            with self.connect() as con,con.cursor() as cur:
                self._guard(cur)
                for table,binding in (('nexus_oauth_v1.enrollment_locks',self.read),('nexus_google_write_oauth_v1.credential_locks',self.write)):
                    cur.execute('DELETE FROM '+table+' WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(binding,self.nonce))
                    if cur.fetchone()!=(binding,):raise PermissionError('Owned unlock failed')
                cur.execute('UPDATE '+self.table+" SET state='complete' WHERE state='stored'")
                if cur.rowcount!=2:raise PermissionError('Pair completion failed')
            stage='independent_postcommit_readback'
            with self.connect() as con,con.cursor() as cur:
                # New transaction, no provider, writes or lock mutations.
                self.custody._identity(cur)
                if self._authority(cur)!=self.authority or self._catalog(cur)!=self.catalog or self._rows(cur,locking=False)!=self.current:raise PermissionError('Postcommit authority or stored pair changed')
                for table,before in self.previous_pairs.items():
                    cur.execute('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY lane')
                    if cur.fetchall()!=before:raise PermissionError('Prior refresh evidence changed after commit')
                cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
                if not self.initial<=now<self.until-timedelta(minutes=2) or min(datetime.fromisoformat(x['expires_at']) for x in self.old.values())<=now+timedelta(minutes=15):raise PermissionError('Postcommit coverage unconfirmed')
                cur.execute('SELECT lane,state FROM '+self.table+' ORDER BY lane')
                if cur.fetchall()!=[('read','complete'),('write','complete')]:raise PermissionError('Completion unconfirmed')
                for table,binding in (('nexus_oauth_v1.enrollment_locks',self.read),('nexus_google_write_oauth_v1.credential_locks',self.write)):
                    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE binding_hash=%s)',(binding,))
                    if cur.fetchone()!=(True,):raise PermissionError('Exclusion release unconfirmed')
            result.update(status='CURRENT_TEST_PAIR_REFRESHED_VERIFIED',scope_config_pin_updated=rebound,scope_expiry_unchanged=True,policy_unchanged=True)
        except Exception:
            result.update(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if self.claim_attempted else 'REFUSED_BEFORE_CLAIM',stage=stage)
        result['provider_calls']=self.calls
        return result
