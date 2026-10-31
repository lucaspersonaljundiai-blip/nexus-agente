"""Eight new disposable PG16.15 claim cases; no Google/Render/server launch.
Actual claim/approval/custody/CAS/transaction SQL; credential snapshot and finite
provider loop are explicit fakes. Existing 27/15 suites are not invoked.
"""
import os,sys,threading,unittest
from pathlib import Path
from datetime import timedelta
from dataclasses import replace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'private_maintenance'),str(ROOT/'private_maintenance/supplied'),str(ROOT/'nexus_integrado')]
import psycopg
from psycopg import sql
import concrete_wiring as wiring
import test_concrete_wiring as source_fixture
import common
DSN='host=127.0.0.1 hostaddr=127.0.0.1 port=55449 dbname=nexus_test user=agent password=fixture-local-only connect_timeout=5 sslmode=disable options='
TABLE='nexus_pilot_refresh_v1.private_approvals'
ROLE=common.migrate.ROLE

def conn():return psycopg.connect(DSN)
def acknowledge():
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':
        raise PermissionError('Explicit disposable-service acknowledgement required')
def validate(c):
    acknowledge()
    proof=c.execute("SELECT current_database(),current_user,session_user,current_setting('server_version_num')::int").fetchone()
    if proof!=('nexus_test','agent','agent',160015):raise PermissionError('Wrong disposable database identity/version')
    return proof

def reset():
    acknowledge()  # No connection before acknowledgement, even via discovery.
    with conn() as c:
        validate(c)  # Same connection BEFORE destructive SQL.
        c.execute('DROP SCHEMA IF EXISTS nexus_pilot_refresh_v1 CASCADE; CREATE SCHEMA nexus_pilot_refresh_v1');c.commit()
        c.execute((ROOT/'private_maintenance/private_approvals_REVIEW_ONLY.sql').read_text().replace('ROLLBACK;','COMMIT;'))
        migration=(ROOT/'private_maintenance/private_execution_once_REVIEW_ONLY.sql').read_text()
        c.execute(migration)
        assert c.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='nexus_pilot_refresh_v1' AND table_name='private_approvals' AND column_name='execution_claim_nonce'").fetchone()==(0,)
        c.commit();c.execute(migration.replace('ROLLBACK;','COMMIT;'))
        if c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(ROLE,)).fetchone() is None:
            c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture-local-only'").format(sql.Identifier(ROLE)))
        c.execute(sql.SQL('GRANT USAGE ON SCHEMA nexus_pilot_refresh_v1 TO {}').format(sql.Identifier(ROLE)))

def claim_row():
    with conn() as c:return c.execute('SELECT execution_claim_nonce,execution_claimed_at FROM '+TABLE).fetchone()

class CommitFault:
    def __init__(self,after):self.c=conn();self.after=after
    def __getattr__(self,name):return getattr(self.c,name)
    def commit(self):
        if self.after:self.c.commit()
        raise OSError('synthetic commit acknowledgement fault')

class WorkerClaimPG(unittest.TestCase):
    def setUp(self):
        reset()
        self.source=source_fixture.WiringTests();self.source.setUp();self.addCleanup(self.source.doCleanups)
        self.args=self.source.args|dict(connect=conn,user='agent',allow_approved_profile=True)
        self.w=wiring.PrivateRuntimeWiring(**self.args)
        with conn() as c:self.now=c.execute('SELECT clock_timestamp()').fetchone()[0]
        self.opens=self.now-timedelta(seconds=10);self.closes=self.opens+timedelta(hours=2)
        self.authority=self.closes+timedelta(seconds=90)
        self.snapshot=replace(self.source.snapshot,
            policy=replace(self.source.snapshot.policy,binding_hash=self.w.policy_hash,revision=2,valid_until=self.authority),
            scope_row=(1,),read=replace(self.source.snapshot.read,expires_at=self.now+timedelta(hours=1)),
            write=replace(self.source.snapshot.write,expires_at=self.now+timedelta(hours=1)))
        # Only the pre-existing encrypted credential snapshot boundary is fake.
        # _capture still validates actual SQL approval, scope/policy refs and times.
        self.capture=patch.object(wiring._SnapshotReader,'_capture_cursor',return_value=self.snapshot)
        self.capture.start();self.addCleanup(self.capture.stop)
        row=dict(group_id=self.w.read_hash,run_id=self.w.run_id,custodian_nonce=self.w.custodian_nonce,reference='approval',policy_binding_hash=self.w.policy_hash,
            read_binding_hash=self.w.read_hash,write_binding_hash=self.w.write_hash,valid_from=self.opens,approved_until=self.closes,
            run_opens_at=self.opens,run_closes_at=self.closes,read_authorized=True,write_authorized=True,revoked=False,
            source_ref='fixture-approved-source',config_revision=1,config_digest='d'*64,approved_by=self.w.approved_by,
            code_hash=self.w.code_hash,deployment_ref=self.w.deployment_ref,minimum_policy_revision=2,scope_revision=1,
            policy_ref='policy-original',consent_ref='consent-original',authority_valid_until=self.authority)
        with conn() as c:c.execute('INSERT INTO '+TABLE+' ('+','.join(row)+') VALUES ('+','.join(['%s']*len(row))+')',tuple(row.values()))
    def fresh(self,connect=conn):return wiring.PrivateRuntimeWiring(**(self.args|{'connect':connect}))
    def test_01_ddl_rollback_default_and_claim_shape(self):
        self.assertEqual(claim_row(),(None,None))
        for change in ("execution_claim_nonce='"+'a'*64+"'","execution_claimed_at=clock_timestamp()","execution_claim_nonce='bad',execution_claimed_at=clock_timestamp()"):
            with self.subTest(change=change),self.assertRaises(psycopg.errors.CheckViolation):
                with conn() as c:c.execute('UPDATE '+TABLE+' SET '+change)
        self.assertEqual(claim_row(),(None,None))
    def test_02_ack_precedes_effects_and_restart_never_reenters(self):
        def effect(**kwargs):
            row=claim_row();self.assertIsNotNone(row[0]);self.assertIsNotNone(row[1]);return {'status':'FINITE_RUN_ENDED'}
        with patch('fenced_maintenance.run_finite',side_effect=effect) as run:
            self.assertEqual(self.w.run(enabled=True)['status'],'FINITE_RUN_ENDED')
            before=claim_row()
            self.assertEqual(self.w.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(self.fresh().run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(run.call_count,1);self.assertEqual(claim_row(),before)
    def test_03_two_real_sessions_one_claim_winner(self):
        barrier=threading.Barrier(2);results=[];errors=[];pids=[];lock=threading.Lock()
        def connect():
            c=conn()
            with lock:pids.append(c.info.backend_pid)
            return c
        instances=[self.fresh(connect),self.fresh(connect)]
        def attempt(w):
            barrier.wait()
            try:result=('ok',w._claim_execution())
            except PermissionError:result=('denied',None)
            except Exception as e:
                errors.append(type(e).__name__);return
            with lock:results.append(result)
        threads=[threading.Thread(target=attempt,args=(w,)) for w in instances]
        for t in threads:t.start()
        for t in threads:t.join(15);self.assertFalse(t.is_alive())
        self.assertEqual(errors,[]);self.assertEqual(sorted(x[0] for x in results),['denied','ok'])
        self.assertEqual(len(set(pids)),2);self.assertEqual(claim_row()[0],next(v for k,v in results if k=='ok'))
    def test_04_lost_commit_ack_retains_claim_zero_effects_restart_denied(self):
        first=self.fresh(lambda:CommitFault(True))
        with patch('fenced_maintenance.run_finite') as run:
            self.assertEqual(first.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            before=claim_row();self.assertIsNotNone(before[0])
            self.assertEqual(self.fresh().run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            run.assert_not_called();self.assertEqual(claim_row(),before)
    def test_05_precommit_failure_rolls_back_no_effect_same_object_denied(self):
        first=self.fresh(lambda:CommitFault(False))
        with patch('fenced_maintenance.run_finite') as run:
            self.assertEqual(first.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(claim_row(),(None,None))
            self.assertEqual(first.run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');run.assert_not_called()
        # Fresh explicitly invoked fixture can claim only because prior transaction
        # provably rolled back and no provider effect was ever entered. No auto retry.
        owner=self.fresh()._claim_execution();self.assertEqual(claim_row()[0],owner)
    def test_06_consumed_claim_immutable_delete_and_truncate_denied(self):
        self.w._claim_execution();before=claim_row()
        changes=["execution_claim_nonce=NULL,execution_claimed_at=NULL","execution_claim_nonce='"+'f'*64+"'",
            "execution_claimed_at=execution_claimed_at+interval '1 second'","run_id='other-run'","custodian_nonce='"+'e'*64+"'",
            "group_id=decode(repeat('aa',32),'hex'),read_binding_hash=decode(repeat('aa',32),'hex')"]
        queries=['UPDATE '+TABLE+' SET '+x for x in changes]+['DELETE FROM '+TABLE,'TRUNCATE '+TABLE]
        for q in queries:
            with self.subTest(sql=q),self.assertRaises(psycopg.errors.RaiseException):
                with conn() as c:c.execute(q)
            self.assertEqual(claim_row(),before)
    def test_07_runtime_acl_denied_and_column_select_custody_closed(self):
        for q in ('SELECT execution_claim_nonce FROM '+TABLE,'UPDATE '+TABLE+' SET execution_claim_nonce=NULL','TRUNCATE '+TABLE):
            with self.subTest(sql=q),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with psycopg.connect(DSN,user=ROLE) as c:c.execute(q)
        with conn() as c:
            c.execute(sql.SQL('GRANT SELECT(execution_claim_nonce) ON '+TABLE+' TO {}').format(sql.Identifier(ROLE)))
            self.assertFalse(c.execute('SELECT has_table_privilege(%s,%s,\'SELECT\')',(ROLE,TABLE)).fetchone()[0])
            self.assertTrue(c.execute('SELECT has_any_column_privilege(%s,%s,\'SELECT\')',(ROLE,TABLE)).fetchone()[0])
        try:
            with self.assertRaises(PermissionError):self.w._claim_execution()
            self.assertEqual(claim_row(),(None,None))
        finally:
            with conn() as c:c.execute(sql.SQL('REVOKE SELECT(execution_claim_nonce) ON '+TABLE+' FROM {}').format(sql.Identifier(ROLE)))
    def test_08_revoked_or_code_mismatch_cannot_consume(self):
        for field,value in (('revoked',True),('code_hash','0'*64),('deployment_ref','other-deployment')):
            with self.subTest(field=field):
                with conn() as c:
                    c.execute('UPDATE '+TABLE+' SET revoked=FALSE,code_hash=%s,deployment_ref=%s',(self.w.code_hash,self.w.deployment_ref))
                    c.execute(sql.SQL('UPDATE '+TABLE+' SET {}=%s').format(sql.Identifier(field)),(value,))
                with patch('fenced_maintenance.run_finite') as run:
                    self.assertEqual(self.fresh().run(enabled=True)['status'],'RECONCILIATION_REQUIRED_NO_RETRY');run.assert_not_called()
                self.assertEqual(claim_row(),(None,None))

if __name__=='__main__':
    acknowledge()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(WorkerClaimPG)
    if suite.countTestCases()!=8:raise SystemExit('Expected exactly eight worker claim cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
