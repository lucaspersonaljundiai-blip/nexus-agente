"""Behavioral tests of the durable-session decision boundaries, no provider I/O."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from scripts.v6_independent_booking import Request
from scripts.v8_session_flow import (action_transition, approval_is_current,
    booking_authority, offer_transition, time_transition)
from scripts.v8_session_protocol import build_message, sender_digest
from scripts.v8_session_store import initial_state, _validate_state


NOW = datetime(2026, 11, 19, 18, 0, tzinfo=timezone.utc)
KEY = b's'*32


def session():
    return dict(session_id='v8s-test', clinic_id='clinic-test', sender_digest=sender_digest(
        digest_key=KEY, clinic_id='clinic-test', sender='5511995814886'),
        calendar_id='test-calendar', patient_sender='5511995814886',
        professional_sender='5511995814886', binding_hash='2'*64,
        audio_enabled=False, answers={'motive':'avaliacao_ficticia',
            'visit':'primeira_consulta','exams':'nao'},
        self_review_approved=True, confirmed_at=(NOW-timedelta(hours=2)).isoformat(),
        expires_at=(NOW+timedelta(hours=22)).isoformat(), phase='NEEDS_OFFER',
        generation=0, revision=0, state=initial_state())


def apply(view, transition):
    return deepcopy(view) | deepcopy(transition) | {'revision': view['revision']+1}


def offered():
    view = session()
    slots = [dict(slot_id='test-slot-'+str(i), start=(NOW+timedelta(hours=2,minutes=30*i)).isoformat(),
                  end=(NOW+timedelta(hours=2,minutes=30*(i+1))).isoformat()) for i in range(3)]
    return apply(view, offer_transition(view, slots, checked_at=NOW, now=NOW))


def action(view, name, *, role='PATIENT', proof='3', choice=None, now=NOW):
    return apply(view, action_transition(view, role=role, action=name, choice=choice,
        event_digest=proof*64, occurred_at=now, now=now))


def pending():
    view = action(offered(), 'SELECT', choice='test-slot-0')
    return action(view, 'CONFIRM', proof='4', now=NOW+timedelta(seconds=30))


class DurableSessionFlowTest(unittest.TestCase):
    def test_professional_can_approve_after_selection_offer_expired(self):
        view = pending()
        later = NOW+timedelta(minutes=10)
        self.assertIsNone(time_transition(view, now=later))
        approved = action(view, 'APPROVE', role='PROFESSIONAL_TEST', proof='5', now=later)
        self.assertEqual(approved['phase'], 'APPROVED')
        self.assertTrue(approval_is_current(approved, now=later))

    def test_expired_patient_offer_requires_new_choice_but_keeps_intake_deadline(self):
        view = offered()
        with self.assertRaises(PermissionError):
            action(view, 'SELECT', choice='test-slot-0', now=NOW+timedelta(minutes=6))
        expired = apply(view, time_transition(view, now=NOW+timedelta(minutes=6)))
        renewed = action(expired, 'RENEW', proof='6', now=NOW+timedelta(minutes=7))
        self.assertEqual(renewed['phase'], 'NEEDS_OFFER')
        self.assertEqual(renewed['expires_at'], view['expires_at'])
        self.assertEqual(view['phase'], 'OFFERED')

    def test_patient_confirmation_cannot_be_professional_approval(self):
        view = pending()
        for role, proof in [('PATIENT','5'), ('PROFESSIONAL_TEST','4')]:
            with self.assertRaises(PermissionError):
                action(view, 'APPROVE', role=role, proof=proof)
        view['self_review_approved'] = False
        with self.assertRaises(PermissionError):
            action(view, 'APPROVE', role='PROFESSIONAL_TEST', proof='5')

    def test_distinct_second_patient_action_is_mandatory(self):
        selected = action(offered(), 'SELECT', choice='test-slot-0')
        with self.assertRaises(PermissionError):
            action(selected, 'CONFIRM', proof='3')
        with self.assertRaises(PermissionError):
            action(offered(), 'CONFIRM', proof='4')

    def test_requesting_another_time_requires_new_patient_and_professional_proofs(self):
        view = pending()
        changed = action(view, 'CHANGE', role='PROFESSIONAL_TEST', proof='6')
        replacement = apply(changed, offer_transition(changed, offered()['state']['options'],
            checked_at=NOW, now=NOW))
        self.assertEqual(replacement['generation'], 2)
        self.assertIsNone(replacement['state']['confirmation_event_digest'])
        self.assertIsNone(replacement['state']['professional_event_digest'])
        self.assertFalse(approval_is_current(replacement, now=NOW))
        self.assertEqual(view['state']['confirmation_event_digest'], '4'*64)

    def test_review_deadline_is_before_appointment_and_never_past_intake(self):
        view = pending()
        self.assertEqual(view['state']['professional_expires_at'],
            (NOW+timedelta(hours=2)-timedelta(minutes=5)).isoformat())
        expired = time_transition(view, now=NOW+timedelta(hours=2))
        self.assertEqual(expired['phase'], 'NEEDS_REOFFER')
        view['expires_at'] = (NOW+timedelta(minutes=40)).isoformat()
        self.assertFalse(approval_is_current(view, now=NOW+timedelta(minutes=41)))

    def test_twenty_four_hour_limit_is_not_renewed_by_a_later_click(self):
        view = offered()
        later = NOW+timedelta(hours=22)
        expired = time_transition(view, now=later)
        self.assertEqual(expired['phase'], 'EXPIRED')
        with self.assertRaises(PermissionError):
            action(view, 'RENEW', proof='6', now=later)

    def test_booking_requires_global_claim_for_exact_request_and_all_roles(self):
        approved = action(pending(), 'APPROVE', role='PROFESSIONAL_TEST', proof='5')
        req = Request('nia-v6-v7-epoch-test', 'clinic-test', 'op-test', 'test-slot-0')
        self.assertFalse(booking_authority(approved, approved, req, now=NOW))
        current = deepcopy(approved)
        current['phase'] = 'BOOKING'
        current['state']['booking'] = dict(status='CLAIMED', run_id=req.run_id,
                                          operation_ref=req.operation_ref)
        self.assertTrue(booking_authority(current, approved, req, now=NOW))
        altered = deepcopy(current)
        altered['state']['options'][0]['start'] = (NOW+timedelta(hours=3)).isoformat()
        self.assertFalse(booking_authority(altered, approved, req, now=NOW))
        current['state']['booking']['status'] = 'UNKNOWN'
        self.assertFalse(booking_authority(current, approved, req, now=NOW))
        with self.assertRaises(PermissionError):
            action(current, 'RENEW', proof='6')

    def test_stale_availability_and_naive_times_are_not_new_offers(self):
        view = session()
        with self.assertRaises(PermissionError):
            offer_transition(view, offered()['state']['options'],
                checked_at=NOW-timedelta(minutes=1), now=NOW)
        slots = deepcopy(offered()['state']['options'])
        slots[0]['start'] = '2026-11-19T20:00:00'
        with self.assertRaises(ValueError):
            offer_transition(view, slots, checked_at=NOW, now=NOW)

    def test_missing_empty_or_nonpilot_role_bindings_cannot_approve_or_book(self):
        good = action(pending(), 'APPROVE', role='PROFESSIONAL_TEST', proof='5')
        for patient, professional in ((None,None), ('',''), (' ',' '),
                ('5511888888888','5511888888888'), ('5511995814886','5511888888888'),
                (5511995814886,5511995814886)):
            with self.subTest(patient=patient, professional=professional):
                view = pending()
                view.update(patient_sender=patient, professional_sender=professional)
                with self.assertRaises(PermissionError):
                    action(view, 'APPROVE', role='PROFESSIONAL_TEST', proof='5')
                with self.assertRaises(PermissionError):
                    action(view, 'CHANGE', role='PROFESSIONAL_TEST', proof='6')
                current = deepcopy(good)
                current.update(patient_sender=patient, professional_sender=professional)
                self.assertFalse(approval_is_current(current, now=NOW))
        del good['patient_sender']
        del good['professional_sender']
        self.assertFalse(approval_is_current(good, now=NOW))

    def test_nonpilot_identity_cannot_start_patient_flow(self):
        view = session()
        view['patient_sender'] = view['professional_sender'] = '5511888888888'
        with self.assertRaises(PermissionError):
            offer_transition(view, offered()['state']['options'], checked_at=NOW, now=NOW)
        selected = offered()
        selected['patient_sender'] = None
        with self.assertRaises(PermissionError):
            action(selected, 'SELECT', choice='test-slot-0')

    def test_unsorted_calendar_candidates_are_canonical_before_rendering(self):
        view = session()
        slots = list(reversed(offered()['state']['options']))
        supplied = deepcopy(slots)
        result = apply(view, offer_transition(view, slots, checked_at=NOW, now=NOW))
        self.assertEqual(slots, supplied)
        self.assertEqual([slot['slot_id'] for slot in result['state']['options']],
                         ['test-slot-0', 'test-slot-1', 'test-slot-2'])
        rendered = build_message(result, 'offer', KEY, result['patient_sender'])
        self.assertEqual([action['choice'] for action in rendered['actions']],
                         ['test-slot-0', 'test-slot-1', 'test-slot-2'])

    def test_each_transition_preserves_required_durable_state_fields(self):
        offered_view = offered()
        selected = action(offered_view, 'SELECT', choice='test-slot-0')
        requested = action(selected, 'CONFIRM', proof='4')
        approved = action(requested, 'APPROVE', role='PROFESSIONAL_TEST', proof='5')
        changed = action(requested, 'CHANGE', role='PROFESSIONAL_TEST', proof='6')
        new_offer = apply(changed, offer_transition(changed, offered_view['state']['options'],
            checked_at=NOW, now=NOW))
        for view in (session(), offered_view, selected, requested, approved, changed, new_offer):
            with self.subTest(phase=view['phase']):
                self.assertTrue(set(initial_state()) <= set(view['state']))
                _validate_state(view['state'], view['phase'])
        for key in ('selected_slot', 'selection_event_digest', 'confirmation_event_digest',
                    'professional_event_digest', 'professional_expires_at', 'booking'):
            self.assertIsNone(new_offer['state'][key])
        self.assertEqual(changed['state']['confirmation_event_digest'], '4'*64)
        self.assertEqual(changed['state']['last_user_at'], new_offer['state']['last_user_at'])

    def test_new_time_and_renewal_require_distinct_authenticated_events(self):
        requested = pending()
        for proof in ('3', '4'):
            with self.subTest(proof=proof), self.assertRaises(PermissionError):
                action(requested, 'CHANGE', role='PROFESSIONAL_TEST', proof=proof)
        selected = action(offered(), 'SELECT', choice='test-slot-0')
        with self.assertRaises(PermissionError):
            action(selected, 'CHANGE', proof='6', now=NOW+timedelta(minutes=6))
        expired = apply(selected, time_transition(selected, now=NOW+timedelta(minutes=6)))
        with self.assertRaises(PermissionError):
            action(expired, 'RENEW', proof='3', now=NOW+timedelta(minutes=7))
        renewed = action(expired, 'RENEW', proof='6', now=NOW+timedelta(minutes=7))
        self.assertEqual(renewed['phase'], 'NEEDS_OFFER')


if __name__ == '__main__':
    unittest.main()
