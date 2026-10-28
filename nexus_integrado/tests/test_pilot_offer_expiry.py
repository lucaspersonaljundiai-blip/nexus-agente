"""Five-minute pilot offers: durable deadline and no late mock calendar write."""
from datetime import timedelta
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from pilot_flow_scenario import PilotLab
from nexus_adaptacao.advance_bridge import AdvanceRejected
from nexus_adaptacao.booking_bridge import BridgeRejected
from nexus_adaptacao.cascade import CascadeEngine


class PilotOfferExpiryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.lab = PilotLab(temporary.name)

    def offer(self, *, new_booking=False):
        self.lab.cancel_ana()
        offer = self.lab.next_offer('bruno', 'H1', 0)
        if not new_booking:
            return offer, self.lab.advance, 'H1'
        self.lab.advance.submit(offer.offer_id, 'H1', 'move-bruno', now=self.lab.now)
        offer = self.lab.next_offer('carla', 'H2', 1)
        self.lab.advance.submit(offer.offer_id, 'H2', 'move-carla', now=self.lab.now)
        return self.lab.next_offer('diego', 'H3', 2), self.lab.booking, 'H3'

    def provider_snapshot(self):
        with sqlite3.connect(self.lab.root / 'provider.sqlite') as db:
            return tuple((table, tuple(db.execute('SELECT * FROM ' + table + ' ORDER BY 1,2')))
                         for table in ('mock_events', 'mock_operations', 'mock_revisions'))

    def assert_late_rejected(self, *, new_booking, seconds, restart=False):
        offer, bridge, target = self.offer(new_booking=new_booking)
        before_positions = self.lab.positions()
        before_provider = self.provider_snapshot()
        now = self.lab.now + timedelta(seconds=seconds)
        if restart:
            self.lab.reopen()
            bridge = self.lab.booking if new_booking else self.lab.advance
        error = BridgeRejected if new_booking else AdvanceRejected
        with self.assertRaises(error):
            bridge.submit(offer.offer_id, target, 'too-late', now=now)
        self.assertEqual(self.lab.positions(), before_positions)
        self.assertEqual(self.provider_snapshot(), before_provider)
        self.assertFalse(self.lab.agenda.internal_holds)

    def test_initial_and_cascade_offers_store_exact_five_minute_deadline(self):
        offer, _, _ = self.offer()
        self.lab.reopen()
        with self.lab.agenda.lock:
            self.assertEqual(len(self.lab.agenda.offers), 4)
            for stored in self.lab.agenda.offers.values():
                self.assertEqual(stored.expires_at - stored.created_at, timedelta(seconds=300))
            self.assertEqual(self.lab.agenda.offers[offer.offer_id].expires_at.isoformat(),
                             offer.expires_at)

    def test_move_confirmed_just_before_expiry(self):
        offer, bridge, target = self.offer()
        result = bridge.submit(offer.offer_id, target, 'on-time',
                               now=self.lab.now + timedelta(seconds=299, microseconds=999999))
        self.assertEqual(result.status, 'confirmed')
        self.assertEqual(self.lab.positions()['bruno'], 'H1')

    def test_move_rejected_at_exact_expiry_without_tick(self):
        self.assert_late_rejected(new_booking=False, seconds=300)

    def test_move_rejected_after_expiry_and_restart(self):
        self.assert_late_rejected(new_booking=False, seconds=301, restart=True)

    def test_new_booking_confirmed_just_before_expiry(self):
        offer, bridge, target = self.offer(new_booking=True)
        result = bridge.submit(offer.offer_id, target, 'on-time',
                               now=self.lab.now + timedelta(seconds=299, microseconds=999999))
        self.assertEqual(result.status, 'confirmed')
        self.assertEqual(self.lab.positions()['diego'], 'H3')

    def test_new_booking_rejected_at_exact_expiry_without_tick(self):
        self.assert_late_rejected(new_booking=True, seconds=300)

    def test_new_booking_rejected_after_expiry_and_restart(self):
        self.assert_late_rejected(new_booking=True, seconds=301, restart=True)

    def test_selection_before_expiry_does_not_extend_confirmation_deadline(self):
        offer, bridge, target = self.offer(new_booking=True)
        before = self.provider_snapshot()
        selected = bridge.request(offer.offer_id, target, 'selected-before-expiry',
                                  now=self.lab.now + timedelta(seconds=299))
        self.assertEqual(selected.status, 'requested')
        self.assertEqual(self.provider_snapshot(), before)
        self.lab.reopen()
        with self.assertRaises(BridgeRejected):
            self.lab.booking.stage(offer.offer_id, target, 'selected-before-expiry',
                                   now=self.lab.now + timedelta(seconds=300))
        self.assertNotIn('diego', self.lab.positions())
        self.assertEqual(self.provider_snapshot(), before)

    def test_restart_does_not_renew_existing_deadline(self):
        offer, _, _ = self.offer()
        with self.lab.agenda.lock:
            deadline = self.lab.agenda.offers[offer.offer_id].expires_at
        self.lab.now += timedelta(seconds=299)
        self.lab.reopen()
        self.lab.engine.tick(now=self.lab.now)
        with self.lab.agenda.lock:
            self.assertEqual(self.lab.agenda.offers[offer.offer_id].expires_at, deadline)
        self.lab.now += timedelta(seconds=1)
        self.lab.engine.tick(now=self.lab.now)
        with self.lab.agenda.lock:
            self.assertEqual(self.lab.agenda.offers[offer.offer_id].status, 'expired')
        self.assertEqual(self.lab.positions()['bruno'], 'H2')

    def test_explicit_short_ttl_does_not_change_legacy_cascade_default(self):
        self.lab.cancel_ana()
        engine = CascadeEngine(self.lab.agenda, refresh=lambda now: None)
        offered = engine.tick(now=self.lab.now).newly_prepared[0]
        with self.lab.agenda.lock:
            stored = self.lab.agenda.offers[offered.offer_id]
            self.assertEqual(stored.expires_at - stored.created_at, timedelta(minutes=20))

    def test_invalid_cascade_lifetime_is_rejected_before_dispatch(self):
        for value in (True, False, 0, -1, 5.0, '5', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CascadeEngine(self.lab.agenda, refresh=lambda now: None,
                              offer_ttl_minutes=value)

    def test_invalid_direct_vacancy_lifetime_is_rejected(self):
        self.lab.cancel_ana()
        for value in (True, False, 0, -1, 5.0, '5', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.lab.agenda.next_offer_for_vacancy('H1', now=self.lab.now,
                                                      ttl_minutes=value)
        with self.lab.agenda.lock:
            self.assertFalse(any(o.status == 'pending' for o in self.lab.agenda.offers.values()))


if __name__ == '__main__':
    unittest.main()
