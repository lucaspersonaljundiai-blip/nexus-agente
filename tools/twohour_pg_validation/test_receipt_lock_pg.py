"""Five new local-service PG cases for v3 own-transaction receipt reads.
No server launch, CI dispatch, Google/Render network, or production grants.
"""
import sys,unittest,ast
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import psycopg
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'nexus_integrado'),str(Path(__file__).parent/'fullflow_fixture')]
import test_fullflow_pg as old
from test_real_pg import conn,DSN
import manual_cancel_pg16 as base
import manual_reschedule_pg16 as move
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao import pilot_cancel_finalize_v3 as finalize
from nexus_adaptacao.calendar_write_candidate import WriteOutcome
ROLE='fixture_receipt_runtime'
RECEIPTS='morpheus_changes_v1.applied_events'

def runtime():return psycopg.connect(DSN,user=ROLE)
def setup():
    old.reset() # Existing ack/identity/version guard BEFORE destructive DDL.
    with conn() as c:
        old.validate_disposable(c)  # Same connection before fixture role/grants.
        assert c.execute("SELECT pg_current_xact_id() < '4294967296'::xid8").fetchone()==(True,), 'Disposable fixture must be pre-wrap; product denies later epochs'
        if c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(ROLE,)).fetchone() is None:
            c.execute("CREATE ROLE fixture_receipt_runtime LOGIN PASSWORD 'fixture-local-only'")
        c.execute('GRANT USAGE ON SCHEMA public,morpheus_changes_v1 TO fixture_receipt_runtime')
        c.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public,morpheus_changes_v1 TO fixture_receipt_runtime')
        c.execute('REVOKE UPDATE,DELETE ON '+RECEIPTS+' FROM fixture_receipt_runtime')
        assert c.execute("SELECT has_table_privilege(%s,%s,'SELECT'),has_table_privilege(%s,%s,'INSERT'),has_table_privilege(%s,%s,'UPDATE')",(ROLE,RECEIPTS,ROLE,RECEIPTS,ROLE,RECEIPTS)).fetchone()==(True,True,False)

def seeded(cls=base.Case):
    case=cls();case.seed();case.confirm();case.engine.provider.connect=runtime;return case

class SubtransactionCursor:
    def __init__(self,cursor,witness):self.c=cursor;self.witness=witness;self.pending=None
    def __getattr__(self,name):return getattr(self.c,name)
    def execute(self,query,args=()):
        self.pending=None
        if query.startswith('INSERT INTO '+RECEIPTS):
            self.c.execute('SAVEPOINT receipt_child');self.c.execute(query,args);self.pending=self.c.fetchone()
            self.c.execute('SELECT xmin=pg_current_xact_id()::xid FROM '+RECEIPTS)
            self.witness.append(self.c.fetchone()[0]);self.c.execute('RELEASE SAVEPOINT receipt_child')
        else:return self.c.execute(query,args)
    def fetchone(self):
        if self.pending is not None:row=self.pending;self.pending=None;return row
        return self.c.fetchone()
class SubtransactionConnection:
    def __init__(self,witness):self.c=runtime();self.witness=witness
    def __getattr__(self,name):return getattr(self.c,name)
    def __enter__(self):self.c.__enter__();return self
    def __exit__(self,*args):return self.c.__exit__(*args)
    def cursor(self):return SubtransactionCursor(self.c.cursor(),self.witness)

class ReceiptLockPG(unittest.TestCase):
    def setUp(self):setup()
    def test_01_cancel_and_reschedule_with_insert_select_without_update(self):
        for i,cls in enumerate((base.Case,move.Case)):
            with self.subTest(operation=cls.__module__):
                if i:setup()
                case=seeded(cls)
                self.assertEqual(case.run(),base.m.CancelProgress('applied',True,True))
                self.assertEqual(case.http,['GET','DELETE' if cls is base.Case else 'PATCH'])
                self.assertEqual(base.state()[2],1)
                with runtime() as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM '+RECEIPTS).fetchone(),(1,))
                    self.assertFalse(c.execute("SELECT has_table_privilege(current_user,%s,'UPDATE')",(RECEIPTS,)).fetchone()[0])
    def test_02_old_committed_receipt_cannot_release_held_origin(self):
        case=seeded();captured={}
        with conn() as c:
            cur=c.cursor();case.scope.begin(cur)
            cmd,_,_=case.engine._load(cur,'clinic',base.CONTACT,case.op,executing=True)
            finalize.stage_first_cancel_claim_v3_in_transaction(cur,origin=cmd.origin,intent=cmd.intent,confirmation_reference=cmd.confirmation_reference,confirmation_digest=cmd.confirmation_digest,enabled=True)
        def hostile_fixture_only(cur,**kwargs):
            # Deliberately commit an impossible/incomplete chain as adversarial data.
            # The REAL hook is not bypassed in the assertion below.
            captured.update(kwargs);return hook.OriginReleaseResult(True,2)
        with conn() as c,patch.object(hook,'release_first_cancelled_origin_v3_in_transaction',side_effect=hostile_fixture_only):
            finalize.stage_first_cancel_v3_in_transaction(c.cursor(),origin=cmd.origin,operation_id=cmd.intent.operation_id,intent_fingerprint=cmd.intent.fingerprint,
                expected_etag=cmd.intent.expected_etag,confirmation_reference=cmd.confirmation_reference,confirmation_digest=cmd.confirmation_digest,
                outcome=WriteOutcome('applied','delete_acknowledged',cmd.origin.event_id,None),enabled=True)
        with conn() as c:
            self.assertEqual(c.execute('SELECT xmin=pg_current_xact_id()::xid FROM '+RECEIPTS).fetchone(),(False,))
            self.assertEqual(c.execute('SELECT occupancy_state FROM trinity_test_booking_claim').fetchone(),('held',))
        with self.assertRaises(hook.OriginReleaseRejected):
            with runtime() as c:hook.release_first_cancelled_origin_v3_in_transaction(c.cursor(),**captured)
        with conn() as c:self.assertEqual(c.execute('SELECT occupancy_state FROM trinity_test_booking_claim').fetchone(),('held',))
    def test_03_other_session_cannot_see_or_mutate_uncommitted_receipt(self):
        case=seeded();real=hook.release_first_cancelled_origin_v3_in_transaction;observed=[]
        def inspect_then_release(cur,**kwargs):
            cur.execute('SELECT xmin=pg_current_xact_id()::xid FROM '+RECEIPTS)
            self.assertEqual(cur.fetchone(),(True,))
            with conn() as other:
                other.execute("SET LOCAL lock_timeout='500ms'")
                self.assertEqual(other.execute('SELECT count(*) FROM '+RECEIPTS).fetchone(),(0,))
                self.assertEqual(other.execute('UPDATE '+RECEIPTS+' SET revision=revision WHERE operation_id=%s',(case.op,)).rowcount,0)
                self.assertEqual(other.execute('DELETE FROM '+RECEIPTS+' WHERE operation_id=%s',(case.op,)).rowcount,0)
                observed.append(other.info.backend_pid)
            self.assertNotEqual(observed[-1],cur.connection.info.backend_pid)
            return real(cur,**kwargs)
        with patch.object(hook,'release_first_cancelled_origin_v3_in_transaction',side_effect=inspect_then_release):
            self.assertEqual(case.run(),base.m.CancelProgress('applied',True,True))
        self.assertEqual(len(observed),1)
    def test_04_subtransaction_insert_fails_closed_and_rolls_back(self):
        case=seeded();witness=[];case.engine.provider.connect=lambda:SubtransactionConnection(witness)
        self.assertEqual(case.run().state,'reconciliation_required')
        self.assertEqual(witness,[False]);self.assertEqual(case.http,['GET','DELETE'])
        self.assertEqual(base.state(),([('claimed',)],(True,case.op,0),0,('held',1),('none',)))
    def test_05_v3_replay_still_requires_share_lock_and_v2_branch_unchanged(self):
        case=seeded();real=hook.release_first_cancelled_origin_v3_in_transaction;captured={}
        def capture(cur,**kwargs):captured.update(kwargs);return real(cur,**kwargs)
        with patch.object(hook,'release_first_cancelled_origin_v3_in_transaction',side_effect=capture):
            self.assertEqual(case.run(),base.m.CancelProgress('applied',True,True))
        with self.assertRaises(hook.OriginReleaseRejected):
            with runtime() as c:real(c.cursor(),**captured)  # lacks UPDATE needed by historical FOR SHARE
        with conn() as c:self.assertEqual(real(c.cursor(),**captured),hook.OriginReleaseResult(False,2))
        # v2 is NOT relabelled as PG-validated here: assert exact actual branch
        # selection while pre-existing offline v2 regressions remain separate.
        tree=ast.parse(Path(hook.__file__).read_text())
        assignments=[n for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='receipt_guard' for t in n.targets)]
        self.assertEqual(len(assignments),1);expression=ast.Expression(assignments[0].value)
        compiled=compile(expression,'<actual receipt guard>','eval')
        own_guard=eval(compiled,{},dict(version=3,row={'occupancy_state':'held'}))
        self.assertEqual(own_guard," AND pg_current_xact_id() < '4294967296'::xid8 AND xmin=pg_current_xact_id()::xid")
        self.assertEqual(eval(compiled,{},dict(version=2,row={'occupancy_state':'held'})),' FOR SHARE')
        self.assertEqual(eval(compiled,{},dict(version=3,row={'occupancy_state':'cancelled'})),' FOR SHARE')

if __name__=='__main__':
    old.require_acknowledgement()
    with conn() as c:print('Disposable identity:',old.validate_disposable(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ReceiptLockPG)
    if suite.countTestCases()!=5:raise SystemExit('Expected exactly five receipt-lock delta cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
