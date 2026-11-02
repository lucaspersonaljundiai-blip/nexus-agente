"""Prepared real PostgreSQL16.15 confirm->origin->journal acceptance.

No provider CREATE is executed. Only the predecessor CREATE is seeded; predecessor
cancellation uses the existing fake-HTTP worker. Successors MUST be made by the
real signed-ingest/confirmation, provider, admission and journal SQL paths.
No server/CI/bootstrap is launched on import or without the existing explicit ACK.
"""
from contextlib import contextmanager
import hashlib
import importlib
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
MANIFEST=HERE/'booking_episode_runtime_pg_manifest.json'


def verify_sources():
    record=json.loads(MANIFEST.read_text())
    for path,expected in record['required_sha256'].items():
        if hashlib.sha256((ROOT/path).read_bytes()).hexdigest()!=expected:
            raise PermissionError('Runtime PG source mismatch: '+path)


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


def old_history():
    return [query(sql) for sql in (
        "SELECT * FROM nexus_family_pilot_bookings WHERE episode_id='v1:'||repeat('a',64)",
        "SELECT * FROM nexus_family_calendar_writes WHERE booking_id='booking'",
        "SELECT * FROM trinity_test_booking_claim WHERE booking_id='booking'",
        "SELECT * FROM morpheus_changes_v1.bookings WHERE booking='booking'",
        "SELECT * FROM morpheus_changes_v1.operations WHERE booking='booking' ORDER BY operation_id",
        "SELECT * FROM morpheus_changes_v1.applied_events WHERE booking='booking' ORDER BY operation_id",
        "SELECT * FROM nexus_family_cancel_confirmations WHERE booking_id='booking' ORDER BY booking_revision")]


@unittest.skipUnless(os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')==ACK,
                     'explicit existing disposable PostgreSQL16.15 ACK required')
class BookingEpisodeRuntimePG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global acl,base,fixture
        if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!=ACK:
            raise PermissionError('Explicit existing disposable ACK required')
        # Hash checks happen BEFORE importing connection/reset-capable modules.
        verify_sources()
        sys.path[:0]=[str(ROOT/'nexus_integrado'),str(HERE),str(HERE/'fullflow_fixture')]
        # Refuse a cached/import-shadowed v1 tree before any DB acquisition.
        for name in ('family_pilot_pg','family_calendar_provider_pg',
                     'family_calendar_write_pg','pilot_shared_create_authority_pg'):
            module=importlib.import_module('nexus_adaptacao.'+name)
            expected=ROOT/'nexus_integrado/nexus_adaptacao'/ (name+'.py')
            if Path(module.__file__).resolve()!=expected.resolve():
                raise PermissionError('Wrong runtime import tree: '+name)
        acl=importlib.import_module('test_activation_acl_pg')
        base=importlib.import_module('manual_cancel_pg16')
        fixture=importlib.import_module('episode_runtime_fixture')
        with acl.owner() as db:acl.validate(db,acl.OWNER)

    def setUp(self):
        verify_sources();acl.acknowledge();acl.reset()  # unchanged existing fixture
        migrate('nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql')
        self.predecessor=base.Case();self.predecessor.seed()

    def ready(self,*,uncertain=False):
        self.predecessor.confirm()
        self.predecessor.fail=uncertain  # existing late-finalization rollback fixture
        result=self.predecessor.run()
        if uncertain:
            self.assertNotEqual(result.state,'applied')
            self.assertEqual(query('SELECT active,pending IS NOT NULL FROM morpheus_changes_v1.bookings'),[(True,True)])
        else:self.assertEqual(result.state,'applied')
        migrate('nexus_integrado/sql/booking_episode_v2_REVIEW_ONLY.sql')
        self.old=old_history()
        return fixture.RuntimeEpisodeCase(self.predecessor)

    def assert_staged(self,case,result):
        self.assertIn('_private_staged',result)
        b=case.journal_binding(result);i=b.intent
        self.assertIsNotNone(b.episode_id)
        self.assertEqual(query('SELECT episode_id,confirmation_event_digest FROM nexus_family_pilot_bookings WHERE episode_id=%s',(b.episode_id,)),[(b.episode_id,b.source_event_digest)])
        self.assertEqual(query('SELECT state,source_event_digest,booking_id FROM nexus_family_calendar_writes WHERE operation_id=%s',(i.operation_id,)),[('staged',b.source_event_digest,i.booking_id)])
        self.assertEqual(query('SELECT state,confirmation_ref,occupancy_state FROM trinity_test_booking_claim WHERE booking_id=%s',(i.booking_id,)),[('confirmed',b.source_event_digest,'held')])
        self.assertEqual(query('SELECT delivery_state,reply_text,reply_payload FROM nexus_family_pilot_events WHERE event_digest=%s',(b.source_event_digest,)),[('none','',None)])
        self.assertEqual(old_history(),self.old)
        return b

    def test_cancelled_to_successor_real_confirm_origin_journal_and_replay(self):
        case=self.ready()
        with case.service_boundary():
            choice=case.prepare_confirmation(prefix='runtime-successor')
            result=case.confirm(choice);binding=self.assert_staged(case,result)
            before=case.snapshot()
            replay=case.confirm(choice)
            self.assertFalse(replay['new']);self.assertEqual(case.snapshot(),before)
            # Old authenticated cancellation confirmation is deduplicated, never
            # retargeted to the newly staged source/operation.
            old=case.ingest(self.predecessor.button,'wamid.confirm',button=True)
            self.assertFalse(old['new']);self.assertEqual(case.snapshot(),before)
            self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])

    def race(self,case,first,second):
        prepared=threading.Event();release=threading.Event();pids={};results={};errors={};lock=threading.Lock()
        original_connect=case.connect
        def tracked_connect():
            db=original_connect()
            with lock:pids.setdefault(threading.current_thread().name,[]).append(db.info.backend_pid)
            return db
        case.set_connect(tracked_connect)
        original=case.journal.prepare_in_transaction
        def observed(cur,binding,check):
            # Instrument AFTER the real origin+journal writes, retaining the
            # actual outer transaction/common lock. Never replace admission.
            result=original(cur,binding,check)
            if threading.current_thread().name=='episode-winner':
                prepared.set()
                if not release.wait(10):raise AssertionError('Observer did not release transaction')
            return result
        def attempt(choice):
            try:
                answer=case.confirm(choice)
                with lock:results[threading.current_thread().name]=answer
            except Exception as error:
                with lock:errors[threading.current_thread().name]=type(error).__name__
        one=threading.Thread(target=attempt,args=(first,),name='episode-winner')
        two=threading.Thread(target=attempt,args=(second,),name='episode-rival')
        blocked=False
        with patch.object(case.journal,'prepare_in_transaction',side_effect=observed):
            one.start()
            try:
                self.assertTrue(prepared.wait(5));two.start()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    with lock:winners=list(pids.get('episode-winner',()));rivals=list(pids.get('episode-rival',()))
                    blocked=any(set(query('SELECT pg_blocking_pids(%s)',(pid,))[0][0]) & set(winners) for pid in rivals)
                    if blocked:break
                    time.sleep(.02)
                self.assertTrue(blocked,'Actual PG shared-lock blocking was not observed')
                self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(1,)])
            finally:
                release.set();one.join(20)
                if two.ident is not None:two.join(20)
        self.assertFalse(one.is_alive());self.assertFalse(two.is_alive())
        self.assertIn('episode-winner',results)
        self.assert_staged(case,results['episode-winner'])
        self.assertTrue(set(pids['episode-winner']).isdisjoint(pids['episode-rival']))
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])
        self.assertEqual(query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='staged'"),[(1,)])
        self.assertNotIn('_private_staged',results.get('episode-rival',{}))
        if errors:
            self.assertEqual(set(errors),{'episode-rival'})
            self.assertIn(errors['episode-rival'],('CalendarJournalRejected','ProviderUnavailable','SharedCreateRejected'))
        return results,errors

    def test_same_patient_competing_events_have_one_winner(self):
        case=self.ready()
        with case.service_boundary():
            first=case.prepare_confirmation(prefix='patient-race')
            second=case.with_identity(first,'wamid.patient-rival-confirm')
            results,errors=self.race(case,first,second)
            self.assertFalse(errors)

    def test_different_patients_overlapping_slot_aliases_have_one_winner(self):
        case=self.ready()
        with case.service_boundary():
            first=case.prepare_confirmation(slot='episode-slot-a',prefix='alias-first')
            second=case.prepare_confirmation(sender='5511888888888',slot='episode-slot-b',prefix='alias-second')
            self.race(case,first,second)
            # Different source slots, same buffered resource interval. Slot-only
            # uniqueness cannot be the reason for rejecting this rival.
            self.assertNotEqual(first.slot,second.slot)

    def test_uncertain_predecessor_cannot_restart_or_create_successor(self):
        case=self.ready(uncertain=True)
        before=case.snapshot()
        with case.service_boundary(),self.assertRaises(PermissionError):
            case.ingest('REINICIAR','wamid.unknown-restart')
        self.assertEqual(case.snapshot(),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(1,)])

    def test_late_ingest_commit_ack_lost_recovers_same_operation_without_new_source(self):
        case=self.ready()
        with case.service_boundary():choice=case.prepare_confirmation(prefix='lost-ack')
        normal=case.connect;lost=[False]
        @contextmanager
        def uncertain():
            with normal() as db:
                yield db
                staged=db.execute("SELECT EXISTS(SELECT 1 FROM nexus_family_calendar_writes WHERE state='staged')").fetchone()[0]
            if staged and not lost[0]:lost[0]=True;raise OSError('synthetic ingest commit ACK lost')
        case.set_connect(uncertain)
        with case.service_boundary(),self.assertRaises(OSError):case.confirm(choice)
        self.assertTrue(lost[0]);before=case.snapshot()
        case.set_connect(normal)
        with case.service_boundary():result=case.confirm(choice)
        self.assertFalse(result['new']);self.assertEqual(case.snapshot(),before)
        self.assertEqual(query('SELECT count(*) FROM nexus_family_pilot_bookings'),[(2,)])
        self.assertEqual(query("SELECT count(*) FROM nexus_family_calendar_writes WHERE state='staged'"),[(1,)])
        self.assertEqual(old_history(),self.old)

if __name__=='__main__':unittest.main()
