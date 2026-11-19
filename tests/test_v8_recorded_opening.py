from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult
from scripts.nexus2_whatsapp import PilotMetaBinding
from scripts.v7_conversation import Conversation, Message, WELCOME_V8
from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_private_question_sender import V7PrivateQuestionSender
from scripts.v7_reviewed_media import ReviewedAsset, load_v8_welcome


def fixture_recording(root):
    data = b'Fictitious approved opening audio fixture'
    digest = hashlib.sha256(data).hexdigest()
    folder = root / 'private_assets'
    folder.mkdir()
    (folder / 'v8_welcome.mp3').write_bytes(data)
    return data, digest


class RecordedOpeningTests(unittest.TestCase):
    def test_v8_uses_the_recording_before_releasing_image_and_text(self):
        sender = V7PrivateQuestionSender.__new__(V7PrivateQuestionSender)
        sender.runtime = SimpleNamespace(
            authority=Mock(current=Mock(return_value=True)),
            env={'NEXUS_V6_META_ACCESS_TOKEN': 'mock'},
            line=Mock(verify_configured=Mock(return_value=True), binding=PilotMetaBinding(
                '10001', '10002', '10003', 'v27.0', 'https://pilot.example/webhooks/whatsapp/v7', '10000000000')),
            config=SimpleNamespace(run_id='nia-v6-v7-v8-rehearsal', recipient='10000000000'),
            binding={'clinic_id': 'fictitious-clinic'}, digest_key=b'x' * 32,
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data, digest = fixture_recording(root)
            with (patch('scripts.v7_reviewed_media.V8_WELCOME_SHA256', digest),
                  patch('scripts.v7_reviewed_media.V8_WELCOME_SIZE', len(data))):
                welcome = load_v8_welcome(root)
        self.assertEqual(hashlib.sha256(welcome.data).hexdigest(), welcome.sha256)
        sender.audios = {'welcome': welcome}
        sender.image = ReviewedAsset('welcome', 'image', 'fake-image-digest', b'fake-image')
        sender._media_id = Mock(side_effect=lambda asset: '10001' if asset is welcome else '10002')
        sent = []

        def accept(kind, contents):
            sent.append((kind, contents))
            return GraphResult('accepted', f'wamid.local{len(sent)}')

        sender.wire = Mock()
        sender.wire.send_audio.side_effect = lambda recipient, ref: accept('audio', ref)
        sender.wire.send_image.side_effect = lambda recipient, ref: accept('image', ref)
        sender.wire._post.side_effect = lambda path, body, *args, **kwargs: accept('text', json.loads(body))

        store = V7PgConversation.__new__(V7PgConversation)
        store.welcome = WELCOME_V8
        store.audio_first = True
        store.binding = (sender.runtime.config.run_id, 'fictitious-clinic', 'a' * 64)
        store.digest_key = b'x' * 32
        state = Conversation(phase='audio', opening_audio_first=True, revision=1)

        def save(cursor, updated):
            nonlocal state
            state = updated

        cursor = Mock(fetchone=Mock(return_value=(1,)))
        store._tx = lambda: nullcontext(cursor)
        store._guard = Mock(return_value=datetime.now(timezone.utc))
        store._state = lambda cursor: state
        store._save = save
        store._audio_delivery = Mock(return_value='WAITING_AUDIO_DELIVERY')

        def next_message():
            return store.send_next(send=sender.send, media_permitted=sender.media_permitted)

        with patch('scripts.v7_private_question_sender.narrate_mp3') as tts:
            self.assertEqual(next_message(), 'ACCEPTED_BY_META')
            self.assertEqual(sent, [('audio', '10001')])
            self.assertIs(sender._media_id.call_args.args[0], welcome)
            self.assertEqual(next_message(), 'WAITING_AUDIO_DELIVERY')
            self.assertEqual(len(sent), 1)
            store._audio_delivery.return_value = 'DELIVERED'
            self.assertEqual(next_message(), 'ACCEPTED_BY_META')
            self.assertEqual(next_message(), 'ACCEPTED_BY_META')
            tts.assert_not_called()
        self.assertEqual([kind for kind, _ in sent], ['audio', 'image', 'text'])
        choices = sent[-1][1]['interactive']['action']['buttons']
        self.assertEqual([button['reply']['title'] for button in choices], ['Por voz', 'Por texto'])
        sender.wire.upload_mp3.assert_not_called()
        review = Message('review_visit', 'audio', 5, 'Você escolheu retorno.')
        self.assertTrue(sender._synthetic_audio(review))

    def test_rejects_modified_recording(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data, digest = fixture_recording(root)
            modified = bytes([data[0] ^ 1]) + data[1:]
            (root / 'private_assets' / 'v8_welcome.mp3').write_bytes(modified)
            with (patch('scripts.v7_reviewed_media.V8_WELCOME_SHA256', digest),
                  patch('scripts.v7_reviewed_media.V8_WELCOME_SIZE', len(data)),
                  self.assertRaises(PermissionError)):
                load_v8_welcome(root)
