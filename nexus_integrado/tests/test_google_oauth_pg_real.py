"""Opt-in REAL PostgreSQL tests, dedicated local Unix-socket lab only.

Requires NEXUS_PG_TEST_ROOT with an explicit lab marker; never accepts a DSN,
network hostname, credentials or existing Render database. Test data is synthetic.
Schema resets and server restart are destructive only inside this dedicated lab.
"""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import timedelta
import getpass
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from nexus_adaptacao.google_oauth_backend_http import _Intent, VerifiedAccountBinding
from nexus_adaptacao.google_oauth_official_exchange import PendingClinicGoogleTokens
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage, EnvelopeCipher, SCHEMA_SQL
from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
import test_google_oauth_backend_http as fixtures
from test_google_oauth_pg_storage import FixtureKeys

ENABLED = os.environ.get("NEXUS_PG_REAL_TESTS") == "local-synthetic-only"
DBNAME = "nexus_oauth_lab"
APP = "nexus_oauth_test_app"


def lab_root():
    if not ENABLED:
        raise RuntimeError("Local PostgreSQL test opt-in required")
    root = Path(os.environ["NEXUS_PG_TEST_ROOT"]).resolve()
    if (root.name != "pg-local-lab" or
            (root / "LOCAL_SYNTHETIC_ONLY").read_text().strip() != "nexus-oauth-local-lab-v1"):
        raise RuntimeError("Dedicated local test cluster required")
    return root


def connect(admin=False):
    import psycopg
    return psycopg.connect(host=str(lab_root()/"socket"), port=55439, dbname=DBNAME,
        user=getpass.getuser() if admin else APP, connect_timeout=5,
        options="-c statement_timeout=5000 -c lock_timeout=3000",
        application_name="nexus_synthetic_oauth_test", autocommit=False)


def storage(factory=connect):
    return PostgresOAuthStorage(factory, EnvelopeCipher(FixtureKeys()),
                                clock=lambda:fixtures.NOW, index_key=b"i"*32)


def preflight(store):
    return GoogleOAuthReadOnlyPreflight(state_store=store,
        allowed_calendars_by_clinic={"clinic-test":("test-calendar@example.invalid",)},
        client_id="synthetic.apps.googleusercontent.com", redirect_uri=fixtures.REDIRECT)


RACE_GATE = None

def race_init(barrier):
    global RACE_GATE
    RACE_GATE = barrier

def race_worker(args):
    kind, payload = args
    if RACE_GATE is not None:
        RACE_GATE.wait(timeout=20)
    try:
        s = storage()
        if kind == "take":
            state, ctx = payload
            s.take(state, ctx, fixtures.NOW)
        elif kind == "consume":
            started = payload
            preflight(s).consume_callback(state=started.state, pkce_verifier=started.pkce_verifier,
                clinic_id="clinic-test", calendar_id="test-calendar@example.invalid",
                now=fixtures.NOW, code_received=True)
        elif kind == "lock":
            s.acquire_binding(payload)
        elif kind == "vault":
            s.store(*payload)
        return True
    except PermissionError:
        return False


@unittest.skipUnless(ENABLED, "Explicit isolated PostgreSQL lab required")
class RealPostgresTests(unittest.TestCase):
    def setUp(self):
        lab_root()
        with connect(admin=True) as db:
            db.execute("DROP SCHEMA IF EXISTS nexus_oauth_v1 CASCADE")
            db.execute(SCHEMA_SQL)
            db.execute("GRANT USAGE ON SCHEMA nexus_oauth_v1 TO nexus_oauth_test_app")
            db.execute("GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA nexus_oauth_v1 TO nexus_oauth_test_app")
        self.store = storage()
        self.f = fixtures.BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.ctx = self.f.ctx
        self.intent = _Intent(self.ctx, "state"*12, "pkce"*16, fixtures.NOW+timedelta(minutes=5))
        self.binding = VerifiedAccountBinding(self.ctx.clinic_id,self.ctx.calendar_id,self.ctx.expected_google_account)
        self.tokens = PendingClinicGoogleTokens(self.ctx.clinic_id,self.ctx.calendar_id, fixtures.ACCESS,
            fixtures.REFRESH,fixtures.NOW+timedelta(hours=1),(fixtures.SCOPE,))

    def race(self, kind, payload, count=8):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(count)
        with ProcessPoolExecutor(max_workers=count, mp_context=ctx, initializer=race_init, initargs=(barrier,)) as pool:
            results = list(pool.map(race_worker, [(kind,payload)]*count))
        self.assertEqual(1, sum(results))

    def configure_http(self, vault=None):
        self.f.preflight = preflight(self.store)
        self.f.store = self.store
        self.f.vault = vault or self.store
        self.f.app = self.f.build()

    def test_01_server_is_local_only_and_role_least_privilege(self):
        with connect(admin=True) as db:
            self.assertEqual("", db.execute("SHOW listen_addresses").fetchone()[0])
            self.assertTrue(db.execute("SHOW server_version").fetchone()[0].startswith("16."))
            role = db.execute("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s",(APP,)).fetchone()
            self.assertEqual((False,)*5, role)
        with connect() as db:
            self.assertEqual(APP,db.execute("SELECT current_user").fetchone()[0])
            self.assertFalse(db.execute("SELECT has_schema_privilege(current_user,'nexus_oauth_v1','CREATE')").fetchone()[0])

    def test_02_atomic_intent_take_eight_processes(self):
        self.store.put(self.intent, fixtures.NOW)
        self.race("take",(self.intent.state,self.ctx))

    def test_03_atomic_preflight_consume_eight_processes(self):
        started = preflight(self.store).begin(clinic_id=self.ctx.clinic_id,calendar_id=self.ctx.calendar_id,
            now=fixtures.NOW,operator_authorized_upstream=True)
        self.race("consume",started)

    def test_04_unique_binding_eight_processes(self):
        self.race("lock",self.ctx)
        newer=replace(self.ctx,session_id="z"*48)
        self.assertFalse(storage().binding_available(newer))
        storage().release_binding(newer)
        self.assertFalse(storage().binding_available(self.ctx))

    def test_05_insert_only_vault_eight_processes(self):
        self.race("vault",(self.tokens,self.binding))
        with connect() as db:
            self.assertEqual(1,db.execute("SELECT count(*) FROM nexus_oauth_v1.tokens").fetchone()[0])

    def test_06_wrong_session_and_pkce_do_not_consume(self):
        self.store.put(self.intent,fixtures.NOW)
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state,replace(self.ctx,session_id="x"*48),fixtures.NOW)
        self.store.take(self.intent.state,self.ctx,fixtures.NOW)
        p=preflight(self.store)
        started=p.begin(clinic_id=self.ctx.clinic_id,calendar_id=self.ctx.calendar_id,now=fixtures.NOW,operator_authorized_upstream=True)
        args=dict(state=started.state,clinic_id=self.ctx.clinic_id,calendar_id=self.ctx.calendar_id,now=fixtures.NOW,code_received=True)
        with self.assertRaises(PermissionError):
            p.consume_callback(pkce_verifier="x"*64,**args)
        p.consume_callback(pkce_verifier=started.pkce_verifier,**args)

    def test_07_real_transaction_rollback(self):
        with self.assertRaises(RuntimeError):
            with self.store._tx() as cur:
                cur.execute("INSERT INTO nexus_oauth_v1.enrollment_locks(binding_hash,owner_hash) VALUES (%s,%s)",(b"a"*32,b"b"*32))
                raise ValueError("synthetic-sensitive-error")
        with connect() as db:
            self.assertEqual(0,db.execute("SELECT count(*) FROM nexus_oauth_v1.enrollment_locks").fetchone()[0])

    def test_08_actual_vault_commit_lost_ack_preserves_latch(self):
        class LostAck:
            def __init__(inner):
                inner.db=connect()
            def __getattr__(inner,name):
                return getattr(inner.db,name)
            def commit(inner):
                inner.db.commit()
                raise TimeoutError("synthetic-sensitive-ack")
        failing=storage(LostAck)
        self.configure_http(vault=failing)
        result=self.f.callback(self.f.begin())
        self.assertEqual(503,result["status"])
        self.assertTrue(result["body"]["reconciliation_required"])
        self.store=storage()
        self.configure_http()
        self.assertEqual(409,self.f.call()["status"])
        with connect() as db:
            self.assertEqual(1,db.execute("SELECT count(*) FROM nexus_oauth_v1.tokens").fetchone()[0])

    def test_09_real_ciphertext_and_tamper(self):
        self.store.put(self.intent,fixtures.NOW)
        self.store.store(self.tokens,self.binding)
        with connect() as db:
            rows=db.execute("SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens").fetchall()
            raw=b"".join(bytes(row[2]) for row in rows)
            self.assertNotIn(fixtures.ACCESS.encode(),raw)
            self.assertNotIn(fixtures.REFRESH.encode(),raw)
            envelope=rows[0]
            decoded=json.loads(self.store._cipher.open("tokens",self.store._binding(self.binding),envelope))
            self.assertEqual(fixtures.REFRESH,decoded["refresh_token"])
        with connect(admin=True) as db:
            db.execute("UPDATE nexus_oauth_v1.intents SET ciphertext=%s",(b"tampered",))
        with self.assertRaises(PermissionError):
            self.store.take(self.intent.state,self.ctx,fixtures.NOW)
        with connect() as db:
            self.assertEqual(0,db.execute("SELECT count(*) FROM nexus_oauth_v1.intents").fetchone()[0])

    def test_10_full_http_exchange_fake_storage_real(self):
        self.configure_http()
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite forbidden")):
            state=self.f.begin()
            self.store=storage()
            self.configure_http()
            result=self.f.callback(state)
            self.assertEqual(200,result["status"])
            self.assertFalse(result["body"]["google_connected"])
            self.assertEqual(403,self.f.callback(state)["status"])

    def test_11_restart_server_preserves_state_vault_and_lock(self):
        self.store.put(self.intent,fixtures.NOW)
        self.store.acquire_binding(self.ctx)
        self.store.store(self.tokens,self.binding)
        started=preflight(self.store).begin(clinic_id=self.ctx.clinic_id,calendar_id=self.ctx.calendar_id,
            now=fixtures.NOW,operator_authorized_upstream=True)
        root=lab_root();ctl=str(root/"install/bin/pg_ctl")
        subprocess.run([ctl,"-D",str(root/"data"),"stop","-m","fast","-w"],check=True,capture_output=True)
        subprocess.run([ctl,"-D",str(root/"data"),"-l",str(root/"server.log"),"start","-w"],check=True,capture_output=True)
        s=storage()
        self.assertFalse(s.binding_available(self.ctx))
        self.assertEqual(self.intent.state,s.take(self.intent.state,self.ctx,fixtures.NOW).state)
        preflight(s).consume_callback(state=started.state,pkce_verifier=started.pkce_verifier,
            clinic_id=self.ctx.clinic_id,calendar_id=self.ctx.calendar_id,now=fixtures.NOW,code_received=True)
        with connect() as db:
            envelope=db.execute("SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens").fetchone()
            decoded=json.loads(s._cipher.open("tokens",s._binding(self.binding),envelope))
            self.assertEqual(fixtures.REFRESH,decoded["refresh_token"])

if __name__ == "__main__":
    unittest.main()
