"""Fresh post-click Google occupancy tests, entirely synthetic and offline."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from scripts.v6_fresh_prewrite_availability import V6FinalSlotReadAuthority
from scripts.v6_independent_booking import Request
from scripts.v6_pg_offer_store import StoredOffer
from scripts.v6_reused_menus import V6Offer
from nexus_integrado.nexus_adaptacao.rules import Slot, Appointment
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent


class V6PrewriteAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 14, tzinfo=timezone.utc)
        self.slot = Slot(
            "ci-slot-001", "ci-service", "ci-professional", "ci-unit",
            self.now + timedelta(hours=2),
            self.now + timedelta(hours=2, minutes=30),
            source_version="rules-v1")
        self.run_id = "nia-v6-ci-prewrite"
        self.req = Request(self.run_id, "ci-clinic", "ci-operation", self.slot.slot_id)
        self.offer = V6Offer(
            self.run_id, "ci-clinic", "a"*64, "ci-offer",
            self.now + timedelta(minutes=10),
            ((self.slot.slot_id, self.slot.start.isoformat()),))
        self.snapshot = StoredOffer(
            self.offer, "CONFIRMED", self.slot.slot_id, "b"*64, "c"*64)
        self.intent = WriteIntent(
            self.req.clinic_id, "ci-calendar@example.com",
            self.slot.professional_id, self.slot.unit_id,
            self.run_id + ":" + self.req.operation_ref,
            self.req.operation_ref, "create", self.slot.start, self.slot.end)
        self.blockers = ()
        self.read_count = [0]
        self.permission = [True]
        self.revoked_during_get = [False]
        self.fetched_at = [self.now]

    def reader(self, calendar, professional, unit, start, end):
        self.read_count[0] += 1
        if self.revoked_during_get[0]:
            self.permission[0] = False
        return GoogleBusySnapshot(
            calendar, professional, unit, start, end, self.fetched_at[0],
            self.blockers, "synthetic-current-busy")

    def authority(self):
        return V6FinalSlotReadAuthority(
            trusted_slot=self.slot, calendar_id=self.intent.calendar_id,
            clock=lambda: self.now, read_busy_fresh=self.reader,
            local_authority=lambda *_: self.permission[0])

    def test_rechecks_google_each_time_and_allows_fresh_empty(self):
        guard = self.authority()
        self.assertTrue(guard(self.req, self.snapshot, self.intent))
        self.assertTrue(guard(self.req, self.snapshot, self.intent))
        self.assertEqual(self.read_count[0], 2)

    def test_other_patient_books_during_two_clicks_blocks(self):
        guard = self.authority()
        self.assertTrue(guard(self.req, self.snapshot, self.intent))
        self.blockers = (Appointment(
            "another-booking", "synthetic", self.slot.professional_id,
            self.slot.unit_id,
            self.slot.start+timedelta(minutes=5),
            self.slot.end+timedelta(minutes=5)),)
        self.assertFalse(guard(self.req, self.snapshot, self.intent))
        self.assertEqual(self.read_count[0], 2)

    def test_provider_buffer_blocks_neighboring_slot(self):
        self.blockers = (Appointment(
            "another-booking", "synthetic", self.slot.professional_id,
            self.slot.unit_id, self.slot.end, self.slot.end+timedelta(minutes=20),
            buffer_before_minutes=5),)
        self.assertFalse(self.authority()(self.req, self.snapshot, self.intent))

    def test_wrong_slot_or_intent_time_rejected_before_read(self):
        self.assertFalse(self.authority()(
            replace(self.req, slot_id="different-slot"), self.snapshot,
            self.intent))
        self.assertFalse(self.authority()(
            self.req, self.snapshot, replace(
                self.intent, start=self.intent.start+timedelta(minutes=10))))
        self.assertFalse(self.authority()(
            self.req, self.snapshot, replace(
                self.intent, calendar_id="different@example.com")))
        self.assertEqual(self.read_count[0], 0)

    def test_prewrite_uses_the_second_day_selected_slot(self):
        second = replace(self.slot, slot_id='second-day', start=self.slot.start+timedelta(days=1),
                         end=self.slot.end+timedelta(days=1))
        options = self.offer.options + ((second.slot_id,second.start.isoformat()),)
        snapshot = replace(self.snapshot, offer=replace(self.offer, options=options),
                           selected_slot=second.slot_id)
        request = replace(self.req, slot_id=second.slot_id)
        intent = replace(self.intent, start=second.start, end=second.end)
        guard = V6FinalSlotReadAuthority(trusted_slot=self.slot, additional_slots=(second,),
            calendar_id=self.intent.calendar_id, clock=lambda:self.now, read_busy_fresh=self.reader,
            local_authority=lambda *_:True)
        self.assertFalse(guard(request,snapshot,self.intent))
        self.assertTrue(guard(request,snapshot,intent))
        self.assertEqual(self.read_count[0],1)

    def test_local_revocation_before_and_after_read(self):
        self.permission[0] = False
        self.assertFalse(self.authority()(self.req, self.snapshot, self.intent))
        self.assertEqual(self.read_count[0], 0)
        self.permission[0] = True
        self.revoked_during_get[0] = True
        self.assertFalse(self.authority()(self.req, self.snapshot, self.intent))
        self.assertEqual(self.read_count[0], 1)

    def test_stale_google_evidence_not_authority(self):
        self.fetched_at[0] = self.now - timedelta(minutes=3)
        self.assertFalse(self.authority()(self.req, self.snapshot, self.intent))

    def test_no_new_google_read_during_outage_returns_false(self):
        guard = V6FinalSlotReadAuthority(
            trusted_slot=self.slot, calendar_id=self.intent.calendar_id,
            clock=lambda: self.now,
            read_busy_fresh=lambda *args: (_ for _ in ()).throw(
                OSError("private provider unavailable")),
            local_authority=lambda *_: True)
        self.assertFalse(guard(self.req, self.snapshot, self.intent))

    def test_only_explicit_versioned_slot_can_be_bound(self):
        with self.assertRaises(PermissionError):
            V6FinalSlotReadAuthority(
                trusted_slot=replace(self.slot, source_version=""),
                calendar_id=self.intent.calendar_id, clock=lambda: self.now,
                read_busy_fresh=self.reader, local_authority=lambda *_: True)


if __name__ == "__main__":
    unittest.main()
