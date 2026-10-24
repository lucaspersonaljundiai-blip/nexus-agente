"""Integration regressions against the local DurableAgenda/CascadeEngine.

No Google/Meta/Render calls: every case uses fictitious bookings in SQLite.
"""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_cascade import NOW, original
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda


class SingleSlotCascadeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'strict.sqlite'
        DurableAgenda.create(self.path, 'pilot', original())

    def engine(self, clinic='pilot', **kwargs):
        return CascadeEngine(DurableAgenda.open(self.path, clinic),
                             refresh=lambda now: None, **kwargs)

    @staticmethod
    def add_compatible_second_option(engine):
        with engine.agenda.lock:
            first = engine.agenda.slots['d1']
            engine.agenda.slots['extra'] = replace(
                first, slot_id='extra',
                start=first.start + timedelta(hours=2),
                end=first.end + timedelta(hours=2))

    def test_pilot_reopen_cannot_disable_persisted_single_slot(self):
        strict = self.engine(single_slot=True, persist_single_slot=True)
        self.add_compatible_second_option(strict)
        with self.assertRaisesRegex(ValueError, 'relax'):
            self.engine(single_slot=False)
        offer = self.engine().cancel('ba', now=NOW).newly_prepared[0]
        self.assertEqual(offer.option_ids, ('d1',))

    def test_worker_created_before_opt_in_observes_stricter_policy(self):
        old = self.engine(single_slot=False)
        self.add_compatible_second_option(old)
        self.engine(single_slot=True, persist_single_slot=True)
        offer = old.cancel('ba', now=NOW).newly_prepared[0]
        self.assertEqual(offer.option_ids, ('d1',))
        # Mutable legacy attribute must not override a clinic-wide guard.
        old.single_slot = False
        with old.agenda.lock:
            self.assertTrue(old._single_slot_required())

    def test_prepared_legacy_multislot_menu_is_invalidated(self):
        old = self.engine(single_slot=False)
        self.add_compatible_second_option(old)
        offered = old.cancel('ba', now=NOW).newly_prepared[0]
        self.assertIn('extra', offered.option_ids)
        self.engine(single_slot=True, persist_single_slot=True)
        result = old.tick(now=NOW)
        self.assertEqual(DurableAgenda.open(self.path, 'pilot').offers[offered.offer_id].status,
                         'stale')
        self.assertTrue(all(len(new.option_ids) == 1 for new in result.newly_prepared))
        self.assertEqual(DurableAgenda.open(self.path, 'pilot').bookings['bb'].slot_id, 'd2')

    def test_prepared_multislot_reply_without_tick_is_rejected(self):
        old = self.engine(single_slot=False)
        self.add_compatible_second_option(old)
        offered = old.cancel('ba', now=NOW).newly_prepared[0]
        self.assertIn('extra', offered.option_ids)
        self.engine(single_slot=True, persist_single_slot=True)
        decided = old.respond(offered.offer_id, 'd1', now=NOW)
        self.assertEqual(decided.decision['status'], 'rejected')
        self.assertEqual(DurableAgenda.open(self.path, 'pilot').bookings['bb'].slot_id, 'd2')

    def test_unconfigured_clinic_keeps_legacy_multislot(self):
        old = self.engine(single_slot=False)
        self.add_compatible_second_option(old)
        offered = old.cancel('ba', now=NOW).newly_prepared[0]
        self.assertIn('extra', offered.option_ids)

    def test_opt_in_rolls_back_if_outer_transaction_fails(self):
        old = self.engine(single_slot=False)
        with self.assertRaisesRegex(RuntimeError, 'rollback'):
            with old.agenda.lock:
                CascadeEngine(old.agenda, refresh=lambda now: None,
                              single_slot=True, persist_single_slot=True)
                raise RuntimeError('rollback')
        with old.agenda.lock:
            self.assertFalse(old._single_slot_required())
        self.engine(single_slot=False)  # Not rejected; policy never committed.

    def test_persisted_opt_in_is_clinic_scoped(self):
        self.engine(single_slot=True, persist_single_slot=True)
        DurableAgenda.create(self.path, 'other', original())
        other = self.engine('other', single_slot=False)
        with other.agenda.lock:
            self.assertFalse(other._single_slot_required())

    def test_persist_single_slot_requires_boolean(self):
        for invalid in (1, None, 'yes'):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                self.engine(persist_single_slot=invalid)


if __name__ == '__main__':
    unittest.main()
