"""Real local bridges + synthetic custody. NOT WhatsApp authentication tests."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nexus_adaptacao.advance_bridge import AdvanceRejected
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.pilot_patient_request_gate import (
    PatientActionReceipt, PatientRequestRejected, PilotPatientRequestGate,
)
from test_advance_bridge import fixture, NOW
from pilot_flow_scenario import PilotLab, run


class PilotPatientRequestGateTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'agenda.sqlite'
        self.agenda = DurableAgenda.create(self.path, 'a', fixture())
        self.provider = SQLiteMockCalendar(self.root / 'provider.sqlite')
        self.saga = CalendarSaga(self.root / 'saga.sqlite', self.provider)
        booking = BookingBridge(self.path, 'a', self.saga)
        offer = self.agenda.create_offer('p0', now=NOW)
        self.booking_id = booking.submit(offer.offer_id, 's1', 'initial', now=NOW).booking_id
        self.receipts = {}  # Fabricated custody, deliberately no real authentication.
        self.gate = self.reopen()

    def reopen(self, clinic='a'):
        return PilotPatientRequestGate(self.path, clinic, self.saga,
                                       resolve_receipt=self.receipts.get, enabled=True)

    def issue(self, operation='reschedule', **changes):
        args = dict(booking_id=self.booking_id, patient_token='p0', channel_ref='channel-a',
                    contact_ref='contact-ana', review_ref='synthetic-review',
                    operation=operation, now=NOW,
                    target_slot_id='s3' if operation == 'reschedule' else None)
        args.update(changes)
        return self.gate.issue_after_review(**args)

    def receipt(self, challenge, ref='ingress-1', **changes):
        value = PatientActionReceipt(ref, 'a', 'channel-a', 'contact-ana', 'message-1',
            challenge.token, challenge.operation, challenge.booking_id,
            challenge.offer_id, challenge.target_slot_id, 'self', 'explicit_confirm', NOW)
        value = replace(value, **changes)
        self.receipts[ref] = value
        return value

    def grant_status(self, challenge):
        agenda = DurableAgenda.open(self.path, 'a')
        with agenda.lock:
            return self.gate._row(agenda, challenge.token)['status']

    def booking(self):
        return DurableAgenda.open(self.path, 'a').bookings[self.booking_id]

    def assert_untouched(self, challenge):
        self.assertEqual(self.booking().slot_id, 's1')
        self.assertEqual(self.booking().status, 'confirmed')
        self.assertEqual(self.grant_status(challenge), 'pending')
        self.assertEqual(DurableAgenda.open(self.path, 'a').internal_holds, {})
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM advance_bridge').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cancel_bridge').fetchone()[0], 0)

    def test_default_off(self):
        with self.assertRaises(PatientRequestRejected):
            PilotPatientRequestGate(self.path, 'a', self.saga, resolve_receipt=self.receipts.get)

    def test_reviewed_postponement_stages_then_existing_bridge_confirms(self):
        challenge = self.issue()
        self.receipt(challenge)
        result = self.gate.stage('ingress-1', now=NOW)
        self.assertEqual(result.status, 'pending_external')
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(self.booking().slot_id, 's1')
        self.assertTrue(DurableAgenda.open(self.path, 'a').internal_holds)
        self.assertEqual(self.grant_status(challenge), 'used')
        self.assertFalse(result.google_written)
        self.assertEqual(result.messages_sent, 0)
        final = self.gate.advance.process(challenge.request_id)
        self.assertEqual((final.status, final.freed_slot_id), ('confirmed', 's1'))
        self.assertEqual(self.booking().slot_id, 's3')

    def test_cancel_requires_own_challenge_and_keeps_slot_until_commit(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        result = self.gate.stage('ingress-1', now=NOW)
        self.assertEqual(result.status, 'pending_external')
        self.assertIsNone(result.freed_slot_id)
        self.assertEqual(self.booking().status, 'pending_cancel')
        final = self.gate.cancel.process(challenge.request_id)
        self.assertEqual((final.status, final.freed_slot_id), ('confirmed', 's1'))

    def test_contact_channel_clinic_booking_action_and_selection_are_exact(self):
        challenge = self.issue()
        for changes in ({'contact_ref': 'another-contact'}, {'channel_ref': 'another-channel'},
                        {'clinic_id': 'b'}, {'booking_id': 'another-booking'},
                        {'target_slot_id': 's2'}, {'offer_id': 'another-offer'},
                        {'operation': 'cancel'}, {'acting_for': 'third_party'},
                        {'action': 'selection_only'}, {'action': 'ambiguous_yes'}):
            with self.subTest(changes=changes):
                self.receipt(challenge, **changes)
                with self.assertRaises(PatientRequestRejected):
                    self.gate.stage('ingress-1', now=NOW)
                self.assert_untouched(challenge)

    def test_same_contact_cannot_authorize_other_patient_during_issue(self):
        with self.assertRaises(PatientRequestRejected):
            self.issue(patient_token='p1')
        self.assertEqual(DurableAgenda.open(self.path, 'a').internal_holds, {})

    def test_caller_cannot_supply_identity_or_action_payload_to_stage(self):
        challenge = self.issue()
        with self.assertRaises(TypeError):
            self.gate.stage('forged', now=NOW, contact_ref='contact-ana')
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage({'clinic_id': 'a', 'initiator': 'patient'}, now=NOW)
        self.assert_untouched(challenge)

    def test_missing_wrong_type_wrong_reference_and_failed_custody_are_rejected(self):
        challenge = self.issue()
        for value in (None, {'action': 'explicit_confirm'},
                      replace(self.receipt(challenge), receipt_ref='other-receipt')):
            self.receipts['ingress-1'] = value
            with self.assertRaises(PatientRequestRejected):
                self.gate.stage('ingress-1', now=NOW)
        with patch.object(self.gate, 'resolve_receipt', side_effect=RuntimeError('unavailable')):
            with self.assertRaises(PatientRequestRejected):
                self.gate.stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)

    def test_expiry_future_and_pre_challenge_receipts_rejected(self):
        challenge = self.issue()
        for received, when in ((NOW, challenge.expires_at),
                               (NOW + timedelta(seconds=1), NOW),
                               (NOW - timedelta(seconds=1), NOW)):
            with self.subTest(received=received, now=when):
                self.receipt(challenge, received_at=received)
                with self.assertRaises((PatientRequestRejected, AdvanceRejected)):
                    self.gate.stage('ingress-1', now=when)
                self.assert_untouched(challenge)

    def test_cancel_expiry_is_checked_in_authorization_transaction(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-1', now=challenge.expires_at)
        self.assert_untouched(challenge)

    def test_revocation_survives_restart(self):
        challenge = self.issue()
        self.receipt(challenge)
        self.gate.revoke(challenge.token)
        with self.assertRaises(PatientRequestRejected):
            self.reopen().stage('ingress-1', now=NOW)
        self.assertEqual(self.grant_status(challenge), 'revoked')
        self.assertEqual(self.booking().slot_id, 's1')

    def test_revocation_during_provider_read_wins_before_staging(self):
        challenge = self.issue()
        self.receipt(challenge)
        original = self.provider.event_state
        def revoke_before_commit(*args):
            self.gate.revoke(challenge.token)
            return original(*args)
        with patch.object(self.provider, 'event_state', side_effect=revoke_before_commit):
            with self.assertRaises(PatientRequestRejected):
                self.gate.stage('ingress-1', now=NOW)
        self.assertEqual(self.grant_status(challenge), 'revoked')
        self.assertEqual(DurableAgenda.open(self.path, 'a').internal_holds, {})

    def test_contact_revocation_blocks_cancellation(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        with self.agenda.lock:
            self.agenda.patients['p0'] = replace(self.agenda.patients['p0'], contact_authorized=False)
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)

    def test_target_changed_after_review_rejected_without_consuming(self):
        challenge = self.issue()
        self.receipt(challenge)
        with self.agenda.lock:
            target = self.agenda.slots['s3']
            self.agenda.slots['s3'] = replace(target, start=target.start+timedelta(minutes=5))
        with self.assertRaises(AdvanceRejected):
            self.gate.stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)

    def test_booking_moved_away_and_back_requires_new_review(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        for index, slot in enumerate(('s2', 's1')):
            offer = self.agenda.create_patient_requested_offer('p0', now=NOW)
            self.gate.advance.submit(offer.offer_id, slot, 'separate-'+str(index), now=NOW)
        self.assertEqual(self.booking().slot_id, 's1')
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-1', now=NOW)
        self.assertEqual(self.grant_status(challenge), 'pending')
        self.assertEqual(self.booking().status, 'confirmed')

    def test_exact_replay_survives_restart_and_expiry_without_new_operation(self):
        challenge = self.issue()
        self.receipt(challenge)
        self.gate.stage('ingress-1', now=NOW)
        final = self.gate.advance.process(challenge.request_id)
        result = self.reopen().stage('ingress-1', now=NOW+timedelta(days=1))
        self.assertEqual(result, final)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM advance_bridge').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0], 1)

    def test_cancel_exact_replay_survives_completed_operation(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        self.gate.stage('ingress-1', now=NOW)
        final = self.gate.cancel.process(challenge.request_id)
        self.assertEqual(self.reopen().stage('ingress-1', now=NOW+timedelta(days=1)), final)

    def test_changed_receipt_and_new_receipt_cannot_reuse_consumed_grant(self):
        challenge = self.issue()
        receipt = self.receipt(challenge)
        self.gate.stage('ingress-1', now=NOW)
        self.receipts['ingress-1'] = replace(receipt, source_message_ref='edited-message')
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-1', now=NOW)
        self.receipt(challenge, ref='ingress-2', source_message_ref='message-2')
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-2', now=NOW)
        self.assertEqual(self.grant_status(challenge), 'used')

    def test_same_message_cannot_consume_new_challenge_after_move(self):
        first = self.issue()
        self.receipt(first)
        self.gate.stage('ingress-1', now=NOW)
        self.gate.advance.process(first.request_id)
        second = self.issue('cancel')
        self.receipt(second, ref='ingress-2')  # Same physical source_message_ref.
        with self.assertRaises(PatientRequestRejected):
            self.gate.stage('ingress-2', now=NOW)
        self.assertEqual(self.grant_status(second), 'pending')
        self.assertEqual(self.booking().status, 'confirmed')

    def test_parallel_replay_consumes_once_in_real_sqlite_connections(self):
        challenge = self.issue()
        self.receipt(challenge)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.reopen().stage('ingress-1', now=NOW), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.grant_status(challenge), 'used')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM advance_bridge').fetchone()[0], 1)

    def test_two_receipts_compete_for_same_grant_only_one_wins(self):
        challenge = self.issue()
        self.receipt(challenge)
        self.receipt(challenge, ref='ingress-2', source_message_ref='message-2')
        def attempt(ref):
            try:
                return self.reopen().stage(ref, now=NOW).status
            except PatientRequestRejected:
                return 'rejected'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, ('ingress-1', 'ingress-2')))
        self.assertCountEqual(results, ['pending_external', 'rejected'])

    def test_bridge_insert_failure_rolls_back_grant_hold_and_offer(self):
        challenge = self.issue()
        self.receipt(challenge)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER fail_stage BEFORE INSERT ON advance_bridge
                BEGIN SELECT RAISE(ABORT,'injected test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.gate.stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TRIGGER fail_stage')
        self.assertEqual(self.reopen().stage('ingress-1', now=NOW).status, 'pending_external')

    def test_cancel_insert_failure_rolls_back_authorization_and_pending_cancel(self):
        challenge = self.issue('cancel')
        self.receipt(challenge)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER fail_stage BEFORE INSERT ON cancel_bridge
                BEGIN SELECT RAISE(ABORT,'injected test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.gate.stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)

    def test_other_clinic_cannot_resolve_or_consume_grant(self):
        challenge = self.issue()
        self.receipt(challenge, clinic_id='b')
        DurableAgenda.create(self.path, 'b', fixture())
        with self.assertRaises(PatientRequestRejected):
            self.reopen('b').stage('ingress-1', now=NOW)
        self.assert_untouched(challenge)

    def test_plain_challenge_token_not_persisted(self):
        challenge = self.issue()
        with sqlite3.connect(self.path) as db:
            self.assertNotIn(challenge.token, str(db.execute(
                'SELECT * FROM pilot_patient_change_grants').fetchall()))

    def test_issue_and_revoke_are_not_identity_proof_or_undo(self):
        # A fabricated trusted resolver deliberately passes. It is the HOST's
        # obligation to authenticate custody, not a property of these values.
        challenge = self.issue()
        self.receipt(challenge)
        self.gate.stage('ingress-1', now=NOW)
        with self.assertRaises(PatientRequestRejected):
            self.gate.revoke(challenge.token)
        self.assertEqual(self.grant_status(challenge), 'used')

    def test_four_role_flow_rejects_bruno_cancelling_ana_then_recovers_one_vacancy(self):
        test = self
        def reviewed_cancellation(lab):
            receipts = {}
            gate = PilotPatientRequestGate(lab.path, lab.clinic, lab.saga,
                                           resolve_receipt=receipts.get, enabled=True)
            challenge = gate.issue_after_review(
                booking_id=lab.initial_ids['ana'], patient_token='ana',
                channel_ref='synthetic-channel', contact_ref='synthetic-contact-ana',
                review_ref='synthetic-reviewed-ana-booking', operation='cancel', now=lab.now)
            valid = PatientActionReceipt('synthetic-ingress', lab.clinic, 'synthetic-channel',
                'synthetic-contact-ana', 'synthetic-source-message', challenge.token,
                'cancel', challenge.booking_id, None, None, 'self', 'explicit_confirm', lab.now)
            before = lab.positions()
            for invalid in (replace(valid, contact_ref='synthetic-contact-bruno'),
                            replace(valid, acting_for='third_party')):
                receipts[valid.receipt_ref] = invalid
                with test.assertRaises(PatientRequestRejected):
                    gate.stage(valid.receipt_ref, now=lab.now)
                test.assertEqual(lab.positions(), before)
            receipts[valid.receipt_ref] = valid
            staged = gate.stage(valid.receipt_ref, now=lab.now)
            test.assertEqual(staged.status, 'pending_external')
            test.assertIsNone(staged.freed_slot_id)
            return gate.cancel.process(challenge.request_id)
        with patch.object(PilotLab, 'cancel_ana', reviewed_cancellation):
            result = run()
        self.assertEqual(result['status'], 'passed_offline')
        self.assertEqual(result['final_bookings'], {'bruno': 'H1', 'carla': 'H2', 'diego': 'H3'})
        self.assertEqual(result['metrics']['recovered_vacancies_vs_cancel_only'], 1)
        self.assertEqual(result['messages_sent'], 0)


if __name__ == '__main__':
    unittest.main()
