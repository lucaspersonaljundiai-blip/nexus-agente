from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.v7_conversation import Conversation, WELCOME, WELCOME_V8, pending
from scripts.v7_private_flow import V7PrivateFlow
from scripts.v7_question_payload import question_payload
from scripts.v8_solo_medical_approval import record_approval, review_reference


class SoloMedicalApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 18, 11, tzinfo=timezone.utc)
        self.run_id = 'nia-v6-v7-v8-solo-test'
        self.offer = SimpleNamespace(
            state='CONFIRMED', selected_slot='slot-1', confirmation_event_digest='a' * 64,
            offer=SimpleNamespace(run_id=self.run_id, offer_ref='offer-1', clinic_id='clinic',
                                  sender_digest='b' * 64, expires_at=self.now + timedelta(minutes=1)),
        )
        self.flow = V7PrivateFlow.__new__(V7PrivateFlow)
        self.flow.runtime = SimpleNamespace(
            config=SimpleNamespace(run_id=self.run_id, offer_ref='offer-1'),
            offers=Mock(current=Mock(return_value=self.offer)), clock=lambda: self.now,
            connect=Mock(), tick_once=Mock(return_value='BOOKING'),
        )
        self.flow.conversation = Mock()
        self.flow.conversation.snapshot.return_value = SimpleNamespace(stage='ready', ready=True)
        self.flow.conversation.auxiliary_state.return_value = 'ACCEPTED'
        self.flow._menu_state = lambda kind: None if kind == 'RECEIPT' else 'ACCEPTED'
        self.flow._auxiliary = Mock(return_value='ACCEPTED_BY_META')

    def test_patient_second_click_waits_for_professional_before_booking(self):
        with patch('scripts.v7_private_flow.approval_recorded', return_value=False) as approved:
            self.assertEqual(self.flow.tick_once(), 'V8_WAITING_MEDICAL_APPROVAL')
            approved.assert_called_once_with(self.flow.runtime.connect, self.offer)
        self.flow.runtime.tick_once.assert_not_called()
        with patch('scripts.v7_private_flow.approval_recorded', return_value=True):
            self.assertEqual(self.flow.tick_once(), 'BOOKING')
        self.flow.runtime.tick_once.assert_called_once_with()

    def test_notice_uses_the_existing_outbox_before_approval(self):
        self.flow.conversation.auxiliary_state.side_effect = (
            lambda phase: None if phase == 'approval_pending' else 'ACCEPTED')
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        phase, authority = self.flow._auxiliary.call_args.args
        self.assertEqual(phase, 'approval_pending')
        self.assertTrue(authority())
        self.now = self.offer.offer.expires_at
        self.assertFalse(authority())
        self.flow.runtime.tick_once.assert_not_called()

    def test_v7_booking_and_welcome_still_use_existing_path(self):
        self.flow.runtime.config.run_id = 'nia-v6-v7-previous-test'
        self.assertEqual(self.flow.tick_once(), 'BOOKING')
        state = Conversation(phase='text')
        for run, welcome in ((self.flow.runtime.config.run_id, WELCOME), (self.run_id, WELCOME_V8)):
            payload = question_payload(pending(state, welcome=welcome), recipient='10000000000',
                                       clinic_id='clinic', conversation_ref=run, digest_key=b'x' * 32)
            self.assertEqual(payload['text']['body'], welcome)

    def test_approval_reference_binds_patient_confirmation_and_slot(self):
        reference = review_reference(self.offer)
        connect_owner = Mock()
        self.offer.selected_slot = 'slot-2'
        self.assertFalse(record_approval(connect_owner, self.offer, reference))
        self.offer.selected_slot = 'slot-1'
        self.offer.confirmation_event_digest = 'c' * 64
        self.assertFalse(record_approval(connect_owner, self.offer, reference))
        connect_owner.assert_not_called()
