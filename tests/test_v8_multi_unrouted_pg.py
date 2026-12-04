"""Rehearsal of the first-message mailbox with the REAL restricted receiver role.

The receiver connection runs as nexus_v6_runtime (the production runtime role, with only the grants the
migrations give it); the worker side runs as the database owner. A test that used the owner for the
receiver would hide exactly the production failure this feature fixes.
Needs NEXUS_TEST_PG_DSN (disposable database, migrations applied). Fictitious numbers only.
"""
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.v8_intake_store import CALENDAR, CLINIC, V8IntakeStore
from scripts.v8_multi_ingress import V8MultiIngress
from scripts.v8_multi_unrouted import UnroutedDrain
from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_store import V8SessionStore
from tests.test_v8_multi_ingress_pg import KEY, PHONE, PRO, SECRET, envelope

DSN = os.environ.get('NEXUS_TEST_PG_DSN')
SQL = Path(__file__).resolve().parents[1] / 'migrations' / 'v8_multi_unrouted.sql'


@unittest.skipUnless(DSN, 'NEXUS_TEST_PG_DSN required')
class UnroutedPg(unittest.TestCase):
    def setUp(self):
        os.environ['NEXUS_V8_MULTI_PATIENT'] = 'YES'
        import psycopg
        self.psycopg = psycopg
        with psycopg.connect(DSN, autocommit=True) as c:
            if c.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            c.execute(SQL.read_text())
            c.execute('SET session_replication_role = replica')
            for t in ('v8_attendance_attempt', 'v8_attendance_review', 'v8_multi_unrouted_done', 'v8_multi_unrouted_inbox', 'v8_intake_inbox', 'v8_intake_events',
                      'v8_intake_outbox', 'v8_intake_states'):
                c.execute('TRUNCATE nexus_v7_test.%s CASCADE' % t)

        def restricted():
            conn = psycopg.connect(DSN)
            conn.execute('SET ROLE nexus_v6_runtime')
            conn.commit()
            return conn
        self.restricted = restricted
        auth = lambda: True
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_id='prof-1', unit_id='unit-1',
                    professional_sender=PRO, phone_id=PHONE)
        # public receiver: restricted role, cannot open attendances
        self.rec = V8MultiIngress(store=V8SessionStore(restricted, current_authority=auth, enabled=True),
            intake_store=V8IntakeStore(restricted, current_authority=auth, enabled=True),
            base_binding=base, app_secret=SECRET, digest_key=KEY)
        # private worker: owner role
        owner = lambda: psycopg.connect(DSN)
        self.ostore = V8SessionStore(owner, current_authority=auth, enabled=True)
        self.ointake = V8IntakeStore(owner, current_authority=auth, enabled=True)
        self.owner_ing = V8MultiIngress(store=self.ostore, intake_store=self.ointake, base_binding=base,
                                        app_secret=SECRET, digest_key=KEY, open_new=True)
        self.now = [datetime.now(timezone.utc)]
        self.drain = lambda cap=50: UnroutedDrain(store=self.ostore, ingress=self.owner_ing, clinic_id=CLINIC,
            phone_id=PHONE, app_secret=SECRET, digest_key=KEY, clock=lambda: datetime.now(timezone.utc),
            daily_cap=cap)

    def tearDown(self):
        os.environ.pop('NEXUS_V8_MULTI_PATIENT', None)

    def d(self, n):
        return sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=n)

    def rows(self, sql, *a):
        with self.psycopg.connect(DSN) as c:
            return c.execute(sql, a).fetchall()

    def test_restricted_role_really_cannot_open_attendances_or_read_the_mailbox(self):
        with self.restricted() as c:
            for sql in ("INSERT INTO nexus_v7_test.v8_intake_states (intake_id) VALUES ('x')",
                        'SELECT 1 FROM nexus_v7_test.v8_multi_unrouted_inbox',
                        "UPDATE nexus_v7_test.v8_multi_unrouted_inbox SET clinic_id='x'",
                        'DELETE FROM nexus_v7_test.v8_multi_unrouted_inbox',
                        'SELECT 1 FROM nexus_v7_test.v8_multi_unrouted_done'):
                with self.assertRaises(self.psycopg.errors.InsufficientPrivilege, msg=sql):
                    c.execute(sql)
                c.rollback()

    def test_new_number_is_queued_by_the_restricted_receiver_then_opened_by_the_worker(self):
        a = '5511933330101'
        raw, sig = envelope(a, 'wamid.un1')
        self.assertEqual(self.rec.receive(raw, sig), 'ENQUEUED')
        self.assertIsNone(self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
                                                         sender_digest=self.d(a)))
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(1,)])
        self.assertEqual(self.drain().drain(), 1)
        iid = self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR, sender_digest=self.d(a))
        self.assertIsNotNone(iid)
        self.assertEqual(self.rows('SELECT outcome,intake_id FROM nexus_v7_test.v8_multi_unrouted_done'),
                         [('OPENED', iid)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s', iid),
                         [(1,)])
        # once the attendance exists, the restricted receiver routes the next message by itself
        raw2, sig2 = envelope(a, 'wamid.un2', text='segunda')
        self.assertEqual(self.rec.receive(raw2, sig2), 'ENQUEUED')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s', iid),
                         [(2,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(1,)])

    def test_redelivery_is_idempotent(self):
        raw, sig = envelope('5511933330102', 'wamid.un3')
        self.assertEqual(self.rec.receive(raw, sig), 'ENQUEUED')
        self.assertEqual(self.rec.receive(raw, sig), 'ALREADY_ENQUEUED')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(1,)])

    def test_two_messages_queued_before_the_worker_runs_keep_meta_order(self):
        a, now = '5511933330103', datetime.now(timezone.utc)
        later, first = envelope(a, 'wamid.un5', text='depois', now=now - timedelta(seconds=2)), \
            envelope(a, 'wamid.un4', text='antes', now=now - timedelta(seconds=5))
        self.assertEqual(self.rec.receive(*later), 'ENQUEUED')      # arrives first, was sent second
        self.assertEqual(self.rec.receive(*first), 'ENQUEUED')
        self.assertEqual(self.drain().drain(), 2)
        self.assertEqual(self.rows("SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done d "
            "JOIN nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) ORDER BY u.message_at"),
            [('OPENED',), ('ROUTED',)])

    def test_signed_32k_envelope_and_content_collision(self):
        import json
        import hashlib
        import hmac
        raw, sig = envelope('5511933330190', 'wamid.large', text='sim')
        body = json.loads(raw)
        # Extra signed metadata, not an oversized conversational text field.
        body['entry'][0]['changes'][0]['value']['audit_padding'] = ''
        n = 32768 - len(json.dumps(body).encode())
        body['entry'][0]['changes'][0]['value']['audit_padding'] = 'x' * n
        raw = json.dumps(body).encode()
        self.assertEqual(len(raw), 32768)
        sig = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        self.assertEqual(self.rec.receive(raw,sig), 'ENQUEUED')
        self.assertEqual(self.rec.receive(raw,sig), 'ALREADY_ENQUEUED')
        self.assertNotIn(self.rec.receive(*envelope('5511933330190','wamid.large',text='outro')),
                         ('ENQUEUED','ALREADY_ENQUEUED','DROPPED_INVALID'))
        self.assertEqual(self.rec.receive(*envelope('5511933330190','wamid.distinct',text='sim')), 'ENQUEUED')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(2,)])
        self.assertEqual(self.rows('SELECT raw_sha256 FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE octet_length(raw_body)=32768'),
                         [(hashlib.sha256(raw).hexdigest(),)])

    def test_fifty_nine_minute_signed_message_can_open_intake(self):
        a = '5511933330191'
        raw, sig = envelope(a, 'wamid.old-valid', now=datetime.now(timezone.utc)-timedelta(minutes=59))
        self.assertEqual(self.rec.receive(raw,sig), 'ENQUEUED')
        self.assertEqual(self.drain().drain(), 1)
        self.assertEqual(self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done'), [('OPENED',)])

    def test_message_too_old_to_open_an_attendance_is_expired_not_retried(self):
        a = '5511933330104'
        raw, sig = envelope(a, 'wamid.un6', now=datetime.now(timezone.utc) - timedelta(minutes=61))
        self.assertEqual(self.rec.receive(raw, sig), 'ENQUEUED')
        self.assertEqual(self.drain().drain(), 1)
        self.assertEqual(self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done'), [('EXPIRED',)])
        self.assertIsNone(self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
                                                         sender_digest=self.d(a)))
        self.assertEqual(self.drain().drain(), 0)
        self.assertEqual(self.rows('SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery'), [('DEAD_LETTER','EXPIRED')])

    def test_ten_sequential_new_numbers_each_get_their_own_attendance_without_mixing_or_duplicates(self):
        nums = ['55119333302%02d' % i for i in range(10)]
        for i, n in enumerate(nums):
            for j in range(2):
                raw, sig = envelope(n, 'wamid.ten%d_%d' % (i, j), text='msg%d' % j)
                self.assertEqual(self.rec.receive(raw, sig), 'ENQUEUED')
                self.assertEqual(self.rec.receive(raw, sig), 'ALREADY_ENQUEUED')   # Meta retry
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(20,)])
        d = self.drain(cap=10)
        d.batch = 50
        self.assertEqual(d.drain(), 20)
        self.assertEqual(d.drain(), 0)
        self.assertEqual(sorted(r[0] for r in self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done')),
                         ['OPENED'] * 10 + ['ROUTED'] * 10)
        ids = set()
        for n in nums:
            iid = self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR, sender_digest=self.d(n))
            self.assertIsNotNone(iid)
            ids.add(iid)
            self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s', iid),
                             [(2,)])
        self.assertEqual(len(ids), 10)

    def _concurrent_new_senders(self, count):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Lock
        import json

        barrier = Barrier(count, timeout=60)
        pids, pid_lock = set(), Lock()
        nums = ['551193334%04d' % i for i in range(count)]
        def send(pair):
            i, number = pair
            first = True
            def connect():
                nonlocal first
                conn = self.restricted()
                if first:
                    first = False
                    try:
                        with pid_lock:
                            pids.add(conn.info.backend_pid)
                        barrier.wait()
                    except BaseException:
                        conn.close()
                        raise
                return conn
            ingress = V8MultiIngress(
                store=V8SessionStore(connect, current_authority=lambda: True, enabled=True),
                intake_store=V8IntakeStore(connect, current_authority=lambda: True, enabled=True),
                base_binding=dict(self.rec.base), app_secret=SECRET, digest_key=KEY)
            for j in range(2):
                raw, sig = envelope(number, 'wamid.concurrent%d_%d' % (i, j),
                                    text='synthetic-%d-%d' % (i, j))
                self.assertEqual(ingress.receive(raw, sig), 'ENQUEUED')
                self.assertEqual(ingress.receive(raw, sig), 'ALREADY_ENQUEUED')
        with ThreadPoolExecutor(max_workers=count) as pool:
            list(pool.map(send, enumerate(nums)))
        self.assertEqual(len(pids), count)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'), [(2 * count,)])
        drain = self.drain(cap=count)
        drain.batch = 2 * count
        self.assertEqual(drain.drain(), 2 * count)
        self.assertEqual(drain.drain(), 0)
        self.assertEqual(sorted(r[0] for r in self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done')),
                         ['OPENED'] * count + ['ROUTED'] * count)
        ids = set()
        for i, number in enumerate(nums):
            iid = self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
                                                sender_digest=self.d(number))
            self.assertIsNotNone(iid)
            ids.add(iid)
            rows = self.rows('SELECT raw FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s', iid)
            messages = [json.loads(bytes(row[0]))['entry'][0]['changes'][0]['value']['messages'][0]
                        for row in rows]
            self.assertEqual({m['from'] for m in messages}, {number})
            self.assertEqual({m['text']['body'] for m in messages},
                             {'synthetic-%d-0' % i, 'synthetic-%d-1' % i})
            self.assertEqual(len(messages), 2)
        self.assertEqual(len(ids), count)
        print('V8_CONCURRENT_INGRESS patients=%d independent_backends=%d messages=%d' %
              (count, len(pids), 2 * count))

    def test_concurrent_10_independent_receivers(self):
        self._concurrent_new_senders(10)

    def test_concurrent_30_independent_receivers(self):
        self._concurrent_new_senders(30)

    def test_concurrent_50_independent_receivers(self):
        self._concurrent_new_senders(50)

    def test_schema_preflight_rejects_missing_table_and_preserves_receiver_acl(self):
        from scripts.v8_apply_multi_unrouted import require_schema
        require_schema(self.restricted)
        with self.ostore.owner_transaction() as cur:
            cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox RENAME TO v8_multi_unrouted_inbox_x')
        try:
            with self.assertRaises(SystemExit) as result:
                require_schema(self.restricted)
            self.assertEqual(result.exception.code, 1)
        finally:
            with self.ostore.owner_transaction() as cur:
                cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox_x RENAME TO v8_multi_unrouted_inbox')

    def test_actual_worker_process_exits_before_consumption_with_missing_schema(self):
        import subprocess
        import sys
        from scripts.v6_private_pilot_runtime import WORKER
        with self.ostore.owner_transaction() as cur:
            cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox RENAME TO v8_multi_unrouted_inbox_x')
        try:
            source = (
                "import os, psycopg\n"
                "from unittest.mock import patch\n"
                "from scripts import v6_private_pilot_runtime as runtime\n"
                "from scripts import v8_session_worker as worker\n"
                "from scripts import v8_multi_worker as multi\n"
                "def unexpected(*a, **kw): raise AssertionError('WORKER_FACTORY_REACHED')\n"
                "with patch.object(runtime, 'owner_connection', lambda env: psycopg.connect(os.environ['NEXUS_TEST_PG_DSN'])), patch.object(multi, 'build_multi_worker', unexpected):\n"
                "    raise SystemExit(worker.main())\n"
            )
            env = dict(os.environ, RENDER_SERVICE_ID=WORKER, NEXUS_V8_MULTI_PATIENT='YES')
            env.pop('NEXUS_V8_APPLY_MIGRATION', None)
            proc = subprocess.run([sys.executable, '-c', source], env=env, capture_output=True,
                                  text=True, timeout=20)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn('V8_STARTUP_SCHEMA_NOT_READY', proc.stdout)
            self.assertNotIn('WORKER_FACTORY_REACHED', proc.stdout + proc.stderr)
        finally:
            with self.ostore.owner_transaction() as cur:
                cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox_x RENAME TO v8_multi_unrouted_inbox')

    def test_schema_rejects_excessive_receiver_privileges(self):
        from scripts.v8_apply_multi_unrouted import require_schema
        with self.ostore.owner_transaction() as cur:
            cur.execute('GRANT SELECT ON nexus_v7_test.v8_multi_unrouted_inbox TO nexus_v6_runtime')
        try:
            with self.assertRaises(SystemExit) as result:
                require_schema(self.restricted)
            self.assertEqual(result.exception.code, 1)
        finally:
            with self.ostore.owner_transaction() as cur:
                cur.execute('REVOKE SELECT ON nexus_v7_test.v8_multi_unrouted_inbox FROM nexus_v6_runtime')

    def test_daily_cap_limits_new_attendances(self):
        for i, n in enumerate(('5511933330105', '5511933330106')):
            self.assertEqual(self.rec.receive(*envelope(n, 'wamid.cap%d' % i)), 'ENQUEUED')
        self.assertEqual(self.drain(cap=1).drain(), 1)
        self.assertEqual(self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done'), [('OPENED',)])
        self.assertEqual(self.rows('SELECT state,reason,notice_state FROM nexus_v7_test.v8_multi_unrouted_recovery'), [('WAIT_CAPACITY','CAPACITY','PENDING')])
        self.assertEqual(self.drain(cap=1).drain(), 0)

    def test_capacity_notice_attempt_is_durable_and_never_repeated_after_timeout(self):
        from types import SimpleNamespace
        calls = []
        for i,n in enumerate(('5511933330194','5511933330195')):
            self.assertEqual(self.rec.receive(*envelope(n,'wamid.notice%d'%i)), 'ENQUEUED')
        drain = self.drain(cap=1)
        def notify(sender,reason,deadline,guard):
            self.assertTrue(guard())
            self.assertEqual(reason,'CAPACITY')
            self.assertGreater(deadline,datetime.now(timezone.utc))
            self.assertEqual(self.rows('SELECT notice_state FROM nexus_v7_test.v8_multi_unrouted_recovery'), [('ATTEMPTED',)])
            calls.append(sender)
            return SimpleNamespace(state='UNKNOWN')
        drain.notify = notify
        self.assertEqual(drain.drain(),1)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.rows('SELECT notice_state FROM nexus_v7_test.v8_multi_unrouted_recovery'), [('UNKNOWN',)])
        restarted = self.drain(cap=1)
        restarted.notify = notify
        self.assertEqual(restarted.drain(),0)
        self.assertEqual(len(calls),1)

    def test_capacity_wait_retries_after_available_and_recovers_without_discard(self):
        for i,n in enumerate(('5511933330196','5511933330197')):
            self.assertEqual(self.rec.receive(*envelope(n,'wamid.wait%d'%i)), 'ENQUEUED')
        self.assertEqual(self.drain(cap=1).drain(),1)
        with self.ostore.owner_transaction() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET retry_at=clock_timestamp()-interval '1 second'")
        self.assertEqual(self.drain(cap=2).drain(),1)
        self.assertEqual(self.rows('SELECT state FROM nexus_v7_test.v8_multi_unrouted_recovery'), [('RECOVERED',)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'), [(2,)])

    def test_two_drain_workers_cannot_hold_same_clinic_lock(self):
        drain = self.drain()
        self.assertEqual(self.rec.receive(*envelope('5511933330198','wamid.lock')), 'ENQUEUED')
        with self.ostore.leader_lock(drain.lock_id) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(self.drain().drain(),0)
        self.assertEqual(drain.drain(),1)

    def test_cap_survives_a_crash_between_opening_and_recording_the_outcome(self):
        a, b = '5511933330107', '5511933330108'
        for i, n in enumerate((a, b)):
            self.assertEqual(self.rec.receive(*envelope(n, 'wamid.crash%d' % i)), 'ENQUEUED')
        first = self.drain(cap=1)
        real = first._mark
        def boom(*args, **kwargs):
            raise RuntimeError('crash after the attendance was opened')
        first._mark = boom
        with self.assertRaises(RuntimeError):
            first.drain()
        first._mark = real
        self.drain(cap=1).drain()
        outcomes = dict((self.rows('SELECT outcome,count(*) FROM nexus_v7_test.v8_multi_unrouted_done GROUP BY 1')))
        self.assertIsNone(outcomes.get('CAPPED'))
        self.assertEqual(self.rows("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_recovery WHERE state='WAIT_CAPACITY'"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM nexus_v7_test.v8_intake_states "
                                   "WHERE request_ref LIKE 'auto-v8s-%%'")[0][0], 1)

    def test_one_sender_with_many_pending_rows_cannot_fill_the_batch(self):
        a, b = '5511933330109', '5511933330110'
        for i in range(8):
            self.assertEqual(self.rec.receive(*envelope(a, 'wamid.flood%d' % i)), 'ENQUEUED')
        self.assertEqual(self.rec.receive(*envelope(b, 'wamid.other')), 'ENQUEUED')
        d = self.drain()
        d.batch = 3
        pending = d._pending()
        self.assertEqual(len(pending), 3)
        self.assertEqual(len({p[4] for p in pending}), 2)   # the second sender is inside the batch

    def test_missing_table_is_visible_in_the_logs_with_class_and_sqlstate_only(self):
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.ostore.owner_transaction() as cur:
                cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox RENAME TO v8_multi_unrouted_inbox_x')
            try:
                from scripts.v8_multi_worker import MultiWorker
                w = MultiWorker(lister=lambda: [], factory=lambda item: None,
                                clock=lambda: datetime.now(timezone.utc),
                                unrouted=lambda: self.drain().drain())
                w.tick()
            finally:
                with self.ostore.owner_transaction() as cur:
                    cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox_x RENAME TO v8_multi_unrouted_inbox')
        out = buf.getvalue()
        self.assertIn('V8_MULTI_WORKER_UNROUTED_FAILED_', out)
        self.assertIn('42P01', out)
        self.assertNotIn('relation', out)       # never the exception text

    def test_regression_old_behaviour_failed_for_the_restricted_role(self):
        # The production bug: a receiver that opens attendances itself is denied by the real role.
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_id='prof-1', unit_id='unit-1',
                    professional_sender=PRO, phone_id=PHONE)
        auth = lambda: True
        old = V8MultiIngress(store=V8SessionStore(self.restricted, current_authority=auth, enabled=True),
            intake_store=V8IntakeStore(self.restricted, current_authority=auth, enabled=True),
            base_binding=base, app_secret=SECRET, digest_key=KEY, open_new=True)
        self.assertEqual(old.receive(*envelope('5511933330107', 'wamid.old1')), 'NOT_COMMITTED')

    def test_one_senders_refusal_does_not_block_the_other_senders_in_the_same_cycle(self):
        a, b, now = '5511933330108', '5511933330109', datetime.now(timezone.utc)
        self.assertEqual(self.rec.receive(*envelope(a, 'wamid.h1', now=now - timedelta(seconds=9))), 'ENQUEUED')
        self.assertEqual(self.rec.receive(*envelope(a, 'wamid.h2', text='mais uma', now=now - timedelta(seconds=8))),
                         'ENQUEUED')
        self.assertEqual(self.rec.receive(*envelope(b, 'wamid.h3', now=now - timedelta(seconds=1))), 'ENQUEUED')
        real, da = self.owner_ing._open_intake, self.d(a)
        self.owner_ing._open_intake = lambda sender, digest, opened_at: None if digest == da else real(sender, digest, opened_at)
        self.assertEqual(self.drain().drain(), 1)                 # only B is processed; A is held, in order
        self.assertIsNotNone(self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
                                                            sender_digest=self.d(b)))
        self.assertIsNone(self.ointake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR, sender_digest=da))
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'), [(1,)])
        self.owner_ing._open_intake = real                        # the refusal clears: A's two messages go in order
        with self.ostore.owner_transaction() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET retry_at=clock_timestamp()-interval '1 second' WHERE state='WAIT_RETRY'")
        self.assertEqual(self.drain().drain(), 2)
        self.assertEqual(self.rows("SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done d JOIN "
            "nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) WHERE u.sender_digest=%s "
            "ORDER BY u.message_at", da), [('OPENED',), ('ROUTED',)])

    def test_receiver_without_mailbox_support_is_refused(self):
        class Old:
            def snapshot(self, *a): ...
            def enqueue_raw(self, *a, **k): ...
            def latest_for_sender(self, *a, **k): ...
            def prepare_once(self, *a, **k): ...
            def receipt_route(self, *a, **k): ...
        with self.assertRaises(PermissionError):
            V8MultiIngress(store=Old(), intake_store=Old(), app_secret=SECRET, digest_key=KEY,
                base_binding=dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_sender=PRO, phone_id=PHONE))


    def test_connection_terminated_after_ack_recovers_without_message_loss(self):
        from scripts.v8_multi_worker import MultiWorker
        # Real PostgreSQL backend termination, strictly in the disposable CI DB.
        # Acknowledged bytes and receipt are already durable; kill the next
        # worker's connection before it can claim or route any message.
        raw,sig=envelope('5511933330201','wamid.chaos.afterack')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        doomed=self.psycopg.connect(DSN)
        pid=doomed.info.backend_pid
        with self.psycopg.connect(DSN) as ctl:
            self.assertEqual(ctl.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            self.assertEqual(ctl.execute('SELECT pg_terminate_backend(%s)',(pid,)).fetchone(),(True,))
        real=self.ostore.connect
        self.ostore.connect=lambda:doomed
        drain=self.drain()
        mw=MultiWorker(lister=lambda:[],factory=None,clock=None,unrouted=drain.drain)
        try:
            self.assertEqual(mw.tick(),'WAIT_DATABASE_RECONNECT')
            self.assertFalse(mw.halted)
            self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'),[(0,)])
        finally:
            doomed.close()
            self.ostore.connect=real
        self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        # New drain instance represents a fresh worker after the loss.
        self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.drain().drain(),0)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(1,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'),[(1,)])
        print('V8_CHAOS_DB backend_terminated=1 durable_ack=1 recovered=1 duplicates=0')

    def test_uncommitted_insert_is_rolled_back_by_backend_termination(self):
        import hashlib
        from scripts.v8_session_protocol import inspect_incoming
        raw,sig=envelope('5511933330202','wamid.chaos.beforecommit')
        at=datetime.now(timezone.utc)
        event=inspect_incoming(raw,sig,app_secret=SECRET,digest_key=KEY,
                               clinic_id=CLINIC,phone_id=PHONE,sender='5511933330202',now=at)
        doomed=self.restricted()
        try:
            with doomed.cursor() as cur:
                cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_receipts(event_digest,raw_sha256) VALUES(%s,%s)',
                            (event['event_digest'],hashlib.sha256(raw).hexdigest()))
                cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_inbox(event_digest,clinic_id,sender_digest,phone_id,raw_body,signature,message_at) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                            (event['event_digest'],CLINIC,event['sender_digest'],PHONE,raw,sig,event['timestamp']))
            with self.psycopg.connect(DSN) as ctl:
                self.assertEqual(ctl.execute('SELECT current_database()').fetchone(),('v7_disposable',))
                self.assertEqual(ctl.execute('SELECT pg_terminate_backend(%s)',(doomed.info.backend_pid,)).fetchone(),(True,))
            with self.assertRaises(self.psycopg.OperationalError):
                doomed.commit()
        finally:
            doomed.close()
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(0,)])
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(1,)])
        print('V8_CHAOS_DB precommit_rollback=1 redelivery=1 duplicates=0')

    def test_stop_between_messages_leaves_remaining_signed_bytes_for_restart(self):
        import threading
        stop=threading.Event()
        for i,number in enumerate(('5511933330203','5511933330204','5511933330205')):
            self.assertEqual(self.rec.receive(*envelope(number,'wamid.chaos.stop%d'%i)),'ENQUEUED')
        drain=self.drain()
        drain.stop_requested=stop.is_set
        mark=drain._mark
        def mark_and_stop(*args,**kwargs):
            mark(*args,**kwargs)
            stop.set()
        drain._mark=mark_and_stop
        self.assertEqual(drain.drain(),1)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(3,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'),[(1,)])
        self.assertEqual(drain.drain(),0)
        self.assertEqual(self.drain().drain(),2)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(3,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'),[(3,)])
        print('V8_CHAOS_STOP received=3 before_stop=1 after_restart=2 lost=0')

    def test_worker_listing_scope_excludes_foreign_phone_calendar_and_clinic(self):
        from scripts.v8_multi_worker import list_attendances
        self.assertEqual(self.rec.receive(*envelope('5511933330206','wamid.chaos.scope')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        items=list_attendances(self.ostore,scope=scope)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['kind'],'INTAKE')
        for field in scope:
            with self.subTest(field=field):
                foreign=dict(scope,**{field:'foreign-'+scope[field]})
                self.assertEqual(list_attendances(self.ostore,scope=foreign),[])


    def test_retention_prunes_only_verified_redundant_bytes_and_preserves_replay(self):
        from scripts.v8_session_protocol import inspect_incoming
        import hashlib
        sender='5511933330207'
        raw,sig=envelope(sender,'wamid.retention.done')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        pending,psig=envelope('5511933330208','wamid.retention.pending')
        self.assertEqual(self.rec.receive(pending,psig),'ENQUEUED')
        with self.ostore.owner_transaction() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_inbox SET message_at=clock_timestamp()-interval '91 days',created_at=clock_timestamp()-interval '91 days'")
            cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_done SET done_at=clock_timestamp()-interval '91 days'")
        drain=self.drain()
        self.assertEqual(drain.archive_verified_copies(),1)
        self.assertEqual(drain.archive_verified_copies(),0)
        self.assertEqual(self.rows("SELECT raw_body IS NULL,signature IS NULL,archived_at IS NOT NULL FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",self.d(sender)),
                         [(True,True,True)])
        self.assertEqual(self.rows("SELECT raw_sha256 FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",self.d(sender)),[(hashlib.sha256(raw).hexdigest(),)])
        self.assertEqual(self.rows("SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox"),[(raw,sig)])
        self.assertEqual(self.rows("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_receipts"),[(2,)])
        self.assertEqual(self.rows("SELECT raw_body,signature FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE archived_at IS NULL"),[(pending,psig)])
        event=inspect_incoming(raw,sig,app_secret=SECRET,digest_key=KEY,clinic_id=CLINIC,
                               phone_id=PHONE,sender=sender,now=datetime.now(timezone.utc))
        self.assertEqual(self.rec.intake.enqueue_unrouted(clinic_id=CLINIC,sender_digest=self.d(sender),
            phone_id=PHONE,raw=raw,signature=sig,event_digest=event['event_digest'],message_at=event['timestamp'])['status'],'ALREADY_ENQUEUED')
        print('V8_RETENTION raw_duplicate_pruned=1 signed_origin_retained=1 pending_preserved=1 replay_deduped=1')

    def test_restricted_role_cannot_forge_archived_envelope(self):
        with self.restricted() as conn:
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                conn.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_inbox(event_digest,clinic_id,sender_digest,phone_id,raw_sha256,message_at,archived_at) VALUES(%s,%s,%s,%s,%s,clock_timestamp(),clock_timestamp())",('a'*64,CLINIC,'b'*64,PHONE,'c'*64))
            conn.rollback()


    def test_persistent_routing_backoff_then_dead_letter_preserves_signed_envelope(self):
        raw,sig=envelope('5511933330210','wamid.dlq.retry')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        self.owner_ing._open_intake=lambda *args:None
        for count in (1,2,3):
            self.assertEqual(self.drain().drain(),1 if count==3 else 0)
            state='DEAD_LETTER' if count==3 else 'WAIT_RETRY'
            self.assertEqual(self.rows('SELECT state,reason,attempt_count FROM nexus_v7_test.v8_multi_unrouted_recovery'),
                             [(state,'ROUTING_FAILED',count)])
            self.assertEqual(self.rows('SELECT raw_body,signature FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(raw,sig)])
            if count<3:
                self.assertEqual(self.drain().drain(),0)
                self.assertEqual(self.rows('SELECT attempt_count FROM nexus_v7_test.v8_multi_unrouted_recovery'),[(count,)])
                with self.ostore.owner_transaction() as cur:
                    cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET retry_at=clock_timestamp()-interval '1 second'")
        self.assertEqual(self.drain().drain(),0)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(0,)])
        self.assertEqual(self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done'),[('DENIED',)])
        print('V8_DLQ routing_attempts=3 persisted=1 auto_replay=0')

    def test_unknown_intake_commit_is_held_without_automatic_retry(self):
        raw,sig=envelope('5511933330211','wamid.dlq.unknown')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        calls=[]
        def uncertain(*args,**kwargs):
            calls.append(True)
            return {'status':'COMMIT_UNKNOWN_NO_RETRY'}
        self.ointake.prepare_once=uncertain
        self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.drain().drain(),0)
        self.assertEqual(calls,[True])
        self.assertEqual(self.rows('SELECT state,reason,attempt_count FROM nexus_v7_test.v8_multi_unrouted_recovery'),
                         [('DEAD_LETTER','ROUTING_UNKNOWN',1)])
        self.assertEqual(self.rows('SELECT raw_body,signature FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(raw,sig)])

    def test_legacy_capped_outcome_is_recovered_into_dlq_without_reopening(self):
        raw,sig=envelope('5511933330212','wamid.dlq.legacy')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        with self.ostore.owner_transaction() as cur:
            cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) SELECT event_digest,'CAPPED' FROM nexus_v7_test.v8_multi_unrouted_inbox")
        with self.psycopg.connect(DSN,autocommit=True) as conn:
            self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            conn.execute(SQL.read_text())
        self.assertEqual(self.rows('SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery'),[('DEAD_LETTER','CAPACITY')])
        self.assertEqual(self.rows('SELECT raw_body,signature FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(raw,sig)])
        self.assertEqual(self.drain().drain(),0)


    def test_startup_gate_rejects_disabled_fingerprint_and_old_payload_constraint(self):
        from scripts.v8_apply_multi_unrouted import require_schema
        require_schema(self.restricted)
        with self.ostore.owner_transaction() as cur:
            cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox DISABLE TRIGGER v8_multi_unrouted_fingerprint')
        try:
            with self.assertRaises(SystemExit) as raised:
                require_schema(self.restricted)
            self.assertEqual(raised.exception.code,1)
        finally:
            with self.ostore.owner_transaction() as cur:
                cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox ENABLE TRIGGER v8_multi_unrouted_fingerprint')
        with self.ostore.owner_transaction() as cur:
            cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox DROP CONSTRAINT v8_multi_unrouted_inbox_raw_body_check, ADD CONSTRAINT v8_multi_unrouted_inbox_raw_body_check CHECK (octet_length(raw_body) BETWEEN 1 AND 16384)')
        try:
            with self.assertRaises(SystemExit) as raised:
                require_schema(self.restricted)
            self.assertEqual(raised.exception.code,1)
        finally:
            with self.ostore.owner_transaction() as cur:
                cur.execute('ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox DROP CONSTRAINT v8_multi_unrouted_inbox_raw_body_check, ADD CONSTRAINT v8_multi_unrouted_inbox_raw_body_check CHECK (octet_length(raw_body) BETWEEN 1 AND 32768)')
        require_schema(self.restricted)

    def test_actual_postgresql_deadlock_rolls_back_and_retries_only_local_transaction(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier,Lock
        from scripts.v8_db_retry import retry_transaction
        for i,number in enumerate(('5511933330213','5511933330214')):
            self.assertEqual(self.rec.receive(*envelope(number,'wamid.deadlock%d'%i)),'ENQUEUED')
        digests=[r[0] for r in self.rows('SELECT event_digest FROM nexus_v7_test.v8_multi_unrouted_inbox ORDER BY event_digest')]
        barrier,mutex=Barrier(2,timeout=15),Lock()
        retries=[]
        def contend(index):
            count=0
            order=digests if index==0 else list(reversed(digests))
            def action():
                nonlocal count
                count+=1
                with self.psycopg.connect(DSN,options='-c deadlock_timeout=100ms -c lock_timeout=5000') as conn:
                    if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                        raise RuntimeError('Refusing non-disposable database')
                    for n,digest in enumerate(order):
                        conn.execute('SELECT event_digest FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE event_digest=%s FOR UPDATE',(digest,))
                        if n==0 and count==1:
                            barrier.wait()
                    conn.execute('SELECT 1')
                return 'COMMITTED'
            def retry(attempt):
                with mutex:
                    retries.append((index,attempt))
            return retry_transaction(action,on_retry=retry)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(contend,range(2))),['COMMITTED','COMMITTED'])
        self.assertEqual(len(retries),1)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(2,)])
        print('V8_DEADLOCK sqlstate=40P01 detected=1 retried=1 unhandled=0')

    def test_transaction_retry_never_replays_connection_failure_or_unknown_commit(self):
        from scripts.v8_db_retry import retry_transaction
        calls=[]
        def broken():
            calls.append(1)
            raise self.psycopg.OperationalError('synthetic unknown commit')
        with self.assertRaises(self.psycopg.OperationalError):
            retry_transaction(broken)
        self.assertEqual(calls,[1])


    def test_actual_sigterm_worker_process_stops_after_durable_unit_and_resumes(self):
        import subprocess,sys,textwrap
        for i,n in enumerate(('5511933330293','5511933330294','5511933330295')):
            self.assertEqual(self.rec.receive(*envelope(n,'wamid.signal%d'%i)),'ENQUEUED')
        child=textwrap.dedent("""
            import os,signal
            import psycopg
            from datetime import datetime,timezone
            from unittest.mock import patch
            from scripts import v8_session_worker as main
            from scripts import v8_multi_worker as multi
            from scripts import v8_apply_multi_unrouted as migration
            from scripts.v8_intake_store import CALENDAR,CLINIC,V8IntakeStore
            from scripts.v8_session_store import V8SessionStore
            from scripts.v8_multi_ingress import V8MultiIngress
            from scripts.v8_multi_unrouted import UnroutedDrain
            from tests.test_v8_multi_ingress_pg import KEY,PHONE,PRO,SECRET
            def connect():
                conn=psycopg.connect(os.environ['NEXUS_TEST_PG_DSN'])
                if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                    conn.close()
                    raise RuntimeError('Refusing non-disposable database')
                conn.commit()
                return conn
            def factory(env,*,stop_requested):
                auth=lambda:True
                store=V8SessionStore(connect,current_authority=auth,enabled=True)
                intake=V8IntakeStore(connect,current_authority=auth,enabled=True)
                owner=V8MultiIngress(store=store,intake_store=intake,base_binding=dict(
                    clinic_id=CLINIC,calendar_id=CALENDAR,professional_id='prof-1',unit_id='unit-1',
                    professional_sender=PRO,phone_id=PHONE),app_secret=SECRET,digest_key=KEY,open_new=True)
                drain=UnroutedDrain(store=store,ingress=owner,clinic_id=CLINIC,phone_id=PHONE,
                    app_secret=SECRET,digest_key=KEY,clock=lambda:datetime.now(timezone.utc),stop_requested=stop_requested)
                mark=drain._mark
                def completed(*args,**kwargs):
                    mark(*args,**kwargs)
                    os.kill(os.getpid(),signal.SIGTERM)
                drain._mark=completed
                return multi.MultiWorker(lister=lambda:[],factory=None,clock=None,unrouted=drain.drain,stop_requested=stop_requested)
            with patch.object(migration,'require_worker_startup'),patch.object(multi,'build_multi_worker',side_effect=factory):
                raise SystemExit(main.main())
        """)
        result=subprocess.run([sys.executable,'-c',child],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('V8_SESSION_SUPERVISOR_STOPPED',result.stdout)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done'),[(1,)])
        self.assertEqual(self.drain().drain(),2)
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(3,)])
        self.assertEqual(self.drain().drain(),0)
        print('V8_SIGTERM_PROCESS exit=0 committed_before_stop=1 resumed=2 lost=0')


    def test_routed_receipt_prevents_redelivery_to_a_new_attendance_and_scope_collision(self):
        a,b='5511933330296','5511933330297'
        raw,sig=envelope(a,'wamid.history.same',text='sim')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        original=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(a))
        self.assertEqual(self.rec.receive(*envelope(b,'wamid.history.same',text='sim')),'CONFLICT')
        self.assertEqual(self.rec.receive(*envelope(a,'wamid.history.same',text='nao')),'CONFLICT')
        # Simulate route rollover without modifying immutable intake history.
        from unittest.mock import patch
        with patch.object(self.rec.intake,'latest_for_sender',side_effect=AssertionError('history must precede route lookup')):
            self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        self.assertEqual(self.rec.receive(*envelope(a,'wamid.history.distinct',text='sim')),'ENQUEUED')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s',original),[(2,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_inbox'),[(1,)])
        print('V8_GLOBAL_RECEIPT historical=deduped foreign_sender=blocked distinct_id=accepted')

    def test_dlq_unknown_commit_recovers_exact_receipt_without_replaying_provider_effects(self):
        from unittest.mock import patch
        raw,sig=envelope('5511933330298','wamid.dlq.committed')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        real=self.owner_ing.receive
        def lost_commit_response(*args):
            self.assertEqual(real(*args),'ENQUEUED')
            return 'COMMIT_UNKNOWN_NO_RETRY'
        with patch.object(self.owner_ing,'receive',side_effect=lost_commit_response):
            self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.rows('SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery'),[('DEAD_LETTER','ROUTING_UNKNOWN')])
        with patch.object(self.owner_ing,'receive',side_effect=AssertionError('already routed must never replay')):
            self.assertEqual(self.drain().drain(),0)
            self.assertEqual(self.drain().drain(),0)
        self.assertEqual(self.rows('SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery'),[('RECOVERED','ROUTING_UNKNOWN')])
        self.assertEqual(self.rows('SELECT outcome FROM nexus_v7_test.v8_multi_unrouted_done'),[('DENIED',)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(1,)])
        print('V8_DLQ_RECONCILE durable_receipt=1 replays=0 history_preserved=1')


    def test_pending_mailbox_receipt_cannot_be_bypassed_by_later_direct_route(self):
        a='5511933330299'
        at=datetime.now(timezone.utc)
        raw,sig=envelope(a,'wamid.history.mailbox',now=at)
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        iid=self.owner_ing._open_intake(a,self.d(a),at)
        self.assertIsNotNone(iid)
        self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        self.assertEqual(self.rec.receive(*envelope(a,'wamid.history.mailbox',text='different',now=at)),'CONFLICT')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(0,)])
        self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s',iid),[(raw,sig)])
        self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        print('V8_GLOBAL_RECEIPT pending_mailbox_bypass=blocked owner_route=1')

    def test_concurrent_mailbox_and_direct_route_commit_exactly_one_destination(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from scripts.v8_session_protocol import inspect_incoming
        a='5511933330300'
        at=datetime.now(timezone.utc)
        raw,sig=envelope(a,'wamid.history.race',now=at)
        iid=self.owner_ing._open_intake(a,self.d(a),at)
        self.assertIsNotNone(iid)
        event=inspect_incoming(raw,sig,app_secret=SECRET,digest_key=KEY,clinic_id=CLINIC,phone_id=PHONE,sender=a,now=at)
        barrier=Barrier(2,timeout=15)
        def direct():
            barrier.wait()
            return self.rec.receive(raw,sig)
        def mailbox():
            barrier.wait()
            return self.rec.intake.enqueue_unrouted(clinic_id=CLINIC,calendar_id=CALENDAR,
                sender_digest=self.d(a),phone_id=PHONE,raw=raw,signature=sig,
                event_digest=event['event_digest'],message_at=event['timestamp'])['status']
        with ThreadPoolExecutor(max_workers=2) as pool:
            x,y=pool.submit(direct),pool.submit(mailbox)
            self.assertEqual(sorted([x.result(),y.result()]),['ALREADY_ENQUEUED','ENQUEUED'])
        self.drain().drain()
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s',iid),[(raw,sig)])
        self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        print('V8_GLOBAL_RECEIPT mailbox_direct_race=2 routed=1 duplicates=0')


    def test_dlq_known_failure_recovers_only_untouched_intake_atomically(self):
        from unittest.mock import patch
        a='5511933330301'
        at=datetime.now(timezone.utc).replace(microsecond=0)
        raw,sig=envelope(a,'wamid.dlq.safe',text='agendar',now=at)
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        iid=self.owner_ing._open_intake(a,self.d(a),at)
        self.assertIsNotNone(iid)
        with self.ostore.owner_transaction() as cur:
            cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) SELECT event_digest,'DENIED' FROM nexus_v7_test.v8_multi_unrouted_inbox")
            cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery(event_digest,state,reason,attempt_count) SELECT event_digest,'DEAD_LETTER','ROUTING_FAILED',3 FROM nexus_v7_test.v8_multi_unrouted_inbox")
        with patch.object(self.owner_ing,'receive',side_effect=AssertionError('must not replay ingress or external effects')):
            self.assertEqual(self.drain().drain(),0)
            self.assertEqual(self.drain().drain(),0)
        self.assertEqual(self.rows('SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery'),[('RECOVERED','ROUTING_FAILED')])
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s',iid),[(raw,sig)])
        self.assertEqual(self.rows('SELECT revision FROM nexus_v7_test.v8_intake_states WHERE intake_id=%s',iid),[(0,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_outbox'),[(0,)])
        self.assertEqual(self.rec.receive(raw,sig),'ALREADY_ENQUEUED')
        print('V8_DLQ_SAFE_RECOVERY local_insert=1 external_replay=0')

    def test_dlq_unknown_without_receipt_and_nonstart_message_stay_held(self):
        a,b='5511933330302','5511933330303'
        at=datetime.now(timezone.utc).replace(microsecond=0)
        for sender,mid,body,reason in ((a,'wamid.dlq.unknown.safe','agendar','ROUTING_UNKNOWN'),
                                       (b,'wamid.dlq.nonstart','sim','ROUTING_FAILED')):
            raw,sig=envelope(sender,mid,text=body,now=at)
            self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
            self.assertIsNotNone(self.owner_ing._open_intake(sender,self.d(sender),at))
            with self.ostore.owner_transaction() as cur:
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) SELECT event_digest,'DENIED' FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",(self.d(sender),))
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery(event_digest,state,reason,attempt_count) SELECT event_digest,'DEAD_LETTER',%s,3 FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",(reason,self.d(sender)))
        self.assertEqual(self.drain().drain(),0)
        self.assertEqual(self.rows("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_recovery WHERE state='DEAD_LETTER'"),[(2,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(0,)])
        print('V8_DLQ_SAFE_RECOVERY unknown=held nonstart=held')


    def test_attendance_review_survives_worker_restart_and_does_not_block_other_patient(self):
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        from types import SimpleNamespace
        ids=[]
        for i,sender in enumerate(('5511933330304','5511933330305')):
            self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review%d'%i)),'ENQUEUED')
        self.assertEqual(self.drain().drain(),2)
        for sender in ('5511933330304','5511933330305'):
            ids.append(self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender)))
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        items=[dict(kind='INTAKE',id=i) for i in ids]
        calls=[]
        def factory(item):
            def tick():
                calls.append(item['id'])
                if item['id']==ids[0]:
                    raise RuntimeError('synthetic private detail')
                return 'WAIT_USER_MESSAGE'
            return SimpleNamespace(tick=tick)
        w=MultiWorker(lister=lambda:items,factory=factory,clock=None,review=MessageReview(self.ostore,scope))
        self.assertEqual(w.tick(),'HOLD_PRIVATE_REVIEW')
        self.assertEqual(calls,ids)
        self.assertEqual(self.rows('SELECT attendance_id,failure_code FROM nexus_v7_test.v8_attendance_review'),[(ids[0],'RuntimeError_NONE')])
        calls.clear()
        restarted=MultiWorker(lister=lambda:items,factory=factory,clock=None,review=MessageReview(self.ostore,scope))
        self.assertEqual(restarted.tick(),'WAIT_USER_MESSAGE')
        self.assertEqual(calls,[ids[1]])
        self.assertTrue(restarted.review.blocked(dict(kind='SESSION',id=ids[0])))
        from scripts.v8_multi_worker import list_attendances
        self.assertEqual(list_attendances(self.ostore,scope=scope,exclude_review=True),[items[1]])
        with self.restricted() as conn:
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                conn.execute('SELECT * FROM nexus_v7_test.v8_attendance_review')
            conn.rollback()
        print('V8_DURABLE_REVIEW restart=held other_patient=progressed')

    def test_expired_intake_pending_message_is_audited_once_without_deleting_bytes(self):
        from scripts.v8_message_review import MessageReview
        a='5511933330306'
        raw,sig=envelope(a,'wamid.expired.audit')
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(a))
        # Simulate passage of time without changing the signed inbox.
        with self.psycopg.connect(DSN) as conn:
            self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            conn.execute('SET LOCAL session_replication_role=replica')
            conn.execute("UPDATE nexus_v7_test.v8_intake_states SET created_at=statement_timestamp()-interval '25 hours',expires_at=statement_timestamp()-interval '1 hour' WHERE intake_id=%s",(iid,))
        review=MessageReview(self.ostore,dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE))
        foreign=MessageReview(self.ostore,dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id='foreign'))
        self.assertEqual(foreign.audit_expired_intakes(),0)
        self.assertEqual(review.audit_expired_intakes(),1)
        self.assertEqual(review.audit_expired_intakes(),0)
        self.assertEqual(self.rows('SELECT intake_id,reason FROM nexus_v7_test.v8_expired_intake_review'),[(iid,'INTAKE_EXPIRED')])
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s',iid),[(raw,sig)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_events WHERE inbox_event_digest IS NOT NULL'),[(0,)])
        print('V8_EXPIRED_INTAKE_AUDIT pending=1 recorded=1 raw_preserved=1 replay=0')



    def test_mailbox_collision_is_denied_before_owner_opens_or_routes_attendance(self):
        a,b='5511933330390','5511933330391'
        at=datetime.now(timezone.utc)
        raw,sig=envelope(a,'wamid.mailbox.scope',now=at)
        changed=envelope(a,'wamid.mailbox.scope',text='alterado',now=at)
        foreign=envelope(b,'wamid.mailbox.scope',now=at)
        self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
        for packet in (changed,foreign):
            self.assertEqual(self.rec.receive(*packet),'CONFLICT')
            self.assertEqual(self.owner_ing.receive(*packet),'CONFLICT')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_states'),[(0,)])
        iid=self.owner_ing._open_intake(a,self.d(a),at)
        self.assertIsNotNone(iid)
        self.assertEqual(self.owner_ing.receive(*changed),'CONFLICT')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_intake_inbox'),[(0,)])
        self.assertEqual(self.drain().drain(),1)
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox'),[(raw,sig)])
        self.assertEqual(self.owner_ing.receive(raw,sig),'ALREADY_ENQUEUED')
        print('V8_MAILBOX_COLLISION restricted=denied owner=denied foreign=denied original=1')

    def test_dlq_held_first_batch_does_not_starve_later_recoverable_receipt(self):
        a,b='5511933330392','5511933330393'
        at=datetime.now(timezone.utc).replace(microsecond=0)
        packets=[]
        for i,sender in enumerate((a,b)):
            raw,sig=envelope(sender,'wamid.dlq.rotate.'+str(i),text='agendar',now=at)
            packets.append((raw,sig))
            self.assertEqual(self.rec.receive(raw,sig),'ENQUEUED')
            self.assertIsNotNone(self.owner_ing._open_intake(sender,self.d(sender),at))
            with self.ostore.owner_transaction() as cur:
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) SELECT event_digest,'DENIED' FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",(self.d(sender),))
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery(event_digest,state,reason,attempt_count) SELECT event_digest,'DEAD_LETTER',%s,3 FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE sender_digest=%s",('ROUTING_UNKNOWN' if i==0 else 'ROUTING_FAILED',self.d(sender)))
        drain=self.drain()
        drain.batch=1
        self.assertEqual(drain.reconcile_dlq_receipts(),0)
        self.assertEqual(drain.reconcile_dlq_receipts(),1)
        self.assertEqual(self.rows("SELECT r.state FROM nexus_v7_test.v8_multi_unrouted_recovery r JOIN nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) WHERE u.sender_digest=%s",self.d(a)),[('DEAD_LETTER',)])
        self.assertEqual(self.rows('SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox'),[packets[1]])
        self.assertEqual(drain.reconcile_dlq_receipts(),0)
        self.assertEqual(drain.reconcile_dlq_receipts(),0)
        print('V8_DLQ_ROTATION held_first=1 later_recovered=1 external_replay=0')


    def test_review_guard_excludes_concurrent_worker_until_hold_is_committed(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from types import SimpleNamespace
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330394'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.guard')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        item=dict(kind='INTAKE',id=iid)
        entered,release=Event(),Event()
        class PausedReview(MessageReview):
            def record(self,item,error):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError('fixture timeout')
                return super().record(item,error)
        def failure():
            raise RuntimeError('synthetic private detail')
        first=MultiWorker(lister=lambda:[item],factory=lambda _:SimpleNamespace(tick=failure),
                          clock=None,review=PausedReview(self.ostore,scope))
        second=MultiWorker(lister=lambda:[item],factory=lambda _:self.fail('concurrent replay'),
                           clock=None,review=MessageReview(self.ostore,scope))
        with ThreadPoolExecutor(max_workers=1) as pool:
            run=pool.submit(first.tick)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(second.tick(),'WAIT_NO_ATTENDANCE')
            finally:
                release.set()
            self.assertEqual(run.result(timeout=10),'HOLD_PRIVATE_REVIEW')
        self.assertEqual(second.tick(),'WAIT_NO_ATTENDANCE')
        self.assertEqual(self.rows('SELECT attendance_id FROM nexus_v7_test.v8_attendance_review'),[(iid,)])
        print('V8_REVIEW_GUARD concurrent_replay=0 durable_hold=1')


    def test_failed_review_journal_retries_before_lister_and_never_replays_attendance(self):
        from types import SimpleNamespace
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330395'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.db.failure')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        attempts,calls=[],[]
        class FailOnce(MessageReview):
            def record(self,item,error):
                attempts.append(item['id'])
                if len(attempts)==1:
                    raise self.store_error
                return super().record(item,error)
        review=FailOnce(self.ostore,scope)
        review.store_error=self.psycopg.OperationalError('synthetic unavailable')
        def fail():
            calls.append('tick')
            raise RuntimeError('synthetic failure')
        def list_items():
            return [item] if not calls else []
        worker=MultiWorker(lister=list_items,factory=lambda _:SimpleNamespace(tick=fail),
            clock=None,review=review)
        self.assertEqual(worker.tick(),'WAIT_DATABASE_RECONNECT')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_review'),[(0,)])
        self.assertEqual(worker.tick(),'WAIT_NO_ATTENDANCE')
        self.assertEqual(attempts,[iid,iid])
        self.assertEqual(calls,['tick'])
        self.assertEqual(self.rows('SELECT attendance_id FROM nexus_v7_test.v8_attendance_review'),[(iid,)])
        print('V8_REVIEW_RETRY journal_attempts=2 worker_ticks=1 durable_hold=1')



    def test_interrupted_attempt_recovered_without_lister_or_provider_replay(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330396'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.process.kill')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        item=dict(kind='INTAKE',id=iid)
        # Independent OS process. The synthetic effect is outside PostgreSQL.
        # Terminate the actual advisory-lock backend, then SIGKILL the worker
        # before it can write a review. No in-memory state is reused.
        code = """
import json, os, sys, time
from pathlib import Path
import psycopg
from scripts.v8_session_store import V8SessionStore
from scripts.v8_message_review import MessageReview
from scripts.v8_multi_worker import MultiWorker
from types import SimpleNamespace
item, scope = json.loads(sys.argv[1]), json.loads(sys.argv[2])
store = V8SessionStore(lambda: psycopg.connect(os.environ['NEXUS_TEST_PG_DSN'],
    application_name='v8-p0-crash-fixture'), current_authority=lambda: True, enabled=True)
def effect():
    with open(sys.argv[3], 'ab') as f:
        f.write(b'one\\n')
        f.flush()
        os.fsync(f.fileno())
    print('EFFECT', flush=True)
    while True:
        time.sleep(1)
worker = MultiWorker(lister=lambda:[item], factory=lambda _:SimpleNamespace(tick=effect),
                     clock=None, review=MessageReview(store,scope))
worker.tick()
"""
        import json
        import selectors
        with tempfile.TemporaryDirectory() as td:
            marker=Path(td)/'effect'
            proc=subprocess.Popen([sys.executable,'-u','-c',code,json.dumps(item),json.dumps(scope),str(marker)],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout,selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=15),'child did not reach effect barrier')
                    self.assertEqual(proc.stdout.readline().strip(),'EFFECT')
                self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s',iid),[(1,)])
                with self.psycopg.connect(DSN,autocommit=True) as conn:
                    rows=conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                      "WHERE application_name='v8-p0-crash-fixture'").fetchall()
                    self.assertTrue(rows)
                    self.assertTrue(all(r==(True,) for r in rows))
                proc.kill()
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
                proc.stdout.close()
                proc.stderr.close()
            self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_review'),[(0,)])
            foreign=MessageReview(self.ostore,dict(scope,phone_id='foreign'))
            foreign.recover_orphans()
            self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(1,)])
            review=MessageReview(self.ostore,scope)
            self.assertEqual(MultiWorker(lister=lambda:[],factory=lambda _:self.fail('unexpected factory'),
                clock=None,review=review).tick(),'WAIT_NO_ATTENDANCE')
            self.assertEqual(self.rows('SELECT attendance_id,failure_code FROM nexus_v7_test.v8_attendance_review'),
                             [(iid,'INTERRUPTED_ATTEMPT')])
            self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(0,)])
            for _ in range(2):
                worker=MultiWorker(lister=lambda:[item],factory=lambda _:self.fail('provider replay'),
                                   clock=None,review=MessageReview(self.ostore,scope))
                self.assertEqual(worker.tick(),'WAIT_NO_ATTENDANCE')
            self.assertEqual(marker.read_bytes(),b'one\n')
        print('V8_ATTENDANCE_ATTEMPT backend_terminated=1 process_killed=1 replay=0')

    def test_unacknowledged_attempt_commit_never_runs_factory(self):
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330397'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.ack.loss')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        class LostAck(MessageReview):
            def begin(self,item):
                super().begin(item)
                raise self.store_error
        review=LostAck(self.ostore,scope)
        review.store_error=self.psycopg.OperationalError('synthetic lost commit acknowledgment')
        self.assertEqual(MultiWorker(lister=lambda:[item],factory=lambda _:self.fail('unacknowledged factory'),
            clock=None,review=review).tick(),'WAIT_DATABASE_RECONNECT')
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(1,)])
        self.assertEqual(MultiWorker(lister=lambda:[item],factory=lambda _:self.fail('replayed factory'),
            clock=None,review=MessageReview(self.ostore,scope)).tick(),'WAIT_NO_ATTENDANCE')
        self.assertEqual(self.rows('SELECT failure_code FROM nexus_v7_test.v8_attendance_review'),[('INTERRUPTED_ATTEMPT',)])

    def test_attendance_journal_forces_synchronous_commit(self):
        from contextlib import contextmanager
        from scripts.v8_message_review import MessageReview
        sender='5511933330398'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.sync.commit')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        observed=[]
        class InspectStore(V8SessionStore):
            @contextmanager
            def owner_transaction(self):
                with super().owner_transaction() as cur:
                    cur.execute('SHOW synchronous_commit')
                    if cur.fetchone()!=('off',):
                        raise AssertionError('fixture must start with asynchronous commit')
                    yield cur
                    cur.execute('SHOW synchronous_commit')
                    observed.append(cur.fetchone()[0])
        store=InspectStore(lambda:self.psycopg.connect(DSN,options='-c synchronous_commit=off'),
                           current_authority=lambda:True,enabled=True)
        review=MessageReview(store,scope)
        with review.serialized(item) as acquired:
            self.assertTrue(acquired)
            token=review.begin(item)
            self.assertIsNotNone(token)
            review.finish(item,token)
            self.assertIsNotNone(review.begin(item))
        review.recover_orphans()
        review.record(item,RuntimeError('synthetic'))
        # Orphan scan is read-only; every journal mutation must force WAL flush.
        self.assertEqual(observed,['on','on','on','off','on','on'])
        self.assertEqual(self.rows('SELECT attendance_id FROM nexus_v7_test.v8_attendance_review'),[(iid,)])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(0,)])


    def test_finish_failure_before_commit_preserves_review_without_replay(self):
        from types import SimpleNamespace
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330399'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.finish.before')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        calls=[]
        failure=self.psycopg.OperationalError('synthetic failure before finish commit')
        class BeforeCommit(MessageReview):
            def finish(self,item,token):
                raise failure
        def effect():
            calls.append('effect')
            return 'WAIT_NO_ATTENDANCE'
        worker=MultiWorker(lister=lambda:[item],factory=lambda _:SimpleNamespace(tick=effect),
            clock=None,review=BeforeCommit(self.ostore,scope))
        self.assertEqual(worker.tick(),'WAIT_DATABASE_RECONNECT')
        self.assertEqual(worker.halted,set())
        self.assertEqual(worker.pending_reviews,{})
        self.assertEqual(self.rows('SELECT attendance_id FROM nexus_v7_test.v8_attendance_attempt'),[(iid,)])
        restarted=MultiWorker(lister=lambda:[item],factory=lambda _:self.fail('provider replay'),
            clock=None,review=MessageReview(self.ostore,scope))
        self.assertEqual(restarted.tick(),'WAIT_NO_ATTENDANCE')
        self.assertEqual(self.rows('SELECT attendance_id,failure_code FROM nexus_v7_test.v8_attendance_review'),
                         [(iid,'INTERRUPTED_ATTEMPT')])
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(0,)])
        self.assertEqual(calls,['effect'])

    def test_finish_ack_loss_after_commit_does_not_create_false_review(self):
        from types import SimpleNamespace
        from scripts.v8_message_review import MessageReview
        from scripts.v8_multi_worker import MultiWorker
        sender='5511933330400'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.finish.after')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        calls=[]
        failure=self.psycopg.OperationalError('synthetic lost finish acknowledgment')
        class AfterCommit(MessageReview):
            def finish(self,item,token):
                super().finish(item,token)
                raise failure
        def effect():
            calls.append('effect')
            return 'WAIT_NO_ATTENDANCE'
        worker=MultiWorker(lister=lambda:[item],factory=lambda _:SimpleNamespace(tick=effect),
            clock=None,review=AfterCommit(self.ostore,scope))
        self.assertEqual(worker.tick(),'WAIT_DATABASE_RECONNECT')
        self.assertEqual(worker.halted,set())
        self.assertEqual(worker.pending_reviews,{})
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt'),[(0,)])
        review=MessageReview(self.ostore,scope)
        review.recover_orphans()
        self.assertFalse(review.blocked(item))
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_review'),[(0,)])
        # Only the attendance journal is under test. Provider replay safety
        # when the lister still returns this attendance requires separate
        # effect-specific journal tests.
        self.assertEqual(calls,['effect'])



    def test_finish_real_tcp_commit_ack_loss(self):
        """Drop the actual PostgreSQL CommandComplete(COMMIT), not a Python mock."""
        import select
        import socket
        import struct
        from concurrent.futures import ThreadPoolExecutor
        from psycopg.conninfo import conninfo_to_dict
        from scripts.v8_message_review import MessageReview

        cfg=conninfo_to_dict(DSN)
        self.assertEqual(cfg.get('dbname'),'v7_disposable')
        self.assertIn(cfg.get('host'),('127.0.0.1','localhost'))
        self.assertFalse(cfg.get('hostaddr'))
        target=('127.0.0.1',int(cfg.get('port',5432)))
        sender='5511933330401'
        self.assertEqual(self.rec.receive(*envelope(sender,'wamid.review.finish.tcp')),'ENQUEUED')
        self.assertEqual(self.drain().drain(),1)
        iid=self.ointake.latest_for_sender(clinic_id=CLINIC,calendar_id=CALENDAR,sender_digest=self.d(sender))
        item=dict(kind='INTAKE',id=iid)
        scope=dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE)
        review=MessageReview(self.ostore,scope)

        def relay(listener):
            with listener:
                listener.settimeout(10)
                client,_=listener.accept()
                with client,socket.create_connection(target,timeout=5) as server:
                    client.settimeout(5)
                    server.settimeout(5)
                    buf=bytearray()
                    while True:
                        ready,_,_=select.select([client,server],[],[],10)
                        if not ready:
                            raise AssertionError('TCP proxy idle before COMMIT acknowledgment')
                        for source in ready:
                            data=source.recv(65536)
                            if not data:
                                raise AssertionError('TCP closed before COMMIT acknowledgment')
                            if source is client:
                                server.sendall(data)
                                continue
                            buf.extend(data)
                            while len(buf)>=5:
                                size=struct.unpack('!I',buf[1:5])[0]
                                if not 4<=size<=16*1024*1024:
                                    raise AssertionError('Invalid backend frame length')
                                end=1+size
                                if len(buf)<end:
                                    break
                                frame=bytes(buf[:end])
                                del buf[:end]
                                if frame[0:1]==b'C' and frame[5:]==b'COMMIT\x00':
                                    # Backend finished the real commit; neither its
                                    # completion frame nor ReadyForQuery reaches libpq.
                                    client.shutdown(socket.SHUT_RDWR)
                                    return 'DROPPED_COMMIT'
                                client.sendall(frame)

        with review.serialized(item) as acquired:
            self.assertTrue(acquired)
            token=review.begin(item)
            self.assertIsNotNone(token)
            self.assertTrue(review.blocked(item))
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
                listener.bind(('127.0.0.1',0))
                listener.listen(1)
                port=listener.getsockname()[1]
                def proxied():
                    return self.psycopg.connect(DSN,host='127.0.0.1',port=port,
                        sslmode='disable',gssencmode='disable',connect_timeout=5)
                through=MessageReview(V8SessionStore(proxied,current_authority=lambda:True,enabled=True),scope)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    proxy=pool.submit(relay,listener)
                    with self.assertRaises(self.psycopg.OperationalError):
                        through.finish(item,token)
                    self.assertEqual(proxy.result(timeout=15),'DROPPED_COMMIT')

        # A fresh direct connection establishes what actually survived.
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s',iid),[(0,)])
        review.recover_orphans()
        self.assertFalse(review.blocked(item))
        self.assertEqual(self.rows('SELECT count(*) FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s',iid),[(0,)])
        print('V8_REAL_PG_ACK_LOSS tcp_commit_frame_dropped=1 durable_finish=1 false_review=0')


if __name__ == '__main__':
    unittest.main()
