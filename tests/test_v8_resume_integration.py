"""V8 continuation wiring at the actual driver/flow/payload boundaries.

Database/provider operations are injected mocks. Transactional transfer behavior
is exercised separately by test_v8_private_resume against v7_disposable.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts.v6_private_pilot_runtime import V6PrivateSoloRuntime
from scripts.v7_conversation import Conversation, Message
from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_private_driver import build_flow, drive, private_resume_source
from scripts.v7_private_flow import V7PrivateFlow
from scripts.v7_question_payload import SYSTEM_TEXT, question_payload
from scripts.v8_private_resume import ResumeSource, V8PrivateResume


SOURCE = ResumeSource('nia-v6-v7-v8-original-intake', 21, 'a' * 64)
TARGET = 'nia-v6-v7-v8-continued-intake'
CLINIC = 'resume-integration-test'
CALENDAR = 'resume-integration-calendar'
DIGEST = 'b' * 64
KEY = b'test-resume-integration-key-32-bytes'
ANSWERS = (('motive', 'avaliacao_ficticia'), ('visit', 'primeira_consulta'),
           ('exams', 'sim'), ('exam_kind', 'radiografia_ficticia'))


def descriptor_env(**changes):
    env = {'NEXUS_V8_PRIVATE_RESUME_APPROVED': 'YES',
           'NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON': json.dumps({
               'run_id': SOURCE.run_id, 'revision': SOURCE.revision,
               'state_sha256': SOURCE.state_sha256})}
    env.update(changes)
    return env


class ResumeDescriptorTests(unittest.TestCase):
    def test_default_off_and_exact_descriptor(self):
        self.assertIsNone(private_resume_source({}, run_id=TARGET))
        self.assertEqual(private_resume_source(descriptor_env(), run_id=TARGET), SOURCE)

    def test_partial_or_nonexact_private_approval_is_denied(self):
        env = descriptor_env()
        cases = ({'NEXUS_V8_PRIVATE_RESUME_APPROVED': 'YES'},
                 {'NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON': env['NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON']},
                 descriptor_env(NEXUS_V8_PRIVATE_RESUME_APPROVED='yes'),
                 descriptor_env(NEXUS_V8_PRIVATE_RESUME_APPROVED=True),
                 descriptor_env(NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON={}),
                 descriptor_env(NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON=' ' * 513))
        for value in cases:
            with self.subTest(value=value), self.assertRaises(PermissionError):
                private_resume_source(value, run_id=TARGET)

    def test_json_is_exact_and_cannot_override_duplicate_fields(self):
        valid = json.loads(descriptor_env()['NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON'])
        cases = ('null', '[]', 'true', '{',
                 json.dumps({**valid, 'approval': True}),
                 json.dumps({k: v for k, v in valid.items() if k != 'revision'}),
                 json.dumps({**valid, 'revision': True}),
                 json.dumps({**valid, 'revision': 21.0}),
                 json.dumps({**valid, 'revision': 0}),
                 json.dumps({**valid, 'state_sha256': 'A' * 64}),
                 json.dumps({**valid, 'run_id': 'nia-v6-v7-legacy'}),
                 '{"revision":0,' + json.dumps(valid)[1:])
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                private_resume_source(descriptor_env(NEXUS_V8_PRIVATE_RESUME_SOURCE_JSON=raw),
                                      run_id=TARGET)

    def test_cannot_reopen_source_or_opt_legacy_run_into_resume(self):
        for run in (SOURCE.run_id, 'nia-v6-v7-legacy', 'nia-v6-original'):
            with self.subTest(run=run), self.assertRaises(PermissionError):
                private_resume_source(descriptor_env(), run_id=run)


class ResumeFlowTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 19, 14, tzinfo=timezone.utc)
        self.connect = Mock(side_effect=AssertionError('Unexpected database access'))
        self.authority = Mock(return_value=True)
        self.runtime = SimpleNamespace(
            config=SimpleNamespace(run_id=TARGET, offer_ref='continued-offer',
                                   closes_at=self.now + timedelta(minutes=19)),
            binding={'clinic_id': CLINIC, 'calendar_id': CALENDAR}, sender_digest=DIGEST,
            connect=self.connect, clock=Mock(return_value=self.now),
            start_once=Mock(return_value='STARTED'),
            issue_offer_once=Mock(return_value='HELD'), offer_availability=Mock(),
            offers=SimpleNamespace(current=Mock(return_value=None),
                                   confirmed_for_receipt=Mock(return_value=None)),
            pilot=SimpleNamespace(_menu_sender=SimpleNamespace(bind_confirmation_context=Mock())),
        )
        self.conversation = V7PgConversation(self.connect, run_id=TARGET, clinic_id=CLINIC,
            sender_digest=DIGEST, digest_key=KEY, current_authority=self.authority, enabled=True)
        self.conversation.provision_once = Mock(return_value='PROVISIONED')
        self.state = Conversation(stage='ready', phase='text', answers=ANSWERS,
                                  audio_enabled=False, opening_audio_first=True)
        self.conversation.snapshot = Mock(side_effect=lambda: self.state)
        self.conversation.send_next = Mock(side_effect=AssertionError('Welcome was restarted'))
        self.phases, self.events, self.deliveries = {}, [], {}
        self.conversation.auxiliary_state = Mock(side_effect=lambda phase: self.phases.get(phase))
        self.conversation.auxiliary_audio_delivery = Mock(
            side_effect=lambda phase: self.deliveries.get(phase, 'WAITING_AUDIO_DELIVERY'))

        def send(phase, **kwargs):
            self.events.append(phase)
            self.assertTrue(kwargs['current_phase_authority']())
            self.phases[phase] = 'ACCEPTED'
            return 'ACCEPTED_BY_META'

        self.conversation.send_auxiliary = Mock(side_effect=send)
        self.resumer = V8PrivateResume(self.connect, run_id=TARGET, clinic_id=CLINIC,
            sender_digest=DIGEST, calendar_id=CALENDAR, current_authority=self.authority, enabled=True)
        self.resumer.provision_once = Mock(return_value='PROVISIONED')
        self.wire = SimpleNamespace(send=Mock(), media_permitted=Mock(return_value=True))
        self.flow = V7PrivateFlow(runtime=self.runtime, conversation=self.conversation,
            wire=self.wire, resume_source=SOURCE, resumer=self.resumer)
        self.flow._menu_state = Mock(return_value=None)

    def assert_no_lookup(self):
        self.runtime.offers.current.assert_not_called()
        self.runtime.offers.confirmed_for_receipt.assert_not_called()
        self.runtime.offer_availability.assert_not_called()
        self.runtime.issue_offer_once.assert_not_called()

    def test_start_denied_never_provisions_either_path(self):
        for result in ('DENIED', 'UNKNOWN_NO_RETRY', 'ALREADY_STARTED'):
            self.runtime.start_once.return_value = result
            self.assertEqual(self.flow.start_once(), 'V7_START_DENIED')
        self.resumer.provision_once.assert_not_called()
        self.conversation.provision_once.assert_not_called()
        self.connect.assert_not_called()

    def test_resume_start_calls_transfer_once_without_normal_provision(self):
        self.assertEqual(self.flow.start_once(), 'V7_STARTED')
        self.runtime.start_once.assert_called_once_with()
        self.resumer.provision_once.assert_called_once_with(SOURCE)
        self.conversation.provision_once.assert_not_called()
        self.conversation.send_next.assert_not_called()

    def test_ordinary_start_keeps_original_provision_path(self):
        flow = V7PrivateFlow(runtime=self.runtime, conversation=self.conversation, wire=self.wire)
        self.assertEqual(flow.start_once(), 'V7_STARTED')
        self.conversation.provision_once.assert_called_once_with(audio_enabled=True)
        self.resumer.provision_once.assert_not_called()

    def test_uncertain_or_existing_transfer_stops_drive_without_tick_or_retry(self):
        self.flow.tick_once = Mock(side_effect=AssertionError('No tick after held START'))
        for result, expected in (
            ('RESUME_COMMIT_UNKNOWN_NO_RETRY', 'V8_RESUME_COMMIT_UNKNOWN_NO_RETRY'),
            ('ALREADY_RESUMED', 'V8_RESUME_HELD_NO_RETRY'),
            ('DENIED', 'V8_RESUME_HELD_NO_RETRY'),
            ('NOT_COMMITTED', 'V8_RESUME_HELD_NO_RETRY'),
        ):
            with self.subTest(result=result):
                self.runtime.start_once.reset_mock()
                self.resumer.provision_once.reset_mock(return_value=False)
                self.resumer.provision_once.return_value = result
                sleep, emit = Mock(), Mock()
                self.assertEqual(drive(self.flow, sleep=sleep, emit=emit), expected)
                self.runtime.start_once.assert_called_once_with()
                self.resumer.provision_once.assert_called_once_with(SOURCE)
                sleep.assert_not_called()
                emit.assert_not_called()
        self.flow.tick_once.assert_not_called()
        self.runtime.clock.assert_not_called()
        self.conversation.provision_once.assert_not_called()

    def test_constructor_requires_paired_descriptor_and_exact_binding(self):
        invalid = ((SOURCE, None), (None, self.resumer), (SOURCE, Mock()))
        for source, resumer in invalid:
            with self.subTest(source=source, resumer=resumer), self.assertRaises(PermissionError):
                V7PrivateFlow(runtime=self.runtime, conversation=self.conversation,
                              wire=self.wire, resume_source=source, resumer=resumer)
        for changes in ({'run_id': 'nia-v6-v7-v8-other'}, {'clinic_id': 'other-clinic'},
                        {'sender_digest': 'd' * 64}, {'calendar_id': 'other-calendar'}):
            args = dict(run_id=TARGET, clinic_id=CLINIC, sender_digest=DIGEST,
                        calendar_id=CALENDAR, current_authority=self.authority, enabled=True)
            args.update(changes)
            resumer = V8PrivateResume(self.connect, **args)
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                V7PrivateFlow(runtime=self.runtime, conversation=self.conversation,
                              wire=self.wire, resume_source=SOURCE, resumer=resumer)
        self.connect.assert_not_called()

    def test_text_resume_sends_notice_before_lookup_without_any_audio(self):
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['resume_notice_text'])
        self.assert_no_lookup()
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['resume_notice_text', 'lookup_text'])
        self.assert_no_lookup()
        self.assertEqual(self.flow.tick_once(), 'V7_OFFER_HELD_NO_SEND')
        self.runtime.issue_offer_once.assert_called_once_with()
        self.conversation.auxiliary_audio_delivery.assert_not_called()
        self.conversation.send_next.assert_not_called()
        self.assertEqual(self.state.answers, ANSWERS)

    def test_voice_notice_requires_delivery_before_text_or_lookup(self):
        self.state = replace(self.state, audio_enabled=True)
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['resume_notice_audio'])
        self.assertEqual(self.flow.tick_once(), 'WAITING_AUDIO_DELIVERY')
        self.assertEqual(self.events, ['resume_notice_audio'])
        self.assert_no_lookup()
        self.deliveries['resume_notice_audio'] = 'DELIVERED'
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['resume_notice_audio', 'resume_notice_text'])
        self.assert_no_lookup()
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['resume_notice_audio', 'resume_notice_text', 'lookup_audio'])
        self.assert_no_lookup()

    def test_failed_notice_audio_uses_existing_text_fallback_without_repeating_audio(self):
        self.state = replace(self.state, audio_enabled=True)
        self.phases['resume_notice_audio'] = 'ACCEPTED'
        self.deliveries['resume_notice_audio'] = 'AUDIO_DELIVERY_FAILED'
        self.assertEqual(self.flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.events, ['voice_fallback'])
        self.assertEqual(self.flow.tick_once(), 'V8_WAITING_TEXT_FALLBACK')
        self.assertEqual(self.events, ['voice_fallback'])
        self.assert_no_lookup()

    def test_unknown_notice_send_stops_drive_before_lookup(self):
        self.conversation.send_auxiliary.side_effect = None
        self.conversation.send_auxiliary.return_value = 'UNKNOWN_NO_RETRY'
        self.assertEqual(drive(self.flow, sleep=Mock(), emit=Mock()), 'V7_PHASE_HELD_NO_RETRY')
        self.conversation.send_auxiliary.assert_called_once()
        self.assertEqual(self.conversation.send_auxiliary.call_args.args[0], 'resume_notice_text')
        self.assert_no_lookup()


class ResumeBuildTests(unittest.TestCase):
    def setUp(self):
        # The concrete class is required by build_flow. Construction is bypassed
        # solely to inject all preflight effects; no credentials are loaded.
        self.runtime = V6PrivateSoloRuntime.__new__(V6PrivateSoloRuntime)
        self.runtime.config = SimpleNamespace(run_id=TARGET)
        self.runtime.binding = {'clinic_id': CLINIC, 'calendar_id': CALENDAR}
        self.runtime.sender_digest, self.runtime.digest_key = DIGEST, KEY
        self.runtime.env = descriptor_env()
        self.runtime.authority = SimpleNamespace(current=Mock(return_value=True))
        self.runtime.connect = MagicMock()
        self.runtime.pilot = SimpleNamespace(_menu_sender=SimpleNamespace(bind_confirmation_context=Mock()))
        self.runtime.start_once = Mock()

    def test_changed_source_denies_preflight_before_start_or_media(self):
        with patch('scripts.v7_private_driver.inspect_resume_source',
                   return_value=replace(SOURCE, state_sha256='f' * 64)), \
                patch('scripts.v7_private_driver.V7PrivateQuestionSender') as sender, \
                self.assertRaises(PermissionError):
            build_flow(self.runtime, Path('.'))
        self.runtime.start_once.assert_not_called()
        self.runtime.connect.assert_not_called()
        sender.assert_not_called()

    def test_valid_source_wires_live_runtime_authority_and_finishes_preflight_without_start(self):
        wire = SimpleNamespace(image=object(), audios={}, send=Mock(),
                               media_permitted=Mock(), _media_id=Mock())
        with patch('scripts.v7_private_driver.inspect_resume_source', return_value=SOURCE) as inspect, \
                patch('scripts.v7_private_driver.V7PrivateQuestionSender', return_value=wire), \
                patch('scripts.v7_private_driver.narrate_mp3'), \
                patch('scripts.v7_private_driver.prepare_recognizer', return_value='model'):
            flow = build_flow(self.runtime, Path('.'))
        inspect.assert_called_once_with(self.runtime.connect, source_run_id=SOURCE.run_id,
            clinic_id=CLINIC, sender_digest=DIGEST, calendar_id=CALENDAR,
            read_authority=self.runtime.authority.current)
        self.assertEqual(flow.resume_source, SOURCE)
        self.assertIs(type(flow.resumer), V8PrivateResume)
        self.assertIs(flow.resumer.authority, self.runtime.authority.current)
        self.assertEqual(flow.resumer.binding, (TARGET, CLINIC, DIGEST))
        wire._media_id.assert_called_once_with(wire.image)
        self.runtime.start_once.assert_not_called()

    def test_skip_opening_override_cannot_be_combined_with_transfer(self):
        self.runtime.env['NEXUS_V8_SKIP_OPENING_AUDIO_RUN'] = TARGET
        with patch('scripts.v7_private_driver.inspect_resume_source') as inspect, \
                self.assertRaises(PermissionError):
            build_flow(self.runtime, Path('.'))
        inspect.assert_not_called()
        self.runtime.connect.assert_not_called()
        self.runtime.start_once.assert_not_called()


class ResumePayloadTests(unittest.TestCase):
    def setUp(self):
        self.store = V7PgConversation(Mock(), run_id=TARGET, clinic_id=CLINIC,
            sender_digest=DIGEST, digest_key=KEY, current_authority=lambda: True, enabled=True)

    def test_existing_payload_hashes_remain_byte_compatible(self):
        # Fixed vectors from the deployed pre-recording serialization contract.
        vectors = (
            (Message('welcome', 'audio', 1),
             'e824da5be68ddc24bdb68ff00eef3c984b3e27bd4b0d1271dad5bd42f90cd39d'),
            (Message('motive', 'text', 4, 'Avaliação'),
             '00eeec0e69aff22d8824f66733f329b6eb66dc5716922413013e24bc0b845d45'),
            (Message('slot_review', 'text', 200001, 'Resumo da consulta de teste:\nMotivo: Avaliação',
                     'NXS6.' + 'a' * 64),
             '2fce2d079bc3b25a7ffeae1060100c18a22ed268a5d148d35864ba4680904c2f'),
        )
        for message, expected in vectors:
            with self.subTest(message=message):
                self.assertEqual(self.store._payload_digest(message), expected)

    def test_recording_identity_changes_hash_and_cannot_collide_with_choice_id(self):
        message = Message('mode', 'audio', 4)
        candidates = (message, replace(message, recording='voice_retry'),
                      replace(message, recording='welcome'),
                      replace(message, choice_id='voice_retry'))
        self.assertEqual(len({self.store._payload_digest(item) for item in candidates}), 4)

    def test_resume_notice_payload_and_audio_use_same_approved_text(self):
        captured = []
        self.store._send_auxiliary = lambda message, **kwargs: captured.append(message) or 'ACCEPTED_BY_META'
        for phase in ('resume_notice_text', 'resume_notice_audio'):
            self.assertEqual(self.store.send_auxiliary(phase, send=Mock(), media_permitted=Mock(),
                current_phase_authority=lambda: True), 'ACCEPTED_BY_META')
        self.assertEqual([item.kind for item in captured], ['text', 'audio'])
        self.assertEqual([item.revision for item in captured], [100010, 100011])
        self.assertTrue(all(item.text == SYSTEM_TEXT['resume_notice'] for item in captured))
        payload = question_payload(captured[0], recipient='10000000000', clinic_id=CLINIC,
                                   conversation_ref=TARGET, digest_key=KEY)
        self.assertEqual(payload['text']['body'], SYSTEM_TEXT['resume_notice'])
        with self.assertRaises(ValueError):
            question_payload(replace(captured[0], recording='welcome'), recipient='10000000000',
                             clinic_id=CLINIC, conversation_ref=TARGET, digest_key=KEY)


if __name__ == '__main__':
    unittest.main()
