"""Prepared three-table integral PG harness — NOT executed during local preparation.
Only nexus_admin_recovery_v1 administrative DDL; original source fixture unchanged.

Opt-in fixed disposable PG16.15 only. Reuses the pinned successor assembler and
existing full activation fixture. Real source62 DB identity/ACL/AEAD/decoders,
ConcreteCustody and QuarantineAdapter run unmodified. Only backend/provider
observations are synthetic and TargetCursor substitutes explicit local DB/TLS
transport, exactly as the existing fixture does. No server is started here.

Required in a future authorized fixture executor:
 NEXUS_QUARANTINE_INTEGRAL_PG=local-disposable-source62-only
 NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only
 NEXUS_ROLLOVER_TEST_DSN=host=127.0.0.1 port=55449 dbname=nexus_test user=agent ...
 NEXUS_QUARANTINE_HELPER_ROOT=<readonly pinned45 tools/successor_admin_validation>
 NEXUS_SUCCESSOR_SOURCE_ROOT=<absolute checkout containing exact runtime62>
The helper setUpClass verifies runtime source-map, fixture manifests and SQL pins
before its destructive LOCAL bootstrap. The dependency checkout must be pinned
45b9285ca5693a2a65d727b47cbaa75520d37753 by the caller/workflow.
"""
import copy,importlib.util,json,os,sys,unittest,subprocess
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from quarantine_plan import digest,BLOCKED
from concrete_custody import ConcreteCustody,implementation_digest
from transactional_adapter import QuarantineAdapter

HERE=Path(__file__).resolve().parent
HELPER_PIN='45b9285ca5693a2a65d727b47cbaa75520d37753'
ENABLED=os.environ.get('NEXUS_QUARANTINE_INTEGRAL_PG')=='local-disposable-source62-only'

class FixtureBackend:
    """Fake provider/archive only; never a production suspension proof."""
    def __init__(self,group,run):self.group,self.run=group,run
    def fetch_service(self,service):
        return dict(service={'id':service,'suspended':'suspended' if service=='fixture-worker' else 'not_suspended'},
            fetched_at=datetime.now(timezone.utc),account_id='fixture-render-owner',source='authenticated_render_connector')
    def fetch_runtime_state(self,service):
        from quarantine_plan import CODE
        return dict(protocol_version=1,source='authenticated_existing_backend',service_id=service,code_sha=CODE,supervisor_enabled=False,
            supervisor_running=False,refresh_enabled=False,cancel_enabled=False,reschedule_enabled=False,
            fence_state='UNKNOWN',create_enabled=False,observed_at=datetime.now(timezone.utc))
    def read_verified_archive(self,ref):
        return dict(kind='HISTORICAL_REAL_READ_QUALIFIED' if ref=='1'*64 else 'EXCLUSION_AND_PREIMAGE_ARCHIVE',
            sha256=ref,group=self.group,run=self.run,meaning='READ_24H_SUCCESS_NOT_AVAILABILITY_NOT_WRITE',
            fixture_only=True)

@unittest.skipUnless(ENABLED,'Integral PostgreSQL opt-in absent; no socket attempted')
class IntegralQuarantinePG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper=Path(os.environ['NEXUS_QUARANTINE_HELPER_ROOT'])
        source=Path(os.environ['NEXUS_SUCCESSOR_SOURCE_ROOT'])
        configured=Path(os.environ['NEXUS_QUARANTINE_SOURCE_ROOT'])
        if not helper.is_absolute() or not source.is_absolute() or not configured.is_absolute():raise PermissionError('Absolute fixture paths required')
        if source.resolve()!=configured.resolve():raise PermissionError('Explicit runtime source roots must agree')
        from verify_runtime62 import verify
        verify(source)
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        pinned=subprocess.run(['git','-C',str(helper),'rev-parse','HEAD'],env=env,text=True,capture_output=True,timeout=5,check=True).stdout.strip()
        if pinned!=HELPER_PIN:raise PermissionError('Successor helper checkout pin mismatch')
        # No fallback to other repositories or workstation paths in CI.
        required=helper/'test_successor_stage_pg.py'
        if not required.is_file():raise PermissionError('Pinned successor fixture helper missing')
        oldpath=sys.path[:];cls.addClassCleanup(lambda:sys.path.__setitem__(slice(None),oldpath))
        sys.path.insert(0,str(helper))
        spec=importlib.util.spec_from_file_location('quarantine_existing_pg_fixture',required)
        h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
        cls.h=h
        # This validates fixed LOCAL target before importing/bootstrap/connect.
        h.guarded_dsn()
        h.SuccessorStagePG.setUpClass.__func__(cls)
        # Runtime imports are now from the verified exact62 temporary tree.

    def setUp(self):
        from final_config_fixture import ui
        original=ui.proposal_content
        # Synthetic DATA only: config must cover an honestly expired old run.
        # Parser/API/approval/AEAD validation remain the real implementations.
        def content(raw):
            d=json.loads(raw);d['effective_from']=(datetime.now(timezone.utc)-timedelta(hours=4)).isoformat()
            if len(d['slot_starts'])==3:
                d['slot_starts'].append((datetime.fromisoformat(d['slot_starts'][-1])+timedelta(minutes=20)).isoformat())
            return original(json.dumps(d))
        with patch.object(ui,'proposal_content',content):self.fixture=self.legacy.Fixture(self)
        from test_final_activation_pg import apply_replacement_acl
        apply_replacement_acl();self.fixture.prepare_packet()
        self.seed_unknown_with_real_envelopes()
        self.commit_count=0;self.lose_close_ack=False
        legacy=self.legacy;test=self
        class Connection:
            def __init__(self,raw):self.raw=raw
            def __getattr__(self,k):return getattr(self.raw,k)
            def cursor(self,*a,**kw):return legacy.TargetCursor(self.raw.cursor(*a,**kw))
            def commit(self):
                self.raw.commit();test.commit_count+=1
                if test.lose_close_ack and test.commit_count==2:raise ConnectionError('fixture lost close ACK')
            def rollback(self):return self.raw.rollback()
            def close(self):return self.raw.close()
        self.connect=lambda:Connection(legacy.owner())
        from concrete_wiring import PrivateRuntimeWiring
        f=self.fixture
        self.wiring=PrivateRuntimeWiring(connect=self.connect,deps=f.deps,store=f.store,vault=f.vault,
            payload=f.common.fixed.payload_from_env(f.env),user=legacy.OWNER,client_id='fixture-oauth-client',
            env={'NEXUS_GOOGLE_CLIENT_ID':'fixture-oauth-client'},run_id=legacy.RUN,custodian_nonce='d'*64,
            approved_by='fixture',code_hash=self.h.DIGEST,deployment_ref='fixture',
            allow_approved_profile=True,changes_enabled=True,enabled=True)
        self.backend=FixtureBackend(f.group.hex(),legacy.RUN)
        self.custody=ConcreteCustody(wiring=self.wiring,render_reader=self.backend,
            implementation_sha256=implementation_digest(),expected_owner=legacy.OWNER)
        self.rid='9'*64
        self.prepare_real_close_authority()

    def seed_unknown_with_real_envelopes(self):
        from test_activation_acl_pg import insert
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        from read_decoder import READ
        f=self.fixture;legacy=self.legacy
        current=f.config.api.load_current(f.config.request,service_id='consulta-piloto',
            professional_id=f.fields['professional_id'],unit_id=f.fields['unit_id'])
        with legacy.owner() as c:
            now=c.execute('SELECT clock_timestamp()').fetchone()[0]
            end=now-timedelta(minutes=5);start=end-timedelta(hours=2);authority=end+timedelta(seconds=90)
            expiry=now+timedelta(hours=1)
            read={k:f.fields[k] for k in ('clinic_id','calendar_id','google_account')}
            read.update(access_token='a'*40,refresh_token='r'*40,expires_at=expiry.isoformat(),granted_scopes=[READ,'openid'])
            c.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',
                (*f.deps.cipher.seal('tokens',f.group,json.dumps(read).encode()),f.group))
            wb=f.vault._binding_fields(f.common.binding_fields(f.fields))
            enrollment=_digest(f.deps.index_key,'write-enrollment-metadata-v1',['fixture-enrollment'])
            ref=_digest(f.deps.index_key,'write-credential-reference-v1',[wb.hex(),enrollment.hex()])
            write=f.common.binding_fields(f.fields)
            write.update(access_token='w'*40,refresh_token='z'*40,expires_at=expiry.isoformat(),
                granted_scopes=list(f.common.WRITE_SCOPES),enrollment_reference='fixture-enrollment',oauth_client_id='fixture-oauth-client')
            from common import _PURPOSE
            envelope=f.deps.cipher.seal(_PURPOSE,wb+ref,json.dumps(write).encode())
            c.execute('UPDATE nexus_google_write_oauth_v1.credentials SET credential_ref=%s,enrollment_hash=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',(ref,enrollment,*envelope,wb))
            wp={**f.fields,'policy_ref':'fixture-existing-policy','consent_ref':'fixture-existing-consent','credential_ref':ref.hex()}
            c.execute('UPDATE nexus_google_write_policy_v1.policies SET valid_until=%s,create_authorized=FALSE,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',
                (authority,*f.deps.cipher.seal('google-write-policy-v1',f.ids['write'],json.dumps(wp).encode()),f.ids['write']))
            c.execute('UPDATE nexus_calendar_policy_v1.policies SET valid_until=%s WHERE binding_hash=%s',(authority,f.ids['read']))
            scope={**f.scope_fields,'source_ref':current.source_ref,'config_revision':current.revision,'config_digest':current.config_digest,'max_age_seconds':60}
            c.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET valid_until=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',
                (authority,*f.store._seal('operator-pilot-scope-v1',f.ids['scope'],scope),f.ids['scope']))
            insert(c,'public.nexus_family_pilot_window_history',dict(run_id=legacy.RUN,clinic_id=legacy.CLINIC,
                opens_at=start,closes_at=end,duration_seconds=7200,source_created_at=start,
                previous_run_id=None,actor_id='fixture',approval_id='fixture-old',reason='synthetic expired fixture',recorded_at=start))
            c.execute('UPDATE public.nexus_family_pilot_window SET opens_at=%s,closes_at=%s,duration_seconds=7200,active_run_id=%s',(start,end,legacy.RUN))
            insert(c,'nexus_pilot_refresh_v1.fences',dict(group_id=f.group,clinic_id=legacy.CLINIC,run_id=legacy.RUN,
                generation=2,state='UNKNOWN',owner_nonce='f'*64,maintenance_until=now-timedelta(minutes=4),
                authority_until=end,read_refresh_authorized=True,write_refresh_authorized=True,custodian_nonce='d'*64))
            rev=c.execute('SELECT revision FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(f.ids['write'],)).fetchone()[0]
            sr=c.execute('SELECT revision FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s',(f.ids['scope'],)).fetchone()[0]
            insert(c,'nexus_pilot_refresh_v1.private_approvals',dict(group_id=f.group,run_id=legacy.RUN,custodian_nonce='d'*64,
                reference='fixture-expired-old',policy_binding_hash=f.ids['write'],read_binding_hash=f.group,write_binding_hash=wb,
                valid_from=start-timedelta(minutes=1),approved_until=end,run_opens_at=start,run_closes_at=end,
                read_authorized=True,write_authorized=True,revoked=False,source_ref=current.source_ref,
                config_revision=current.revision,config_digest=current.config_digest,approved_by='fixture',
                code_hash=self.h.DIGEST,deployment_ref='fixture',minimum_policy_revision=rev,scope_revision=sr,
                policy_ref='fixture-existing-policy',consent_ref='fixture-existing-consent',authority_valid_until=authority,
                execution_claim_nonce='e'*64,execution_claimed_at=start))
            c.execute('DROP SCHEMA IF EXISTS nexus_admin_recovery_v1 CASCADE')
            lines=HERE.joinpath('administrative_REVIEW_ONLY.sql').read_text().splitlines()
            if [x.strip() for x in lines].count('BEGIN;')!=1 or [x.strip() for x in lines].count('ROLLBACK;')!=1:raise PermissionError('DDL wrapper changed')
            c.execute('\n'.join(x for x in lines if x.strip() not in ('BEGIN;','ROLLBACK;')))

    def prepare_real_close_authority(self):
        """Synthetic local owner provisioning only. No auth/check function patched.

        A rolled-back provisional attempt permits preimage inspection; it is
        never passed to close_once and is absent before authenticated consumption.
        """
        f=self.fixture;c=self.custody
        g=dict(action='CLOSE_UNKNOWN_ONLY',group=f.group.hex(),clinic=self.legacy.CLINIC,
            run=self.legacy.RUN,generation=2,owner='f'*64,custodian='d'*64,old_claim='e'*64,
            preimage_sha256='0'*64,implementation_sha256=implementation_digest(),render_owner='fixture-render-owner',
            worker_service='fixture-worker',web_service='fixture-web',read_evidence='1'*64,archive_evidence='2'*64)
        with self.legacy.owner() as raw:
            now=raw.execute('SELECT clock_timestamp()').fetchone()[0];deadline=now+timedelta(minutes=5)
            raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'CLOSE_UNKNOWN_ONLY',%s::jsonb,%s,%s)",(self.rid,json.dumps(g),'fixture-close-actor',deadline))
            raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,generation,authority_preimage_sha256,implementation_sha256,consumed_at) VALUES(%s,'CLOSE_UNKNOWN_ONLY','close',%s,%s,2,%s,%s,%s)",
                (self.rid,f.group,self.legacy.RUN,'0'*64,implementation_digest(),now))
            c.grant=(g,'fixture-close-actor',deadline);c.id=self.rid
            _,_,_,material,_=c._capture(self.legacy.TargetCursor(raw.cursor()))
            g['preimage_sha256']=digest({k:v for k,v in material.items() if k!='new_attempt'})
            raw.rollback() # removes provisional record; immutable real attempt not consumed
        c.grant=None;c.id=None;c.before=None
        with self.legacy.owner() as raw:
            raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until,revoked) VALUES(%s,'CLOSE_UNKNOWN_ONLY',%s::jsonb,%s,%s,FALSE)",
                (self.rid,json.dumps(g),'fixture-close-actor',deadline))
        self.commit_count=0

    def actual_state(self):
        with self.legacy.owner() as c:
            row=c.execute('SELECT state,generation,owner_nonce,custodian_nonce,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone()
            claim=c.execute('SELECT execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals').fetchone()
            create=c.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone()
            audit=c.execute("SELECT count(*) FROM nexus_admin_recovery_v1.audit WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'").fetchone()[0]
            attempts=c.execute("SELECT count(*) FROM nexus_admin_recovery_v1.attempts WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'").fetchone()[0]
        self.assertEqual(claim,('e'*64,));self.assertEqual(create,(False,));self.assertEqual(row[1:],(2,'f'*64,'d'*64,None))
        return row[0],audit,attempts

    def test_real_expired_old_profile_fresh_close_commits_only_quarantine(self):
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(out.status,BLOCKED,(out.status,out.stage))
        self.assertEqual(self.actual_state(),('CLOSED',1,1))

    def test_real_expired_close_denied_before_attempt_consumption(self):
        with self.legacy.owner() as c:c.execute("UPDATE nexus_admin_recovery_v1.authorities SET valid_until=clock_timestamp()-interval '1 second' WHERE purpose='CLOSE_UNKNOWN_ONLY'")
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(out.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(self.actual_state(),('UNKNOWN',0,0))

    def test_real_audit_failure_rolls_back_close_preserves_consumed_attempt(self):
        with self.legacy.owner() as c:
            c.execute("CREATE FUNCTION nexus_pilot_refresh_v1.fixture_audit_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'fixture audit failure'; END $$; CREATE TRIGGER fixture_audit_failure BEFORE INSERT ON nexus_admin_recovery_v1.audit FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.fixture_audit_failure()")
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(out.stage,'cas_close_and_audit');self.assertEqual(out.status,'HELD_REJECTED_NO_RETRY')
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

    def test_real_close_commit_lost_ack_never_replays(self):
        self.lose_close_ack=True
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(out.status,'HELD_UNCERTAIN_NO_RETRY');self.assertEqual(self.actual_state(),('CLOSED',1,1))
        self.lose_close_ack=False
        again=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(again.status,'HELD_REJECTED_NO_RETRY');self.assertEqual(self.actual_state(),('CLOSED',1,1))

    def test_real_aead_tamper_rejected_without_close(self):
        with self.legacy.owner() as c:
            c.execute("UPDATE nexus_oauth_v1.tokens SET ciphertext=set_byte(ciphertext,0,get_byte(ciphertext,0)#1)")
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual((out.status,out.stage),('HELD_REJECTED_NO_RETRY','observe_preimages'))
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

    def test_real_config_revocation_rejected_without_close(self):
        with self.legacy.owner() as c:
            c.execute("UPDATE nexus_approved_service_config_v1.heads SET revoked_at=clock_timestamp(),revocation_ref='fixture-revoked'")
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual((out.status,out.stage),('HELD_REJECTED_NO_RETRY','observe_preimages'))
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

    def test_real_expanded_runtime_acl_rejected_before_consumption(self):
        with self.legacy.owner() as c:
            c.execute('GRANT SELECT ON nexus_admin_recovery_v1.authorities TO nexus_pilot_runtime_v1')
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual((out.status,out.stage),('HELD_REJECTED_NO_RETRY','authenticate_exclusion'))
        self.assertEqual(self.actual_state(),('UNKNOWN',0,0))

    def test_real_append_only_audit_and_attempt_triggers(self):
        import psycopg
        out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual(out.status,BLOCKED,(out.status,out.stage))
        for table in ('audit','attempts'):
            for mutation in ("UPDATE {t} SET authority_id=authority_id WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'","DELETE FROM {t} WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'",'TRUNCATE {t} CASCADE'):
                with self.subTest(table=table,mutation=mutation):
                    # CASCADE passes FK prerequisites; actual append-only
                    # trigger must reject the operation before any deletion.
                    expected=psycopg.errors.RaiseException
                    with self.assertRaises(expected):
                        with self.legacy.owner() as c:
                            c.execute(mutation.format(t='nexus_admin_recovery_v1.'+table))
        # Including both related tables passes the FK prerequisite, but still
        # must fail in the actual append-only trigger (not a broad SQL error).
        with self.assertRaisesRegex(psycopg.errors.RaiseException,'append-only administrative receipt'):
            with self.legacy.owner() as c:
                c.execute('TRUNCATE nexus_admin_recovery_v1.attempts, nexus_admin_recovery_v1.audit')
        self.assertEqual(self.actual_state(),('CLOSED',1,1))

    def test_real_concurrent_target_lock_rejects_without_retry(self):
        # A distinct PostgreSQL session owns the target row while the actual
        # adapter tries NOWAIT. No threading or fake lock query results.
        other=self.legacy.owner()
        try:
            other.execute('SELECT 1 FROM nexus_pilot_refresh_v1.fences FOR UPDATE')
            out=QuarantineAdapter(self.custody).close_once(self.rid)
            self.assertEqual((out.status,out.stage),('HELD_REJECTED_NO_RETRY','lock_scope'))
        finally:
            other.rollback();other.close()
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

    def test_real_stale_generation_cas_writes_no_audit(self):
        from quarantine_plan import plan
        from transactional_adapter import LOCK_SQL
        self.custody.authenticate_consume_and_exclude(self.rid)
        c=self.custody.connect_private()
        try:
            with c.cursor() as cur:
                self.custody.lock_scope(cur);cur.execute(LOCK_SQL)
                observation,now=self.custody.observe_locked(cur)
                self.custody.verify_authorized_preimage(cur,observation,self.rid)
                prepared=plan(observation,reconciliation_id=self.rid,now=now)
                # Inject a changed preimage in this isolated transaction only;
                # execute the genuine CAS unmodified and prove zero mutations.
                cur.execute('UPDATE nexus_pilot_refresh_v1.fences SET generation=generation+1')
                cur.execute(prepared.sql,prepared.params)
                self.assertIsNone(cur.fetchone())
                cur.execute("SELECT count(*) FROM nexus_admin_recovery_v1.audit WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'")
                self.assertEqual(cur.fetchone(),(0,))
        finally:
            c.rollback();c.close()
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

    def test_real_close_ttl_expires_during_precommit_rolls_back(self):
        with self.legacy.owner() as c:
            deadline=c.execute("UPDATE nexus_admin_recovery_v1.authorities SET valid_until=clock_timestamp()+interval '3 seconds' WHERE purpose='CLOSE_UNKNOWN_ONLY' RETURNING valid_until").fetchone()[0]
        actual=self.custody.verify_precommit
        def delayed(cur,observation,rid):
            # Real DB clock advances; no clock/authentication result is forged.
            cur.execute("SELECT pg_sleep(GREATEST(0,EXTRACT(EPOCH FROM (%s::timestamptz-clock_timestamp())))+0.03)",(deadline,))
            cur.fetchone()
            return actual(cur,observation,rid)
        with patch.object(self.custody,'verify_precommit',delayed):
            out=QuarantineAdapter(self.custody).close_once(self.rid)
        self.assertEqual((out.status,out.stage),('HELD_REJECTED_NO_RETRY','precommit_revalidation'))
        self.assertEqual(self.actual_state(),('UNKNOWN',0,1))

if __name__=='__main__':unittest.main(verbosity=2)
