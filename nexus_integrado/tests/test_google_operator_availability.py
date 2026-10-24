"""Focused synthetic read-to-eligibility composition; no provider or database."""
from dataclasses import replace
from datetime import timedelta
import unittest
from unittest.mock import Mock

from tests import test_google_operator_calendar_reader as reader_fixtures
from nexus_adaptacao.google_operator_availability import (
    GoogleOperatorAvailability, OperatorScheduleSnapshot,
)
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.rules import Appointment, OfferRequest, Practitioner, ServiceProfile, Slot

NOW = reader_fixtures.NOW


class OperatorAvailabilityTests(unittest.TestCase):
    def setUp(self):
        # Reuse only the synthetic session/vault/provider fixture, not its tests.
        self.fixture = reader_fixtures.OperatorCalendarReaderTests()
        self.fixture.setUp()
        self.reader = self.fixture.reader(enabled=True)
        self.service = ServiceProfile('service', 'specialty', 30,
            buffer_before_minutes=15, buffer_after_minutes=15)
        slot = Slot('slot', 'service', 'pro', 'unit',
                    NOW + timedelta(hours=1), NOW + timedelta(hours=2))
        self.schedule = OperatorScheduleSnapshot('clinic', self.fixture.policy.scope,
            'revision-1', 'schedule-1', NOW + timedelta(minutes=20),
            NOW, NOW + timedelta(days=1), self.service,
            Practitioner('pro', frozenset({'specialty'})), (slot,), (),
            OfferRequest('service', 'synthetic-patient', True))
        self.schedules = Mock(side_effect=lambda *_: self.schedule)

    def adapter(self, *, enabled=True):
        return GoogleOperatorAvailability(reader=self.reader,
            resolve_operator=self.fixture.resolver, load_read_policy=self.fixture.policies,
            load_schedule=self.schedules, clock=self.fixture.clock, enabled=enabled)

    def query(self):
        return self.adapter().query(self.fixture.env)

    def reject(self):
        with self.assertRaises(CalendarReadOnlyError) as got:
            self.query()
        self.assertEqual(str(got.exception), 'Authorized availability unavailable')
        self.assertIsNone(got.exception.__cause__)

    def test_configured_options_only_no_booking_or_patient_disclosure(self):
        result = self.query()
        self.assertEqual([o.slot_id for o in result.options], ['slot'])
        self.assertEqual(result.options[0].ends_at - result.options[0].begins_at,
                         timedelta(minutes=30))
        self.assertTrue(result.offerings_not_bookings)
        self.assertFalse(result.reservation_stored)
        self.assertFalse(result.booking_performed)
        self.assertNotIn('synthetic-patient', repr(result))
        self.assertNotIn(self.fixture.credential.access_token, repr(result))
        self.schedule = replace(self.schedule, slots=())
        self.assertEqual(self.query().options, ())

    def test_default_off_and_paused_policy_have_no_provider_calls(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.adapter(enabled=False).query(self.fixture.env)
        self.fixture.sessions.assert_not_called()
        self.schedules.assert_not_called()
        self.fixture.policy = replace(self.fixture.policy, paused=True)
        self.reject()
        self.schedules.assert_not_called()
        self.fixture.pages.assert_not_called()

    def test_wrong_clinic_scope_service_or_incomplete_buffer_coverage_rejected(self):
        original = self.schedule
        for change in (
                {'clinic_id': 'other'},
                {'scope': replace(original.scope, unit_id='other')},
                {'slots': (replace(original.slots[0], professional_id='other'),)},
                {'slots': (replace(original.slots[0], service_id='other'),)},
                {'period_start': original.slots[0].start},
                {'period_end': original.slots[0].start + timedelta(minutes=30)},
                {'valid_until': NOW}):
            with self.subTest(change=change):
                self.schedule = replace(original, **change)
                self.reject()
        self.fixture.pages.assert_not_called()

    def test_google_blockers_use_existing_service_buffers(self):
        # Event ends at 12:55, before 13:00 slot, but inside its 12:45 buffer.
        self.fixture.pages.return_value = {'items': [{'id': 'buffer-event',
            'start': {'dateTime': (NOW + timedelta(minutes=40)).isoformat()},
            'end': {'dateTime': (NOW + timedelta(minutes=55)).isoformat()}}]}
        self.assertEqual(self.query().options, ())

    def test_existing_contact_human_approval_and_cross_professional_patient_rules(self):
        self.schedule = replace(self.schedule,
            request=replace(self.schedule.request, contact_authorized=False))
        self.assertEqual(self.query().options, ())
        self.schedule = replace(self.schedule,
            request=replace(self.schedule.request, contact_authorized=True),
            service=replace(self.service, requires_human_approval=True))
        self.assertEqual(self.query().options, ())
        self.schedule = replace(self.schedule, service=self.service,
            local_appointments=(Appointment('local', 'synthetic-patient', 'other-pro',
                'other-unit', NOW + timedelta(hours=1), NOW + timedelta(hours=2)),))
        self.assertEqual(self.query().options, ())

    def test_schedule_change_during_read_or_final_lookup_discards_options(self):
        original = self.schedule
        def page(*_):
            self.schedule = replace(original, schedule_version='schedule-2')
            return {'items': []}
        self.fixture.pages.side_effect = page
        self.reject()
        self.fixture.pages.side_effect = None
        self.schedule = original
        self.schedules.side_effect = [original, replace(original, slots=())]
        self.reject()  # even if a broken repository fails to advance version
        self.assertEqual(self.fixture.pages.call_count, 2)

    def test_policy_change_or_expiry_at_final_schedule_read_discards_options(self):
        # The final policy lookup occurs before the final schedule lookup;
        # expiry during that lookup must be checked at completion.
        calls = []
        def schedule(*_):
            calls.append(1)
            if len(calls) == 2:
                self.fixture.clock.return_value = NOW + timedelta(minutes=21)
            return self.schedule
        self.schedules.side_effect = schedule
        self.reject()
        self.assertEqual(self.fixture.pages.call_count, 1)
        self.fixture.clock.return_value = NOW
        calls.clear()
        def revoke(*_):
            calls.append(1)
            if len(calls) == 2:
                self.fixture.policy = replace(self.fixture.policy, permission_version='revision-2')
            return self.schedule
        self.schedules.side_effect = revoke
        self.reject()
        self.assertEqual(self.fixture.pages.call_count, 2)
