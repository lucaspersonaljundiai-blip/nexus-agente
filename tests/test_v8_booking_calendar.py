"""Native V8 Calendar boundaries; signed historical fixture, fake HTTP only."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from urllib.error import HTTPError

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import TestCalendarGrant, WriteIntent
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from scripts.v8_booking_calendar import (
    NativeBookingCalendar, NativeMutationCapability, NativeReadCapability,
)
from scripts.v8_booking_changes import ChangeIntent, CurrentBooking, PROTECTED_SESSION
from scripts.v8_booking_origin import load_booking_origin
from scripts.v8_session_briefing import BookingPosition
from tests.test_v8_booking_origin import historical_fixture, KEY, SECRET, at


NOW = at(3600)
TOKEN = 'native-calendar-test-only-' + 'x' * 40


class Response:
    def __init__(self, status=200, body=None):
        self.status = status
        self.raw = body if type(body) is bytes else json.dumps(body).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, maximum):
        return self.raw[:maximum]


class NativeBookingCalendarTests(unittest.TestCase):
    def setUp(self):
        history, _ = historical_fixture()
        self.origin = load_booking_origin(history, 'v8s-origin-unit-test',
            app_secret=SECRET, digest_key=KEY, now=NOW, enabled=True)
        self.assertIsNotNone(self.origin)
        self.now = NOW
        self.read_allowed = self.mutation_allowed = self.admitted = self.lock_allowed = True
        self.calls, self.capability_calls, self.lock_events, self.admissions = [], [], [], []
        self.queued, self.on_network, self.available_result = [], None, True
        o = self.origin
        self.grant = TestCalendarGrant(o.clinic_id, o.calendar_id, o.professional_id, o.unit_id,
            NOW + timedelta(hours=2), TOKEN, WRITE_SCOPES, True)
        self.intent = ChangeIntent('native-calendar-change', 'RESCHEDULE', o.session_id,
            o.origin_sha256, o.booking_id, 0, o.clinic_id, o.calendar_id, o.professional_id,
            o.unit_id, o.event_id, '"v1"', o.starts_at, o.ends_at,
            o.starts_at + timedelta(hours=1), o.ends_at + timedelta(hours=1),
            NOW + timedelta(minutes=2), 'a' * 64, self.original().fingerprint)
        self.event = self.event_for(self.original(), etag='"v1"')

    def original(self):
        o = self.origin
        return WriteIntent(o.clinic_id, o.calendar_id, o.professional_id, o.unit_id,
            o.booking_id, o.operation_ref, 'create', o.starts_at, o.ends_at)

    def provider_intent(self):
        o, i = self.origin, self.intent
        return WriteIntent(o.clinic_id, o.calendar_id, o.professional_id, o.unit_id,
            o.booking_id, 'v8change-' + i.intent_sha256[:48],
            'cancel' if i.kind == 'CANCEL' else 'reschedule',
            i.old_starts_at if i.kind == 'CANCEL' else i.target_starts_at,
            i.old_ends_at if i.kind == 'CANCEL' else i.target_ends_at, i.expected_etag)

    @staticmethod
    def event_for(intent, *, etag='"v2"'):
        return dict(id=intent.event_id, status='confirmed', summary='NEXUS - TESTE FICTICIO',
            etag=etag, transparency='opaque', eventType='default',
            start={'dateTime': intent.start.isoformat()}, end={'dateTime': intent.end.isoformat()},
            extendedProperties={'private': {'nexusOwner': intent.owner, 'nexusIntent': intent.fingerprint}})

    def read_access(self, origin):
        self.capability_calls.append(('READ', origin.origin_sha256))
        return NativeReadCapability(self.grant, lambda: self.read_allowed)

    def mutation_access(self, origin, intent):
        self.capability_calls.append(('MUTATE', intent.intent_sha256))
        return NativeMutationCapability(origin.origin_sha256, intent.intent_sha256, intent.kind,
            self.grant, intent.expires_at, lambda: self.mutation_allowed)

    @contextmanager
    def lock(self, binding):
        self.lock_events.append(('ENTER', deepcopy(binding)))
        try:
            yield self.lock_allowed
        finally:
            self.lock_events.append(('EXIT', deepcopy(binding)))

    def admission(self, intent):
        self.admissions.append(intent)
        return self.admitted and intent == self.intent

    def available(self, origin, current, target):
        self.assertEqual(origin, self.origin)
        if target is None:
            return (dict(slot_id='new-slot', start=self.intent.target_starts_at.isoformat(),
                         end=self.intent.target_ends_at.isoformat()),)
        self.assertEqual(target, (self.intent.target_starts_at, self.intent.target_ends_at))
        self.assertEqual(self.lock_events[-1][0], 'ENTER')
        return self.available_result

    def opener(self, request, timeout):
        self.calls.append((request.method, request.full_url, dict(request.headers), request.data))
        if self.on_network is not None:
            self.on_network(request.method)
        if self.queued:
            value = self.queued.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        if request.method == 'GET':
            return Response(body=self.event)
        self.assertEqual(self.lock_events[-1][0], 'ENTER')
        if request.method == 'PATCH':
            self.event = self.event_for(self.provider_intent())
            return Response(body=self.event)
        if request.method == 'DELETE':
            return Response(204, b'')
        self.fail('No CREATE or unrelated network request is permitted')

    def calendar(self, **changes):
        args = dict(read_access=self.read_access, mutation_access=self.mutation_access,
            availability=self.available, resource_lock=self.lock, clock=lambda: self.now,
            enabled=True, open_request=self.opener)
        args.update(changes)
        return NativeBookingCalendar(**args)

    def current(self, **changes):
        o = self.origin
        return replace(CurrentBooking(o.origin_sha256, o.session_id, o.booking_id, 0,
            o.calendar_id, o.event_id, '"v1"', o.starts_at, o.ends_at, True, False, 'b' * 64,
            None, self.original().fingerprint), **changes)

    def position(self, **changes):
        o = self.origin
        return replace(BookingPosition(o.origin_sha256, 0, o.starts_at, o.ends_at,
            True, False, 'b' * 64, '"v1"', self.original().fingerprint), **changes)

    def execute(self, **changes):
        return self.calendar(**changes).execute_change(self.origin, self.intent, admission=self.admission)

    def test_disabled_adapter_performs_no_capability_lock_or_network_work(self):
        calendar = self.calendar(enabled=False)
        self.assertIsNone(calendar.read_current(self.origin))
        self.assertIsNone(calendar.briefing_readback(self.origin, self.position()))
        self.assertEqual(calendar.availability(self.origin), ())
        self.assertEqual(calendar.execute_change(self.origin, self.intent, admission=self.admission).state, 'REJECTED')
        self.assertEqual(calendar.reconcile_change(self.origin, self.intent).state, 'UNKNOWN')
        self.assertEqual((self.calls, self.capability_calls, self.lock_events), ([], [], []))

    def test_read_and_briefing_are_bound_get_only_and_do_not_obtain_mutation_capability(self):
        calendar = self.calendar()
        proof = calendar.read_current(self.origin)
        self.assertEqual((proof.event_id, proof.etag, proof.provider_fingerprint),
            (self.origin.event_id, '"v1"', self.original().fingerprint))
        briefing = calendar.briefing_readback(self.origin, self.position())
        self.assertEqual((briefing.event_id, briefing.booking_id), (self.origin.event_id, self.origin.booking_id))
        self.assertEqual([call[0] for call in self.calls], ['GET', 'GET'])
        self.assertTrue(all(call[0] == 'READ' for call in self.capability_calls))
        self.assertEqual(self.lock_events, [])

    def test_read_capability_never_substitutes_for_native_mutation_capability(self):
        result = self.execute(mutation_access=lambda origin, intent: self.read_access(origin))
        self.assertEqual(result.state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_mutation_capability_must_match_exact_origin_intent_kind_and_deadline(self):
        capability = self.mutation_access(self.origin, self.intent)
        for changes in ({'origin_sha256': 'f' * 64}, {'intent_sha256': 'f' * 64},
                        {'kind': 'CANCEL'}, {'not_after': self.now},
                        {'grant': replace(self.grant, calendar_id='unrelated-calendar')},
                        {'grant': replace(self.grant, enabled=False)}):
            with self.subTest(changes=changes):
                bad = replace(capability, **changes)
                self.assertEqual(self.execute(mutation_access=lambda *_: bad).state, 'REJECTED')
                self.assertEqual(self.calls, [])

    def test_pending_cancelled_or_wrong_current_projection_stops_before_get(self):
        calendar = self.calendar()
        for changes in ({'pending_change': True}, {'active': False}, {'origin_sha256': 'f' * 64},
                        {'calendar_id': 'foreign-calendar'}, {'event_id': 'e' * 64},
                        {'session_id': 'foreign-session'}, {'booking_id': 'foreign-booking'}):
            with self.subTest(changes=changes):
                self.assertIsNone(calendar.read_current(self.origin, self.current(**changes)))
        for changes in ({'pending_change': True}, {'active': False}, {'origin_sha256': 'f' * 64}):
            self.assertIsNone(calendar.briefing_readback(self.origin, self.position(**changes)))
        self.assertEqual((self.calls, self.capability_calls), ([], []))

    def test_revision_after_remarking_requires_exact_new_fingerprint_interval_and_etag(self):
        self.event = self.event_for(self.provider_intent())
        current = self.current(revision=1, starts_at=self.intent.target_starts_at,
            ends_at=self.intent.target_ends_at, etag='"v2"', provider_intent_sha256=self.provider_intent().fingerprint)
        self.assertIsNotNone(self.calendar().read_current(self.origin, current))
        for changes in ({'provider_intent_sha256': 'f' * 64}, {'etag': '"foreign"'},
                        {'starts_at': self.origin.starts_at}, {'provider_intent_sha256': None}):
            self.assertIsNone(self.calendar().read_current(self.origin, replace(current, **changes)))

    def test_get_rejects_foreign_ownership_metadata_interval_or_version(self):
        original = deepcopy(self.event)
        changes = [dict(id='f' * 64), dict(status='cancelled'), dict(summary='Patient details'),
            dict(transparency='transparent'), dict(eventType='outOfOffice'), dict(etag='unquoted'),
            dict(attendees=[{'email': 'fixture@example.test'}]), dict(attendeesOmitted=True),
            dict(recurrence=['RRULE:FREQ=DAILY']), dict(recurringEventId='parent'),
            dict(originalStartTime={'dateTime': self.origin.starts_at.isoformat()}),
            dict(endTimeUnspecified=True), dict(start={'dateTime': self.origin.starts_at.isoformat(), 'date': '2026-11-20'}),
            dict(start={'dateTime': self.origin.starts_at.replace(tzinfo=None).isoformat()}),
            dict(extendedProperties={'private': {'nexusOwner': 'f' * 64, 'nexusIntent': self.original().fingerprint}}),
            dict(extendedProperties={'private': {'nexusOwner': self.original().owner, 'nexusIntent': 'f' * 64}})]
        for change in changes:
            with self.subTest(change=change):
                self.event = original | change
                self.assertIsNone(self.calendar().read_current(self.origin))

    def test_native_patch_requires_lock_admission_current_availability_and_exact_etag(self):
        result = self.execute()
        self.assertEqual(result.state, 'APPLIED')
        self.assertEqual(result.provider_fingerprint, self.provider_intent().fingerprint)
        self.assertEqual([call[0] for call in self.calls], ['GET', 'PATCH'])
        self.assertEqual(self.calls[1][2]['If-match'], self.intent.expected_etag)
        self.assertEqual(self.calls[1][1].split('?', 1)[1], 'sendUpdates=none')
        self.assertGreaterEqual(len(self.admissions), 2)
        self.assertTrue(all(value == self.intent for value in self.admissions))
        self.assertEqual([event[0] for event in self.lock_events], ['ENTER', 'EXIT'])

    def test_denied_lock_admission_or_unavailable_target_never_mutates(self):
        for field in ('lock_allowed', 'admitted', 'mutation_allowed'):
            with self.subTest(field=field):
                setattr(self, field, False)
                self.assertEqual(self.execute().state, 'REJECTED')
                self.assertEqual(self.calls, [])
                setattr(self, field, True)
        self.available_result = False
        self.assertEqual(self.execute().state, 'CONFLICT')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.execute(availability=None).state, 'REJECTED')

    def test_old_approval_expired_intent_wrong_binding_and_protected_booking_never_write(self):
        original = self.intent
        for changes in ({'expires_at': self.now}, {'clinic_id': 'another-clinic'},
                        {'event_id': 'f' * 64}, {'booking_id': 'unrelated-booking'},
                        {'origin_sha256': 'f' * 64}, {'intent_sha256': 'invalid'},
                        {'kind': 'CREATE'}):
            with self.subTest(changes=changes):
                self.intent = replace(original, **changes)
                self.assertEqual(self.execute().state, 'REJECTED')
                self.assertEqual(self.calls, [])
        self.origin = replace(self.origin, session_id=PROTECTED_SESSION)
        self.intent = replace(original, session_id=PROTECTED_SESSION)
        self.assertEqual(self.execute().state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_availability_staleness_and_admission_revocation_during_get_prevent_patch(self):
        self.on_network = lambda method: setattr(self, 'now', NOW + timedelta(seconds=31))
        self.assertEqual(self.execute().state, 'REJECTED')
        self.assertEqual([call[0] for call in self.calls], ['GET'])
        self.now, self.calls = NOW, []
        self.on_network = lambda method: setattr(self, 'admitted', False)
        self.assertEqual(self.execute().state, 'REJECTED')
        self.assertEqual([call[0] for call in self.calls], ['GET'])

    def test_read_expiry_or_revocation_before_and_during_get_fails_closed(self):
        self.read_allowed = False
        self.assertIsNone(self.calendar().read_current(self.origin))
        self.assertEqual(self.calls, [])
        self.read_allowed = True
        self.on_network = lambda method: setattr(self, 'read_allowed', False)
        self.assertIsNone(self.calendar().read_current(self.origin))
        self.read_allowed, self.on_network = True, lambda method: setattr(self, 'now', self.grant.expires_at)
        self.assertIsNone(self.calendar().read_current(self.origin))

    def test_mutation_expiry_or_revocation_after_http_never_produces_a_false_success(self):
        for method in ('GET', 'PATCH'):
            for reason in ('expiry', 'revocation'):
                with self.subTest(method=method, reason=reason):
                    self.now, self.mutation_allowed, self.calls = NOW, True, []
                    self.event = self.event_for(self.original(), etag='"v1"')
                    def revoke(at_method):
                        if at_method == method:
                            if reason == 'expiry':
                                self.now = self.intent.expires_at
                            else:
                                self.mutation_allowed = False
                    self.on_network = revoke
                    self.assertEqual(self.execute().state, 'UNKNOWN')
                    self.assertEqual([call[0] for call in self.calls],
                        ['GET'] if method == 'GET' else ['GET', 'PATCH'])

    def test_admission_loss_during_mutation_yields_unknown_without_another_write(self):
        original = self.intent
        for kind, method in (('RESCHEDULE', 'PATCH'), ('CANCEL', 'DELETE')):
            with self.subTest(kind=kind):
                self.intent = replace(original, kind=kind,
                    target_starts_at=original.target_starts_at if kind == 'RESCHEDULE' else None,
                    target_ends_at=original.target_ends_at if kind == 'RESCHEDULE' else None)
                self.event = self.event_for(self.original(), etag='"v1"')
                self.calls, self.admitted = [], True
                self.on_network = lambda at_method: setattr(self, 'admitted', False) if at_method == method else None
                self.assertEqual(self.execute().state, 'UNKNOWN')
                self.assertEqual([call[0] for call in self.calls], ['GET', method])

    def test_wrong_version_or_prior_fingerprint_never_overwrites(self):
        self.event['etag'] = '"external-version"'
        self.assertEqual(self.execute().state, 'CONFLICT')
        self.assertEqual([call[0] for call in self.calls], ['GET'])
        self.calls, self.event['etag'] = [], '"v1"'
        self.event['extendedProperties']['private']['nexusIntent'] = 'f' * 64
        self.assertEqual(self.execute().state, 'REJECTED')
        self.assertEqual([call[0] for call in self.calls], ['GET'])

    def test_412_is_get_reconciliation_and_never_a_second_patch(self):
        self.queued = [Response(body=self.event), HTTPError('https://fixture.invalid', 412, 'private', {}, None),
                       Response(body=self.event)]
        self.assertEqual(self.execute().state, 'CONFLICT')
        self.assertEqual([call[0] for call in self.calls], ['GET', 'PATCH', 'GET'])

    def test_delete_requires_one_empty_receipt_and_missing_event_is_unknown(self):
        self.intent = replace(self.intent, kind='CANCEL', target_starts_at=None, target_ends_at=None)
        self.assertEqual(self.execute(availability=None).state, 'APPLIED')
        self.assertEqual([call[0] for call in self.calls], ['GET', 'DELETE'])
        self.calls = []
        self.queued = [HTTPError('https://fixture.invalid', 404, 'private', {}, None)]
        self.assertEqual(self.execute().state, 'UNKNOWN')
        self.assertEqual([call[0] for call in self.calls], ['GET'])
        self.calls = []
        self.assertEqual(self.calendar().reconcile_change(self.origin, self.intent).state, 'UNKNOWN')
        self.assertEqual(self.calls, [])

    def test_delete_404_after_valid_preflight_is_still_unknown_not_a_cancellation_receipt(self):
        self.intent = replace(self.intent, kind='CANCEL', target_starts_at=None, target_ends_at=None)
        self.queued = [Response(body=self.event),
            HTTPError('https://fixture.invalid', 404, 'private missing event', {}, None)]
        self.assertEqual(self.execute().state, 'UNKNOWN')
        self.assertEqual([call[0] for call in self.calls], ['GET', 'DELETE'])

    def test_patch_reconciliation_after_original_expiry_is_get_only_with_new_read_access(self):
        self.event = self.event_for(self.provider_intent())
        self.now = self.intent.expires_at + timedelta(minutes=3)
        self.mutation_allowed = False
        result = self.calendar().reconcile_change(self.origin, self.intent)
        self.assertEqual(result.state, 'APPLIED')
        self.assertEqual(result.provider_fingerprint, self.provider_intent().fingerprint)
        self.assertEqual([call[0] for call in self.calls], ['GET'])
        self.assertEqual([call[0] for call in self.capability_calls], ['READ'])
        self.assertEqual(self.lock_events, [])

    def test_patch_reconciliation_requires_exact_own_fingerprint_and_current_read_capability(self):
        self.assertEqual(self.calendar().reconcile_change(self.origin, self.intent).state, 'UNKNOWN')
        self.event = self.event_for(self.provider_intent())
        self.on_network = lambda method: setattr(self, 'read_allowed', False)
        self.assertEqual(self.calendar().reconcile_change(self.origin, self.intent).state, 'UNKNOWN')
        self.assertTrue(all(call[0] == 'GET' for call in self.calls))

    def test_successful_patch_response_and_reconciliation_reject_malformed_event_metadata(self):
        invalid = ({'originalStartTime': {'dateTime': self.intent.target_starts_at.isoformat()}},
                   {'endTimeUnspecified': True},
                   {'start': {'dateTime': self.intent.target_starts_at.isoformat(), 'date': '2026-11-20'}})
        for metadata in invalid:
            with self.subTest(metadata=metadata):
                malformed = self.event_for(self.provider_intent()) | metadata
                self.queued = [Response(body=self.event), Response(body=malformed), Response(body=malformed)]
                self.assertNotEqual(self.execute().state, 'APPLIED')
                self.queued = [Response(body=malformed)]
                self.assertEqual(self.calendar().reconcile_change(self.origin, self.intent).state, 'UNKNOWN')

    def test_ambiguous_json_cannot_prove_readback_or_patch_reconciliation(self):
        for reconcile in (False, True):
            with self.subTest(reconcile=reconcile):
                event = self.event_for(self.provider_intent()) if reconcile else self.event
                raw = ('{"status":"cancelled",' + json.dumps(event)[1:]).encode()
                self.queued = [Response(body=raw)]
                if reconcile:
                    self.assertEqual(self.calendar().reconcile_change(self.origin, self.intent).state, 'UNKNOWN')
                else:
                    self.assertIsNone(self.calendar().read_current(self.origin))


if __name__ == '__main__':
    unittest.main()
