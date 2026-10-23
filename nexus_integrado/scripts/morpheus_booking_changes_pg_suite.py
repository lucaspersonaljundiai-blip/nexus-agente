"""Real PG, fictitious Calendar. Only the marked private Unix VM is accepted."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import os
import threading
import unittest
from unittest.mock import patch

import psycopg
import test_calendar_write_candidate as calendar
from nexus_adaptacao.calendar_write_candidate import WriteOutcome
from morpheus_booking_changes import ChangeStore,change_booking,SCHEMA_SQL

OPT_IN='morpheus-booking-changes-private-vm-v1'
CASE_COUNT=29


def connect(admin=False):
    root=Path('/data/pg-local-lab')
    if (os.environ.get('NEXUS_MORPHEUS_CHANGES_TESTS')!=OPT_IN or os.geteuid()==0 or
        any(k.startswith('PG') for k in os.environ) or
        (root/'LOCAL_SYNTHETIC_ONLY').read_text().strip()!='nexus-oauth-local-lab-v1' or
        sorted(p.name for p in Path('/sys/class/net').iterdir())!=['lo']):
        raise RuntimeError('Marked private synthetic VM required')
    db=psycopg.connect(host=str(root/'socket'),port=55439,dbname='nexus_oauth_lab',
        user='postgres' if admin else 'nexus_oauth_test_app',connect_timeout=3,
        options='-c statement_timeout=5000 -c lock_timeout=3000',autocommit=False)
    try:
        assert db.execute('SHOW listen_addresses').fetchone()==('',)
        assert 160000<=int(db.execute('SHOW server_version_num').fetchone()[0])<170000
        assert db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s',
                          ('nexus_oauth_test_app',)).fetchone()==(False,)*5
        db.rollback();return db
    except BaseException:
        db.close();raise


class FaultConnection:
    def __init__(self,owner,phase):self.db=connect();self.owner=owner;self.phase=phase
    def __enter__(self):return self
    def __exit__(self,kind,value,tb):
        try:
            if kind:self.db.rollback()
            else:self.db.commit()
        finally:self.db.close()
    def execute(self,*args):return self.db.execute(*args)
    def commit(self):
        if self.owner.before_commit:
            self.owner.before_commit(self.phase)
        if self.owner.fault==(self.phase,'before'):raise OSError('Synthetic commit failure')
        self.db.commit()
        if self.owner.fault==(self.phase,'after'):raise OSError('Synthetic ACK loss')


@unittest.skipUnless(os.environ.get('NEXUS_MORPHEUS_CHANGES_TESTS')==OPT_IN,
                     'Dedicated private VM required; collection is not execution')
class ChangePGTests(unittest.TestCase):
    def setUp(self):
        self.cal=calendar.CalendarCandidateTests();self.cal.setUp();self.addCleanup(self.cal.doCleanups)
        with connect(True) as db:
            assert db.execute("SELECT count(*) FROM pg_namespace WHERE nspname='morpheus_changes_v1'").fetchone()==(0,)
            db.execute(SCHEMA_SQL)
            db.execute('GRANT USAGE ON SCHEMA morpheus_changes_v1 TO nexus_oauth_test_app')
            db.execute('GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA morpheus_changes_v1 TO nexus_oauth_test_app')
            db.execute('REVOKE UPDATE ON morpheus_changes_v1.applied_events FROM nexus_oauth_test_app')
        self.addCleanup(self.cleanup)
        self.fault=None;self.phase='claim';self.before_commit=None
        self.store=ChangeStore(self.connection,'clinic-a',mode='synthetic-only')
        created=self.cal.create();self.seed(self.cal.intent,created.etag)
        self.move=self.cal.move(created.etag)
        self.cancel=self.cal.cancel(created.etag)
        self.cal.provider.calls.clear()
    def cleanup(self):
        with connect(True) as db:db.execute('DROP SCHEMA morpheus_changes_v1 CASCADE')
    def connection(self):return FaultConnection(self,self.phase)
    def seed(self,i,etag):
        with connect(True) as db:
            db.execute('''INSERT INTO morpheus_changes_v1.bookings
                (clinic,booking,calendar,professional,unit,event,starts,ends,etag)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(i.clinic_id,i.booking_id,
                i.calendar_id,i.professional_id,i.unit_id,i.event_id,i.start,i.end,etag))
    def booking(self,booking='booking-a',clinic='clinic-a'):
        with connect(True) as db:
            return db.execute('SELECT starts,ends,etag,active,pending FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s',
                              (clinic,booking)).fetchone()
    def outcome(self,i=None,*,recovery=False,guard=None,transport=None):
        self.phase='claim'
        def provider(req):
            self.phase='finish'
            if req.method!='GET':
                # A second real connection must observe the prior claim.
                self.assertEqual(self.booking()[4],(i or self.move).operation_id)
            return (transport or self.cal.provider)(req)
        return change_booking(i or self.move,self.store,
            self.cal.candidate(guard=guard,transport=provider),recovery=recovery)
    def other(self,key='booking-b',hours=4,clinic='clinic-a'):
        i=replace(self.cal.intent,booking_id=key,operation_id='create-'+key,clinic_id=clinic,
                  start=self.cal.intent.start+timedelta(hours=hours),end=self.cal.intent.end+timedelta(hours=hours))
        self.seed(i,'"b1"');return replace(i,operation='reschedule',operation_id='move-'+key,expected_etag='"b1"')
    def test_01_reschedule_then_cancel_changes_committed_booking(self):
        result=self.outcome();self.assertTrue(result.may_notify)
        row=self.booking();self.assertEqual(row[:2],(self.move.start,self.move.end))
        cancel=replace(self.move,operation='cancel',operation_id='cancel-new',expected_etag=row[2])
        self.assertTrue(self.outcome(cancel).may_notify)
        self.assertFalse(self.booking()[3]);self.assertEqual([r.method for r in self.cal.provider.writes],['PATCH','DELETE'])
    def test_02_four_claims_one_booking_one_provider_write(self):
        barrier=threading.Barrier(4)
        def run(n):
            barrier.wait(timeout=10)
            i=replace(self.move,operation_id='move-'+str(n))
            return change_booking(i,ChangeStore(connect,'clinic-a',mode='synthetic-only'),self.cal.candidate())
        with ThreadPoolExecutor(max_workers=4) as pool:r=list(pool.map(run,range(4)))
        self.assertEqual(sum(x.may_notify for x in r),1);self.assertEqual(len(self.cal.provider.writes),1)
    def test_03_overlapping_target_claims_different_bookings_one_winner(self):
        b=self.other();target=replace(b,start=self.move.start+timedelta(minutes=10),end=self.move.end+timedelta(minutes=10))
        barrier=threading.Barrier(2)
        def run(i):barrier.wait(timeout=10);return ChangeStore(connect,'clinic-a',mode='synthetic-only').claim(i)
        with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(run,[self.move,target]))
        self.assertEqual(sum(r),1)
    def test_04_confirmation_guard_denial_preserves_original(self):
        r=self.outcome(guard=lambda i:False);self.assertFalse(r.may_notify);self.assertEqual(r.state,'rejected')
        self.assertEqual(self.booking()[:2],(self.cal.intent.start,self.cal.intent.end));self.assertIsNone(self.booking()[4]);self.assertFalse(self.cal.provider.writes)
    def test_05_stale_local_version_never_calls_provider(self):
        r=self.outcome(replace(self.move,expected_etag='"stale"'));self.assertEqual(r.state,'conflict');self.assertFalse(self.cal.provider.calls)
    def test_06_cross_clinic_intent_never_calls_provider(self):
        r=self.outcome(replace(self.move,clinic_id='foreign'));self.assertFalse(r.may_notify);self.assertFalse(self.cal.provider.calls)
    def test_07_unknown_holds_old_and_new_intervals_read_only_recovery(self):
        def lost(req):
            result=self.cal.provider(req)
            if req.method=='PATCH' or (req.method=='GET' and self.cal.provider.writes):raise TimeoutError('Synthetic loss')
            return result
        r=self.outcome(transport=lost);self.assertEqual(r.state,'unknown');self.assertFalse(r.may_notify)
        b=self.other()
        for t in (self.cal.intent,self.move):
            self.assertFalse(ChangeStore(connect,'clinic-a',mode='synthetic-only').claim(replace(b,start=t.start,end=t.end)))
        self.store=ChangeStore(self.connection,'clinic-a',mode='synthetic-only')
        self.assertTrue(self.outcome(recovery=True).may_notify);self.assertEqual(len(self.cal.provider.writes),1)
    def test_08_cancel_lost_ack_never_releases_or_retries(self):
        self.cal.provider.fail_after='DELETE'
        self.assertEqual(self.outcome(self.cancel).state,'unknown')
        before=len(self.cal.provider.writes)
        self.assertEqual(self.outcome(self.cancel,recovery=True).state,'unknown')
        self.assertTrue(self.booking()[3]);self.assertIsNotNone(self.booking()[4]);self.assertEqual(len(self.cal.provider.writes),before)
    def test_09_claim_commit_failure_before_write_rolls_back(self):
        self.fault=('claim','before');self.assertFalse(self.outcome().may_notify)
        self.assertIsNone(self.booking()[4]);self.assertFalse(self.cal.provider.calls)
    def test_10_claim_ack_loss_blocks_retry_and_keeps_reservation(self):
        self.fault=('claim','after');self.assertFalse(self.outcome().may_notify)
        self.assertIsNotNone(self.booking()[4]);self.assertFalse(self.cal.provider.calls)
        self.fault=None;self.assertEqual(self.outcome().state,'conflict')
        self.assertEqual(self.outcome(recovery=True).state,'unknown');self.assertIsNotNone(self.booking()[4]);self.assertFalse(self.cal.provider.writes)
    def test_11_final_commit_failure_recovers_without_second_write(self):
        self.fault=('finish','before');r=self.outcome();self.assertFalse(r.may_notify)
        self.assertEqual(self.booking()[:2],(self.cal.intent.start,self.cal.intent.end))
        self.fault=None;self.assertTrue(self.outcome(recovery=True).may_notify);self.assertEqual(len(self.cal.provider.writes),1)
    def test_12_final_ack_loss_never_replays_or_confirms_early(self):
        self.fault=('finish','after');self.assertFalse(self.outcome().may_notify)
        self.assertEqual(self.booking()[:2],(self.move.start,self.move.end))
        self.fault=None;self.assertFalse(self.outcome().may_notify);self.assertFalse(self.outcome(recovery=True).may_notify)
        self.assertEqual(len(self.cal.provider.writes),1)
    def test_13_changed_recovery_payload_does_not_query_provider(self):
        self.assertTrue(self.store.claim(self.move))
        r=self.outcome(replace(self.move,end=self.move.end+timedelta(minutes=5)),recovery=True)
        self.assertFalse(r.may_notify);self.assertFalse(self.cal.provider.calls)
    def test_14_other_clinic_same_booking_and_time_independent(self):
        b=self.other(key='booking-a',hours=0,clinic='clinic-b');b=replace(b,start=self.move.start,end=self.move.end)
        self.assertTrue(self.store.claim(self.move))
        self.assertTrue(ChangeStore(connect,'clinic-b',mode='synthetic-only').claim(b))
    def test_15_provider_version_conflict_keeps_original(self):
        self.cal.provider.events[self.move.event_id]['etag']='"external"'
        r=self.outcome();self.assertEqual(r.state,'conflict');self.assertFalse(r.may_notify)
        self.assertIsNone(self.booking()[4]);self.assertEqual(self.booking()[:2],(self.cal.intent.start,self.cal.intent.end))
    def test_16_cancel_wrong_interval_never_calls_provider(self):
        r=self.outcome(replace(self.cancel,end=self.cancel.end+timedelta(minutes=5)))
        self.assertFalse(r.may_notify);self.assertFalse(self.cal.provider.calls)
    def test_17_wrong_provider_event_cannot_finalize(self):
        wrong=SimpleNamespace(attempt=lambda i:WriteOutcome('applied','fixture','wrong-event','"v9"'))
        r=change_booking(self.move,self.store,wrong);self.assertFalse(r.may_notify)
        self.assertIsNotNone(self.booking()[4]);self.assertEqual(self.booking()[0],self.cal.intent.start)
    def test_18_permissions_and_explicit_mode(self):
        with self.assertRaises(ValueError):ChangeStore(connect,'clinic-a',mode='production')
        with connect() as db:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute('DROP TABLE morpheus_changes_v1.bookings')
            db.rollback()

    def test_19_lost_write_ack_then_mismatch_preserves_both_intervals(self):
        def changed_after_write(req):
            result=self.cal.provider(req)
            if req.method=='PATCH':
                self.cal.provider.events[self.move.event_id]['extendedProperties']['private']['nexusIntent']='foreign-intent'
                raise TimeoutError('Synthetic lost acknowledgement')
            return result
        r=self.outcome(transport=changed_after_write)
        self.assertEqual(r.state,'unknown');self.assertFalse(r.may_notify)
        self.assertIsNotNone(self.booking()[4])
        b=self.other()
        for t in (self.cal.intent,self.move):
            self.assertFalse(ChangeStore(connect,'clinic-a',mode='synthetic-only').claim(replace(b,start=t.start,end=t.end)))
        self.assertEqual(len(self.cal.provider.writes),1)

    def event_rows(self):
        with connect(True) as db:
            return db.execute('''SELECT clinic,operation_id,booking,revision,event,resulting_etag
                FROM morpheus_changes_v1.applied_events ORDER BY clinic,booking,revision''').fetchall()

    def current_event(self, i=None):
        return ChangeStore(connect,'clinic-a',mode='synthetic-only').applied_event(i or self.move)

    def test_20_lost_final_ack_recovers_stable_event_from_fresh_connections(self):
        self.fault=('finish','after')
        self.assertFalse(self.outcome().may_notify)
        calls=len(self.cal.provider.calls)
        with ThreadPoolExecutor(max_workers=4) as pool:
            events=list(pool.map(lambda _:self.current_event(),range(8)))
        self.assertTrue(all(e is not None and e==events[0] for e in events))
        event=events[0]
        self.assertEqual(event.intent,self.move)
        self.assertEqual(event.revision,1)
        self.assertEqual(event.resulting_etag,self.booking()[2])
        self.assertEqual(len(event.event_key),64)
        self.assertEqual(len({e.event_key for e in events}),1)
        self.assertEqual(len(self.event_rows()),1)
        self.assertEqual(len(self.cal.provider.calls),calls)
        self.assertEqual(len(self.cal.provider.writes),1)

    def test_21_cancel_final_ack_loss_retains_recoverable_event(self):
        self.fault=('finish','after')
        self.assertFalse(self.outcome(self.cancel).may_notify)
        event=self.current_event(self.cancel)
        self.assertIsNotNone(event)
        self.assertEqual(event.intent.operation,'cancel')
        self.assertEqual(event.revision,1)
        self.assertIsNone(event.resulting_etag)
        self.assertFalse(self.booking()[3])
        self.fault=None
        self.assertFalse(self.outcome(self.cancel,recovery=True).may_notify)
        self.assertEqual(self.current_event(self.cancel),event)
        self.assertEqual([r.method for r in self.cal.provider.writes],['DELETE'])

    def test_22_outbox_insert_denied_rolls_back_all_then_read_only_recovery(self):
        with connect(True) as db:
            db.execute('REVOKE INSERT ON morpheus_changes_v1.applied_events FROM nexus_oauth_test_app')
        self.assertFalse(self.outcome().may_notify)
        self.assertEqual(self.booking()[:2],(self.cal.intent.start,self.cal.intent.end))
        self.assertEqual(self.booking()[4],self.move.operation_id)
        self.assertIsNone(self.current_event())
        with connect(True) as db:
            self.assertEqual(db.execute('SELECT state FROM morpheus_changes_v1.operations').fetchall(),[('claimed',)])
            self.assertEqual(db.execute('SELECT revision FROM morpheus_changes_v1.bookings').fetchall(),[(0,)])
            db.execute('GRANT INSERT ON morpheus_changes_v1.applied_events TO nexus_oauth_test_app')
        self.assertTrue(self.outcome(recovery=True).may_notify)
        self.assertEqual(self.current_event().revision,1)
        self.assertEqual(len(self.event_rows()),1)
        self.assertEqual(len(self.cal.provider.writes),1)

    def test_23_result_and_event_not_visible_before_final_commit(self):
        seen=[]
        def inspect(phase):
            if phase=='finish':
                seen.append(True)
                self.assertIsNone(self.current_event())
                self.assertFalse(self.event_rows())
                self.assertEqual(self.booking()[:2],(self.cal.intent.start,self.cal.intent.end))
        self.before_commit=inspect
        self.assertTrue(self.outcome().may_notify)
        self.assertEqual(seen,[True])
        self.assertEqual(self.current_event().revision,1)
        self.assertEqual(self.booking()[:2],(self.move.start,self.move.end))

    def test_24_concurrent_finalizers_record_one_event_and_one_revision(self):
        self.assertTrue(self.store.claim(self.move))
        result=self.cal.candidate().attempt(self.move)
        self.assertEqual(result.state,'applied')
        barrier=threading.Barrier(4)
        def finish(_):
            barrier.wait(timeout=10)
            return ChangeStore(connect,'clinic-a',mode='synthetic-only').finish(self.move,result)
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes=list(pool.map(finish,range(4)))
        self.assertEqual(sum(outcomes),1)
        self.assertEqual(len(self.event_rows()),1)
        self.assertEqual(self.current_event().revision,1)
        self.assertEqual(len(self.cal.provider.writes),1)

    def test_25_nonapplied_results_never_create_events(self):
        for n,state in enumerate(('unknown','conflict','rejected')):
            with self.subTest(state=state):
                intent=self.other(key='nonapplied-'+state,hours=4+n*2)
                self.assertTrue(self.store.claim(intent))
                self.assertTrue(self.store.finish(intent,WriteOutcome(state,'fixture',intent.event_id)))
                self.assertIsNone(self.current_event(intent))
        self.assertFalse(self.event_rows())
        self.assertFalse(self.cal.provider.calls)

    def test_26_event_read_requires_exact_intent_and_clinic(self):
        self.assertTrue(self.outcome().may_notify)
        for changed in (replace(self.move,end=self.move.end+timedelta(minutes=5)),
                        replace(self.move,operation_id='unrelated'),
                        replace(self.move,expected_etag='"other"')):
            self.assertIsNone(self.current_event(changed))
        other=ChangeStore(connect,'clinic-b',mode='synthetic-only')
        with self.assertRaises(ValueError):other.applied_event(self.move)
        self.assertIsNone(other.applied_event(replace(self.move,clinic_id='clinic-b')))

    def test_27_newer_cancel_suppresses_old_result_preserves_history(self):
        self.assertTrue(self.outcome().may_notify)
        first=self.current_event()
        cancel=replace(self.move,operation='cancel',operation_id='cancel-new',expected_etag=first.resulting_etag)
        self.assertTrue(self.outcome(cancel).may_notify)
        latest=self.current_event(cancel)
        self.assertEqual(latest.revision,2)
        self.assertNotEqual(latest.event_key,first.event_key)
        self.assertIsNone(self.current_event())
        self.assertEqual([row[3] for row in self.event_rows()],[1,2])

    def test_28_pending_change_suppresses_previous_event_until_rejected(self):
        self.assertTrue(self.outcome().may_notify)
        first=self.current_event()
        cancel=replace(self.move,operation='cancel',operation_id='cancel-new',expected_etag=first.resulting_etag)
        self.assertTrue(self.store.claim(cancel))
        self.assertIsNone(self.current_event())
        self.assertTrue(self.store.finish(cancel,WriteOutcome('unknown','fixture',cancel.event_id)))
        self.assertIsNone(self.current_event())
        self.assertTrue(self.store.finish(cancel,WriteOutcome('rejected','fixture',cancel.event_id)))
        self.assertEqual(self.current_event(),first)
        self.assertIsNone(self.current_event(cancel))
        self.assertEqual(len(self.event_rows()),1)

    def test_29_event_permissions_and_same_ids_in_other_clinic(self):
        self.assertTrue(self.outcome().may_notify)
        first=self.current_event()
        intent=self.other(key='booking-a',hours=0,clinic='clinic-b')
        intent=replace(intent,operation_id=self.move.operation_id,start=self.move.start,end=self.move.end)
        other=ChangeStore(connect,'clinic-b',mode='synthetic-only')
        self.assertTrue(other.claim(intent))
        self.assertTrue(other.finish(intent,WriteOutcome('applied','fixture',intent.event_id,'"b2"')))
        second=other.applied_event(intent)
        self.assertEqual(second.revision,1)
        self.assertNotEqual(first.event_key,second.event_key)
        for sql in ("UPDATE morpheus_changes_v1.applied_events SET resulting_etag=NULL",
                    "DELETE FROM morpheus_changes_v1.applied_events"):
            with connect() as db:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute(sql)
                db.rollback()
        self.assertEqual(self.current_event(),first)
        self.assertEqual(other.applied_event(intent),second)


if __name__=='__main__':unittest.main()
