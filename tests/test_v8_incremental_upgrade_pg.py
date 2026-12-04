"""Upgrade populated old schemas, using the real runner and an isolated DB only."""
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from datetime import timedelta

import psycopg
from psycopg.conninfo import conninfo_to_dict
from scripts import v8_apply_native_workflows as native
from scripts import v8_apply_multi_unrouted as mailbox
from tests.test_v8_apply_native_workflows import ENV
from tests import test_v8_booking_origin_pg as origin_pg

ROOT = Path(__file__).resolve().parents[1]


class IncrementalUpgradePg(unittest.TestCase):
    def test_populated_baseline_upgrade_and_rollback(self):
        dsn = os.environ['NEXUS_V7_DISPOSABLE_TEST_DSN']
        cfg = conninfo_to_dict(dsn)
        self.assertEqual((cfg.get('host'), cfg.get('dbname'), cfg.get('user')),
                         ('127.0.0.1', 'v7_disposable', native.OWNER))
        self.assertFalse(cfg.get('service'))
        self.assertFalse(cfg.get('hostaddr'))
        with psycopg.connect(dsn, autocommit=True) as conn:
            self.assertEqual(conn.execute('SELECT current_database(),current_user').fetchone(),
                             ('v7_disposable', native.OWNER))
            self.assertIsNone(conn.execute("SELECT to_regnamespace('nexus_v7_test')").fetchone()[0])
            conn.execute('CREATE ROLE nexus_v6_runtime NOLOGIN NOINHERIT')
            conn.execute('CREATE ROLE nexus_pilot_runtime_v1 NOLOGIN')
        # Build historical rows with existing production signing and session APIs.
        origin_pg.BookingOriginPgTests.setUpClass()
        case = origin_pg.BookingOriginPgTests(methodName='runTest')
        case.setUp()
        case.book()
        origin = case.load()
        self.assertIsNotNone(origin)
        source = case.snapshot_tables()
        at = case.now()
        case.sql("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,"
                 "authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) "
                 "VALUES(%s,%s,%s,%s,%s,%s,'CLOSED',false,true,true)",
                 (origin.run_id,origin.clinic_id,origin.calendar_id,at-timedelta(minutes=5),
                  at-timedelta(minutes=1),at))
        case.sql("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) "
                 "VALUES(%s,%s,%s,%s,%s,'CONFIRMED',%s)",
                 (origin.run_id,origin.clinic_id,origin.calendar_id,origin.operation_ref,origin.slot_id,origin.event_id))
        original_receipt = case.sql("SELECT to_jsonb(b) FROM nexus_v6_test.bookings b")
        # Install the exact OLD native baseline, not the new schema.
        full = (ROOT/'migrations'/'v8_booking_changes.sql').read_bytes()
        prefix, _ = full.split(native.INCREMENTAL_BOUNDARY.encode(), 1)
        baseline = prefix + b'COMMIT;\n'
        self.assertEqual(hashlib.sha256(baseline).hexdigest(), native.BASE_BOOKING_SQL_HASH)
        native.incremental_body()
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(baseline.decode())
            conn.execute((ROOT/'migrations'/'v8_session_briefing.sql').read_text())
            # The historical standalone fixtures install old solo-briefing ACLs;
            # the deployed restricted receiver does not have those grants.
            for table in ('solo_briefing_deliveries','solo_briefings'):
                if conn.execute('SELECT to_regclass(%s)',('nexus_v7_test.'+table,)).fetchone()[0]:
                    conn.execute('REVOKE ALL ON nexus_v7_test.'+table+' FROM nexus_v6_runtime')
        def local_connect(_ignored_fixture_dsn, **kwargs):
            self.assertEqual(kwargs['dbname'], 'v7_disposable')
            return psycopg.connect(dsn, autocommit=False, options=kwargs['options'])
        plan = native.run(dict(ENV), disposable=True, incremental=True, connect=local_connect)
        self.assertEqual(plan['status'], 'PLAN_READY', plan.get('reason'))
        original_check = native._legacy_occupancy
        def fail_after_ddl(cur, *, after=False):
            original_check(cur, after=after)
            if after:
                raise native.Denied('SYNTHETIC_ROLLBACK_TEST')
        with patch.object(native, '_legacy_occupancy', side_effect=fail_after_ddl):
            failure = native.run(dict(ENV), disposable=True, incremental=True,
                                 apply=True, connect=local_connect)
        self.assertEqual(failure.get('reason'), 'SYNTHETIC_ROLLBACK_TEST')
        self.assertFalse(failure['committed'])
        self.assertEqual(case.sql("SELECT to_regclass('nexus_v6_test.v8_one_occupying_slot')"), [(None,)])
        self.assertEqual(case.sql("SELECT to_jsonb(b) FROM nexus_v6_test.bookings b"), original_receipt)
        success = native.run(dict(ENV), disposable=True, incremental=True, apply=True, connect=local_connect)
        self.assertEqual(success['status'], 'APPLIED', success.get('reason'))
        self.assertEqual(success['before'], success['after'])
        self.assertEqual(success['legacy_bookings_before'], success['legacy_bookings_after'])
        self.assertEqual(case.snapshot_tables(), source)
        self.assertEqual(case.load(), origin)
        self.assertEqual(case.sql("SELECT to_jsonb(b)-'released_at'-'release_change_id' FROM nexus_v6_test.bookings b"),
                         original_receipt)
        self.assertEqual(case.sql("SELECT count(*) FROM nexus_v6_test.bookings WHERE released_at IS NULL"),[(1,)])
        with self.assertRaises(psycopg.errors.UniqueViolation):
            case.sql("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state) "
                     "VALUES(%s,%s,%s,'duplicate',%s,'CLAIMED')",
                     (origin.run_id,origin.clinic_id,origin.calendar_id,origin.slot_id))
        with self.assertRaises(psycopg.Error):
            case.sql("UPDATE nexus_v6_test.bookings SET released_at=clock_timestamp(),release_change_id='forged'")
        repeat = native.run(dict(ENV), disposable=True, incremental=True, apply=True, connect=local_connect)
        self.assertEqual(repeat['status'], 'BLOCKED')
        self.assertEqual(case.snapshot_tables(), source)
        # Upgrade an actual populated old mailbox, using its exact pinned SQL.
        old = (ROOT/'tests'/'fixtures'/'v8_multi_unrouted_legacy_20261204.sql').read_bytes()
        self.assertEqual(hashlib.sha256(old).hexdigest(),
                         '9279b6be2ffd2c971f026ea54acf004b448cfbf3926159da452a176fde7dfc75')
        event, raw = 'a'*64, b'synthetic historical signed envelope'
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(old.decode())
            conn.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_inbox"
                         "(event_digest,clinic_id,sender_digest,phone_id,raw_body,signature,message_at) "
                         "VALUES(%s,'synthetic','" + 'b'*64 + "','123456',%s,%s,clock_timestamp())",
                         (event,raw,'sha256='+'c'*64))
            conn.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) VALUES(%s,'CAPPED')",
                         (event,))
            old_envelope = conn.execute("SELECT to_jsonb(t) FROM nexus_v7_test.v8_multi_unrouted_inbox t").fetchone()
            old_done = conn.execute("SELECT to_jsonb(t) FROM nexus_v7_test.v8_multi_unrouted_done t").fetchone()
        self.assertEqual(mailbox.apply(lambda: psycopg.connect(dsn, autocommit=False)), 'APPLIED')
        self.assertEqual(mailbox.apply(lambda: psycopg.connect(dsn, autocommit=False)), 'APPLIED')
        self.assertTrue(mailbox.schema_ready(lambda: psycopg.connect(dsn, autocommit=False)))
        self.assertEqual(case.sql("SELECT to_jsonb(t)-'raw_sha256'-'archived_at' FROM nexus_v7_test.v8_multi_unrouted_inbox t"),
                         [old_envelope])
        self.assertEqual(case.sql("SELECT to_jsonb(t) FROM nexus_v7_test.v8_multi_unrouted_done t"),[old_done])
        self.assertEqual(case.sql("SELECT event_digest,raw_sha256 FROM nexus_v7_test.v8_multi_unrouted_receipts"),
                         [(event,hashlib.sha256(raw).hexdigest())])
        self.assertEqual(case.sql("SELECT state,reason FROM nexus_v7_test.v8_multi_unrouted_recovery"),
                         [('DEAD_LETTER','CAPACITY')])
        self.assertEqual(case.snapshot_tables(), source)
        self.assertEqual(case.load(), origin)


if __name__ == '__main__':
    unittest.main()
