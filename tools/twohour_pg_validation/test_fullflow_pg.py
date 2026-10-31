"""15 delta cases: real disposable PG; fake policy/READ/Google, no external I/O.
No server/CI is launched here. Explicit entrypoint acknowledgement required.
"""
import os,sys,time,unittest
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
from datetime import timedelta
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(Path(__file__).parent/'fullflow_fixture')]
from test_real_pg import conn,DSN
import manual_cancel_pg16 as base
import manual_reschedule_pg16 as move
import manual_reschedule_concurrency_pg16 as races
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,ProjectionV3Rejected
import psycopg

def require_acknowledgement():
    if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':
        raise PermissionError('Explicit disposable service acknowledgement required')

def validate_disposable(connection):
    require_acknowledgement()
    proof=connection.execute("SELECT current_database(),current_user,session_user,current_setting('server_version_num')::int").fetchone()
    if proof!=('nexus_test','agent','agent',160015):
        raise PermissionError(f'Unexpected disposable identity: {proof!r}')
    return proof

def reset():
    require_acknowledgement()  # Before connection, including unittest/discovery entry.
    with conn() as c:
        validate_disposable(c)  # Same connection as DROP, before any destructive SQL.
        c.execute('DROP SCHEMA IF EXISTS nexus_pilot_refresh_v1 CASCADE; DROP SCHEMA IF EXISTS morpheus_changes_v1 CASCADE; DROP SCHEMA IF EXISTS nexus_google_write_policy_v1 CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public')
    base.ddl()

def wait_closed():
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        with conn() as c:
            if c.execute('SELECT clock_timestamp()>=closes_at FROM nexus_family_pilot_window').fetchone()==(True,):return
        time.sleep(.02)
    raise AssertionError('Fixture run did not close within 5 seconds')

class FullflowPG(unittest.TestCase):
    def setUp(self):reset()
    def case(self,cls=base.Case,remaining=None):
        case=cls()
        if remaining is not None:case.window_remaining=remaining
        case.seed();case.confirm();return case
    def applied(self,case,moving=False):
        self.assertEqual(case.run(),base.m.CancelProgress('applied',True,True))
        self.assertEqual(base.state(),([('applied',)],(moving,None,1),1,('superseded' if moving else 'cancelled',2),('queued',)))
        self.assertEqual(case.http,['GET','PATCH' if moving else 'DELETE'])
    def test_01_ddl_defaults_review_rollback_and_deferred_fk(self):
        # Both review wrappers' rollback behavior is asserted in base.ddl before commit.
        with conn() as c:
            rows=c.execute("SELECT column_name,is_nullable,column_default FROM information_schema.columns WHERE table_schema='nexus_google_write_policy_v1' AND table_name='policies' AND column_name IN ('cancel_authorized','reschedule_authorized') ORDER BY column_name").fetchall()
            self.assertEqual(rows,[('cancel_authorized','NO','false'),('reschedule_authorized','NO','false')])
    def test_02_cancel_happy_atomic_outbox(self):self.applied(self.case())
    def test_03_cancel_replay_immutable_confirmation_sender_fk(self):
        case=self.case();self.applied(case)
        self.assertFalse(case.ingest(case.button,'wamid.confirm',True)['new'])
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual(case.engine.recover(clinic='clinic',contact=base.CONTACT,operation=case.op),base.m.CancelProgress('applied',True,True))
        self.assertEqual(case.http,['GET','DELETE'])
        with self.assertRaises(psycopg.errors.RaiseException):
            with conn() as c:c.execute('UPDATE nexus_family_cancel_confirmations SET confirmation_digest=%s',('f'*64,))
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            with conn() as c:base.insert(c,'nexus_family_cancel_confirmations',dict(clinic_id='clinic',contact_digest='f'*64,challenge='f'*32,snapshot_json='{}',requested_event='a'*64,expires_at=case.expiry))
    def test_04_cancel_rollback_retains_claim_no_retry(self):
        case=self.case();case.fail=True
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual(base.state(),([('claimed',)],(True,case.op,0),0,('held',1),('none',)))
        self.assertEqual(case.run().state,'reconciliation_required');self.assertEqual(case.http,['GET','DELETE'])
    def test_05_reschedule_happy_destination_doctor_view(self):
        case=self.case(move.Case);self.applied(case,True)
        holds=case.holds();self.assertEqual(len(holds),1);self.assertEqual(holds[0].lane,'booking');self.assertEqual(holds[0].occupancy.start,case.start)
        self.assertIn('REMARCADO',case.view());self.assertIn(case.start.isoformat(),case.view());self.assertEqual(case.refreshes,1)
    def test_06_reschedule_replay_and_missing_lineage(self):
        case=self.case(move.Case);self.applied(case,True)
        self.assertFalse(case.ingest(case.button,'wamid.confirm',True)['new'])
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual(case.engine.recover(clinic='clinic',contact=base.CONTACT,operation=case.op),base.m.CancelProgress('applied',True,True))
        self.assertEqual(case.http,['GET','PATCH']);self.assertEqual(case.refreshes,1)
        with conn() as c:
            c.execute('DELETE FROM morpheus_changes_v1.applied_events')
            with self.assertRaises(ProjectionV3Rejected):read_occupancy_v3_in_transaction(c.cursor(),clinic_id='clinic',professional_id='professional',enabled=True)
            c.rollback()
    def test_07_reschedule_rollback_retains_both_holds(self):
        case=self.case(move.Case);case.fail=True
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual(base.state(),([('claimed',)],(True,case.op,0),0,('held',1),('none',)))
        self.assertEqual({h.lane for h in case.holds()},{'create','change-destination'})
        self.assertEqual(case.run().state,'reconciliation_required');self.assertEqual(case.http,['GET','PATCH']);self.assertIn('NAO CONFIRMADO',case.view())
    def test_08_reschedule_unknown_timeout_keeps_holds_no_retry(self):
        case=self.case(move.Case);case.timeout=True
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual({h.lane for h in case.holds()},{'create','change-destination'})
        self.assertEqual(case.http,['GET','PATCH','GET'])
        self.assertEqual(case.run().state,'reconciliation_required');self.assertEqual(case.http,['GET','PATCH','GET'])
        self.assertEqual(base.state(),([('claimed',)],(True,case.op,0),0,('held',1),('none',)))
    def test_09_reschedule_lost_final_commit_ack_readonly_recovery(self):
        case=self.case(move.Case);lost=[False]
        @contextmanager
        def uncertain_commit():
            with base.connect() as c:
                yield c
                applied=c.execute('SELECT state FROM morpheus_changes_v1.operations').fetchone()==('applied',)
            if applied and not lost[0]:lost[0]=True;raise OSError('injected lost final COMMIT ACK')
        case.engine.provider.connect=uncertain_commit
        self.assertEqual(case.run().state,'reconciliation_required');self.assertTrue(lost[0])
        case.engine.provider.connect=base.connect
        self.assertEqual(case.engine.recover(clinic='clinic',contact=base.CONTACT,operation=case.op),base.m.CancelProgress('applied',True,True))
        self.assertEqual(case.run().state,'reconciliation_required');self.assertEqual(case.http,['GET','PATCH'])
    def test_10_same_booking_concurrent_claim(self):races.race()
    def test_11_destination_concurrent_claim(self):races.race(destination=True)
    def test_12_run_closes_before_claim_no_http(self):
        case=self.case(remaining=2);wait_closed()
        with self.assertRaises(PermissionError):case.run()
        self.assertEqual(case.http,[])
        with conn() as c:self.assertEqual(c.execute('SELECT count(*) FROM morpheus_changes_v1.operations').fetchone(),(0,))
    def test_13_run_replaced_confirmation_stale_no_http(self):
        case=self.case()
        with conn() as c:
            c.execute("INSERT INTO nexus_family_pilot_window_history SELECT 'fullflow-run-0002',clinic_id,opens_at,closes_at,duration_seconds,source_created_at,run_id,actor_id,approval_id,reason,recorded_at FROM nexus_family_pilot_window_history WHERE run_id='fullflow-run-0001'")
            c.execute("UPDATE nexus_family_pilot_window SET active_run_id='fullflow-run-0002'")
        with self.assertRaises(PermissionError):case.run()
        self.assertEqual(case.http,[])
    def test_14_run_closes_after_get_before_delete(self):
        case=self.case(remaining=2);factory=case.engine.factory
        class ClosingFactory:
            _authority=factory._authority
            check_ready=factory.check_ready
            def __call__(self,cmd,guard):
                candidate=factory(cmd,guard);original=candidate.transport
                def transport(req):
                    reply=original(req)
                    if req.method=='GET':wait_closed()
                    return reply
                candidate.transport=transport;return candidate
        case.engine.factory=ClosingFactory()
        self.assertEqual(case.run().state,'reconciliation_required');self.assertEqual(case.http,['GET'])
        self.assertEqual(base.state(),([('claimed',)],(True,case.op,0),0,('held',1),('none',)))
    def test_15_unknown_change_retained_while_fence_denies_reentry(self):
        case=self.case(move.Case);case.timeout=True
        self.assertEqual(case.run().state,'reconciliation_required')
        with conn() as c:
            c.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until) SELECT %s,clinic_id,active_run_id,1,'RUNNING',closes_at,TRUE,TRUE,clock_timestamp()+interval '30 seconds' FROM nexus_family_pilot_window",(b'x'*32,))
        fence=PostgresPilotRefreshFence(connect=conn,group_id=b'x'*32,clinic_id='clinic',run_id='fullflow-run-0001',principal='agent',mode='maintenance',enabled=True)
        # Explicit synthetic private transition; not a claim of automatic host wiring.
        fence.pause('a'*64);fence.mark_unknown('a'*64)
        with self.assertRaises(FenceUnavailable):
            with fence.operation(kind='worker'):case.run()
        self.assertEqual(case.http,['GET','PATCH','GET']);self.assertEqual({h.lane for h in case.holds()},{'create','change-destination'})
        self.assertEqual(fence.snapshot()['state'],'UNKNOWN')

if __name__=='__main__':
    require_acknowledgement()
    with conn() as c:
        proof=validate_disposable(c)
        print(f'Disposable PostgreSQL proof: {proof!r}',flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(FullflowPG)
    if suite.countTestCases()!=15:raise SystemExit('Expected exactly 15 fullflow delta cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
