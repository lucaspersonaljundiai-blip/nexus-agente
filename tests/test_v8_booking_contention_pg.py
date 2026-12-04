"""Real disposable PostgreSQL concurrency tests of the production V6/V8 booking primitives.

No remote provider is contacted. A fake Google adapter counts external writes.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Lock
from uuid import uuid4

from scripts.v6_independent_booking import Outcome, Request, execute
from scripts.v6_independent_gate import V6WriteGate
from scripts.v6_pg_ledger import V6PgStore
from scripts.v8_native_calendar_transport import NativeCalendarLock

DSN = os.environ.get('NEXUS_TEST_PG_DSN')


@unittest.skipUnless(DSN, 'NEXUS_TEST_PG_DSN required')
class BookingContentionPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.connect = lambda: psycopg.connect(DSN, connect_timeout=5,
            options='-c statement_timeout=30000 -c lock_timeout=20000')
        self.run_id = 'nia-v6-audit-' + uuid4().hex
        self.clinic = 'clinic-audit'
        self.calendar = 'audit-' + uuid4().hex + '@example.invalid'
        self.now = datetime.now(timezone.utc)
        self.opens = self.now - timedelta(minutes=1)
        self.closes = self.now + timedelta(minutes=30)
        self.authority = self.closes + timedelta(minutes=1)
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT current_database()').fetchone(), ('v7_disposable',))
            conn.execute("INSERT INTO nexus_v6_test.runs (run_id,clinic_id,calendar_id,opens_at,closes_at,"
                         "authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) "
                         "VALUES(%s,%s,%s,%s,%s,%s,'RUNNING',true,true,true)",
                         (self.run_id,self.clinic,self.calendar,self.opens,self.closes,self.authority))

    def tearDown(self):
        with self.connect() as conn:
            for table in ('bookings', 'leases', 'runs'):
                conn.execute('DELETE FROM nexus_v6_test.' + table + ' WHERE run_id=%s', (self.run_id,))

    def ledger(self, connect=None):
        return V6PgStore(connect or self.connect, run_id=self.run_id, clinic_id=self.clinic,
                         calendar_id=self.calendar)

    def request(self, i):
        return Request(self.run_id, self.clinic, 'audit-op-%s' % i, 'same-slot')

    def gate(self):
        return V6WriteGate(datetime.now(timezone.utc), self.opens, self.closes, self.authority,
                           self.run_id, self.calendar, 'nexus_v6_test', True, True, True, True)

    def test_50_independent_booking_claims_one_winner(self):
        barrier, lock, pids = Barrier(50, timeout=60), Lock(), set()
        def attempt(i):
            conn = self.connect()
            try:
                with lock:
                    pids.add(conn.info.backend_pid)
                barrier.wait()
                return self.ledger(lambda: conn).claim_once(self.request(i))
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(attempt, range(50)))
        self.assertEqual(len(pids), 50)
        self.assertEqual(results.count('CLAIMED'), 1)
        self.assertEqual(results.count('CONFLICT'), 49)
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM nexus_v6_test.bookings WHERE run_id=%s',
                                          (self.run_id,)).fetchone(), (1,))
        print('V8_BOOKING_CLAIM connections=50 claimed=1 conflicts=49')

    def test_50_concurrent_bookings_only_one_provider_write(self):
        barrier, lock, pids = Barrier(50, timeout=60), Lock(), set()
        writes = []
        class Google:
            def lookup_operation(self, req):
                return ('ABSENT_VERIFIED', None)
            def create_once(self, req, lease):
                with lock:
                    writes.append(req.operation_ref)
                return 'audit-event'
            def verify_operation(self, req, event):
                return event == 'audit-event'
        def attempt(i):
            first = True
            def connect():
                nonlocal first
                conn = self.connect()
                if first:
                    first = False
                    try:
                        with lock:
                            pids.add(conn.info.backend_pid)
                        barrier.wait()
                    except BaseException:
                        conn.close()
                        raise
                return conn
            return execute(self.request(i), self.gate(), admission=self.ledger(),
                           ledger=self.ledger(connect), calendar=Google())
        with ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(attempt, range(50)))
        self.assertEqual(len(pids), 50)
        self.assertEqual(results.count(Outcome.CONFIRMED), 1)
        self.assertEqual(results.count(Outcome.PENDING), 49)
        self.assertEqual(len(writes), 1)
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT state,count(*) FROM nexus_v6_test.bookings '
                                          'WHERE run_id=%s GROUP BY state', (self.run_id,)).fetchall(),
                             [('CONFIRMED', 1)])
        print('V8_BOOKING_PROVIDER connections=50 confirmed=1 writes=1 losers=49')

    def test_unknown_provider_effect_survives_restart_without_second_write(self):
        writes = []
        class TimeoutGoogle:
            def lookup_operation(self, req):
                return ('ABSENT_VERIFIED', None)
            def create_once(self, req, lease):
                writes.append(req.operation_ref)
                raise TimeoutError('synthetic timeout after possible remote create')
            def verify_operation(self, req, event):
                return False
        req = self.request(0)
        for attempt in (req, req, self.request(1)):
            self.assertEqual(execute(attempt, self.gate(), admission=self.ledger(),
                                     ledger=self.ledger(), calendar=TimeoutGoogle()), Outcome.PENDING)
        self.assertEqual(writes, [req.operation_ref])
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT state FROM nexus_v6_test.bookings WHERE run_id=%s',
                                          (self.run_id,)).fetchall(), [('WRITE_ATTEMPTED',)])

    def test_calendar_lock_excludes_50_connections_across_professionals(self):
        started, attempted, mutex, pids = Barrier(50, timeout=60), Barrier(50, timeout=60), Lock(), set()
        def attempt(i):
            def connect():
                conn = self.connect()
                try:
                    with mutex:
                        pids.add(conn.info.backend_pid)
                    started.wait()
                except BaseException:
                    conn.close()
                    raise
                return conn
            resource = NativeCalendarLock(connect, enabled=True, authority=lambda: True)
            binding = dict(clinic_id=self.clinic, calendar_id=self.calendar,
                           professional_id='professional-%d' % i, unit_id='unit-%d' % i)
            with resource(binding) as acquired:
                attempted.wait()  # winner holds its lock until ALL other contenders attempted
                return acquired
        with ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(attempt, range(50)))
        self.assertEqual(len(pids), 50)
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 49)
        print('V8_CALENDAR_LOCK connections=50 winners=1 blocked=49')

    def test_real_candidate_timeout_readback_matches_only_original_event(self):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
            CalendarWriteCandidate, WriteIntent, TestCalendarGrant, HttpResponse)
        from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
        req = self.request(0)
        intent = WriteIntent(self.clinic,self.calendar,'professional-audit','unit-audit',
                             req.run_id+':'+req.operation_ref,req.operation_ref,'create',
                             self.now+timedelta(hours=1),self.now+timedelta(hours=1,minutes=30))
        grant = TestCalendarGrant(self.clinic,self.calendar,'professional-audit','unit-audit',
                                  self.authority,'synthetic-test-credential-'+'x'*32,WRITE_SCOPES,True)
        ledger = self.ledger()
        self.assertEqual(ledger.claim_once(req),'CLAIMED')
        self.assertTrue(ledger.mark_write_attempt_once(req))
        writes, remote = [], {}
        available = [False]
        def transport(request):
            if request.method == 'POST':
                writes.append(request.body['id'])
                remote.update(request.body,etag='"audit"')
                raise TimeoutError('synthetic response lost after remote create')
            if request.method == 'GET':
                return HttpResponse(200,dict(remote)) if available[0] else HttpResponse(404)
            raise AssertionError('unexpected mutation')
        candidate = CalendarWriteCandidate(grant,transport=transport,clock=lambda:datetime.now(timezone.utc),
                                           prewrite_check=lambda value:value==intent)
        self.assertEqual(candidate.attempt(intent).state,'unknown')
        self.assertEqual(writes,[intent.event_id])
        # 404 alone must never release a slot after an ambiguous POST.
        self.assertEqual(candidate.reconcile(intent).state,'unknown')
        self.assertEqual(self.ledger().claim_once(self.request(1)),'CONFLICT')
        available[0] = True
        observed = candidate.reconcile(intent)
        self.assertEqual((observed.state,observed.event_id),('applied',intent.event_id))
        self.assertTrue(self.ledger().confirm_once(req,observed.event_id))
        self.assertEqual(writes,[intent.event_id])
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT state,event_id FROM nexus_v6_test.bookings WHERE run_id=%s',
                                          (self.run_id,)).fetchone(),('CONFIRMED',intent.event_id))
        print('V8_CALENDAR_TIMEOUT readback_404=held readback_200=confirmed writes=1')

    def test_real_candidate_409_requires_exact_owner_and_intent(self):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
            CalendarWriteCandidate, WriteIntent, TestCalendarGrant, HttpResponse)
        from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
        req = self.request(0)
        intent = WriteIntent(self.clinic,self.calendar,'professional-audit','unit-audit',
                             req.run_id+':'+req.operation_ref,req.operation_ref,'create',
                             self.now+timedelta(hours=1),self.now+timedelta(hours=1,minutes=30))
        grant = TestCalendarGrant(self.clinic,self.calendar,'professional-audit','unit-audit',
                                  self.authority,'synthetic-test-credential-'+'x'*32,WRITE_SCOPES,True)
        ledger = self.ledger()
        self.assertEqual(ledger.claim_once(req),'CLAIMED')
        self.assertTrue(ledger.mark_write_attempt_once(req))
        remote = {}
        writes = []
        def transport(request):
            if request.method=='POST':
                writes.append(request.body['id'])
                remote.update(request.body,etag='"audit"')
                return HttpResponse(409)
            if request.method=='GET':
                return HttpResponse(200,dict(remote)) if remote else HttpResponse(404)
            raise AssertionError('unexpected mutation')
        candidate = CalendarWriteCandidate(grant,transport=transport,clock=lambda:datetime.now(timezone.utc),
                                           prewrite_check=lambda value:value==intent)
        observed = candidate.attempt(intent)
        self.assertEqual((observed.state,observed.event_id),('applied',intent.event_id))
        self.assertTrue(ledger.confirm_once(req,observed.event_id))
        remote['extendedProperties']={'private':{'nexusOwner':'foreign','nexusIntent':intent.fingerprint}}
        self.assertEqual(candidate.reconcile(intent).state,'conflict')
        self.assertEqual(writes,[intent.event_id])

    def test_cross_operation_calendar_lock_30_independent_backends(self):
        # Exercises the production common lock used by CREATE and native
        # CANCEL/RESCHEDULE, not the full provider cancellation workflow.
        start, attempted, mutex, pids = Barrier(30,timeout=60),Barrier(30,timeout=60),Lock(),set()
        def contender(i):
            def connect():
                conn=self.connect()
                try:
                    with mutex:
                        pids.add(conn.info.backend_pid)
                    start.wait()
                except BaseException:
                    conn.close()
                    raise
                return conn
            lock=NativeCalendarLock(connect,enabled=True,authority=lambda:True)
            binding=dict(clinic_id=self.clinic,calendar_id=self.calendar,
                         professional_id='professional-audit',unit_id='unit-audit')
            with lock(binding) as acquired:
                attempted.wait()
                return ('CREATE' if i%2==0 else 'CANCEL',acquired)
        with ThreadPoolExecutor(max_workers=30) as pool:
            results=list(pool.map(contender,range(30)))
        self.assertEqual(len(pids),30)
        self.assertEqual(sum(1 for _, acquired in results if acquired),1)
        self.assertEqual({kind for kind,_ in results},{'CREATE','CANCEL'})
        print('V8_CROSS_LOCK connections=30 create=15 cancel=15 acquired=1')
