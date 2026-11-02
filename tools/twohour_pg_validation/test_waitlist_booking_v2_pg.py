"""Prepared-only NXW2 runtime acceptance on the existing disposable PG16.15 lab.

No SQL/provider connection is attempted at import or without the exact ACK.
Only historical predecessor CREATE/first-offer delivery are seeded. Selection,
second dispatch/receipt, acceptance, episode/origin/journal use concrete runtime.
Fake READ/configuration/HTTP remain explicit fixture boundaries; not operational
E2E or runtime ACL certification. No provider CREATE or first-offer send proof.
"""
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
ACK='fictitious-local-service-only'
MANIFEST=HERE/'waitlist_booking_v2_pg_manifest.json'


def verify_sources():
    """Separate NXW2 pins; the earlier episode manifest remains unchanged."""
    record=json.loads(MANIFEST.read_text())
    pins=record['required_sha256']
    if not isinstance(pins,dict) or not pins:raise PermissionError('Reviewed NXW2 source pins required')
    for path,expected in pins.items():
        candidate=(ROOT/path).resolve()
        if not candidate.is_relative_to(ROOT.resolve()):raise PermissionError('Source pin outside reviewed tree')
        if hashlib.sha256(candidate.read_bytes()).hexdigest()!=expected:
            raise PermissionError('NXW2 source mismatch: '+path)
    return pins


def guard_preimports(pins):
    """Reject wrong cached/spec origins BEFORE DB-capable module imports."""
    expected={
        'test_activation_acl_pg':HERE/'test_activation_acl_pg.py',
        'test_real_pg':HERE/'test_real_pg.py',
        'manual_cancel_pg16':HERE/'fullflow_fixture/manual_cancel_pg16.py',
        'manual_reschedule_pg16':HERE/'fullflow_fixture/manual_reschedule_pg16.py',
        'episode_runtime_fixture':HERE/'episode_runtime_fixture.py',
        'waitlist_booking_v2_pg_fixture':HERE/'waitlist_booking_v2_pg_fixture.py',
        'nexus_adaptacao':ROOT/'nexus_integrado/nexus_adaptacao/__init__.py',
    }
    # concrete_wiring and its flat private imports must resolve to this tree,
    # not a cached similarly named module from an earlier validation checkout.
    for folder in (ROOT/'private_maintenance',ROOT/'private_maintenance/supplied'):
        for path in sorted(folder.glob('*.py')):
            if not path.name.startswith('test_'):expected.setdefault(path.stem,path)
    for name,path in expected.items():
        if path.relative_to(ROOT).as_posix() not in pins:
            raise PermissionError('Unpinned pre-import dependency: '+name)
        cached=sys.modules.get(name)
        if cached is not None and Path(getattr(cached,'__file__','')).resolve()!=path.resolve():
            raise PermissionError('Cached helper escaped NXW2 tree: '+name)
        spec=importlib.util.find_spec(name)
        if spec is None or not spec.origin or Path(spec.origin).resolve()!=path.resolve():
            raise PermissionError('Helper import escaped NXW2 tree: '+name)
    runtime=(ROOT/'nexus_integrado/nexus_adaptacao').resolve()
    for name,module in tuple(sys.modules.items()):
        if name.startswith('nexus_adaptacao.') and module is not None:
            origin=getattr(module,'__file__',None)
            if origin is None or not Path(origin).resolve().is_relative_to(runtime):
                raise PermissionError('Cached runtime escaped NXW2 tree: '+name)


def migrate(path):
    acl.acknowledge()
    with acl.owner() as db:
        acl.validate(db,acl.OWNER)
        db.commit();db.autocommit=True
        raw=(ROOT/path).read_text()
        if not raw.rstrip().endswith('ROLLBACK;'):raise AssertionError('Review DDL required')
        at=raw.rfind('ROLLBACK;')
        db.execute(raw[:at]+'COMMIT;'+raw[at+len('ROLLBACK;'):])


def query(sql,args=()):
    acl.acknowledge()
    with base.connect() as db:
        acl.validate(db)
        return db.execute(sql,args).fetchall()


def predecessor_history():
    return [query(sql) for sql in (
        "SELECT * FROM nexus_family_pilot_bookings WHERE episode_id='v1:'||repeat('a',64)",
        "SELECT * FROM nexus_family_calendar_writes WHERE booking_id='booking'",
        "SELECT * FROM trinity_test_booking_claim WHERE booking_id='booking'",
        "SELECT * FROM morpheus_changes_v1.bookings WHERE booking='booking'",
        "SELECT * FROM morpheus_changes_v1.operations WHERE booking='booking' ORDER BY operation_id",
        "SELECT * FROM morpheus_changes_v1.applied_events WHERE booking='booking' ORDER BY operation_id",
        "SELECT * FROM nexus_family_cancel_confirmations WHERE booking_id='booking' ORDER BY booking_revision")]


def acceptance_state(case):
    """Compare atomic runtime state, excluding intentional admission lease logs."""
    return (case.snapshot(),*[query(sql) for sql in (
        'SELECT * FROM nexus_family_waitlist_handoffs ORDER BY clinic_id,operation_id',
        'SELECT * FROM nexus_family_pilot_sessions ORDER BY clinic_id,contact_digest',
        'SELECT * FROM nexus_family_pilot_events ORDER BY clinic_id,event_digest',
        'SELECT * FROM nexus_family_pilot_audit ORDER BY clinic_id,event_digest',
        'SELECT * FROM nexus_family_calendar_selections ORDER BY clinic_id,contact_digest,offer_id',
        'SELECT * FROM nexus_family_calendar_revalidations ORDER BY clinic_id,source_event_digest')])


@unittest.skipUnless(os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')==ACK,
                     'explicit existing disposable PostgreSQL16.15 ACK required')
class WaitlistBookingV2PG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global acl,base,fixture
        if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!=ACK:
            raise PermissionError('Explicit existing disposable PostgreSQL16.15 ACK required')
        pins=verify_sources()  # BEFORE importing any connection-capable fixture.
        sys.path[:0]=[str(ROOT/'nexus_integrado'),str(HERE),str(HERE/'fullflow_fixture'),
                      str(ROOT/'private_maintenance'),str(ROOT/'private_maintenance/supplied')]
        guard_preimports(pins)
        acl=importlib.import_module('test_activation_acl_pg')
        base=importlib.import_module('manual_cancel_pg16')
        fixture=importlib.import_module('waitlist_booking_v2_pg_fixture')
        from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
        from nexus_adaptacao.family_waitlist_handoff_pg import FamilyWaitlistHandoffPG
        for implementation in (FamilyCalendarWritePG,FamilyWaitlistHandoffPG):
            if not Path(inspect.getfile(implementation)).resolve().is_relative_to((ROOT/'nexus_integrado').resolve()):
                raise PermissionError('Runtime import escaped reviewed NXW2 tree')
        with acl.owner() as db:acl.validate(db,acl.OWNER)

    def setUp(self):
        verify_sources();acl.acknowledge();acl.reset()
        migrate('nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql')
        self.predecessor=base.Case();self.predecessor.seed()
        fixture.install()
        # Hook real waitlist.record_release before actual fake-HTTP cancellation.
        self.case=fixture.Fixture(self.predecessor)

    def ready(self,*,uncertain=False):
        self.predecessor.confirm();self.predecessor.fail=uncertain
        result=self.predecessor.run()
        if uncertain:
            self.assertNotEqual(result.state,'applied')
            self.assertEqual(query('SELECT active,pending IS NOT NULL FROM morpheus_changes_v1.bookings'),[(True,True)])
        else:self.assertEqual(result.state,'applied')
        migrate('nexus_integrado/sql/booking_episode_v2_REVIEW_ONLY.sql')
        self.old=predecessor_history()
        if not uncertain:self.case.ready()
        return self.case

    def prepared_acceptance(self):
        case=self.ready()
        turn=case.select();case.deliver_confirmation(turn)
        return case

    def assert_staged(self,case,result):
        self.assertIn('_private_staged',result)
        b=case.journal_binding(result);i=b.intent
        self.assertIsNotNone(b.episode_id)
        self.assertEqual(query('SELECT episode_id,confirmation_event_digest FROM nexus_family_pilot_bookings WHERE episode_id=%s',(b.episode_id,)),[(b.episode_id,b.source_event_digest)])
        self.assertEqual(query('SELECT state,source_event_digest,booking_id FROM nexus_family_calendar_writes WHERE operation_id=%s',(i.operation_id,)),[('staged',b.source_event_digest,i.booking_id)])
        self.assertEqual(query('SELECT state,confirmation_ref,occupancy_state FROM trinity_test_booking_claim WHERE booking_id=%s',(i.booking_id,)),[('confirmed',b.source_event_digest,'held')])
        self.assertEqual(query('SELECT delivery_state,reply_text,reply_payload FROM nexus_family_pilot_events WHERE event_digest=%s',(b.source_event_digest,)),[('none','',None)])
        h=query('SELECT offer_json,state,selection_event,acceptance_event,selection_delivery_event,acceptance_delivery_event FROM nexus_family_waitlist_handoffs')
        self.assertEqual(len(h),1);original=json.loads(h[0][0])
        self.assertEqual((original['handoff_version'],original['purpose']),(2,'booking_confirmation'))
        self.assertEqual((h[0][1],h[0][3]),('accepted',b.source_event_digest))
        self.assertNotEqual(h[0][2],h[0][3]);self.assertNotEqual(h[0][4],h[0][5])
        final=json.loads(query('SELECT confirmation_offer_snapshot FROM nexus_family_pilot_bookings WHERE episode_id=%s',(b.episode_id,))[0][0])
        self.assertEqual(final['waitlist_source']['original_offer'],original)
        self.assertEqual(final['waitlist_source']['original_offer_sha256'],hashlib.sha256(h[0][0].encode()).hexdigest())
        self.assertEqual(predecessor_history(),self.old)
        return b

    def test_v2_real_acceptance_stages_episode_origin_journal_and_replays_noop(self):
        with self.case.service_boundary():
            case=self.prepared_acceptance()
            original=query('SELECT offer_json,selection_payload,acceptance_payload FROM nexus_family_waitlist_handoffs')
            result=case.accept();self.assert_staged(case,result)
            self.assertEqual(query('SELECT offer_json,selection_payload,acceptance_payload FROM nexus_family_waitlist_handoffs'),original)
            before=acceptance_state(case)
            self.assertFalse(case.accept()['new'])
            self.assertFalse(case.ingest(self.predecessor.button,'wamid.confirm',button=True)['new'])
            self.assertEqual(acceptance_state(case),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])

    def test_missing_second_delivery_cannot_stage_booking(self):
        with self.case.service_boundary():
            case=self.ready();case.select()
            before=acceptance_state(case)
            with self.assertRaises(PermissionError):case.accept()
            self.assertEqual(acceptance_state(case),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(1,)])

    def test_unknown_predecessor_cannot_restart_or_produce_successor(self):
        with self.case.service_boundary():
            case=self.ready(uncertain=True);before=acceptance_state(case)
            with self.assertRaises(PermissionError):case.ingest('REINICIAR','wamid.waitlist-unknown-restart')
            self.assertEqual(acceptance_state(case),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(1,)])

    def test_late_journal_error_rolls_back_handoff_event_audit_session_and_claim(self):
        with self.case.service_boundary():
            case=self.prepared_acceptance();before=acceptance_state(case)
            original=case.journal.prepare_in_transaction
            def fail_after_real_staging(*args,**kwargs):
                original(*args,**kwargs)
                raise RuntimeError('fixture late failure after real journal/origin staging')
            with patch.object(case.journal,'prepare_in_transaction',side_effect=fail_after_real_staging),self.assertRaises(RuntimeError):case.accept()
            self.assertEqual(acceptance_state(case),before)
            self.assert_staged(case,case.accept())

    def test_lost_commit_ack_recovers_same_accepted_episode_without_recreate(self):
        with self.case.service_boundary():case=self.prepared_acceptance()
        normal=case.connect;lost=[False]
        @contextmanager
        def uncertain_commit():
            with normal() as db:
                yield db
                staged=db.execute("SELECT EXISTS(SELECT 1 FROM nexus_family_calendar_writes WHERE state='staged')").fetchone()[0]
            if staged and not lost[0]:lost[0]=True;raise OSError('fixture lost NXW2 commit ACK')
        case.set_connect(uncertain_commit)
        with case.service_boundary(),self.assertRaises(OSError):case.accept()
        self.assertTrue(lost[0]);case.set_connect(normal)
        before=acceptance_state(case)
        with case.service_boundary():result=case.accept()
        self.assertFalse(result['new']);self.assertEqual(acceptance_state(case),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])
        self.assertEqual(query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='staged'"),[(1,)])
        self.assertEqual(predecessor_history(),self.old)

    def test_competing_acceptances_observe_real_pg_blocking_and_single_winner(self):
        with self.case.service_boundary():
            case=self.prepared_acceptance();first=case.acceptance
            second=case.with_identity(first,'wamid.nxw2-rival-confirm')
            prepared=threading.Event();release=threading.Event();pids={};results={};errors={};lock=threading.Lock()
            normal=case.connect
            def tracked_connect():
                db=normal()
                with lock:pids.setdefault(threading.current_thread().name,[]).append(db.info.backend_pid)
                return db
            case.set_connect(tracked_connect)
            original=case.journal.prepare_in_transaction
            def observe(cur,binding,check):
                result=original(cur,binding,check)
                if threading.current_thread().name=='nxw2-winner':
                    prepared.set()
                    if not release.wait(10):raise AssertionError('Observation failed to release transaction')
                return result
            def attempt(choice):
                try:
                    answer=case.accept(raw=choice)
                    with lock:results[threading.current_thread().name]=answer
                except Exception as error:
                    with lock:errors[threading.current_thread().name]=type(error).__name__
            one=threading.Thread(target=attempt,args=(first,),name='nxw2-winner')
            two=threading.Thread(target=attempt,args=(second,),name='nxw2-rival')
            with patch.object(case.journal,'prepare_in_transaction',side_effect=observe):
                one.start()
                try:
                    self.assertTrue(prepared.wait(5));two.start();blocked=False;deadline=time.monotonic()+5
                    while time.monotonic()<deadline:
                        with lock:winners=list(pids.get('nxw2-winner',()));rivals=list(pids.get('nxw2-rival',()))
                        blocked=any(set(query('SELECT pg_blocking_pids(%s)',(pid,))[0][0]) & set(winners) for pid in rivals)
                        if blocked:break
                        time.sleep(.02)
                    self.assertTrue(blocked,'Real PostgreSQL lock blocking was not observed')
                    self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(1,)])
                finally:
                    release.set();one.join(20)
                    if two.ident is not None:two.join(20)
            self.assertFalse(one.is_alive());self.assertFalse(two.is_alive())
            self.assertIn('nxw2-winner',results);self.assert_staged(case,results['nxw2-winner'])
            self.assertNotIn('_private_staged',results.get('nxw2-rival',{}))
            self.assertTrue(set(pids['nxw2-winner']).isdisjoint(pids['nxw2-rival']))
            if errors:
                self.assertEqual(set(errors),{'nxw2-rival'})
                self.assertIn(errors['nxw2-rival'],{'PermissionError','ProviderUnavailable','SharedCreateRejected'})
            self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])
            self.assertEqual(query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='staged'"),[(1,)])

if __name__=='__main__':unittest.main()
