"""Existing serialized agenda + fake read-only DBAPI, never a real database."""
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from unittest.mock import Mock, patch

from tests import test_google_operator_calendar_reader as fixtures
from nexus_adaptacao.durable_agenda import _dump
from nexus_adaptacao.google_operator_availability import GoogleOperatorAvailability
from nexus_adaptacao.google_operator_schedule_source import (
    AuthenticatedScheduleRequest, DurableAgendaScheduleSource,
)
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.rules import Appointment, Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

NOW = fixtures.NOW


class FakeConnection:
    in_transaction = False
    def __init__(self, row):
        self.row, self.calls, self.closed, self.guard = row, [], False, (1,)
    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if sql == 'PRAGMA query_only':
            return Mock(fetchone=lambda: self.guard)
        if sql != 'SELECT payload, version FROM agenda_state WHERE clinic_id=?':
            raise AssertionError('Unexpected mutation or query')
        return Mock(fetchone=lambda: self.row)
    def close(self):
        self.closed = True


class ScheduleSourceTests(unittest.TestCase):
    def setUp(self):
        blocker = patch('sqlite3.connect', side_effect=AssertionError('Real DB forbidden'))
        blocker.start()
        self.addCleanup(blocker.stop)
        self.fixture = fixtures.OperatorCalendarReaderTests()
        self.fixture.setUp()
        self.service = ServiceProfile('service', 'specialty', 30,
            buffer_before_minutes=5, buffer_after_minutes=10)
        self.slot = Slot('slot', 'service', 'pro', 'unit', NOW + timedelta(hours=1),
                         NOW + timedelta(hours=2), frozenset({'room'}))
        self.patient = ClientPreference('synthetic-patient', 'service', True)
        self.agenda = SimulatedAgenda((self.service,),
            (Practitioner('pro', frozenset({'specialty'})),), (self.slot,), (self.patient,))
        self.selection = AuthenticatedScheduleRequest(self.fixture.context,
            self.patient.request(), 'request-1', NOW, NOW + timedelta(days=1),
            NOW + timedelta(minutes=10))
        self.requests = Mock(side_effect=lambda *_: self.selection)
        self.connections = []
        def connect():
            c = FakeConnection((_dump(self.agenda), 1))
            self.connections.append(c)
            return c
        self.connect = Mock(side_effect=connect)

    def source(self, **overrides):
        kwargs = dict(connect=self.connect,
            mappings={('clinic', self.fixture.context.calendar_id): self.fixture.policy.scope},
            request_resolver=self.requests, clock=self.fixture.clock, enabled=True)
        kwargs.update(overrides)
        return DurableAgendaScheduleSource(**kwargs)

    def load(self, source=None):
        return (source or self.source())(self.fixture.context, self.fixture.policy)

    def reject(self, source=None):
        with self.assertRaises(CalendarReadOnlyError) as got:
            self.load(source)
        self.assertEqual(str(got.exception), 'Configured schedule unavailable')
        self.assertIsNone(got.exception.__cause__)

    def test_stable_version_ttl_exact_clinic_and_readonly_queries(self):
        a = self.load()
        self.fixture.clock.return_value = NOW + timedelta(seconds=1)
        b = self.load()
        self.assertEqual(a, b)
        self.assertEqual(a.valid_until, self.selection.valid_until)
        self.assertEqual(a.slots, (self.slot,))
        for c in self.connections:
            self.assertTrue(c.closed)
            self.assertEqual(c.calls[-1][1], ('clinic',))
            self.assertEqual(len(c.calls), 2)
        self.selection = replace(self.selection, revision='request-2')
        self.assertNotEqual(self.load().schedule_version, a.schedule_version)

    def test_preserves_bookings_buffers_resources_external_blockers_and_holds(self):
        self.agenda.bookings['booked'] = Booking('booked', 'synthetic-patient', 'service', 'slot')
        ext = Appointment('external', 'other', 'other-pro', 'unit',
            self.slot.start, self.slot.end, frozenset({'room'}))
        hold = replace(ext, appointment_id='hold')
        self.agenda.external_blockers['external'] = ext
        self.agenda.internal_holds['hold'] = hold
        snapshot = self.load()
        by_id = {a.appointment_id: a for a in snapshot.local_appointments}
        self.assertEqual(set(by_id), {'booked', 'external', 'hold'})
        self.assertEqual(by_id['booked'].buffer_before_minutes, 5)
        self.assertEqual(by_id['booked'].buffer_after_minutes, 10)
        self.assertEqual(by_id['booked'].resource_ids, frozenset({'room'}))
        self.assertEqual(by_id['external'].professional_id, 'other-pro')

    def test_missing_unknown_duplicate_or_legacy_state_never_means_empty(self):
        raw = json.loads(_dump(self.agenda))
        variants = [None, (_dump(self.agenda), 2), ('x' * 2_000_001, 1),
            ('{"services":{},"services":{}}', 1),
            (json.dumps({k: v for k, v in raw.items() if k != 'internal_holds'}), 1),
            (json.dumps(dict(raw, unknown={})), 1)]
        duplicated = json.loads(_dump(self.agenda))
        duplicated['slots']['items'] *= 2
        variants.append((json.dumps(duplicated), 1))
        unknown_field = json.loads(_dump(self.agenda))
        unknown_field['slots']['items'][0][1]['fields']['unknown'] = True
        variants.append((json.dumps(unknown_field), 1))
        for row in variants:
            with self.subTest(row_type=type(row).__name__):
                c = FakeConnection(row)
                self.reject(self.source(connect=lambda: c))
                self.assertTrue(c.closed)

    def test_default_off_mapping_wrong_request_or_consent_stops_before_db(self):
        self.reject(self.source(enabled=False))
        self.requests.assert_not_called()
        self.reject(self.source(mappings={('other-clinic', self.fixture.context.calendar_id):
                                         self.fixture.policy.scope}))
        self.requests.assert_not_called()
        self.selection = replace(self.selection,
            context=replace(self.fixture.context, clinic_id='other-clinic'))
        self.reject()
        self.connect.assert_not_called()
        self.selection = replace(self.selection, context=self.fixture.context,
                                 request=replace(self.patient.request(), contact_authorized=False))
        self.reject()  # stale/different request cannot override stored preference

    def test_query_only_and_fresh_connection_required_no_setting_changes(self):
        for guard, in_transaction in (((0,), False), ((True,), False), ((1,), True)):
            c = FakeConnection((_dump(self.agenda), 1))
            c.guard, c.in_transaction = guard, in_transaction
            self.reject(self.source(connect=lambda: c))
            self.assertEqual(c.calls, [('PRAGMA query_only', ())])
            self.assertTrue(c.closed)

    def test_expiry_during_read_and_changed_occupancy_version(self):
        a = self.load()
        self.agenda.internal_holds['hold'] = Appointment('hold', 'other', 'pro', 'unit',
                                                       self.slot.start, self.slot.end)
        self.assertNotEqual(a.schedule_version, self.load().schedule_version)
        def delayed():
            self.fixture.clock.return_value = self.selection.valid_until
            return FakeConnection((_dump(self.agenda), 1))
        self.reject(self.source(connect=delayed))

    def test_composes_existing_availability_without_empty_hold_fallback(self):
        adapter = GoogleOperatorAvailability(reader=self.fixture.reader(enabled=True),
            resolve_operator=self.fixture.resolver, load_read_policy=self.fixture.policies,
            load_schedule=self.source(), clock=self.fixture.clock, enabled=True)
        self.assertEqual(len(adapter.query(self.fixture.env).options), 1)
        self.agenda.internal_holds['hold'] = Appointment('hold', 'other', 'pro', 'unit',
                                                       self.slot.start, self.slot.end)
        self.assertEqual(adapter.query(self.fixture.env).options, ())

    def test_active_booking_cannot_shrink_occupancy_with_another_service(self):
        self.agenda.services['short'] = replace(self.service, service_id='short',
            duration_minutes=1, buffer_before_minutes=0, buffer_after_minutes=0)
        self.agenda.patients['other'] = ClientPreference('other', 'short', True)
        self.agenda.slots['occupied'] = replace(self.slot, slot_id='occupied',
            start=NOW + timedelta(minutes=45), end=NOW + timedelta(minutes=90))
        self.agenda.bookings['booked'] = Booking('booked', 'other', 'short', 'occupied')
        adapter = GoogleOperatorAvailability(reader=self.fixture.reader(enabled=True),
            resolve_operator=self.fixture.resolver, load_read_policy=self.fixture.policies,
            load_schedule=self.source(), clock=self.fixture.clock, enabled=True)
        with self.assertRaises(CalendarReadOnlyError):
            adapter.query(self.fixture.env)
        self.fixture.pages.assert_not_called()

    def test_malformed_active_references_denied_but_cancelled_history_ignored(self):
        original = Booking('booked', 'synthetic-patient', 'service', 'slot')
        for change in ({'slot_id': 'missing'}, {'service_id': 'missing'},
                       {'patient_token': 'missing'}, {'status': 'unrecognized'}):
            with self.subTest(change=change):
                self.agenda.bookings['booked'] = replace(original, **change)
                self.reject()
        self.agenda.bookings['booked'] = replace(original, status='cancelled',
            service_id='old-service', slot_id='old-slot', patient_token='old-patient')
        self.assertEqual(self.load().local_appointments, ())
