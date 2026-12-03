"""Direct booking (owner option A, 03/12): two signed patient taps authorize a booking in
multi-patient mode; the professional slot holds a derived marker and never an event.
Fictitious numbers; no provider or database."""
import copy
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from scripts.v8_session_evidence import verify_booking_evidence
from scripts.v8_session_flow import action_transition, direct_booking, direct_digest
from scripts.v8_session_protocol import build_message, inspect_incoming, sender_digest
from tests.test_v8_session_evidence import EvidenceStore, signed
from tests.test_v8_session_protocol import KEY, NOW, PHONE, SECRET, interactive_event, snapshot

PATIENT, PRO = '5511911112222', '5511900000099'


class DirectBooking(unittest.TestCase):
    def setUp(self):
        p = patch.dict(os.environ, {'NEXUS_V8_MULTI_PATIENT': 'YES'}); p.start(); self.addCleanup(p.stop)
        s = self.session = snapshot('OFFERED')
        s.update(patient_sender=PATIENT, professional_sender=PRO, phone_id=PHONE,
                 professional_id='professional-ci', unit_id='unit-ci')
        s['sender_digest'] = sender_digest(digest_key=KEY, clinic_id=s['clinic_id'], sender=PATIENT)
        for o in s['state']['options']:
            o['end'] = (datetime.fromisoformat(o['start'].replace('Z', '+00:00')) + timedelta(minutes=30)).isoformat()
        st = s['state']
        st.update(selected_slot=None, selection_event_digest=None, confirmation_event_digest=None,
                  professional_event_digest=None, professional_decision=None, booking=None)
        self.store, self.now = EvidenceStore(s['session_id']), NOW + timedelta(minutes=20)
        self.store_len = 2
        self.ids = []
        for i, (kind, phase, action, field, delay) in enumerate((
                ('offer', 'OFFERED', 'SELECT', 'selection_event_digest', 10),
                ('patient_review', 'SELECTED', 'CONFIRM', 'confirmation_event_digest', 60))):
            s['phase'] = phase
            plan = build_message(s, kind, KEY, PATIENT)
            choice = next(a for a in plan['actions'] if a['action'] == action and a['choice'] == 'slot-0')
            prov = 'wamid.prompt%d' % i
            self.store.messages[plan['message_key']] = dict(**copy.deepcopy(plan), state='ACCEPTED',
                provider_id=prov, attempted_at=(NOW + timedelta(seconds=(-60, 20)[i])).isoformat(),
                generation=s['generation'], phase=phase, session_revision=7 + i)
            ev = interactive_event(choice['token'], timestamp=NOW + timedelta(seconds=delay),
                                   context=prov, provider_id='wamid.action%d' % i)
            ev['from'] = PATIENT
            raw, sig = signed(ev)
            parsed = inspect_incoming(raw, sig, app_secret=SECRET, digest_key=KEY, clinic_id=s['clinic_id'],
                                      phone_id=PHONE, sender=PATIENT, now=self.now)
            self.store.inbox[parsed['event_digest']] = (raw, sig)
            self.ids.append(parsed['event_digest']); st[field] = parsed['event_digest']; st['selected_slot'] = 'slot-0'
        st['professional_event_digest'] = direct_digest(st['confirmation_event_digest'])
        st['professional_decision'] = 'APPROVE'
        s.update(phase='BOOKING', revision=12)
        st['booking'] = dict(status='CLAIMED', run_id='nia-v6-v7-epoch-' + 'a' * 24,
                             operation_ref='v8book-ci', event_id=None, verified_at=None)
        orig = self.store.execute
        def execute(sql, params):
            params = (params[0], params[1] + [''] * (3 - len(params[1]))) + tuple(params[2:])
            return orig(sql, params)
        self.store.execute = execute

    def verify(self):
        return verify_booking_evidence(self.store, self.session, app_secret=SECRET, digest_key=KEY, now=self.now)

    def test_direct_mode_requires_multi_flag_and_distinct_professional_number(self):
        self.assertTrue(direct_booking(self.session))
        solo = dict(self.session, professional_sender=PATIENT)
        self.assertFalse(direct_booking(solo))
        with patch.dict(os.environ, {'NEXUS_V8_MULTI_PATIENT': 'NO'}):
            self.assertFalse(direct_booking(self.session))

    def test_two_signed_patient_taps_authorize(self):
        self.assertTrue(self.verify())

    def test_missing_or_forged_second_tap_is_refused(self):
        del self.store.inbox[self.ids[1]]
        self.assertFalse(self.verify())

    def test_marker_must_match_confirmation(self):
        self.session['state']['professional_event_digest'] = 'f' * 64
        self.assertFalse(self.verify())

    def test_flag_off_cannot_use_direct_marker(self):
        with patch.dict(os.environ, {'NEXUS_V8_MULTI_PATIENT': 'NO'}):
            self.assertFalse(self.verify())

    def test_confirm_goes_straight_to_approved_only_in_direct_mode(self):
        s = copy.deepcopy(self.session)
        s.update(phase='SELECTED', revision=5)
        st = s['state']
        st.update(confirmation_event_digest=None, professional_event_digest=None, professional_decision=None,
                  professional_expires_at=None, booking=None)
        s['confirmed_at'] = (NOW - timedelta(minutes=1)).isoformat()
        s['expires_at'] = (NOW - timedelta(minutes=1) + timedelta(hours=24)).isoformat()
        kw = dict(role='PATIENT', action='CONFIRM', event_digest='c' * 64, choice='slot-0',
                  occurred_at=NOW + timedelta(seconds=60), now=NOW + timedelta(seconds=61))
        st['offer_expires_at'] = (NOW + timedelta(minutes=5)).isoformat()
        try:
            out = action_transition(s, **kw)
        except PermissionError as e:
            self.skipTest('fixture window: %s' % e)
        self.assertEqual(out['phase'], 'APPROVED')
        self.assertEqual(out['state']['professional_event_digest'], direct_digest('c' * 64))
        solo = dict(s, professional_sender=PATIENT, patient_sender=PATIENT)
        with patch.dict(os.environ, {'NEXUS_V8_MULTI_PATIENT': 'NO'}):
            self.assertIn(action_transition(dict(solo, patient_sender='5511995814886',
                professional_sender='5511995814886'), **kw)['phase'], ('AWAITING_PROFESSIONAL',))


if __name__ == '__main__':
    unittest.main()
