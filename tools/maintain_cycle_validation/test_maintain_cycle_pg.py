"""LOCAL prepared PG diagnostic, default OFF. No external API; no admin recovery schema.
Actual source62 run_once + PostgreSQL + AEAD/CAS, SDK exchange is synthetic.
Run in its OWN process with pinned helper45 and explicit disposable target only.
No claimed PG result until separately authorized execution produces evidence.
"""
import importlib.util,json,os,subprocess,sys,unittest,time,hashlib,shutil
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
HELPER_PIN='45b9285ca5693a2a65d727b47cbaa75520d37753'
ENABLED=os.environ.get('NEXUS_MAINTAIN_CYCLE_PG')=='local-disposable-source62-only'
@unittest.skipUnless(ENABLED,'Diagnostic PG opt-in absent; no socket attempted')
class MaintainCyclePG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper=Path(os.environ['NEXUS_QUARANTINE_HELPER_ROOT'])
        source=Path(os.environ['NEXUS_SUCCESSOR_SOURCE_ROOT'])
        configured=Path(os.environ['NEXUS_QUARANTINE_SOURCE_ROOT'])
        if not helper.is_absolute() or not source.is_absolute() or not configured.is_absolute():raise PermissionError('Absolute fixture paths required')
        if source.resolve()!=configured.resolve():raise PermissionError('Explicit runtime source roots must agree')
        # helper bootstrap below verifies full source-map62 before any connection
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
        candidate=Path(os.environ['NEXUS_DIAGNOSTIC_SOURCE_ROOT'])
        manifest=json.loads((Path(__file__).parent/'candidate-source-map.json').read_text())
        if not candidate.is_absolute():raise PermissionError('Absolute candidate required')
        def source_map(root):
            result={}
            for prefix,directory in (('private','private_maintenance'),('runtime','nexus_integrado/nexus_adaptacao')):
                for p in (root/directory).rglob('*.py'):
                    if p.name.startswith('test_') or '__pycache__' in p.parts:continue
                    result[prefix+'/'+p.relative_to(root/directory).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
            return result
        actual=source_map(candidate)
        if actual!=manifest['source_map']:raise PermissionError('Exact candidate source map mismatch')
        digest=hashlib.sha256(json.dumps(actual,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if digest!=manifest['implementation_digest']:raise PermissionError('Candidate digest mismatch')
        old=json.loads((helper/'source-map.json').read_text())
        delta={k:v for k,v in actual.items() if old.get(k)!=v}
        if set(old)-set(actual) or delta!=manifest['changed']:raise PermissionError('Unexpected candidate delta')
        original_assemble=h.assemble_source
        def assemble_candidate(destination):
            target=original_assemble(destination) # still validates entire original62 and SQL pins
            for key in delta:
                prefix,name=key.split('/',1)
                relative=Path('private_maintenance' if prefix=='private' else 'nexus_integrado/nexus_adaptacao')/name
                shutil.copy2(candidate/relative,destination/relative)
            if source_map(destination)!=actual:raise PermissionError('Assembled candidate changed')
            return target
        h.assemble_source=assemble_candidate
        h.DIGEST=digest # synthetic fixture code_hash, never operational approval
        # This validates fixed LOCAL target before importing/bootstrap/connect.
        h.guarded_dsn()
        h.SuccessorStagePG.setUpClass.__func__(cls)
        # Runtime imports are now from the verified exact62 temporary tree.

    def setUp(self):
        from final_config_fixture import ui
        original=ui.proposal_content
        def content(raw):
            d=json.loads(raw)
            if len(d['slot_starts'])==3:
                d['slot_starts'].append((datetime.fromisoformat(d['slot_starts'][-1])+timedelta(minutes=20)).isoformat())
            return original(json.dumps(d))
        with patch.object(ui,'proposal_content',content):self.fixture=self.legacy.Fixture(self)
        from test_final_activation_pg import apply_replacement_acl
        apply_replacement_acl();self.fixture.prepare_packet()
        self.seed_running_real_envelopes()
        legacy=self.legacy
        class Connection:
            def __init__(self,raw):self.raw=raw
            def __getattr__(self,key):return getattr(self.raw,key)
            def cursor(self,*args,**kwargs):return legacy.TargetCursor(self.raw.cursor(*args,**kwargs))
        self.connect=lambda:Connection(legacy.owner())
        from concrete_wiring import PrivateRuntimeWiring
        f=self.fixture
        self.wiring=PrivateRuntimeWiring(connect=self.connect,deps=f.deps,store=f.store,vault=f.vault,
            payload=f.common.fixed.payload_from_env(f.env),user=legacy.OWNER,client_id='fixture-oauth-client',
            env={'NEXUS_GOOGLE_CLIENT_ID':'fixture-oauth-client','NEXUS_GOOGLE_CLIENT_SECRET':'synthetic-not-production'},
            run_id=legacy.RUN,custodian_nonce='d'*64,approved_by='fixture',code_hash=self.h.DIGEST,
            deployment_ref='fixture',allow_approved_profile=True,changes_enabled=True,enabled=True)
    def seed_running_real_envelopes(self):
        from test_activation_acl_pg import insert
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        from read_decoder import READ
        f=self.fixture;legacy=self.legacy
        current=f.config.api.approve(f.config.request,f.config.content,expected_current_revision=2)
        self.assertEqual(current.revision,3)
        with legacy.owner() as c:
            now=c.execute('SELECT clock_timestamp()').fetchone()[0]
            start=f.t0;end=f.t1;authority=f.authority
            expiry=now-timedelta(seconds=5) if self._testMethodName.startswith('test_blocked') else now+timedelta(seconds=150)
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
            c.execute('UPDATE nexus_google_write_policy_v1.policies SET valid_until=%s,create_authorized=TRUE,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',
                (authority,*f.deps.cipher.seal('google-write-policy-v1',f.ids['write'],json.dumps(wp).encode()),f.ids['write']))
            c.execute('UPDATE nexus_calendar_policy_v1.policies SET valid_until=%s WHERE binding_hash=%s',(authority,f.ids['read']))
            scope={**f.scope_fields,'source_ref':current.source_ref,'config_revision':current.revision,'config_digest':current.config_digest,'max_age_seconds':60}
            c.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET valid_until=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',
                (authority,*f.store._seal('operator-pilot-scope-v1',f.ids['scope'],scope),f.ids['scope']))
            insert(c,'public.nexus_family_pilot_window_history',dict(run_id=legacy.RUN,clinic_id=legacy.CLINIC,
                opens_at=start,closes_at=end,duration_seconds=7200,source_created_at=start,
                previous_run_id=None,actor_id='fixture',approval_id='fixture-old',reason='synthetic live refresh fixture',recorded_at=start))
            c.execute('UPDATE public.nexus_family_pilot_window SET opens_at=%s,closes_at=%s,duration_seconds=7200,active_run_id=%s',(start,end,legacy.RUN))
            insert(c,'nexus_pilot_refresh_v1.fences',dict(group_id=f.group,clinic_id=legacy.CLINIC,run_id=legacy.RUN,
                generation=2,state='RUNNING',owner_nonce=None,maintenance_until=None,
                authority_until=end,read_refresh_authorized=True,write_refresh_authorized=True,custodian_nonce='d'*64))
            rev=c.execute('SELECT revision FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(f.ids['write'],)).fetchone()[0]
            sr=c.execute('SELECT revision FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s',(f.ids['scope'],)).fetchone()[0]
            insert(c,'nexus_pilot_refresh_v1.private_approvals',dict(group_id=f.group,run_id=legacy.RUN,custodian_nonce='d'*64,
                reference='fixture-live-refresh',policy_binding_hash=f.ids['write'],read_binding_hash=f.group,write_binding_hash=wb,
                valid_from=f.now-timedelta(seconds=1),approved_until=end,run_opens_at=start,run_closes_at=end,
                read_authorized=True,write_authorized=True,revoked=False,source_ref=current.source_ref,
                config_revision=current.revision,config_digest=current.config_digest,approved_by='fixture',
                code_hash=self.h.DIGEST,deployment_ref='fixture',minimum_policy_revision=rev,scope_revision=sr,
                policy_ref='fixture-existing-policy',consent_ref='fixture-existing-consent',authority_valid_until=authority,
                execution_claim_nonce=None,execution_claimed_at=None))
    def test_real_run_once_two_renewals_restores_create_and_ready(self):
        self.exercise_cycle(fault=False)
    def test_real_postwrite_policy_drift_fails_closed_after_two_sdk_calls(self):
        self.exercise_cycle(fault=True)
    def test_pg_provider_uncertainty_preserves_category(self):
        self.exercise_cycle(fault='provider')
    def test_pg_expired_fence_preserves_reason(self):
        self.exercise_cycle(fault='deadline')
    def exercise_cycle(self,*,fault):
        from google.oauth2 import _client
        from private_ports import PrivateMaintenancePorts
        from fenced_maintenance import run_once
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        w=self.wiring;events=[];sdk_calls=[]
        # Exact source62 consumes the genuine private approval before run_once.
        w._claim_execution()
        gate=PostgresPilotRefreshFence(connect=self.connect,group_id=w.read_hash,
            clinic_id=self.legacy.CLINIC,run_id=self.legacy.RUN,
            principal=self.legacy.OWNER,mode='maintenance',enabled=True)
        def fake_sdk(request,token_uri,refresh_token,client_id,client_secret,scopes=None,can_retry=True):
            self.assertFalse(can_retry);self.assertEqual(client_id,'fixture-oauth-client')
            self.assertEqual(client_secret,'synthetic-not-production')
            self.assertIn(refresh_token,('r'*40,'z'*40))
            sdk_calls.append(refresh_token[0])
            if fault=='provider':raise TimeoutError('synthetic-secret-must-not-escape')
            with self.legacy.owner() as raw:
                self.assertEqual(raw.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,))
                self.assertEqual(raw.execute('SELECT state FROM nexus_pilot_refresh_v1.fences').fetchone(),('REFRESHING',))
            return ('n'*40,refresh_token,datetime.now(timezone.utc)+timedelta(hours=1),
                    {'token_type':'Bearer','expires_in':3600,'scope':' '.join(scopes)})
        orig_cas=PrivateMaintenancePorts.cas_create;orig_renew=PrivateMaintenancePorts.renew_once
        def cas(ports,fence,expected,enable):
            result=orig_cas(ports,fence,expected,enable);events.append('create_on' if enable else 'create_off');return result
        def renew(ports,fence,kind):
            result=orig_renew(ports,fence,kind);events.append(kind+'_persisted')
            if fault is True and kind=='write':
                # Synthetic persisted drift only; no verifier/guard patched.
                with self.legacy.owner() as raw:
                    raw.execute('UPDATE nexus_google_write_policy_v1.policies SET paused=TRUE WHERE binding_hash=%s',(w.policy_hash,))
            if fault=='deadline' and kind=='write':
                with self.legacy.owner() as raw:
                    raw.execute("UPDATE nexus_pilot_refresh_v1.fences SET maintenance_until=clock_timestamp()-interval '1 second'")
            return result
        began=time.monotonic()
        with patch.object(_client,'refresh_grant',fake_sdk),patch.object(PrivateMaintenancePorts,'cas_create',cas),patch.object(PrivateMaintenancePorts,'renew_once',renew):
            result=run_once(gate=gate,approval_factory=w.approval_factory,ports_factory=w.ports_factory,
                live_check=w.live_check,verify_current=w.verify_current,custodian_nonce=w.custodian_nonce,enabled=True)
        elapsed=time.monotonic()-began
        # Failure here is a diagnostic result, never a reason to loosen guards.
        if fault in ('provider','deadline'):
            self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertIs(type(result['cycle_elapsed_ms']),int)
            if fault=='provider':
                self.assertEqual(sdk_calls,['r'])
                self.assertEqual(result['stage'],'renew_read')
                self.assertEqual(result['category'],'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY')
            else:
                self.assertEqual(sdk_calls,['r','z'])
                self.assertEqual(result['stage'],'renew_write')
                self.assertEqual(result['reason'],'maintenance_deadline_exceeded')
            self.assertNotIn('synthetic-secret',json.dumps(result))
            with self.legacy.owner() as raw:
                self.assertEqual(raw.execute('SELECT state,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone(),('UNKNOWN',None))
                self.assertEqual(raw.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,))
            return
        if fault:
            self.assertEqual(sdk_calls,['r','z'],(result,events,sdk_calls))
            self.assertEqual(events,['create_off','read_persisted','write_persisted'])
            self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(result['stage'],'renew_write')
            self.assertIs(type(result['cycle_elapsed_ms']),int)
            with self.legacy.owner() as raw:
                self.assertEqual(raw.execute('SELECT state,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone(),('UNKNOWN',None))
                self.assertEqual(raw.execute('SELECT create_authorized,paused FROM nexus_google_write_policy_v1.policies').fetchone(),(False,True))
            return
        self.assertEqual(result['status'],'RESUMED_VERIFIED',(result,events,sdk_calls))
        self.assertLess(elapsed,60,'Full real cycle exceeded reviewed maintenance budget')
        self.assertEqual(events,['create_off','read_persisted','write_persisted','create_on'])
        self.assertEqual(sdk_calls,['r','z'])
        with self.legacy.owner() as raw:
            row=raw.execute('SELECT generation,state,owner_nonce,refresh_ready_until,clock_timestamp() FROM nexus_pilot_refresh_v1.fences').fetchone()
            self.assertEqual(row[:3],(3,'RUNNING',None));self.assertGreater(row[3],row[4])
            self.assertEqual(raw.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(True,))
            for table in ('nexus_oauth_v1.enrollment_locks','nexus_google_write_oauth_v1.credential_locks'):
                self.assertEqual(raw.execute('SELECT count(*) FROM '+table).fetchone(),(0,))
        a=w.approval_factory('b'*64);credentials=w.inspect_credentials(a)
        self.assertTrue(all(v.expires_at>datetime.now(timezone.utc)+timedelta(minutes=50) for v in credentials.values()))
    def test_blocked_two_expired_profiles_no_readiness(self):
        self.exercise_blocked(None)
    def test_blocked_lost_claim_ack_no_provider_or_restart(self):
        self.exercise_blocked('claim_ack')
    def test_blocked_lost_resume_ack_keeps_admission_closed(self):
        self.exercise_blocked('resume_ack')
    def test_blocked_consumed_old_claim_is_preserved(self):
        self.exercise_blocked('old_claim')
    def test_blocked_provider_uncertainty_preserves_lock(self):
        self.exercise_blocked('provider')
    def exercise_blocked(self,fault):
        from google.oauth2 import _client
        from concrete_wiring import PrivateRuntimeWiring
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
        from private_ports import PrivateMaintenancePorts
        w=self.wiring;calls=[];commits=[]
        with self.legacy.owner() as raw:
            raw.execute('UPDATE nexus_google_write_policy_v1.policies SET create_authorized=FALSE WHERE binding_hash=%s',(w.policy_hash,))
            if fault=='old_claim':
                raw.execute("UPDATE nexus_pilot_refresh_v1.private_approvals SET execution_claim_nonce=%s,execution_claimed_at=clock_timestamp()",('e'*64,))
        def fresh():
            f=self.fixture
            return PrivateRuntimeWiring(connect=self.connect,deps=f.deps,store=f.store,vault=f.vault,
                payload=f.common.fixed.payload_from_env(f.env),user=self.legacy.OWNER,client_id='fixture-oauth-client',
                env=w.env,run_id=w.run_id,custodian_nonce=w.custodian_nonce,approved_by='fixture',
                code_hash=self.h.DIGEST,deployment_ref='fixture',allow_approved_profile=True,changes_enabled=True,enabled=True)
        def sdk(request,token_uri,refresh_token,client_id,client_secret,scopes=None,can_retry=True):
            self.assertFalse(can_retry);calls.append(refresh_token[0])
            with self.legacy.owner() as raw:
                self.assertEqual(raw.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,))
                self.assertEqual(raw.execute('SELECT state,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone(),('REFRESHING',None))
            if fault=='provider':raise TimeoutError('synthetic provider outcome unknown')
            return ('n'*40,refresh_token,datetime.now(timezone.utc)+timedelta(hours=1),{'token_type':'Bearer','expires_in':3600,'scope':' '.join(scopes)})
        original_resume=PostgresPilotRefreshFence.resume
        def resume(gate,*args,**kwargs):
            value=original_resume(gate,*args,**kwargs)
            if fault=='resume_ack':raise OSError('synthetic lost ACK after actual committed resume')
            return value
        if fault=='claim_ack':
            original_connect=w.connect
            def connect_lost():
                inner=original_connect()
                class Lost:
                    def __getattr__(self,key):return getattr(inner,key)
                    def commit(self):
                        inner.commit();commits.append(True);raise OSError('synthetic lost claim ACK after commit')
                return Lost()
            w.connect=connect_lost
        with patch.object(_client,'refresh_grant',sdk),patch.object(PostgresPilotRefreshFence,'resume',resume),patch.object(PostgresPilotRefreshFence,'attest_ready',side_effect=AssertionError('readiness forbidden')),patch.object(PrivateMaintenancePorts,'cas_create',side_effect=AssertionError('CREATE CAS forbidden')):
            result=w.run_create_disabled(enabled=True)
            with self.legacy.owner() as raw:
                fence=raw.execute('SELECT state,refresh_ready_until,generation FROM nexus_pilot_refresh_v1.fences').fetchone()
                claim=raw.execute('SELECT execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals').fetchone()[0]
                self.assertEqual(raw.execute('SELECT create_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,))
                self.assertIsNone(fence[1]);self.assertIsNotNone(claim)
                if fault=='old_claim':self.assertEqual(claim,'e'*64)
                read_locks=raw.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks').fetchone()[0]
                write_locks=raw.execute('SELECT count(*) FROM nexus_google_write_oauth_v1.credential_locks').fetchone()[0]
            before=list(calls)
            retry=fresh().run_create_disabled(enabled=True)
            self.assertEqual(retry['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(retry['stage'],'claim_execution');self.assertEqual(calls,before)
        runtime_gate=PostgresPilotRefreshFence(connect=self.connect,group_id=w.read_hash,clinic_id=self.legacy.CLINIC,run_id=w.run_id,principal=self.legacy.OWNER,mode='maintenance',enabled=True)
        with self.assertRaises(FenceUnavailable):
            with runtime_gate.operation(kind='request'):self.fail('must remain blocked')
        if fault is None:
            self.assertEqual(result['status'],'CREATE_DISABLED_NOT_READY');self.assertEqual(calls,['r','z']);self.assertEqual(fence,('RUNNING',None,3));self.assertEqual((read_locks,write_locks),(0,0))
        elif fault=='resume_ack':
            self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(result['stage'],'fence_finalize_blocked');self.assertEqual(calls,['r','z']);self.assertEqual(fence,('RUNNING',None,3))
        elif fault=='provider':
            self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertEqual(calls,['r']);self.assertEqual(fence[0],'UNKNOWN');self.assertEqual((read_locks,write_locks),(1,0))
        else:
            self.assertEqual(result['stage'],'claim_execution');self.assertEqual(calls,[]);self.assertEqual(fence,('RUNNING',None,2));self.assertEqual((read_locks,write_locks),(0,0))
            if fault=='claim_ack':self.assertEqual(commits,[True])

if __name__=='__main__':unittest.main(verbosity=2)
