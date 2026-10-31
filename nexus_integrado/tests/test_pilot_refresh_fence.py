"""Actual gate SQL through SQLite translation, serialized fake transactions.

Not PostgreSQL concurrency/ACL evidence. No provider or operational database.
"""
import sqlite3,threading,unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence,FenceUnavailable
from nexus_adaptacao.family_reserved_queue import ReservedQueue
sqlite3.register_adapter(datetime,lambda v:v.isoformat())
sqlite3.register_converter('TIMESTAMP',lambda v:datetime.fromisoformat(v.decode()))

class Database:
    def __init__(self):
        self.now=datetime.now(timezone.utc);self.mutex=threading.Lock();self.fail_commit=False
        self.db=sqlite3.connect(':memory:',check_same_thread=False,detect_types=sqlite3.PARSE_DECLTYPES)
        self.db.execute("ATTACH DATABASE ':memory:' AS nexus_pilot_refresh_v1")
        self.db.executescript('''CREATE TABLE nexus_family_pilot_window(clinic_id TEXT PRIMARY KEY,active_run_id TEXT,opens_at TIMESTAMP,closes_at TIMESTAMP);
        CREATE TABLE nexus_pilot_refresh_v1.fences(group_id BLOB PRIMARY KEY,clinic_id TEXT,run_id TEXT,generation INTEGER,state TEXT,owner_nonce TEXT,maintenance_until TIMESTAMP,authority_until TIMESTAMP,read_refresh_authorized BOOLEAN,write_refresh_authorized BOOLEAN,refresh_ready_until TIMESTAMP,custodian_nonce TEXT);
        CREATE TABLE nexus_pilot_refresh_v1.operations(group_id BLOB,operation_id TEXT,generation INTEGER,kind TEXT,started_at TIMESTAMP,PRIMARY KEY(group_id,operation_id));
        CREATE TABLE historical_bookings(id TEXT,state TEXT); INSERT INTO historical_bookings VALUES('completed','applied'),('historical-meta','unknown');''')
        self.db.execute('INSERT INTO nexus_family_pilot_window VALUES(?,?,?,?)',('clinic','run',self.now+timedelta(seconds=60),self.now+timedelta(seconds=7260)))
        self.db.execute('INSERT INTO nexus_pilot_refresh_v1.fences VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(b'g'*32,'clinic','run',1,'RUNNING',None,None,self.now+timedelta(seconds=7260),True,True,self.now+timedelta(seconds=30),None));self.db.commit()
    def connect(self,principal):
        self.mutex.acquire();self.db.execute('BEGIN');return Connection(self,principal)
class Connection:
    autocommit=False
    def __init__(self,db,principal):self.owner=db;self.principal=principal
    def cursor(self):return Cursor(self)
    def commit(self):
        self.owner.db.commit()
        if self.owner.fail_commit:self.owner.fail_commit=False;raise TimeoutError('unknown ack')
    def rollback(self):self.owner.db.rollback()
    def close(self):self.owner.mutex.release()
class Cursor:
    def __init__(self,con):self.con=con;self.cur=con.owner.db.cursor();self.special=None
    def execute(self,sql,args=()):
        self.special=None;self.fence=sql.startswith('SELECT f.generation')
        if sql.startswith('SET LOCAL '):self.special=(True,)
        elif sql=='SELECT current_user,session_user':self.special=(self.con.principal,self.con.principal)
        elif sql=='SHOW transaction_isolation':self.special=('read committed',)
        elif sql=='SELECT clock_timestamp()':self.special=(self.con.owner.now,)
        else:self.cur.execute(sql.replace('%s','?').replace(' FOR UPDATE OF f','').replace(' FOR UPDATE',''),args)
        self.rowcount=self.cur.rowcount
    def fetchone(self):
        if self.special is not None:return self.special
        row=self.cur.fetchone()
        if row is not None and self.fence:row=(*row[:7],bool(row[7]),bool(row[8]),*row[9:])
        return row
    def close(self):self.cur.close()

class Tests(unittest.TestCase):
    def setUp(self):
        self.db=Database();self.owner='a'*64
        args=dict(group_id=b'g'*32,clinic_id='clinic',run_id='run',enabled=True)
        self.runtime=PostgresPilotRefreshFence(connect=lambda:self.db.connect('runtime'),principal='runtime',**args)
        self.private=PostgresPilotRefreshFence(connect=lambda:self.db.connect('private'),principal='private',mode='maintenance',**args)
    def pause_claim(self):
        self.private.pause(self.owner);self.private.acknowledge_drained(self.owner);self.private.claim_refresh(self.owner,1)
    def test_default_off(self):
        with self.assertRaises(ValueError):PostgresPilotRefreshFence(connect=lambda:None,group_id=b'g'*32,clinic_id='clinic',run_id='run',principal='runtime')
    def test_operation_durably_counted_then_removed(self):
        with self.runtime.operation(kind='request'):
            self.assertEqual(1,self.runtime.current_generation());self.assertEqual(1,self.private.snapshot()['inflight'])
        self.assertEqual(0,self.private.snapshot()['inflight'])
    def test_pause_blocks_new_and_requires_actual_inflight_completion(self):
        entered=threading.Event();release=threading.Event();errors=[]
        def task():
            try:
                with self.runtime.operation(kind='worker'):entered.set();release.wait(2)
            except Exception as e:errors.append(type(e))
        t=threading.Thread(target=task);t.start();self.assertTrue(entered.wait(1))
        self.private.pause(self.owner)
        with self.assertRaises(FenceUnavailable):self.private.acknowledge_drained(self.owner)
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='request'):self.fail('must not enter')
        release.set();t.join(1);self.assertEqual([],errors)
        self.assertEqual('DRAINED',self.private.acknowledge_drained(self.owner)['state'])
    def test_exception_retains_durable_operation_and_restart_does_not_clear(self):
        with self.assertRaises(RuntimeError):
            with self.runtime.operation(kind='worker'):raise RuntimeError('provider outcome unknown')
        self.private.pause(self.owner)
        with self.assertRaises(FenceUnavailable):self.private.acknowledge_drained(self.owner)
        self.assertEqual(1,self.private.snapshot()['inflight'])
    def test_private_claim_lost_ack_remains_fenced_not_retried(self):
        self.db.fail_commit=True
        with self.assertRaises(FenceUnavailable):self.private.pause(self.owner)
        self.assertEqual('DRAINING',self.private.snapshot()['state'])
        with self.assertRaises(FenceUnavailable):self.private.pause('b'*64)
    def test_lease_never_expires_into_permission(self):
        self.private.pause(self.owner);self.db.now+=timedelta(seconds=61)
        with self.assertRaises(FenceUnavailable):self.private.snapshot()
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='request'):pass
        self.assertEqual('DRAINING',self.db.db.execute('SELECT state FROM nexus_pilot_refresh_v1.fences').fetchone()[0])
    def test_unknown_barrier_never_resumes(self):
        self.pause_claim();self.private.mark_unknown(self.owner)
        with self.assertRaises(FenceUnavailable):self.private.resume(self.owner,1,lambda cur:True)
        self.assertEqual('UNKNOWN',self.private.snapshot()['state'])
    def test_resume_requires_current_verification_and_increments_generation(self):
        self.pause_claim()
        with self.assertRaises(FenceUnavailable):self.private.resume(self.owner,1,lambda cur:False)
        self.assertEqual(2,self.private.resume(self.owner,1,lambda cur:True))
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='worker',expected_generation=1):pass
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='worker',expected_generation=2):pass
        self.private.attest_ready(self.owner,lambda cur:True)
        with self.runtime.operation(kind='worker',expected_generation=2):pass
    def test_stale_queue_task_never_runs_after_new_generation(self):
        q=ReservedQueue(capacity=2,enabled=True,admission=self.runtime);call=Mock();cleanup=Mock()
        with self.runtime.operation(kind='request'):
            ticket=q.reserve();q.publish(ticket,call,cleanup);q.release(ticket)
        self.pause_claim();self.private.resume(self.owner,1,lambda cur:True)
        with self.assertRaises(FenceUnavailable):q.take()()
        call.assert_not_called();cleanup.assert_called_once()
    def test_runtime_cannot_mutate_private_fence(self):
        with self.assertRaises(FenceUnavailable):self.runtime.pause(self.owner)
    def test_foreign_principal_and_binding_rejected(self):
        self.runtime._principal='foreign'
        with self.assertRaises(FenceUnavailable):self.runtime.snapshot()
        self.runtime._principal='runtime';self.runtime.group_id=b'x'*32
        with self.assertRaises(FenceUnavailable):self.runtime.snapshot()
    def test_heartbeat_is_not_permission_or_unpause(self):
        self.private.attest_ready(self.owner,lambda cur:True)
        with self.assertRaises(FenceUnavailable):self.private.attest_ready('b'*64,lambda cur:True)
        self.private.pause(self.owner)
        with self.assertRaises(FenceUnavailable):self.private.attest_ready(self.owner,lambda cur:True)
    def test_dead_renewal_process_blocks_admission(self):
        self.db.now+=timedelta(seconds=31)
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='request'):pass
    def test_completed_and_unrelated_historical_unknown_never_mutated(self):
        before=self.db.db.execute('SELECT * FROM historical_bookings').fetchall()
        self.pause_claim();self.private.resume(self.owner,1,lambda cur:True)
        self.assertEqual(before,self.db.db.execute('SELECT * FROM historical_bookings').fetchall())
    def test_run_deadline_is_not_extended_by_pause(self):
        self.pause_claim();self.db.now+=timedelta(seconds=7261)
        with self.assertRaises(FenceUnavailable):self.private.resume(self.owner,1,lambda cur:True)
        self.assertEqual('REFRESHING',self.db.db.execute('SELECT state FROM nexus_pilot_refresh_v1.fences').fetchone()[0])

    def test_resume_ack_lost_cannot_admit_without_later_explicit_readiness(self):
        self.pause_claim();self.db.fail_commit=True
        with self.assertRaises(FenceUnavailable):self.private.resume(self.owner,1,lambda cur:True)
        self.assertEqual('RUNNING',self.private.snapshot()['state'])
        self.assertIsNone(self.private.snapshot()['refresh_ready_until'])
        with self.assertRaises(FenceUnavailable):
            with self.runtime.operation(kind='request'):pass
