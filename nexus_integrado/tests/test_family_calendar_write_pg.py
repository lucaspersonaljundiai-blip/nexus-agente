"""Offline SQL/transaction tests with SQLite DB-API translation, NOT PostgreSQL.

Real temporary commits/reopen/concurrent connections; no PG/server/provider.
FOR UPDATE is emulated by BEGIN IMMEDIATE. Shared occupancy uses a test lock.
Production PG constraints/locks/migration still require separate validation.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpResponse, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
)
from nexus_adaptacao.family_calendar_write_pg import (
    BookingBinding, CalendarJournalRejected, FamilyCalendarWritePG,
)


class Crash(BaseException):
    pass


def guard_sql(cur, sql):
    """Fixture assertion, never a production authority or grant."""
    if 'FOR UPDATE' in sql:
        assert getattr(cur, '_begun', False), 'row lock before common lock'
    if 'INSERT INTO nexus_family_calendar_writes' in sql:
        assert getattr(cur, '_prepared', False), 'prepare hook missing'
    if 'SET state=%s,revision=%s' in sql:
        assert getattr(cur, '_claimed', False), 'claim hook missing'
    if 'SET state=%s,event_id=%s' in sql:
        assert getattr(cur, '_finalized', False), 'finalize hook missing'


class FixtureHooks:
    def __init__(self, authorize): self.authorize=authorize
    def begin(self, cur): cur._begun=True
    def verify(self, cur, binding):
        assert getattr(cur, '_begun', False), 'common lock missing'
        assert self.authorize(cur,binding) is True, 'fixture authority rejected'
    def prepare(self, cur, binding):
        self.verify(cur,binding); cur._prepared=True
    def claim(self, cur, binding, *, recovery=False):
        self.verify(cur,binding)
        cur.execute('SELECT state FROM nexus_family_calendar_writes WHERE clinic_id=%s AND operation_id=%s',
                    (binding.intent.clinic_id,binding.intent.operation_id))
        state=cur.fetchone()[0]
        assert state in (('attempted','unknown') if recovery else ('staged',)), 'invalid claim/replay'
        cur._claimed=True
    def finalize(self, cur, binding, outcome):
        self.verify(cur,binding)
        assert outcome.event_id==binding.intent.event_id, 'foreign provider result'
        cur.execute('SELECT state FROM nexus_family_calendar_writes WHERE clinic_id=%s AND operation_id=%s',
                    (binding.intent.clinic_id,binding.intent.operation_id))
        assert cur.fetchone()[0] in ('attempted','unknown'), 'finalize without claim'
        cur._finalized=True


class Database:
    def __init__(self, path):
        self.path = path
        self.fail_claim = None
        self.fail_finalize = None
        self.claim_commits = 0
        self.authority_lock = threading.RLock()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript('''
            CREATE TABLE nexus_family_pilot_bookings(
              clinic_id TEXT,slot_id TEXT,contact_digest TEXT,
              confirmation_event_digest TEXT,confirmation_offer_snapshot TEXT,
              PRIMARY KEY(clinic_id,slot_id));
            CREATE TABLE nexus_family_pilot_events(
              clinic_id TEXT,event_digest TEXT,sender_digest TEXT,reply_text TEXT,
              reply_payload TEXT,delivery_state TEXT,PRIMARY KEY(clinic_id,event_digest));
            CREATE TABLE nexus_family_calendar_writes(
              clinic_id TEXT,operation_id TEXT,booking_id TEXT,slot_id TEXT,
              contact_digest TEXT,source_event_digest TEXT,binding_json TEXT,fingerprint TEXT,
              state TEXT,revision INTEGER,attempted_at TEXT,updated_at TEXT,event_id TEXT,etag TEXT,
              PRIMARY KEY(clinic_id,operation_id),UNIQUE(clinic_id,booking_id),
              UNIQUE(clinic_id,source_event_digest),UNIQUE(clinic_id,slot_id));
            ''')

    def connect(self):
        store = self
        class Cursor:
            def __init__(self, connection):
                self.connection = connection
                self.cursor = connection.db.cursor()
            def execute(self, sql, args=()):
                guard_sql(self,sql)
                if 'SET state=%s,revision=%s' in sql and args[0] == 'attempted':
                    self.connection.claim = True
                if 'SET state=%s,event_id=%s' in sql:
                    self.connection.finalize = True
                sql = sql.replace(' FOR UPDATE OF b,e', '').replace(' FOR UPDATE', '').replace('%s', '?')
                self.cursor.execute(sql, args)
            @property
            def rowcount(self): return self.cursor.rowcount
            def fetchone(self): return self.cursor.fetchone()
            def close(self): self.cursor.close()
        class Connection:
            def __init__(self):
                self.db = sqlite3.connect(store.path, timeout=10)
                self.claim = self.finalize = False
            def __enter__(self):
                self.db.execute('BEGIN IMMEDIATE')
                return self
            def cursor(self): return Cursor(self)
            def __exit__(self, kind, value, tb):
                try:
                    if kind:
                        self.db.rollback()
                        return False
                    fail = store.fail_claim if self.claim else store.fail_finalize if self.finalize else None
                    if self.claim: store.fail_claim = None
                    if self.finalize: store.fail_finalize = None
                    if fail == 'before':
                        self.db.rollback()
                        raise OSError('commit not acknowledged')
                    self.db.commit()
                    if self.claim: store.claim_commits += 1
                    if fail == 'after': raise OSError('commit acknowledgement lost')
                finally:
                    self.db.close()
        return Connection()

    @contextmanager
    def authority(self, binding):
        # Test stand-in only. Production host must reuse interval/buffer
        # occupancy across all lanes, not a per-adapter lock or boolean flag.
        with self.authority_lock:
            def check(cursor, current): return current == binding
            hooks=FixtureHooks(check)
            check.begin=hooks.begin; check.prepare=hooks.prepare
            check.claim=hooks.claim; check.finalize=hooks.finalize
            # Explicit synthetic ownership contract for recovery; no real host.
            check.reconcile = check
            yield check


class JournalTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket', 'socket.create_connection'):
            blocker = patch(target, side_effect=AssertionError('Network forbidden'))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Database(str(Path(self.tmp.name) / 'offline.sqlite'))
        self.now = datetime(2026, 10, 26, tzinfo=timezone.utc)
        self.intent = WriteIntent('clinic','test@example.invalid','professional','unit',
            'booking','operation','create',self.now+timedelta(days=1),
            self.now+timedelta(days=1,minutes=30))
        self.contact, self.event = 'a'*64, 'b'*64
        self.offer = json.dumps({'clinic':'clinic','contact':self.contact,
            'options':[['slot','Fictional label only']]},sort_keys=True,separators=(',',':'))
        self.binding = BookingBinding(self.intent,'slot',self.contact,self.event,
            hashlib.sha256(self.offer.encode()).hexdigest(),'approved-map-v1','busy-snapshot-v1')
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute('INSERT INTO nexus_family_pilot_bookings VALUES(?,?,?,?,?)',
                ('clinic','slot',self.contact,self.event,self.offer))
            db.execute('INSERT INTO nexus_family_pilot_events VALUES(?,?,?,?,?,?)',
                ('clinic',self.event,self.contact,'',None,'none'))
        self.grant = TestCalendarGrant('clinic',self.intent.calendar_id,'professional','unit',
            self.now+timedelta(hours=1),'fake-token-never-send-123',(WRITE_SCOPE,),True)
        self.calls = []
        self.provider_event = None
        self.fail_write = None
        self.hide_event = False
        self.factory_calls = 0
        self.adapter = self.new_adapter()

    def factory(self, binding, prewrite):
        self.factory_calls += 1
        return CalendarWriteCandidate(self.grant, transport=self.transport,
            clock=lambda:self.now, prewrite_check=prewrite)

    def new_adapter(self, **kwargs):
        return FamilyCalendarWritePG(self.store.connect,self.store.authority,self.factory,
            enabled=kwargs.get('enabled',True))

    def transport(self, request):
        self.calls.append(request.method)
        if request.method == 'GET':
            return HttpResponse(200,copy.deepcopy(self.provider_event)) if self.provider_event and not self.hide_event else HttpResponse(404)
        self.assertEqual(request.method,'POST')
        self.assertEqual(self.state()[0],'attempted')
        self.assertGreater(self.store.claim_commits,0)
        self.assertEqual(self.outbox(),('none',''))
        self.provider_event = copy.deepcopy(request.body)
        self.provider_event['etag'] = '"v1"'
        if self.fail_write == 'crash': raise Crash()
        if self.fail_write == 'timeout': raise TimeoutError('not logged')
        return HttpResponse(201,copy.deepcopy(self.provider_event))

    def state(self):
        with closing(sqlite3.connect(self.store.path)) as db, db:
            return db.execute('SELECT state,revision FROM nexus_family_calendar_writes').fetchone()

    def outbox(self):
        with closing(sqlite3.connect(self.store.path)) as db, db:
            return db.execute('SELECT delivery_state,reply_text FROM nexus_family_pilot_events').fetchone()

    def prepare(self):
        result = self.adapter.prepare(self.binding)
        self.assertEqual((result.state,result.persisted),('staged',True))

    def process(self, adapter=None):
        return (adapter or self.adapter).process('clinic','operation')

    def test_default_off(self):
        with self.assertRaises(CalendarJournalRejected): self.new_adapter(enabled=False).prepare(self.binding)
        self.assertIsNone(self.state())
        self.assertEqual(self.factory_calls,0)

    def test_applied_and_existing_outbox_commit_together(self):
        self.prepare()
        result = self.process()
        self.assertEqual((result.state,result.persisted,result.confirmation_queued),('applied',True,True))
        self.assertEqual(self.state()[0],'applied')
        self.assertEqual(self.outbox()[0],'queued')
        self.assertEqual(self.calls,['GET','POST'])

    def test_claim_commit_failure_makes_no_candidate_call(self):
        self.prepare()
        self.store.fail_claim = 'before'
        self.assertFalse(self.process().persisted)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.factory_calls,0)
        self.assertEqual(self.outbox(),('none',''))

    def test_lost_claim_commit_ack_restarts_get_only(self):
        self.prepare()
        self.store.fail_claim = 'after'
        self.assertFalse(self.process().persisted)
        self.assertEqual(self.factory_calls,0)
        self.assertEqual(self.state()[0],'attempted')
        self.assertEqual(self.process(self.new_adapter()).state,'unknown')
        self.assertEqual(self.calls,['GET'])
        self.assertEqual(self.outbox(),('none',''))

    def test_crash_after_provider_write_recovers_get_only(self):
        self.prepare()
        self.fail_write = 'crash'
        with self.assertRaises(Crash): self.process()
        self.assertEqual(self.state()[0],'attempted')
        self.assertEqual(self.outbox(),('none',''))
        result = self.process(self.new_adapter())
        self.assertEqual(result.state,'applied')
        self.assertEqual(self.calls,['GET','POST','GET'])

    def test_unknown_never_queues_or_retries_write(self):
        self.prepare()
        self.fail_write, self.hide_event = 'timeout', True
        self.assertEqual(self.process().state,'unknown')
        self.assertEqual(self.outbox(),('none',''))
        self.assertEqual(self.process(self.new_adapter()).state,'unknown')
        self.assertEqual(self.calls,['GET','POST','GET','GET'])

    def test_finalization_rollback_keeps_confirmation_blocked(self):
        self.prepare()
        self.store.fail_finalize = 'before'
        self.assertFalse(self.process().persisted)
        self.assertEqual(self.state()[0],'attempted')
        self.assertEqual(self.outbox(),('none',''))
        self.assertEqual(self.process().state,'applied')
        self.assertEqual(self.calls,['GET','POST','GET'])

    def test_finalization_commit_ack_lost_readback_no_second_call(self):
        self.prepare()
        self.store.fail_finalize = 'after'
        self.assertFalse(self.process().persisted)
        self.assertEqual(self.state()[0],'applied')
        self.assertEqual(self.outbox()[0],'queued')
        self.assertEqual(self.process().state,'applied')
        self.assertEqual(self.calls,['GET','POST'])

    def test_duplicate_and_changed_binding(self):
        self.prepare()
        self.assertEqual(self.adapter.prepare(self.binding).state,'staged')
        with self.assertRaises(CalendarJournalRejected):
            self.adapter.prepare(replace(self.binding,mapping_revision='different'))
        duplicate = replace(self.binding,intent=replace(self.intent,operation_id='other'))
        self.assertFalse(self.adapter.prepare(duplicate).persisted)
        self.process()
        self.process()
        self.assertEqual(self.calls,['GET','POST'])

    def test_two_workers_share_authority_and_one_attempt(self):
        self.prepare()
        barrier = threading.Barrier(2)
        results = []
        def work():
            barrier.wait(timeout=5)
            results.append(self.process(self.new_adapter()))
        threads = [threading.Thread(target=work) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=10)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual([r.state for r in results],['applied','applied'])
        self.assertEqual(self.calls.count('POST'),1)

    def test_legacy_queued_or_delivered_source_not_promoted(self):
        for state in ('queued','attempted','accepted','unknown'):
            with closing(sqlite3.connect(self.store.path)) as db, db:
                db.execute('UPDATE nexus_family_pilot_events SET delivery_state=?,reply_text=?',
                    (state,'SIMULACAO CONFIRMADA'))
            with self.assertRaises(CalendarJournalRejected): self.adapter.prepare(self.binding)
        self.assertIsNone(self.state())
        self.assertEqual(self.calls,[])

    def test_source_sender_offer_and_mapping_fail_closed(self):
        for bad in (replace(self.binding,contact_digest='c'*64),
                    replace(self.binding,source_event_digest='c'*64),
                    replace(self.binding,offer_sha256='c'*64)):
            with self.assertRaises(CalendarJournalRejected): self.adapter.prepare(bad)
        @contextmanager
        def denied(binding): yield lambda cur,b: False
        denied_adapter = FamilyCalendarWritePG(self.store.connect,denied,self.factory,enabled=True)
        with self.assertRaises(CalendarJournalRejected): denied_adapter.prepare(self.binding)
        self.assertEqual(self.calls,[])

    def test_naive_date_or_non_create_rejected(self):
        for intent in (replace(self.intent,start=self.now.replace(tzinfo=None)),
                       replace(self.intent,operation='cancel',expected_etag='"v1"')):
            with self.assertRaises(CalendarJournalRejected): self.adapter.prepare(replace(self.binding,intent=intent))
        self.assertEqual(self.calls,[])

    def test_source_changed_after_preflight_prevents_write(self):
        self.prepare()
        original = self.transport
        def changed(request):
            response = original(request)
            if request.method == 'GET':
                with closing(sqlite3.connect(self.store.path)) as db, db:
                    db.execute("UPDATE nexus_family_pilot_events SET delivery_state='attempted'")
            return response
        self.transport = changed
        self.assertFalse(self.process().confirmation_queued)
        self.assertEqual(self.calls,['GET'])
        self.assertNotEqual(self.state()[0],'applied')

    def test_mismatched_grant_cannot_bypass_candidate_validation(self):
        self.prepare()
        self.grant = replace(self.grant,calendar_id='other@example.invalid')
        result = self.process()
        self.assertEqual(result.state,'unknown')
        self.assertEqual(self.calls,[])
        self.assertEqual(self.outbox(),('none',''))


if __name__ == '__main__': unittest.main()
