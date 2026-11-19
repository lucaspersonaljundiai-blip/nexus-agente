from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.v6_meta_outbound_payload import build_v8_meta_slot_list
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu, resolve_v6_slot_choice
from scripts.v6_whatsapp_confirmation import build_confirmation_menu
from scripts.v7_conversation import Conversation, LEGACY_MODE_PROMPT, MODE_PROMPT, WELCOME, WELCOME_V8, acknowledge, answer, pending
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
                                  options=(('slot-1','2026-11-18T14:00:00+00:00'),
                                           ('slot-2','2026-11-19T15:30:00+00:00')),
                                  sender_digest='b' * 64, expires_at=self.now + timedelta(minutes=1)),
        )
        self.flow = V7PrivateFlow.__new__(V7PrivateFlow)
        self.flow.resume_source = self.flow.resumer = None
        self.flow.runtime = SimpleNamespace(
            config=SimpleNamespace(run_id=self.run_id, offer_ref='offer-1'),
            offers=Mock(current=Mock(return_value=self.offer)), clock=lambda: self.now,
            connect=Mock(), tick_once=Mock(return_value='BOOKING'),
        )
        self.flow.conversation = Mock()
        self.flow.conversation.snapshot.return_value = Conversation(stage='ready')
        self.flow.conversation.auxiliary_state.return_value = 'ACCEPTED'
        self.flow.conversation.auxiliary_audio_delivery.return_value = 'DELIVERED'
        self.flow.runtime.pilot = SimpleNamespace(_menu_sender=SimpleNamespace(
            _outbox=Mock(receipt_available=Mock(return_value=False))))
        self.flow._menu_state = lambda kind: None if kind == 'RECEIPT' else 'ACCEPTED'
        self.flow._auxiliary = Mock(return_value='ACCEPTED_BY_META')

    def test_patient_second_click_waits_for_professional_before_booking(self):
        with patch('scripts.v7_private_flow.approval_recorded', return_value=False) as approved:
            self.assertEqual(self.flow.tick_once(), 'V8_WAITING_MEDICAL_APPROVAL')
            approved.assert_called_once_with(self.flow.runtime.connect, self.offer)
        self.flow.runtime.tick_once.assert_not_called()
        with patch('scripts.v7_private_flow.approval_recorded', return_value=True):
            self.assertEqual(self.flow.tick_once(), 'BOOKING')
        self.flow.runtime.tick_once.assert_called_once_with(defer_receipt=True)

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

    def test_v8_sends_audio_before_the_corresponding_text(self):
        state = Conversation(phase='audio', opening_audio_first=True)
        opening = pending(state)
        self.assertEqual(opening.recording, 'welcome')
        self.assertEqual(opening.text, '')
        for stage, kind in (('welcome','audio'), ('welcome','image'), ('mode','text')):
            message = pending(state)
            self.assertEqual((message.stage, message.kind), (stage, kind))
            if stage == 'mode':
                self.assertEqual(message.text, LEGACY_MODE_PROMPT)
            state = acknowledge(state, revision=message.revision, outcome='accepted', audio_first=True)
        self.assertIsNone(pending(state))
        state = answer(state, prompt_revision=state.prompt_revision, choice='1', audio_first=True)
        for kind in ('audio','text'):
            message = pending(state)
            self.assertEqual((message.stage, message.kind), ('motive', kind))
            state = acknowledge(state, revision=message.revision, outcome='accepted', audio_first=True)
        state = answer(state, prompt_revision=state.prompt_revision, choice='2', audio_first=True)
        self.assertEqual(state.answers, ())
        for kind in ('audio','text'):
            message = pending(state)
            self.assertEqual((message.stage,message.kind), ('review_motive',kind))
            self.assertIn('Você escolheu limpeza.', message.text)
            state = acknowledge(state, revision=message.revision, outcome='accepted', audio_first=True)
        state = answer(state, prompt_revision=state.prompt_revision, choice='1', audio_first=True)
        self.assertEqual(state.answers, (('motive','limpeza_ficticia'),))
        self.assertEqual((pending(state).stage, pending(state).kind), ('visit','audio'))

    def test_grouped_slot_list_preserves_the_selected_date_and_second_click(self):
        key = b'x' * 32
        slots = (('next-day', '2026-11-19T13:00:00+00:00'),
                 ('today-later', '2026-11-18T16:00:00+00:00'),
                 ('today-first', '2026-11-18T14:30:00+00:00'))
        offer = V6Offer(self.run_id, 'clinic', 'b'*64, 'offer-1', self.now+timedelta(minutes=5), slots)
        menu = build_v6_slot_menu(offer, digest_key=key)
        payload = build_v8_meta_slot_list(menu, recipient='10000000000', allowed_recipient='10000000000')
        sections = payload['interactive']['action']['sections']
        self.assertEqual([s['title'] for s in sections], ['18/11/2026', '19/11/2026'])
        self.assertEqual([r['title'] for r in sections[0]['rows']], ['11:30', '13:00'])
        choice = sections[1]['rows'][0]['id']
        selected = resolve_v6_slot_choice(offer, choice, digest_key=key, now=self.now)
        self.assertEqual(selected, 'next-day')
        confirmation = build_confirmation_menu(offer, selected, 'c'*64, digest_key=key, now=self.now)
        self.assertIn('19/11/2026 às 10:00', confirmation['body'])
        self.assertNotEqual(confirmation['choice_ids'], [choice])

    def test_waits_for_delivery_before_briefing_and_booking(self):
        self.flow.conversation.auxiliary_audio_delivery.return_value = 'WAITING_AUDIO_DELIVERY'
        self.assertEqual(self.flow.tick_once(), 'WAITING_AUDIO_DELIVERY')
        self.flow.runtime.tick_once.assert_not_called()
        self.flow._auxiliary.assert_not_called()

    def test_v8_text_needs_medical_approval_and_sends_receipt_without_audio(self):
        self.flow.conversation.snapshot.return_value = Conversation(stage='ready', audio_enabled=False)
        with patch('scripts.v7_private_flow.approval_recorded', return_value=False):
            self.assertEqual(self.flow.tick_once(), 'V8_WAITING_MEDICAL_APPROVAL')
        self.flow.runtime.tick_once.assert_not_called()
        with patch('scripts.v7_private_flow.approval_recorded', return_value=True):
            self.assertEqual(self.flow.tick_once(), 'BOOKING')
        self.flow.runtime.tick_once.assert_called_once_with()
        self.flow.conversation.auxiliary_audio_delivery.assert_not_called()

    def test_closing_messages_wait_for_their_audio_and_use_the_confirmed_slot(self):
        accepted = {'lookup_audio','lookup_text'}
        self.flow.conversation.auxiliary_state.side_effect = lambda phase: (
            'ACCEPTED' if phase in accepted else None)
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.flow._auxiliary.call_args.args[0], 'approval_pending_audio')
        accepted.add('approval_pending_audio')
        self.flow.conversation.auxiliary_audio_delivery.return_value = 'WAITING_AUDIO_DELIVERY'
        self.assertEqual(self.flow.tick_once(), 'WAITING_AUDIO_DELIVERY')
        self.flow.conversation.auxiliary_audio_delivery.return_value = 'DELIVERED'
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.flow._auxiliary.call_args.args[0], 'approval_pending')
        accepted.add('approval_pending')
        receipt = self.flow.runtime.pilot._menu_sender._outbox.receipt_available
        self.offer.selected_slot = 'slot-2'
        with patch('scripts.v7_private_flow.approval_recorded', return_value=True):
            self.assertEqual(self.flow.tick_once(), 'BOOKING')
            receipt.return_value = True
            self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.flow._auxiliary.call_args.args[0], 'confirmed_audio')
        self.assertIn('19 de novembro de 2026, ao meio-dia e 30 minutos',
                      self.flow._auxiliary.call_args.kwargs['speech'])
