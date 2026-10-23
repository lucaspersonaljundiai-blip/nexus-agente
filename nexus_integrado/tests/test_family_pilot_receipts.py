"""SQLite cursor fixture only: not PostgreSQL/live Meta integration evidence."""
import itertools
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock
from nexus_adaptacao import family_pilot_receipts as ledger


class CursorFixture:
    def __init__(self, db):
        self.cur = db.cursor()
        self.calls = []
    def execute(self, sql, args=()):
        self.calls.append((sql, args))
        return self.cur.execute(sql.replace('%s', '?'), args)
    def fetchone(self):
        return self.cur.fetchone()
    def fetchall(self):
        return self.cur.fetchall()


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'fixture.db')
        self.db = sqlite3.connect(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('''CREATE TABLE nexus_family_pilot_events (
            clinic_id TEXT, event_digest TEXT, sender_digest TEXT,
            delivery_state TEXT, PRIMARY KEY(clinic_id,event_digest))''')
        self.cur = CursorFixture(self.db)
        ledger.install_schema(self.cur)
        self.args = dict(clinic_id='lab', phone_id='1368227223044885',
                         sender_digest='a'*64, provider_id='wamid.FIXTURE_123',
                         digest_key=b'k'*32)
        self.event = 'b'*64
        self.add_event()
        self.db.commit()
    def add_event(self, event=None, clinic='lab', sender='a'*64, state='attempted'):
        self.db.execute('INSERT INTO nexus_family_pilot_events VALUES (?,?,?,?)',
                        (clinic, event or self.event, sender, state))
    def bind(self, event=None, **changes):
        return ledger.bind_accepted_reply(self.cur, event_digest=event or self.event,
                                          **(self.args | changes))
    def receipt(self, state='delivered', **changes):
        return ledger.record_verified_receipt(self.cur, provider_state=state,
                                              **(self.args | changes))
    def inspect(self):
        return ledger.inspect_reply_receipts(self.cur, clinic_id='lab', event_digest=self.event)
    def restart(self):
        self.db.commit()
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.db.execute('PRAGMA foreign_keys=ON')
        self.cur = CursorFixture(self.db)

    def test_acceptance_is_not_delivery(self):
        result = self.bind()
        self.assertTrue(result['correlated'])
        self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(result['retry_allowed'])
        self.assertEqual(result['observed_states'], [])

    def test_already_accepted_reply_can_be_bound_without_changing_state(self):
        self.db.execute("UPDATE nexus_family_pilot_events SET delivery_state='accepted'")
        result = self.bind()
        self.assertTrue(result['correlated'])
        self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(result['retry_allowed'])
        self.assertEqual(self.db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(), ('accepted',))

    def test_receipt_before_bind_reconciles(self):
        orphan = self.receipt()
        self.assertFalse(orphan['correlated'])
        self.assertFalse(orphan['delivery_confirmed'])
        result = self.bind()
        self.assertEqual(result['event_digest'], self.event)
        self.assertTrue(result['delivery_confirmed'])

    def test_duplicates_are_idempotent(self):
        self.bind()
        self.bind()
        first = self.receipt()
        self.assertEqual(first, self.receipt())
        for table in ('nexus_family_reply_refs', 'nexus_family_reply_receipts'):
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM '+table).fetchone(), (1,))

    def test_all_status_orders_keep_delivery_and_failure_evidence(self):
        for sequence in itertools.permutations(('sent', 'delivered', 'read', 'failed')):
            with self.subTest(order=sequence):
                self.db.execute('DELETE FROM nexus_family_reply_receipts')
                self.bind()
                for state in sequence:
                    result = self.receipt(state)
                self.assertEqual(result['observed_states'], ['sent', 'delivered', 'read', 'failed'])
                self.assertTrue(result['delivery_confirmed'])
                self.assertTrue(result['failure_observed'])
                self.assertFalse(result['retry_allowed'])

    def test_failed_and_sent_do_not_confirm_delivery(self):
        self.bind()
        self.receipt('sent')
        result = self.receipt('failed')
        self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(result['retry_allowed'])

    def test_persists_across_connection_restart(self):
        self.receipt('read')
        self.bind()
        expected = self.inspect()
        self.restart()
        self.assertEqual(self.inspect(), expected)

    def test_orphan_persists_across_restart_then_binds(self):
        self.receipt()
        self.restart()
        self.assertTrue(self.bind()['delivery_confirmed'])

    def test_tenant_and_recipient_isolation(self):
        self.bind()
        for changed in ({'clinic_id': 'other'}, {'sender_digest': 'c'*64}):
            with self.subTest(changed=changed):
                result = self.receipt(**changed)
                self.assertFalse(result['correlated'])
                self.assertFalse(result['delivery_confirmed'])
        self.assertFalse(self.inspect()['delivery_confirmed'])

    def test_identity_validation_before_sql(self):
        for changes in ({'phone_id': '999'}, {'digest_key': b'short'},
                        {'provider_id': 'wamid.secret\n'}, {'provider_id': 'not_wamid'},
                        {'provider_id': 'wamid.'+'x'*235}, {'sender_digest': 'invalid'},
                        {'clinic_id': ''}, {'provider_id': None}):
            with self.subTest(field=list(changes)):
                before = len(self.cur.calls)
                with self.assertRaisesRegex(ValueError, '^Invalid receipt identity$'):
                    self.receipt(**changes)
                self.assertEqual(len(self.cur.calls), before)

    def test_wrong_key_cannot_correlate(self):
        self.bind()
        self.assertFalse(self.receipt(digest_key=b'j'*32)['correlated'])

    def test_invalid_status_rejected_before_sql(self):
        for status in ('queued', 'accepted', None, ['delivered']):
            before = len(self.cur.calls)
            with self.assertRaises(ValueError):
                self.receipt(status)
            self.assertEqual(len(self.cur.calls), before)

    def test_binding_requires_matching_attempted_reply(self):
        for state in ('queued', 'none'):
            self.db.execute('UPDATE nexus_family_pilot_events SET delivery_state=?', (state,))
            with self.assertRaisesRegex(ValueError, 'No matching attempted reply'):
                self.bind()
        self.db.execute("UPDATE nexus_family_pilot_events SET delivery_state='attempted'")
        for changes in ({'sender_digest': 'c'*64}, {'clinic_id': 'other'}):
            with self.assertRaises(ValueError):
                self.bind(**changes)
        with self.assertRaises(ValueError):
            self.bind(event='d'*64)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM nexus_family_reply_refs').fetchone(), (0,))

    def test_conflicting_bindings_fail_closed(self):
        self.bind()
        self.add_event(event='c'*64)
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'Conflicting reply association'):
            with self.db:
                self.bind(event='c'*64)
        with self.assertRaisesRegex(ValueError, 'Conflicting reply association'):
            with self.db:
                self.bind(provider_id='wamid.different')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM nexus_family_reply_refs').fetchone(), (1,))
        self.assertEqual(self.inspect()['event_digest'], self.event)

    def test_caller_rollback_removes_uncommitted_evidence(self):
        with self.assertRaises(RuntimeError):
            with self.db:
                self.receipt()
                self.bind()
                raise RuntimeError('fixture transaction failure')
        self.assertFalse(self.inspect()['correlated'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM nexus_family_reply_receipts').fetchone(), (0,))

    def test_database_error_propagates_not_acknowledged(self):
        cur = Mock()
        cur.execute.side_effect = RuntimeError('fixture unavailable')
        with self.assertRaises(RuntimeError):
            ledger.record_verified_receipt(cur, provider_state='read', **self.args)

    def test_unknown_outcome_never_enables_retry_or_changes_send_claim(self):
        self.db.execute("UPDATE nexus_family_pilot_events SET delivery_state='unknown'")
        self.assertFalse(self.inspect()['retry_allowed'])
        self.bind()
        self.assertFalse(self.receipt()['retry_allowed'])
        self.assertEqual(self.db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(), ('unknown',))

    def test_no_raw_id_or_key_in_sql_storage_results(self):
        result = self.bind()
        result.update(self.receipt())
        stored = repr(self.db.execute('SELECT * FROM nexus_family_reply_refs').fetchall())
        stored += repr(self.db.execute('SELECT * FROM nexus_family_reply_receipts').fetchall())
        visible = repr(self.cur.calls) + repr(result) + stored
        self.assertNotIn(self.args['provider_id'], visible)
        self.assertNotIn(self.args['digest_key'].decode(), visible)
        self.assertNotIn('CREATE TABLE', repr(self.cur.calls[2:]))

    def test_parameters_not_interpolated(self):
        clinic = "lab'; DROP TABLE nexus_family_pilot_events;--"
        self.add_event(clinic=clinic)
        self.bind(clinic_id=clinic)
        for sql, params in self.cur.calls:
            self.assertNotIn(clinic, sql)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM nexus_family_pilot_events').fetchone(), (2,))

if __name__ == '__main__':
    unittest.main()
