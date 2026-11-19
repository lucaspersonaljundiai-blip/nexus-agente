"""Recorded opening selection and the existing voice/text preference contract."""
import hashlib
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult
from scripts.v7_conversation import (
    APPROVAL_NOTICE, Conversation, LEGACY_MODE_PROMPT, MODE_PROMPT, Message,
    acknowledge, answer, pending,
)
from scripts.v7_private_question_sender import V7PrivateQuestionSender
from scripts.v7_reviewed_media import load_audio_release
from scripts.v8_reviewed_audio import load_v8_recordings


ROOT = Path(__file__).resolve().parents[1]
WELCOME_SHA256 = '66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f'
WELCOME_SIZE = 301235
RETRY_SHA256 = '73b51a99c87d795c519dcf486d7d851a18adf7d49fe0b5e3b3fff31bd752d973'


class RecordedOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = load_audio_release(ROOT, v8=True)

    def sender(self):
        # Construction loads the image too. This test isolates the recorded
        # audio path with the actual verified audio release and a fake wire.
        sender = V7PrivateQuestionSender.__new__(V7PrivateQuestionSender)
        sender.audios = self.assets
        sender.runtime = SimpleNamespace(
            config=SimpleNamespace(run_id='nia-v6-v7-v8-recorded-test', recipient='5511999999999'),
            authority=SimpleNamespace(current=lambda: True),
            line=SimpleNamespace(verify=lambda **kwargs: True),
            env={'NEXUS_V6_META_ACCESS_TOKEN': 'synthetic-test-token'},
        )
        sender.wire = Mock()
        sender.wire.send_audio.return_value = GraphResult('accepted', 'wamid.recorded-opening')
        sender._media_id = Mock(return_value='123456789')
        return sender

    def test_opening_sends_exact_release_recording_without_synthesis_or_upload(self):
        state = Conversation(phase='audio', revision=1, opening_audio_first=True)
        message = pending(state)
        self.assertEqual(message, Message('welcome', 'audio', 1, recording='welcome'))
        asset = self.assets['welcome']
        self.assertEqual((asset.stage, asset.kind, len(asset.data)), ('welcome', 'audio', WELCOME_SIZE))
        self.assertEqual(asset.sha256, WELCOME_SHA256)
        self.assertEqual(hashlib.sha256(asset.data).hexdigest(), WELCOME_SHA256)
        sender = self.sender()
        with patch('scripts.v7_private_question_sender.narrate_mp3') as synth:
            self.assertEqual(sender.send(message), ('accepted', 'wamid.recorded-opening'))
        synth.assert_not_called()
        sender.wire.upload_mp3.assert_not_called()
        sender.wire.send_image.assert_not_called()
        sender._media_id.assert_called_once_with(asset)
        sender.wire.send_audio.assert_called_once_with('5511999999999', '123456789')

    def test_v8_overrides_only_the_opening_and_adds_the_approved_retry(self):
        legacy = load_audio_release(ROOT)
        self.assertEqual(len(legacy), 10)
        self.assertEqual(len(self.assets), 11)
        self.assertNotEqual(legacy['welcome'].sha256, self.assets['welcome'].sha256)
        self.assertNotIn('voice_retry', legacy)
        for stage in legacy.keys() - {'welcome'}:
            self.assertEqual(self.assets[stage], legacy[stage])
        retry = self.assets['voice_retry']
        self.assertEqual((len(retry.data), retry.sha256), (88692, RETRY_SHA256))
        self.assertEqual(hashlib.sha256(retry.data).hexdigest(), RETRY_SHA256)

    def test_unrecognized_voice_uses_approved_retry_without_changing_question_stage(self):
        for stage in ('mode', 'motive', 'visit', 'exams', 'exam_kind',
                      'review_motive', 'review_visit', 'review_exams', 'review_exam_kind'):
            with self.subTest(stage=stage):
                state = Conversation(stage=stage, phase='audio', revision=9,
                                     opening_audio_first=True, voice_retry=True,
                                     deferred_choice='1' if stage.startswith('review_') else None)
                message = pending(state)
                self.assertEqual(message, Message(stage, 'audio', 9, recording='voice_retry'))
                sender = self.sender()
                with patch('scripts.v7_private_question_sender.narrate_mp3') as synth:
                    self.assertEqual(sender.send(message), ('accepted', 'wamid.recorded-opening'))
                synth.assert_not_called()
                sender.wire.upload_mp3.assert_not_called()
                sender._media_id.assert_called_once_with(self.assets['voice_retry'])
                state = acknowledge(state, revision=state.revision, outcome='accepted', audio_first=True)
                self.assertEqual((state.stage, state.phase), (stage, 'text'))
                self.assertEqual((pending(state).stage, pending(state).kind), (stage, 'text'))

    def test_recording_reference_cannot_replace_unrelated_audio_or_text(self):
        sender = self.sender()
        for message in (
            Message('booking_confirmed', 'audio', 100004, recording='voice_retry'),
            Message('motive', 'audio', 10, recording='welcome'),
            Message('motive', 'audio', 10, 'Replacement text', recording='voice_retry'),
            Message('motive', 'text', 10, recording='voice_retry'),
        ):
            with self.subTest(message=message):
                self.assertFalse(sender._synthetic_audio(message))
                self.assertFalse(sender.media_permitted(message))
        sender._media_id.assert_not_called()

    def test_changed_or_missing_v8_recording_fails_closed(self):
        for problem in ('changed', 'missing'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / 'docs').mkdir()
                (root / 'private_assets').mkdir()
                shutil.copyfile(ROOT / 'docs/V8_AUDIO_RECORDED_RELEASE.json',
                                root / 'docs/V8_AUDIO_RECORDED_RELEASE.json')
                for name in ('v8_opening_20261118.mp3.b64', 'v8_voice_retry_20261118.mp3.b64'):
                    shutil.copyfile(ROOT / 'private_assets' / name, root / 'private_assets' / name)
                opening = root / 'private_assets/v8_opening_20261118.mp3.b64'
                if problem == 'changed':
                    encoded = opening.read_text()
                    opening.write_text(('A' if encoded[0] != 'A' else 'B') + encoded[1:])
                else:
                    opening.unlink()
                with self.assertRaises((PermissionError, FileNotFoundError)):
                    load_v8_recordings(root)

    def test_unpinned_v8_release_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'docs').mkdir()
            raw = (ROOT / 'docs/V8_AUDIO_RECORDED_RELEASE.json').read_bytes()
            (root / 'docs/V8_AUDIO_RECORDED_RELEASE.json').write_bytes(raw + b'\n')
            with self.assertRaises(PermissionError):
                load_v8_recordings(root)

    def test_opening_never_falls_back_to_synthetic_speech(self):
        sender = self.sender()
        message = Message('welcome', 'audio', 1, 'Unapproved replacement speech')
        self.assertFalse(sender._synthetic_audio(message))
        self.assertFalse(sender.media_permitted(message))
        sender._media_id.assert_not_called()
        sender.wire.send_audio.assert_not_called()
        sender.wire.upload_mp3.assert_not_called()

    def test_opening_keeps_stage_order_without_repeating_the_recorded_approval_notice(self):
        state = Conversation(phase='audio', revision=1, opening_audio_first=True)
        self.assertEqual(pending(state).kind, 'audio')
        state = acknowledge(state, revision=state.revision, outcome='accepted', audio_first=True)
        self.assertEqual((pending(state).stage, pending(state).kind), ('welcome', 'image'))
        state = acknowledge(state, revision=state.revision, outcome='accepted', audio_first=True)
        message = pending(state)
        self.assertEqual((message.stage, message.kind, message.text), ('mode', 'text', MODE_PROMPT))
        self.assertNotIn(APPROVAL_NOTICE, message.text)

    def test_explicit_legacy_skip_keeps_the_initial_notice_in_text(self):
        state = Conversation(stage='mode', phase='text', revision=2,
                             opening_audio_first=True, skip_opening_audio=True)
        self.assertEqual(pending(state).text, LEGACY_MODE_PROMPT)

    def test_text_choice_preserves_text_questions_and_reviews(self):
        state = Conversation(stage='mode', phase='waiting', revision=4,
                             prompt_revision=3, opening_audio_first=True)
        state = answer(state, prompt_revision=3, choice='2', audio_first=True)
        self.assertFalse(state.audio_enabled)
        for stage in ('motive', 'visit', 'exams', 'exam_kind'):
            self.assertEqual((pending(state).stage, pending(state).kind), (stage, 'text'))
            self.assertNotIn(APPROVAL_NOTICE, pending(state).text)
            state = acknowledge(state, revision=state.revision, outcome='accepted', audio_first=True)
            state = answer(state, prompt_revision=state.prompt_revision, choice='1', audio_first=True)
            self.assertEqual((pending(state).stage, pending(state).kind), ('review_' + stage, 'text'))
            state = acknowledge(state, revision=state.revision, outcome='accepted', audio_first=True)
            state = answer(state, prompt_revision=state.prompt_revision, choice='1', audio_first=True)
            self.assertFalse(state.audio_enabled)
        self.assertTrue(state.ready)

    def test_mode_retry_does_not_repeat_the_approval_notice(self):
        state = Conversation(stage='mode', phase='text', revision=5,
                             opening_audio_first=True, voice_retry=True)
        self.assertEqual(pending(state).text, MODE_PROMPT)
        self.assertNotIn(APPROVAL_NOTICE, pending(state).text)

    def test_voice_answer_review_remains_available(self):
        state = Conversation(stage='review_motive', phase='audio', revision=8,
                             deferred_choice='1', opening_audio_first=True)
        message = pending(state)
        self.assertEqual((message.stage, message.kind), ('review_motive', 'audio'))
        self.assertIn('Confirme ou corrija', message.text)
        self.assertTrue(self.sender()._synthetic_audio(message))


if __name__ == '__main__':
    unittest.main()
