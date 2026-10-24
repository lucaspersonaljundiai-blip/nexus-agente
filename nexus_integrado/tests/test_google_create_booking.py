"""Offline composition against byte-pinned existing PR64/65 dependencies.

Set NEXUS_CREATE_DEPENDENCY_FIXTURE to an isolated directory containing the
three original files (see docs). No download, install or network is performed.
Without that fixture the integration class explicitly skips; gate tests run.
"""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import hashlib
import importlib.util
import os
import socket
import sys
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao.google_create_booking import (
    ConfirmedCreate, CurrentCreateAuthorization, GoogleCreateBooking, CreateUnavailable,
)
from tests import test_google_operator_availability as availability_fixture
NOW = availability_fixture.NOW

PINS = (
    ('trinity_booking_boundary', 'trinity_booking_boundary.py',
     'eaa056a8a783054c0c28dff7c3aa74172137e6a7'),
    ('trinity_calendar_adapter', 'trinity_calendar_adapter.py',
     'd60db8dfb813031a307eb95651ff029b6759affe'),
    ('nexus_adaptacao.calendar_write_candidate', 'nexus_adaptacao/calendar_write_candidate.py',
     'b8aada1366ac8c8455ebba80a1aad531a7d770cc'),
)


def dependencies(directory):
    loaded = {}
    for name, path, expected in PINS:
        raw = (directory / path).read_bytes()
        actual = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if actual != expected:
            raise AssertionError('Dependency source mismatch: ' + path)
        spec = importlib.util.spec_from_file_location(name, directory / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded


class MemoryOwner:
    """Test double only: not durable, distributed or a consent authority."""
    def __init__(self, confirmed, events):
        self.confirmed, self.events = confirmed, events
        self.claimed = None
        self.retained = False
        self.commit = True
        self.outcomes = []

    def claim_confirmed(self, command):
        self.events.append('claim')
        if command != self.confirmed or self.retained:
            return False
        self.retained = True
        self.claimed = command
        return True

    def still_claimed(self, command):
        self.events.append('check-claim')
        return command == self.claimed == self.confirmed

    def finalize_confirmed(self, command, state, event_id):
        self.events.append('finalize')
        self.outcomes.append((command, state, event_id))
        return self.commit and command == self.claimed


class CreateGateTests(unittest.TestCase):
    def test_default_off_does_not_import_missing_dependencies_or_call_provider(self):
        fixture = availability_fixture.OperatorAvailabilityTests()
        fixture.setUp()
        owner = Mock()
        verify, transport = Mock(), Mock()
        adapter = GoogleCreateBooking(availability=fixture.adapter(),
            resolve_operator=fixture.fixture.resolver, verify_write_authorization=verify,
            owner=owner, transport=transport, clock=fixture.fixture.clock)
        with self.assertRaises(CreateUnavailable):
            adapter.create({}, None)
        verify.assert_not_called()
        transport.assert_not_called()
        owner.claim_confirmed.assert_not_called()


@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'),
                     'Explicit pinned PR64/65 source fixture required (not merged)')
class CreateCompositionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous = {n: sys.modules.get(n) for n, _, _ in PINS}
        cls.modules = dependencies(Path(os.environ['NEXUS_CREATE_DEPENDENCY_FIXTURE']))
        cls.w = cls.modules['nexus_adaptacao.calendar_write_candidate']

    @classmethod
    def tearDownClass(cls):
        for name, old in cls.previous.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    def setUp(self):
        self.network = patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.f = availability_fixture.OperatorAvailabilityTests()
        self.f.setUp()
        self.events = []
        self.intent = self.w.WriteIntent('clinic', self.f.fixture.context.calendar_id,
            'pro', 'unit', 'booking', 'operation', 'create',
            NOW + timedelta(hours=1), NOW + timedelta(hours=1, minutes=30))
        self.command = ConfirmedCreate(self.intent, 'operator', 'synthetic-patient',
            'synthetic-subject', 'service', 'slot', 'America/Sao_Paulo', 'schedule-1',
            'confirmed-on-server', 'stable-idempotency')
        self.grant = self.w.TestCalendarGrant('clinic', self.intent.calendar_id, 'pro', 'unit',
            NOW + timedelta(hours=1), 'SYNTHETIC-WRITE-' + 'z' * 32,
            (self.w.WRITE_SCOPE,), True)
        self.authorization = CurrentCreateAuthorization(self.grant, 'operator',
            'synthetic-subject', 'write-policy-1', 'separate-write-credential',
            'verified-write-consent', NOW + timedelta(minutes=10), True, True, False, False)
        self.owner = MemoryOwner(self.command, self.events)
        self.provider_event = None
        self.requests = []
        self.transport = Mock(side_effect=self.provider)
        self.verify = Mock(side_effect=lambda *_: self.authorization)
        self.f.fixture.pages.side_effect = lambda *_: self.read_calendar()

    def read_calendar(self):
        self.events.append('availability')
        return {'items': []}

    def provider(self, request):
        self.events.append(request.method)
        self.requests.append(request)
        if request.method == 'GET':
            return self.w.HttpResponse(200, self.provider_event) if self.provider_event else self.w.HttpResponse(404)
        self.assertEqual(request.method, 'POST')
        self.provider_event = dict(request.body, etag='"v1"')
        return self.w.HttpResponse(201, self.provider_event)

    def adapter(self):
        return GoogleCreateBooking(availability=self.f.adapter(),
            resolve_operator=self.f.fixture.resolver, verify_write_authorization=self.verify,
            owner=self.owner, transport=self.transport, clock=self.f.fixture.clock, enabled=True)

    def create(self, command=None):
        return self.adapter().create(self.f.fixture.env, command or self.command)

    def no_post(self):
        self.assertNotIn('POST', self.events)

    def test_success_claim_then_get_fresh_buffered_read_post_and_durable_finalize(self):
        result = self.create()
        self.assertEqual(result.state, 'applied')
        self.assertEqual(result.event_id, self.intent.event_id)
        self.assertLess(self.events.index('claim'), self.events.index('GET'))
        self.assertLess(self.events.index('GET'), self.events.index('availability'))
        self.assertLess(self.events.index('availability'), self.events.index('POST'))
        self.assertLess(self.events.index('POST'), self.events.index('finalize'))
        self.assertNotEqual(self.grant.token, self.f.fixture.credential.access_token)
        self.assertEqual(self.requests[-1].body['id'], self.intent.event_id)

    def test_replay_never_new_post(self):
        self.assertEqual(self.create().state, 'applied')
        self.assertEqual(self.create().state, 'conflict')
        self.assertEqual(self.events.count('POST'), 1)

    def test_changed_confirmed_intent_is_not_claimed(self):
        for command in (replace(self.command, patient_ref='other'),
                        replace(self.command, confirmation_ref='new'),
                        replace(self.command, idempotency_key='new'),
                        replace(self.command, intent=replace(self.intent, booking_id='new'))):
            with self.subTest(command=command):
                self.assertEqual(self.create(command).state, 'conflict')
        self.assertFalse(self.requests)

    def test_readonly_expired_and_unconsented_authority_denied_before_claim(self):
        original = self.authorization
        for change in ({'grant': replace(self.grant, scopes=('https://www.googleapis.com/auth/calendar.events.readonly',))},
                       {'grant': replace(self.grant, expires_at=NOW)},
                       {'explicit_write_consent': False}, {'write_authorized': False},
                       {'paused': True}, {'revoked': True}, {'consent_ref': ''},
                       {'valid_until': NOW}, {'google_account': 'other'}):
            with self.subTest(change=change):
                self.authorization = replace(original, **change)
                with self.assertRaises(CreateUnavailable):
                    self.create()
                self.assertFalse(self.events)

    def test_reschedule_cancel_rejected_without_touching_owner(self):
        for operation in ('reschedule', 'cancel'):
            with self.assertRaises(CreateUnavailable):
                self.create(replace(self.command, intent=replace(self.intent,
                    operation=operation, expected_etag='"v1"')))
        self.assertFalse(self.events)

    def test_claim_lost_after_preflight_denies_mutation(self):
        original = self.transport.side_effect
        def mutate(req):
            result = original(req)
            self.owner.confirmed = replace(self.command, patient_ref='changed')
            return result
        self.transport.side_effect = mutate
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_write_revoked_during_fresh_read_denies_mutation(self):
        def read(*_):
            self.authorization = replace(self.authorization, revoked=True)
            return {'items': []}
        self.f.fixture.pages.side_effect = read
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_write_token_rotated_during_read_denies_old_credential(self):
        def read(*_):
            self.authorization = replace(self.authorization,
                grant=replace(self.grant, token='OTHER-SYNTHETIC-' + 'x' * 32))
            return {'items': []}
        self.f.fixture.pages.side_effect = read
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_schedule_version_patient_and_zone_mismatch_denied(self):
        for field, value in (('schedule_version', 'other'), ('patient_ref', 'other'),
                             ('time_zone', 'UTC'), ('service_id', 'other')):
            self.owner = MemoryOwner(replace(self.command, **{field: value}), self.events)
            self.assertEqual(self.create(self.owner.confirmed).state, 'rejected')
            self.no_post()

    def test_buffer_conflict_denies_mutation(self):
        from nexus_adaptacao.rules import Appointment
        self.f.schedule = replace(self.f.schedule, local_appointments=(Appointment(
            'busy', 'other-patient', 'pro', 'unit',
            NOW + timedelta(minutes=50), NOW + timedelta(minutes=55)),))
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_unknown_post_retains_claim_and_no_retry(self):
        def timeout(req):
            self.events.append(req.method)
            if req.method == 'POST':
                raise TimeoutError('private provider details')
            return self.w.HttpResponse(404)
        self.transport.side_effect = timeout
        self.assertEqual(self.create().state, 'unknown')
        self.assertTrue(self.owner.retained)
        self.assertEqual(self.create().state, 'conflict')
        self.assertEqual(self.events.count('POST'), 1)

    def test_finalize_failure_never_returns_applied(self):
        self.owner.commit = False
        self.assertEqual(self.create().state, 'unknown')
        self.assertEqual(self.events.count('POST'), 1)
        self.assertEqual(self.create().state, 'conflict')

    def test_provider_conflict_does_not_repeat_mutation(self):
        def conflict(req):
            self.events.append(req.method)
            return self.w.HttpResponse(409 if req.method == 'POST' else 404)
        self.transport.side_effect = conflict
        self.assertEqual(self.create().state, 'conflict')
        self.assertEqual(self.events.count('POST'), 1)

    def test_wrong_subject_or_clinic_denied_before_claim(self):
        for command in (replace(self.command, google_account='other'),
                        replace(self.command, intent=replace(self.intent, clinic_id='other'))):
            with self.assertRaises(CreateUnavailable):
                self.create(command)
        self.assertFalse(self.events)

    def test_revocation_during_durable_claim_prevents_initial_get(self):
        original = self.owner.claim_confirmed
        def revoke(command):
            claimed = original(command)
            self.authorization = replace(self.authorization, revoked=True)
            return claimed
        self.owner.claim_confirmed = revoke
        self.assertEqual(self.create().state, 'unknown')
        self.assertFalse(self.requests)
        self.assertTrue(self.owner.retained)
        self.assertEqual(self.owner.outcomes[-1][1], 'unknown')

    def test_revocation_during_get_claim_check_prevents_read(self):
        original = self.owner.still_claimed
        def revoke(command):
            claimed = original(command)
            self.authorization = replace(self.authorization, revoked=True)
            return claimed
        self.owner.still_claimed = revoke
        self.assertEqual(self.create().state, 'unknown')
        self.assertFalse(self.requests)
        self.assertTrue(self.owner.retained)

    def test_revocation_after_uncertain_post_prevents_reconciliation_get(self):
        original = self.transport.side_effect
        def lost(request):
            result = original(request)
            if request.method == 'POST':
                self.authorization = replace(self.authorization, revoked=True)
                raise TimeoutError()
            return result
        self.transport.side_effect = lost
        self.assertEqual(self.create().state, 'unknown')
        self.assertEqual([r.method for r in self.requests], ['GET', 'POST'])
        self.assertTrue(self.owner.retained)
        with self.assertRaises(CreateUnavailable):
            self.create()  # still revoked: denied even before another claim
        self.authorization = replace(self.authorization, revoked=False)
        self.assertEqual(self.create().state, 'conflict')  # retained unknown claim
        self.assertEqual(self.events.count('POST'), 1)

    def test_claim_lost_during_claim_prevents_initial_get(self):
        original = self.owner.claim_confirmed
        def lose(command):
            claimed = original(command)
            self.owner.confirmed = replace(command, patient_ref='changed')
            return claimed
        self.owner.claim_confirmed = lose
        self.assertEqual(self.create().state, 'unknown')
        self.assertFalse(self.requests)

    def test_session_expires_during_claim_prevents_initial_get(self):
        original = self.owner.claim_confirmed
        def expire(command):
            claimed = original(command)
            self.f.fixture.clock.return_value = self.f.fixture.context.expires_at
            return claimed
        self.owner.claim_confirmed = expire
        self.assertEqual(self.create().state, 'unknown')
        self.assertFalse(self.requests)

    def test_missing_dependencies_fail_closed_before_claim(self):
        with patch.dict(sys.modules, {'nexus_adaptacao.calendar_write_candidate': None}):
            with self.assertRaises(CreateUnavailable):
                self.create()
        self.assertFalse(self.events)

    def test_slow_final_claim_check_invalidates_availability(self):
        self.advance_at_final_claim(6)
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def advance_at_final_claim(self, seconds):
        original = self.owner.still_claimed
        advanced = []
        def advance(command):
            # Target the final MUTATION guard, not extra initial-GET checks.
            if 'availability' in self.events and not advanced:
                advanced.append(True)
                self.f.fixture.clock.return_value = NOW + timedelta(seconds=seconds)
            return original(command)
        self.owner.still_claimed = advance

    def test_five_second_freshness_boundary_is_accepted(self):
        self.advance_at_final_claim(5)
        self.assertEqual(self.create().state, 'applied')
        self.assertEqual(self.events.count('POST'), 1)

    def test_exact_minimum_notice_boundary_is_accepted(self):
        self.f.schedule = replace(self.f.schedule,
            service=replace(self.f.service, minimum_notice_minutes=60))
        self.assertEqual(self.create().state, 'applied')

    def test_schedule_expiry_inside_five_second_window_denied(self):
        self.f.schedule = replace(self.f.schedule, valid_until=NOW + timedelta(seconds=1))
        self.advance_at_final_claim(2)
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_policy_expiry_inside_five_second_window_denied(self):
        self.f.fixture.policy = replace(self.f.fixture.policy,
            valid_until=NOW + timedelta(seconds=1))
        self.advance_at_final_claim(2)
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_minimum_notice_crossed_during_final_claim_denied(self):
        self.f.schedule = replace(self.f.schedule,
            service=replace(self.f.service, minimum_notice_minutes=60))
        self.advance_at_final_claim(2)
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_schedule_changed_during_read_never_posts(self):
        def read(*_):
            self.f.schedule = replace(self.f.schedule, schedule_version='schedule-2')
            return {'items': []}
        self.f.fixture.pages.side_effect = read
        self.assertEqual(self.create().state, 'rejected')
        self.no_post()

    def test_lost_post_response_reconciles_same_id_without_second_post(self):
        original = self.transport.side_effect
        def lost(req):
            response = original(req)
            if req.method == 'POST':
                raise TimeoutError()
            return response
        self.transport.side_effect = lost
        self.assertEqual(self.create().state, 'applied')
        self.assertEqual(self.events.count('POST'), 1)
        self.assertEqual(self.requests[-1].method, 'GET')
        self.assertTrue(self.requests[-1].url.endswith(self.intent.event_id))
        self.assertEqual(self.create().state, 'conflict')

    def test_command_is_frozen_and_redacts_patient_and_credentials(self):
        from dataclasses import FrozenInstanceError
        with self.assertRaises(FrozenInstanceError):
            self.command.patient_ref = 'changed'
        with self.assertRaises(FrozenInstanceError):
            self.intent.booking_id = 'changed'
        self.assertNotIn(self.command.patient_ref, repr(self.command))
        self.assertNotIn(self.grant.token, repr(self.authorization))

    def test_dependency_hash_mismatch_fails_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, PINS[0][1]).write_text('pass\n')
            with self.assertRaisesRegex(AssertionError, 'Dependency source mismatch'):
                dependencies(Path(directory))
