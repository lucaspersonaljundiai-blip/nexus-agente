"""Six delta cases; no former 27/15/8/5/8/4 suite is invoked.
Requires explicit disposable PostgreSQL16.15 service. Never launches a server.
"""
import copy,sys,threading,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(ROOT/'private_maintenance'),str(ROOT/'private_maintenance/supplied')]
import psycopg
from final_activation_fixture import Fixture,TargetCursor,acknowledge,validate,conn,owner,OWNER,ROLE,RUN,DATA
from final_config_fixture import case_config_ui_no_read_token_and_baseline_replacement_denied,case_config_exact_cas_lineage_and_live_session_grant


def apply_replacement_acl(commit=True):
    """Exact reviewed new ACL, target-only substitution, explicit fixture commit."""
    acknowledge()
    with owner() as c:
        validate(c,OWNER);c.commit();c.autocommit=True
        raw=(DATA/'CONFIG_REPLACEMENT_ACL_REVIEW_ONLY.sql').read_text()
        assert raw.rstrip().endswith('ROLLBACK;')
        raw=raw.replace('nexus_whatsapp_test_inbox_user','fixture_private_owner').replace('nexus_whatsapp_test_inbox','nexus_test')
        raw=raw.replace('COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)',"(current_setting('server_version_num')='160015')")
        if commit:
            at=raw.rfind('ROLLBACK;');raw=raw[:at]+'COMMIT;'+raw[at+len('ROLLBACK;'):]
        c.execute(raw)

class FinalActivationPG(unittest.TestCase):
    def setUp(self):self.f=Fixture(self)
    def prepare(self):
        apply_replacement_acl();self.f.prepare_packet()
    def test_01_real_session_grant_config_ui_without_read_token_and_baseline_denial(self):
        with owner() as c:c.execute('DELETE FROM nexus_oauth_v1.tokens')
        apply_replacement_acl(commit=False)
        case_config_ui_no_read_token_and_baseline_replacement_denied(self,self.f.config)
    def test_02_reviewed_acl_config_cas_lineage_and_auth_negatives(self):
        with owner() as c:c.execute('DELETE FROM nexus_oauth_v1.tokens')
        case_config_exact_cas_lineage_and_live_session_grant(self,self.f.config,apply_replacement_acl)
    def test_03_metadata_readonly_exact_scope_and_real_policy_drift(self):
        self.prepare();f=self.f;before=f.snapshot()
        with owner() as c:
            c.execute('SET TRANSACTION READ ONLY')
            recovered=f.recover.recover(f.env,TargetCursor(c.cursor()))
            self.assertEqual((recovered.scope['clinic_id'],recovered.scope['run_id'],recovered.scope['group_hex']),('nexus-piloto',RUN,f.group.hex()))
            self.assertFalse(recovered.summary()['authorization_granted'])
            self.assertEqual(recovered.metadata['rows']['fence'],[])
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):c.execute('UPDATE nexus_calendar_policy_v1.policies SET paused=TRUE')
            c.rollback()
        self.assertEqual(f.snapshot(),before)
        with owner() as c:
            c.execute('ALTER POLICY pilot_runtime_fence_read ON nexus_pilot_refresh_v1.fences USING (TRUE)')
            with self.assertRaises(PermissionError):f.recover.verify_applied_policies(c.cursor())
            c.rollback()
        with owner() as c:self.assertEqual(f.recover.verify_applied_policies(c.cursor()),(['nexus-piloto'],[RUN],[f.group.hex()]))
    def test_04_actual_stage_commit_existing_run_and_no_readiness_or_reentry(self):
        self.prepare();f=self.f;before=f.snapshot()
        with owner() as c:f.stage(c)
        after=f.snapshot();self.assertEqual(after['config'],before['config'])
        self.assertEqual(after['authorities']['window'][:4],(f.t0,f.t1,7200,RUN))
        self.assertEqual(len(after['history']),2)
        with owner() as c:
            self.assertEqual(c.execute('SELECT run_id,state,refresh_ready_until,authority_until FROM nexus_pilot_refresh_v1.fences').fetchone(),(RUN,'RUNNING',None,f.authority))
            row=c.execute('SELECT run_id,execution_claim_nonce,execution_claimed_at,minimum_policy_revision,scope_revision FROM nexus_pilot_refresh_v1.private_approvals').fetchone()
            self.assertEqual(row[:3],(RUN,None,None));self.assertEqual(row[3:],(after['authorities']['write'][0],after['authorities']['scope'][0]))
        # Same packet cannot prolong/recreate the already-existing authority.
        with self.assertRaises(PermissionError):
            with owner() as c:f.stage(c)
        self.assertEqual(f.snapshot(),after)
    def test_05_real_rollback_custody_scope_and_late_sql_failure(self):
        self.prepare();f=self.f;before=f.snapshot()
        with owner() as c:f.stage(c);c.rollback()
        self.assertEqual(f.snapshot(),before) # sequence gaps deliberately excluded
        with owner() as c:c.execute('GRANT SELECT(execution_claim_nonce) ON nexus_pilot_refresh_v1.private_approvals TO nexus_pilot_runtime_v1')
        try:
            with self.assertRaises(PermissionError):
                with owner() as c:f.stage(c)
            self.assertEqual(f.snapshot(),before)
        finally:
            with owner() as c:c.execute('REVOKE SELECT(execution_claim_nonce) ON nexus_pilot_refresh_v1.private_approvals FROM nexus_pilot_runtime_v1')
        wrong=copy.deepcopy(f.packet)
        # Use a definite wrong prior lineage even if sequence is contiguous.
        wrong['config']['previous_revision']=wrong['config']['revision'];wrong['config']['revision']+=1
        with self.assertRaises(PermissionError):
            with owner() as c:f.stage(c,wrong)
        self.assertEqual(f.snapshot(),before)
        # A pre-existing unclaimed approval for the exact recovered group must
        # deny staging even while old window/preimage remain otherwise eligible.
        from test_activation_acl_pg import insert
        with owner() as c:
            old=before['authorities'];p=f.packet
            insert(c,'nexus_pilot_refresh_v1.private_approvals',dict(group_id=f.group,run_id=RUN,custodian_nonce='d'*64,reference='FICTITIOUS-existing',policy_binding_hash=f.ids['write'],read_binding_hash=f.group,write_binding_hash=f.vault._binding_fields(f.common.binding_fields(f.fields)),valid_from=f.now,approved_until=f.t1,run_opens_at=f.t0,run_closes_at=f.t1,read_authorized=True,write_authorized=True,revoked=False,source_ref=p['config']['source_ref'],config_revision=p['config']['revision'],config_digest=p['config']['digest'],approved_by='fixture',code_hash=f.finite.DIGEST,deployment_ref='fixture',minimum_policy_revision=old['write'][0],scope_revision=old['scope'][0],policy_ref='fixture-existing-policy',consent_ref='fixture-existing-consent',authority_valid_until=f.authority))
            with self.assertRaises(PermissionError):f.stage(c)
            c.rollback()
        self.assertEqual(f.snapshot(),before)
        # Database-side fault AFTER read/write/scope/window/fence mutations proves
        # rollback of the real composed transaction, not a fake stage callback.
        with owner() as c:c.execute("CREATE FUNCTION nexus_pilot_refresh_v1.fixture_reject() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'synthetic late fixture fault'; END;$$; CREATE TRIGGER fixture_reject BEFORE INSERT ON nexus_pilot_refresh_v1.private_approvals FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.fixture_reject()")
        with self.assertRaises(psycopg.errors.RaiseException):
            with owner() as c:f.stage(c)
        self.assertEqual(f.snapshot(),before)
    def test_06_real_locks_concurrent_stage_one_winner_and_stale_cas(self):
        self.prepare();f=self.f;before=f.snapshot()
        hold=owner()
        try:
            hold.execute('SELECT * FROM nexus_calendar_policy_v1.policies FOR SHARE')
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                with owner() as c:f.stage(c)
            self.assertEqual(f.snapshot(),before)
        finally:hold.rollback();hold.close()
        barrier=threading.Barrier(2);results=[];pids=[];lock=threading.Lock()
        def attempt():
            try:
                with owner() as c:
                    with lock:pids.append(c.info.backend_pid)
                    barrier.wait(timeout=5);f.stage(c)
                status='committed'
            except (PermissionError,psycopg.errors.LockNotAvailable):status='denied'
            except BaseException as e:status=type(e).__name__
            with lock:results.append(status)
        threads=[threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(20);self.assertFalse(t.is_alive())
        self.assertEqual(len(set(pids)),2);self.assertEqual(sorted(results),['committed','denied'])
        after=f.snapshot();self.assertEqual(len(after['fences']),1);self.assertEqual(len(after['private_approvals']),1)
        with self.assertRaises(PermissionError):
            with owner() as c:f.stage(c)
        self.assertEqual(f.snapshot(),after)

if __name__=='__main__':
    acknowledge()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(FinalActivationPG)
    if suite.countTestCases()!=6:raise SystemExit('Expected exactly six final activation cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
