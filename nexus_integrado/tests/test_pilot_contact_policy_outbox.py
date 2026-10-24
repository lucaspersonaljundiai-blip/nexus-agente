"""Integration regressions for the simulated, never-sending cascade outbox."""
import sqlite3
from dataclasses import replace
import tempfile
import unittest
from pathlib import Path

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from test_cascade import NOW, original, open_engine


class LocalContactOutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'lab.sqlite'
        self.engine = CascadeEngine(DurableAgenda.create(self.db, 'clinica', original()),
                                    refresh=lambda now: None,
                                    max_daily_contact_attempts=1)

    def count(self):
        with sqlite3.connect(self.db) as db:
            return db.execute('SELECT COUNT(*) FROM cascade_contact_attempts').fetchone()[0]

    def test_claim_and_replay_share_one_local_reservation(self):
        offer = self.engine.cancel('ba', now=NOW).newly_prepared[0]
        lease = self.engine.claim_outbox(now=NOW)[0]
        self.assertEqual(lease.offer_id, offer.offer_id)
        self.assertEqual(self.count(), 1)
        self.assertTrue(open_engine(self.db).preflight_handoff(
            lease.offer_id, lease.claim_token, now=NOW)['permitted_now'])
        self.assertEqual(self.count(), 1)
        self.assertEqual(open_engine(self.db).acknowledge_handoff(
            lease.offer_id, lease.claim_token, now=NOW)['messages_sent'], 0)
        self.assertEqual(self.count(), 1)

    def test_failed_handoff_retry_does_not_reserve_twice(self):
        self.engine.cancel('ba', now=NOW)
        first = self.engine.claim_outbox(now=NOW)[0]
        self.engine.release_handoff(first.offer_id, first.claim_token, now=NOW)
        second = open_engine(self.db).claim_outbox(now=NOW)[0]
        self.assertEqual(second.offer_id, first.offer_id)
        self.assertEqual(self.count(), 1)

    def test_policy_opt_in_after_legacy_lease_is_checked_at_preflight(self):
        legacy_path = Path(self.tmp.name) / 'legacy.sqlite'
        legacy = CascadeEngine(DurableAgenda.create(legacy_path, 'clinica', original()),
                               refresh=lambda now: None)
        legacy.cancel('ba', now=NOW)
        lease = legacy.claim_outbox(now=NOW)[0]
        with sqlite3.connect(legacy_path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cascade_contact_attempts').fetchone()[0], 0)
        CascadeEngine(DurableAgenda.open(legacy_path, 'clinica'),
                      refresh=lambda now: None, max_daily_contact_attempts=1)
        self.assertTrue(open_engine(legacy_path).preflight_handoff(
            lease.offer_id, lease.claim_token, now=NOW)['permitted_now'])
        with sqlite3.connect(legacy_path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cascade_contact_attempts').fetchone()[0], 1)


    def test_direct_ack_rejects_revoked_contact_authorization(self):
        # Exercise the primitive with its lock held. The public Engine wrapper
        # already reconciles, but a future handoff worker must not bypass consent.
        self.engine.cancel('ba', now=NOW)
        lease = self.engine.claim_outbox(now=NOW)[0]
        with self.engine.agenda.lock:
            previous = self.engine.agenda.patients[lease.patient_token]
            self.engine.agenda.patients[lease.patient_token] = replace(
                previous, contact_authorized=False)
            with self.assertRaisesRegex(ValueError, 'inactive lease'):
                self.engine.outbox.acknowledge(
                    lease.offer_id, lease.claim_token, now=NOW)
            row = self.engine.agenda.lock.db.execute(
                "SELECT status FROM cascade_outbox WHERE clinic_id=? AND offer_id=?",
                ('clinica', lease.offer_id)).fetchone()
            self.assertEqual(row, ('leased',))

    def test_direct_ack_rejects_job_no_longer_prepared(self):
        self.engine.cancel('ba', now=NOW)
        lease = self.engine.claim_outbox(now=NOW)[0]
        with self.engine.agenda.lock:
            db = self.engine.agenda.lock.db
            db.execute("""UPDATE cascade_jobs SET status='ready'
                WHERE clinic_id=? AND offer_id=?""", ('clinica', lease.offer_id))
            with self.assertRaisesRegex(ValueError, 'inactive lease'):
                self.engine.outbox.acknowledge(
                    lease.offer_id, lease.claim_token, now=NOW)
            row = db.execute(
                "SELECT status FROM cascade_outbox WHERE clinic_id=? AND offer_id=?",
                ('clinica', lease.offer_id)).fetchone()
            self.assertEqual(row, ('leased',))


    def _legacy_multislot_offer(self):
        from datetime import timedelta
        path = Path(self.tmp.name) / 'legacy_multislot.sqlite'
        legacy = CascadeEngine(DurableAgenda.create(path, 'clinica', original()),
                               refresh=lambda now: None, single_slot=False)
        with legacy.agenda.lock:
            first = legacy.agenda.slots['d1']
            legacy.agenda.slots['extra'] = replace(
                first, slot_id='extra', start=first.start + timedelta(hours=2),
                end=first.end + timedelta(hours=2))
        offered = legacy.cancel('ba', now=NOW).newly_prepared[0]
        self.assertGreater(len(offered.option_ids), 1)
        return path, legacy, offered

    def _enable_persisted_single_slot(self, path):
        CascadeEngine(DurableAgenda.open(path, 'clinica'),
                      refresh=lambda now: None, persist_single_slot=True)

    def test_direct_claim_obsoletes_multislot_after_policy_opt_in(self):
        path, legacy, offered = self._legacy_multislot_offer()
        self._enable_persisted_single_slot(path)
        with legacy.agenda.lock:
            self.assertEqual(legacy.outbox.claim(now=NOW), ())
            status = legacy.agenda.lock.db.execute(
                'SELECT status FROM cascade_outbox WHERE clinic_id=? AND offer_id=?',
                ('clinica', offered.offer_id)).fetchone()
            self.assertEqual(status, ('obsolete',))

    def test_direct_preflight_rejects_multislot_after_policy_opt_in(self):
        path, legacy, offered = self._legacy_multislot_offer()
        lease = legacy.claim_outbox(now=NOW)[0]
        self.assertEqual(lease.offer_id, offered.offer_id)
        self._enable_persisted_single_slot(path)
        with legacy.agenda.lock:
            with self.assertRaisesRegex(ValueError, 'Handoff not valid'):
                legacy.outbox.preflight(lease.offer_id, lease.claim_token, now=NOW)

    def test_direct_ack_rejects_multislot_after_policy_opt_in(self):
        path, legacy, offered = self._legacy_multislot_offer()
        lease = legacy.claim_outbox(now=NOW)[0]
        self.assertEqual(lease.offer_id, offered.offer_id)
        self._enable_persisted_single_slot(path)
        with legacy.agenda.lock:
            with self.assertRaisesRegex(ValueError, 'inactive lease'):
                legacy.outbox.acknowledge(lease.offer_id, lease.claim_token, now=NOW)
            self.assertEqual(legacy.agenda.lock.db.execute(
                'SELECT status FROM cascade_outbox WHERE clinic_id=? AND offer_id=?',
                ('clinica', lease.offer_id)).fetchone(), ('leased',))


if __name__ == '__main__':
    unittest.main()
