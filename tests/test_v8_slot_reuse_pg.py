"""Verified cancel and slot reuse on disposable PostgreSQL, with synthetic Google.

The original native change fixture supplies signed patient confirmation.
No provider network call or production migration is performed.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier,Lock

from scripts.v6_independent_booking import Request
from scripts.v6_pg_ledger import V6PgStore
from scripts.v8_booking_changes import write_intent
from tests import test_v8_booking_change_pg as base


class SlotReusePgTests(base.BookingChangePgTests):
    def original_ledger(self):
        o=self.origin
        at=self.now()
        self.sql("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,"
                 "authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) "
                 "VALUES(%s,%s,%s,%s,%s,%s,'CLOSED',false,true,true)",
                 (o.run_id,o.clinic_id,o.calendar_id,at-timedelta(minutes=5),at-timedelta(minutes=1),at))
        self.sql("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) "
                 "VALUES(%s,%s,%s,%s,%s,'CONFIRMED',%s)",
                 (o.run_id,o.clinic_id,o.calendar_id,o.operation_ref,o.slot_id,o.event_id))
        self.replacement='nia-v6-audit-replacement'
        self.sql("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,"
                 "authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) "
                 "VALUES(%s,%s,%s,%s,%s,%s,'RUNNING',true,true,true)",
                 (self.replacement,o.clinic_id,o.calendar_id,at-timedelta(seconds=30),at+timedelta(minutes=20),at+timedelta(minutes=21)))

    def request(self,index):
        return Request(self.replacement,self.origin.clinic_id,'replacement-%s'%index,self.origin.slot_id)

    def ledger(self,connect=None):
        return V6PgStore(connect or self.connect,run_id=self.replacement,clinic_id=self.origin.clinic_id,
                         calendar_id=self.origin.calendar_id)

    def test_verified_cancellation_releases_once_then_30_real_claims_have_one_winner(self):
        self.original_ledger()
        self.assertEqual(self.ledger().claim_once(self.request('before')),'CONFLICT')
        # An owner-side direct UPDATE without a verified cancellation cannot
        # bypass the occupancy fence.
        with self.assertRaises(self.psycopg.Error):
            self.sql("UPDATE nexus_v6_test.bookings SET released_at=clock_timestamp(),release_change_id='forged' WHERE run_id=%s",
                     (self.origin.run_id,))
        operation=self.ready()
        intent=write_intent(operation)
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'APPLIED'})
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'APPLIED'})
        self.assertEqual(self.calendar.calls,1)
        self.assertEqual(self.sql("SELECT state,event_id,released_at IS NOT NULL,release_change_id FROM nexus_v6_test.bookings WHERE run_id=%s",
                                  (self.origin.run_id,)),[('CONFIRMED',self.origin.event_id,True,intent.change_id)])
        self.assertEqual(self.sql("SELECT event_kind FROM nexus_v7_test.v8_change_events WHERE change_id=%s AND event_ref='slot-release'",
                                  (intent.change_id,)),[('SLOT_FREED',)])
        self.assertEqual(self.source_rows(),self.original)
        self.assertIsNotNone(self.load_origin(self.origin.session_id))
        barrier,mutex,pids=Barrier(30,timeout=60),Lock(),set()
        def attempt(i):
            conn=self.connect()
            try:
                with mutex:
                    pids.add(conn.info.backend_pid)
                barrier.wait()
                return self.ledger(lambda:conn).claim_once(self.request(i))
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=30) as pool:
            results=list(pool.map(attempt,range(30)))
        self.assertEqual(len(pids),30)
        self.assertEqual(results.count('CLAIMED'),1)
        self.assertEqual(results.count('CONFLICT'),29)
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s AND slot_id=%s AND released_at IS NULL",
                                  (self.origin.clinic_id,self.origin.calendar_id,self.origin.slot_id)),[(1,)])
        # A legitimate slot reuse creates two historical rows for the same
        # slot. An old unconditional UNIQUE constraint cannot represent it.
        # Reapply the forward migration twice and compare the complete rows
        # and the original receipt history without changing provider state.
        from pathlib import Path
        from scripts.v8_apply_multi_unrouted import require_native_slot_release
        scope=(self.origin.clinic_id,self.origin.calendar_id,self.origin.slot_id)
        rows_sql=("SELECT row_to_json(b)::text FROM nexus_v6_test.bookings b "
                  "WHERE clinic_id=%s AND calendar_id=%s AND slot_id=%s "
                  "ORDER BY run_id,operation_ref")
        before=self.sql(rows_sql,scope)
        self.assertEqual(len(before),2)
        self.assertEqual(self.sql(
            "SELECT count(*) FROM (SELECT clinic_id,calendar_id,slot_id "
            "FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s AND slot_id=%s "
            "GROUP BY clinic_id,calendar_id,slot_id HAVING count(*)>1) h",scope),[(1,)])
        migration=(Path(__file__).resolve().parents[1]/'migrations/v8_booking_changes.sql').read_text()
        from contextlib import closing
        for _ in range(2):
            with closing(self.connect()) as conn:
                conn.autocommit=True
                self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
                conn.execute(migration)
            require_native_slot_release(self.connect)
            self.assertEqual(self.sql(rows_sql,scope),before)
            self.assertEqual(self.source_rows(),self.original)
            self.assertEqual(self.calendar.calls,1)
        print('V8_MIGRATION_REAPPLY history=2 occupying=1 reapply=2 old_unique_incompatible=1')
        print('V8_SLOT_REUSE cancellation=verified historical=preserved events=1 connections=30 claimed=1 conflicts=29')

    def test_uncertain_cancellation_does_not_release_or_publish_freed_slot(self):
        self.original_ledger()
        self.calendar.uncertain=True
        intent=write_intent(self.ready())
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'UNKNOWN'})
        self.assertEqual(self.ledger().claim_once(self.request(1)),'CONFLICT')
        self.assertEqual(self.sql("SELECT released_at,release_change_id FROM nexus_v6_test.bookings WHERE run_id=%s",
                                  (self.origin.run_id,)),[(None,None)])
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v7_test.v8_change_events WHERE event_kind='SLOT_FREED'"),[(0,)])
        print('V8_SLOT_REUSE uncertain_cancel=held events=0')

    def test_native_slot_startup_requires_occupancy_index_and_active_release_triggers(self):
        from scripts.v8_apply_multi_unrouted import require_native_slot_release
        require_native_slot_release(self.connect)
        self.sql('ALTER TABLE nexus_v7_test.v8_booking_current DISABLE TRIGGER v8_publish_slot_release')
        try:
            with self.assertRaises(SystemExit) as raised:
                require_native_slot_release(self.connect)
            self.assertEqual(raised.exception.code,1)
        finally:
            self.sql('ALTER TABLE nexus_v7_test.v8_booking_current ENABLE TRIGGER v8_publish_slot_release')
        self.sql('DROP INDEX nexus_v6_test.v8_one_occupying_slot')
        try:
            with self.assertRaises(SystemExit):
                require_native_slot_release(self.connect)
        finally:
            self.sql('CREATE UNIQUE INDEX v8_one_occupying_slot ON nexus_v6_test.bookings(clinic_id,calendar_id,slot_id) WHERE released_at IS NULL')
        require_native_slot_release(self.connect)


    def _mixed_cancel_and_claims(self,uncertain):
        from threading import Event
        from unittest.mock import patch
        from scripts.v8_native_calendar_transport import NativeCalendarLock
        self.original_ledger()
        intent=write_intent(self.ready())
        self.calendar.uncertain=uncertain
        entered,release=Event(),Event()
        binding={k:getattr(self.origin,k) for k in ('clinic_id','calendar_id','professional_id','unit_id')}
        resource=NativeCalendarLock(self.connect,enabled=True,authority=lambda:True)
        real=self.calendar.execute_change
        def paused(origin,intent,*,admission):
            with resource(binding) as acquired:
                self.assertTrue(acquired)
                self.assertTrue(admission(intent))
                entered.set()
                self.assertTrue(release.wait(30))
                return real(origin,intent,admission=admission)
        barrier=Barrier(12,timeout=30)
        mutex,pids=Lock(),set()
        def claim(i):
            conn=self.connect()
            try:
                with mutex:
                    pids.add(conn.info.backend_pid)
                barrier.wait()
                return self.ledger(lambda:conn).claim_once(self.request(i))
            finally:
                conn.close()
        with patch.object(self.calendar,'execute_change',side_effect=paused):
            with ThreadPoolExecutor(max_workers=13) as pool:
                cancel=pool.submit(self.coordinator.execute_ready,intent.change_id)
                try:
                    self.assertTrue(entered.wait(10))
                    self.assertEqual(self.changes.snapshot(intent.change_id)['phase'],'ATTEMPTED')
                    with resource(binding) as other:
                        self.assertFalse(other)
                    self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'ATTEMPTED'})
                    results=list(pool.map(claim,range(12)))
                    self.assertEqual(results,['CONFLICT']*12)
                    self.assertEqual(len(pids),12)
                    self.assertEqual(self.sql("SELECT released_at FROM nexus_v6_test.bookings WHERE run_id=%s",
                                              (self.origin.run_id,)),[(None,)])
                finally:
                    release.set()
                self.assertEqual(cancel.result(timeout=30),{'status':'UNKNOWN' if uncertain else 'APPLIED'})
        self.assertEqual(self.calendar.calls,1)
        self.assertEqual(self.ledger().claim_once(self.request('after')),'CONFLICT' if uncertain else 'CLAIMED')
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s AND slot_id=%s AND released_at IS NULL",
                                  (self.origin.clinic_id,self.origin.calendar_id,self.origin.slot_id)),[(1,)])
        self.assertEqual(self.source_rows(),self.original)
        print('V8_MIXED_CANCEL claims=12 conflicts_during=12 cancel_writes=1 after='+('held' if uncertain else 'claimed'))

    def test_simultaneous_cancel_and_twelve_claims_release_only_after_verified_result(self):
        self._mixed_cancel_and_claims(False)

    def test_simultaneous_uncertain_cancel_and_twelve_claims_never_release(self):
        self._mixed_cancel_and_claims(True)
