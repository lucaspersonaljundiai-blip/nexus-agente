"""Single-use refresh of an expired current TEST WRITE credential only.

Requires current consent/policy/scope/session and no active run, custody or
unresolved journal. A durable vault lock excludes every credential reader.
No CREATE, READ refresh, permission/expiry change, retry or public endpoint.
"""
from datetime import datetime,timedelta
import hmac,json,secrets,sys
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'private_maintenance'),str(Path(__file__).resolve().parents[1]/'private_maintenance/supplied')]
import apply_real_test_runtime_acl as common
import load_test_write_scope_inputs as loader
import run_test_write_scope_once as coordinator
from private_calendar_probe_once import CLIENT,refresh_once,refreshed,canonical
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_pg_storage import _binding
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from fenced_maintenance import FencedLiveChecks

TABLE='nexus_private_test_write_refresh_v1.attempt'
DDL='''CREATE SCHEMA nexus_private_test_write_refresh_v1;
REVOKE ALL ON SCHEMA nexus_private_test_write_refresh_v1 FROM PUBLIC;
CREATE TABLE nexus_private_test_write_refresh_v1.attempt(
 id smallint PRIMARY KEY CHECK(id=1),owner_hash bytea NOT NULL CHECK(octet_length(owner_hash)=32),
 state text NOT NULL CHECK(state IN ('claimed','response_retained','stored','complete')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 response_key text,response_nonce bytea,response_ciphertext bytea);
REVOKE ALL ON nexus_private_test_write_refresh_v1.attempt FROM PUBLIC;
CREATE FUNCTION nexus_private_test_write_refresh_v1.retain() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'Private refresh history is retained'; END IF;
 IF (NEW.id,NEW.owner_hash,NEW.created_at) IS DISTINCT FROM (OLD.id,OLD.owner_hash,OLD.created_at)
 OR NOT ((OLD.state='claimed' AND NEW.state='response_retained') OR
 (OLD.state='response_retained' AND NEW.state='stored') OR (OLD.state='stored' AND NEW.state='complete'))
 THEN RAISE EXCEPTION 'Private refresh cannot be retried'; END IF;
 RETURN NEW;
END;$$;
REVOKE ALL ON FUNCTION nexus_private_test_write_refresh_v1.retain() FROM PUBLIC;
CREATE TRIGGER retain_refresh BEFORE UPDATE OR DELETE ON nexus_private_test_write_refresh_v1.attempt FOR EACH ROW EXECUTE FUNCTION nexus_private_test_write_refresh_v1.retain();
CREATE TRIGGER retain_refresh_truncate BEFORE TRUNCATE ON nexus_private_test_write_refresh_v1.attempt FOR EACH STATEMENT EXECUTE FUNCTION nexus_private_test_write_refresh_v1.retain();'''


class ExistingTestWriteRefresh:
    def __init__(self,*,connect,cipher,index,fields,owner=common.scope.OWNER):
        self.connect,self.cipher,self.index,self.fields,self.owner=connect,cipher,index,fields,owner
        self.store=PostgresOperatorLoginStore(lambda:None,cipher,index_key=index)
        self.vault=PostgresWriteCredentialVault(lambda:None,cipher,index_key=index,clock=lambda:datetime.now().astimezone())
        self.binding=self.vault._binding_fields(fields);self.nonce=secrets.token_bytes(32)
        self.subject=self.store._index('subject',['https://accounts.google.com',fields['google_account']])
        self.journals=FencedLiveChecks(connect=connect,clinic_id=fields['clinic_id'],private_user=owner,binding_check=lambda *a:None,changes_enabled=True,professional_id='profissional-piloto')
        self.relations=common.targets((common.scope.ROOT/common.scope.ACL_PATH).read_text())
        self.started=False;self.claim_attempted=False;self.provider_called=False

    def _exclusive(self,cur):
        cur.execute("SET LOCAL statement_timeout='5s'; SET LOCAL lock_timeout='1s'; SET LOCAL transaction_timeout='30s'")
        cur.execute('SELECT current_user,session_user')
        if cur.fetchone()!=(self.owner,self.owner):raise PermissionError('Private owner required')
        cur.execute('LOCK TABLE public.nexus_family_pilot_window,nexus_pilot_refresh_v1.private_approvals,nexus_google_write_oauth_v1.credential_locks,nexus_oauth_v1.enrollment_locks,public.trinity_test_booking_claim,public.nexus_family_calendar_writes,morpheus_changes_v1.operations,morpheus_changes_v1.bookings IN SHARE ROW EXCLUSIVE MODE NOWAIT')
        self.journals.inspect_journals(cur)
        cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>clock_timestamp()) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations) AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE state<>'CLOSED')")
        if cur.fetchone()!=(True,):raise PermissionError('Existing run or operation requires reconciliation')

    def _snapshot(self,cur):
        values=[]
        for query,parameters in [
            ('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s FOR SHARE',(self.subject,)),
            ('SELECT session_hash,expires_at,revoked,key_id,nonce,ciphertext FROM nexus_operator_v1.sessions WHERE subject_hash=%s ORDER BY session_hash FOR SHARE',(self.subject,)),
            ('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext FROM nexus_google_write_policy_v1.policies ORDER BY binding_hash FOR SHARE',()),
            ('SELECT revision,valid_until,enabled,revoked,key_id,nonce,ciphertext FROM nexus_operator_pilot_scope_v1.scopes ORDER BY binding_hash FOR SHARE',()),
            ('SELECT source_ref,revision,revoked_at,revocation_ref FROM nexus_approved_service_config_v1.heads ORDER BY binding_hash FOR SHARE',())]:
            cur.execute(query,parameters);values.append(cur.fetchall())
        return values

    def _credential(self,cur):
        cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR UPDATE',(self.binding,))
        return cur.fetchone()

    def _guard(self,cur,state,expected):
        self._exclusive(cur)
        if self._snapshot(cur)!=self.snapshot:raise PermissionError('Authenticated authority changed')
        if common.metadata(cur,self.relations)!=self.catalog:raise PermissionError('Runtime ACL changed')
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if now+timedelta(minutes=2)>=self.deadline:raise PermissionError('Authority margin elapsed')
        cur.execute('SELECT owner_hash,state FROM '+TABLE+' WHERE id=1 FOR UPDATE')
        if cur.fetchone()!=(self.nonce,state):raise PermissionError('Private refresh state changed')
        cur.execute('SELECT owner_hash FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s FOR UPDATE',(self.binding,))
        if cur.fetchone()!=(self.nonce,):raise PermissionError('Owned credential lock unavailable')
        if self._credential(cur)!=expected:raise PermissionError('Credential CAS preimage changed')
        cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR SHARE',(self.read_hash,))
        if cur.fetchone()!=self.read_row:raise PermissionError('READ enrollment changed')
        return now

    def execute(self,secret,*,transport=refresh_once):
        if self.started:raise PermissionError('No repeat after any attempt')
        self.started=True
        result=dict(status='REFUSED_BEFORE_CLAIM',provider_called=False,pilot_started=False,retry_allowed=False)
        stage='authenticated_snapshot'
        try:
            with self.connect() as con,con.cursor() as cur:
                self._exclusive(cur)
                before=loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields,lock=True)
                if any(getattr(before['policy'],k) is not True for k in ('create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')):raise PermissionError('Existing refresh authority required')
                self.original=self._credential(cur)
                stage='expired_pinned_client_credential'
                old,reference,expiry=self.vault._decode_fields(self.fields,self.original)
                if old.get('oauth_client_id')!=CLIENT or expiry>before['now']-timedelta(minutes=2):raise PermissionError('Only expired pinned-client credential may be refreshed')
                self.reference=reference
                read_hash=_binding(VerifiedAccountBinding(self.fields['clinic_id'],self.fields['calendar_id'],self.fields['google_account']),self.index)
                cur.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR SHARE',(read_hash,))
                self.read_hash,self.read_row=read_hash,cur.fetchone()
                stage='independent_read_binding'
                read=self.store._open('tokens',read_hash,self.read_row)
                if any(read[k]!=self.fields[k] for k in ('clinic_id','calendar_id','google_account')) or hmac.compare_digest(read['refresh_token'],old['refresh_token']):raise PermissionError('Shared or foreign refresh binding requires independent custody')
                cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s)',(read_hash,))
                if cur.fetchone()!=(True,):raise PermissionError('READ enrollment in progress')
                cur.execute('SELECT revision FROM nexus_operator_pilot_scope_v1.scopes')
                scope_revision=cur.fetchone()[0]
                coordinator.verify_result(cur,cipher=self.cipher,index=self.index,fields=self.fields,before=before,receipt=dict(policy_revision=before['policy'].revision,scope_revision=scope_revision,expires_at=before['policy'].valid_until))
                self.deadline=min(before['session_expires_at'],before['policy'].valid_until,before['approved'].content.valid_until)
                self.snapshot=self._snapshot(cur);self.catalog=common.metadata(cur,self.relations)
                stage='private_single_use_journal'
                cur.execute(DDL)
                cur.execute("SELECT has_table_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR has_any_column_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,REFERENCES')",(TABLE,TABLE))
                if cur.fetchone()!=(False,):raise PermissionError('Refresh journal is not private')
                cur.execute('INSERT INTO '+TABLE+"(id,owner_hash,state) VALUES(1,%s,'claimed')",(self.nonce,))
                cur.execute('INSERT INTO nexus_google_write_oauth_v1.credential_locks VALUES(%s,%s)',(self.binding,self.nonce))
                self.claim_attempted=True
            # No provider call before acknowledged durable single-use claim.
            with self.connect() as con,con.cursor() as cur:
                stage='single_provider_attempt'
                self._guard(cur,'claimed',self.original)
                self.provider_called=True
                response=transport(old,secret)
                envelope=self.cipher.seal('current-test-write-refresh-response-v1',self.binding,canonical(response))
                cur.execute('UPDATE '+TABLE+" SET state='response_retained',response_key=%s,response_nonce=%s,response_ciphertext=%s WHERE id=1 AND state='claimed'",envelope)
                if cur.rowcount!=1:raise PermissionError('Response retention failed')
            with self.connect() as con,con.cursor() as cur:
                stage='retained_response_validation_and_credential_cas'
                now=self._guard(cur,'response_retained',self.original)
                updated=refreshed(old,response,now)
                envelope=self.cipher.seal('google-write-credential-v1',self.binding+self.reference,canonical(updated))
                new=(*self.original[:2],*envelope)
                self.vault._decode_fields(self.fields,new)
                cur.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND credential_ref=%s AND enrollment_hash=%s AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING binding_hash',(*envelope,self.binding,*self.original))
                if cur.fetchone()!=(self.binding,):raise PermissionError('Credential CAS failed')
                cur.execute('UPDATE '+TABLE+" SET state='stored' WHERE id=1 AND state='response_retained'")
                if cur.rowcount!=1:raise PermissionError('Stored receipt failed')
            with self.connect() as con,con.cursor() as cur:
                stage='stored_readback_and_owned_unlock'
                self._guard(cur,'stored',new)
                if self.vault._decode_fields(self.fields,self._credential(cur))[0]!=updated:raise PermissionError('Stored credential readback failed')
                cur.execute('DELETE FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%s AND owner_hash=%s RETURNING binding_hash',(self.binding,self.nonce))
                if cur.fetchone()!=(self.binding,):raise PermissionError('Owned lock release failed')
                cur.execute('UPDATE '+TABLE+" SET state='complete' WHERE id=1 AND state='stored'")
                if cur.rowcount!=1:raise PermissionError('Completion receipt failed')
            with self.connect() as con,con.cursor() as cur:
                stage='independent_postcommit_verification'
                cur.execute('SET TRANSACTION READ ONLY')
                after=loader.authenticated_inputs(cur,cipher=self.cipher,index=self.index,fields=self.fields)
                if after['policy']!=before['policy'] or after['approved']!=before['approved'] or self._snapshot_readonly(cur)!=self.snapshot or common.metadata(cur,self.relations)!=self.catalog:
                    raise PermissionError('Final authority changed')
                cur.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(self.binding,))
                data,_,until=self.vault._decode_fields(self.fields,cur.fetchone())
                if data!=updated or until<=after['now']+timedelta(minutes=5):raise PermissionError('Final credential verification failed')
            result.update(status='EXISTING_TEST_WRITE_REFRESHED_VERIFIED',credential_current=True,permissions_unchanged=True)
        except Exception:
            if self.claim_attempted:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
            result['stage']=stage
        result['provider_called']=self.provider_called
        return result

    def _snapshot_readonly(self,cur):
        # Reuse exact snapshot SQL without locking in the postcommit readback.
        class ReadOnly:
            def execute(self,query,parameters=()):cur.execute(query.replace(' FOR SHARE',''),parameters)
            def fetchall(self):return cur.fetchall()
        return self._snapshot(ReadOnly())
