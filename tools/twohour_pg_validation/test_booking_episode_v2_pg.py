"""Prepared PostgreSQL16.15 episode schema acceptance; NOT operational E2E.

Uses the existing disposable acl/manual_cancel harness, never a new server/CI.
The predecessor CREATE is seeded; existing cancellation runtime executes with
HTTP/config doubles BEFORE migration. Successor records are explicit SQL fixture
inserts: these cases certify schema/history, NOT runtime successor admission,
concurrency, authenticated proposal issuance or provider CREATE.

Run only in the restored existing twohour_pg_validation fixture with its exact
canonical SQL/manifest dependencies. No grants/role changes are added here.
Without the existing explicit disposable acknowledgement all cases SKIP.
"""
import importlib
import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DDL = ROOT / 'nexus_integrado/sql/booking_episode_v2_REVIEW_ONLY.sql'
REVISION_DDL = ROOT / 'nexus_integrado/sql/family_cancel_after_reschedule_REVIEW_ONLY.sql'
ACK = 'fictitious-local-service-only'
NEW_EVENT = '9' * 64
NEW_EPISODE = 'ep2:' + '8' * 64
NEW_BOOKING = 'schema-fixture-successor-booking'


def apply_review(path, commit=False):
    """Only the validated existing isolated fixture may commit review DDL."""
    acl.acknowledge()
    with acl.owner() as db:
        acl.validate(db, acl.OWNER)  # exact nexus_test/owner/PostgreSQL16.15
        db.commit()
        db.autocommit = True
        raw = path.read_text()
        if not raw.rstrip().endswith('ROLLBACK;'):
            raise AssertionError('Review transaction must end in ROLLBACK')
        if commit:
            index = raw.rfind('ROLLBACK;')
            raw = raw[:index] + 'COMMIT;' + raw[index + len('ROLLBACK;'):]
        db.execute(raw)


def records(table, where='', params=()):
    with acl.owner() as db:
        acl.validate(db, acl.OWNER)
        cur = db.execute('SELECT * FROM ' + table + where, params)
        names = [c.name for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def insert(table, data):
    with acl.owner() as db:
        acl.validate(db, acl.OWNER)
        acl.insert(db, table, data)


def snapshot():
    return {table: records(table) for table in (
        'nexus_family_pilot_bookings', 'nexus_family_calendar_writes',
        'nexus_family_cancel_confirmations', 'trinity_test_booking_claim',
        'morpheus_changes_v1.bookings', 'morpheus_changes_v1.operations',
        'morpheus_changes_v1.applied_events')}


@unittest.skipUnless(os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG') == ACK,
                     'explicit existing disposable PG16.15 fixture required')
class BookingEpisodeV2PG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global acl, base, psycopg
        sys.path[:0] = [str(ROOT / 'nexus_integrado'), str(HERE),
                        str(HERE / 'fullflow_fixture')]
        # Intentionally fail if opted-in fixture prerequisites are absent.
        # Never substitute a local PostgreSQL17 server or unguarded connection.
        acl = importlib.import_module('test_activation_acl_pg')
        base = importlib.import_module('manual_cancel_pg16')
        psycopg = importlib.import_module('psycopg')
        with acl.owner() as db:
            acl.validate(db, acl.OWNER)

    def setUp(self):
        acl.acknowledge()
        acl.reset()  # existing guarded setup, not invocation of its test suite
        apply_review(REVISION_DDL, commit=True)
        self.case = base.Case()
        self.case.seed()  # Applied CREATE explicitly seeded, not executed.
        self.case.confirm()
        self.assertEqual(self.case.run().state, 'applied')
        from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
        with acl.owner() as db:
            self.assertEqual(read_occupancy_v3_in_transaction(db.cursor(),
                clinic_id='clinic', professional_id='professional', enabled=True), ())
        self.before = snapshot()
        self.old_booking = self.before['nexus_family_pilot_bookings'][0]
        self.old_journal = self.before['nexus_family_calendar_writes'][0]

    def migrate(self):
        apply_review(DDL, commit=True)

    def source(self, event=NEW_EVENT):
        original = records('nexus_family_pilot_events',
                           ' WHERE event_digest=%s',
                           (self.old_booking['confirmation_event_digest'],))[0]
        original.update(event_digest=event, reply_text='', reply_payload=None,
                        delivery_state='none')
        insert('nexus_family_pilot_events', original)

    def successor(self):
        self.source()
        booking = dict(self.old_booking, episode_id=NEW_EPISODE,
                       confirmation_event_digest=NEW_EVENT)
        insert('nexus_family_pilot_bookings', booking)
        journal = dict(self.old_journal, operation_id='schema-fixture-successor-operation',
                       booking_id=NEW_BOOKING, source_event_digest=NEW_EVENT,
                       state='staged', revision=0, attempted_at=None, event_id=None,
                       etag=None)
        # binding_json is deliberately copied fixture data: no CREATE execution
        # is permitted or claimed by these schema tests.
        insert('nexus_family_calendar_writes', journal)
        return booking, journal

    def assert_history(self):
        for table, previous in self.before.items():
            current = records(table)
            for row in previous:
                # Compare every original column/value, ignoring only new keys.
                self.assertEqual(sum(all(candidate[k] == v for k, v in row.items())
                                     for candidate in current), 1, table)

    def test_01_review_rollback_preserves_rows_and_catalog(self):
        apply_review(DDL, commit=False)
        self.assertEqual(snapshot(), self.before)
        with acl.owner() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='nexus_family_pilot_bookings' AND column_name='episode_id'").fetchone(), (0,))

    def test_02_cancelled_predecessor_then_schema_successor_preserves_history(self):
        self.migrate()
        self.successor()
        self.assertEqual(len(records('nexus_family_pilot_bookings')), 2)
        self.assertEqual(len(records('nexus_family_calendar_writes')), 2)
        self.assert_history()

    def test_03_confirmation_replay_cannot_create_second_episode(self):
        self.migrate()
        booking, _ = self.successor()
        duplicate = dict(booking, episode_id='ep2:' + '7' * 64)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            insert('nexus_family_pilot_bookings', duplicate)
        self.assertEqual(len(records('nexus_family_pilot_bookings')), 2)
        self.assert_history()

    def test_04_revision_zero_cancellation_is_distinct_per_booking(self):
        self.migrate()
        self.successor()
        old = records('nexus_family_cancel_confirmations')[0]
        value = json.loads(old['snapshot_json'])
        origin = json.loads(value['origin'])
        origin['booking_id'] = NEW_BOOKING
        value['origin'] = json.dumps(origin, sort_keys=True, separators=(',', ':'))
        new = dict(old, booking_id=NEW_BOOKING, challenge='6' * 32,
                   snapshot_json=json.dumps(value, sort_keys=True, separators=(',', ':')),
                   requested_event=NEW_EVENT, confirmation_event=None,
                   confirmation_digest=None, operation_id=None)
        insert('nexus_family_cancel_confirmations', new)
        rows = records('nexus_family_cancel_confirmations')
        self.assertEqual(len(rows), 2)
        self.assertEqual({r['booking_revision'] for r in rows}, {0})
        self.assertEqual({r['booking_id'] for r in rows}, {old['booking_id'], NEW_BOOKING})
        self.assert_history()

    def test_05_journal_requires_exact_booking_confirmation_source(self):
        self.migrate()
        self.source()
        bad = dict(self.old_journal, operation_id='schema-fixture-orphan-operation',
                   booking_id='schema-fixture-orphan-booking', source_event_digest=NEW_EVENT,
                   state='staged', revision=0, attempted_at=None, event_id=None, etag=None)
        # Event exists, slot/contact exist, but no episode owns NEW_EVENT.
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            insert('nexus_family_calendar_writes', bad)
        self.assert_history()

    def test_06_old_writer_and_history_mutation_fail_closed(self):
        self.migrate()
        self.source()
        old_writer = dict(self.old_booking, confirmation_event_digest=NEW_EVENT)
        with self.assertRaises(psycopg.errors.NotNullViolation):
            insert('nexus_family_pilot_bookings', old_writer)
        with self.assertRaises(psycopg.errors.RaiseException):
            with acl.owner() as db:
                db.execute("UPDATE nexus_family_pilot_bookings SET episode_id=%s",
                           ('ep2:' + '5' * 64,))
        self.assert_history()


if __name__ == '__main__':
    unittest.main(verbosity=2)
