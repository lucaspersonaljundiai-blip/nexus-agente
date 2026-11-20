"""Versioned session audio cannot bypass role actions or pending delivery."""
from copy import deepcopy
from datetime import timedelta
import unittest
from unittest.mock import patch

from scripts.v8_intake_bootstrap import prepare
from scripts.v6_private_pilot_runtime import WORKER
from scripts.v8_session_protocol import build_message, validate_session_payload
from scripts.v8_session_worker import SessionCoordinator
from tests.test_v8_session_protocol import KEY as PROTOCOL_KEY, RECIPIENT, snapshot
from tests import test_v8_session_worker as worker_fixtures
from tests.test_v8_session_worker import BINDING, KEY, SECRET, Calendar, Clock, Store, Transport


class Media:
    def __init__(self, status='READY', blocked=None):
        self.status, self.blocked, self.calls, self.checks = status, blocked, [], 0
    def session_blocked(self, snapshot):
        self.checks += 1
        return self.blocked
    def before_session(self, snapshot, kind):
        self.calls.append(kind)
        return self.status


class SessionAudioProtocolTests(unittest.TestCase):
    def test_derived_audio_provenance_changes_capabilities_but_keeps_role_actions(self):
        text = snapshot()
        audio = deepcopy(text)
        audio.update(audio_enabled=True, audio_protocol_version=2)
        original = build_message(text, 'offer', PROTOCOL_KEY, RECIPIENT)
        changed = build_message(audio, 'offer', PROTOCOL_KEY, RECIPIENT)
        self.assertNotEqual(original['message_key'], changed['message_key'])
        self.assertNotEqual(original['actions'][0]['token'], changed['actions'][0]['token'])
        self.assertEqual([(a['role'], a['action'], a['choice']) for a in original['actions']],
                         [(a['role'], a['action'], a['choice']) for a in changed['actions']])
        self.assertEqual(validate_session_payload(changed['payload'], session=audio, kind='offer',
            digest_key=PROTOCOL_KEY, recipient=RECIPIENT), changed['payload'])
        with self.assertRaises(PermissionError):
            validate_session_payload(original['payload'], session=audio, kind='offer',
                digest_key=PROTOCOL_KEY, recipient=RECIPIENT)

    def test_audio_flag_without_exact_verified_version_is_denied(self):
        for version in (None, True, False, 1, 2.0, '2', 3):
            value = snapshot(); value.update(audio_enabled=True, audio_protocol_version=version)
            with self.subTest(version=version), self.assertRaises(PermissionError):
                build_message(value, 'offer', PROTOCOL_KEY, RECIPIENT)


class SessionAudioWorkerTests(unittest.TestCase):
    add = worker_fixtures.WorkerTest.add

    def setUp(self):
        self.clock = Clock(); self.store = Store(self.clock)
        self.transport = Transport(self.store); self.calendar = Calendar(self.store, self.clock)
        self.store.view.update(audio_enabled=True, audio_protocol_version=2)
        self.media = Media()
        self.worker = self.make(self.media)

    def make(self, media):
        return SessionCoordinator(store=self.store, session_id=BINDING['session_id'], binding=BINDING,
            app_secret=SECRET, digest_key=KEY, transport=self.transport, calendar=self.calendar,
            clock=self.clock, media=media)

    def test_opening_delivery_blocks_calendar_and_image_until_ready(self):
        self.media.status = 'WAIT_AUDIO_DELIVERY'
        self.add(text='continuar')
        self.assertEqual(self.worker.tick(), 'WAIT_AUDIO_DELIVERY')
        self.assertEqual((self.calendar.reads, self.calendar.books, self.transport.calls), (0, [], []))
        self.assertEqual(self.store.claims, [])
        self.make(self.media).tick()
        self.assertEqual(self.calendar.reads, 0)
        self.media.status = 'READY'
        self.assertEqual(self.worker.tick(), 'OFFERED')
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume', 'offer'])
        self.make(self.media).tick()
        self.assertEqual(len(self.transport.calls), 2)
        self.assertEqual(self.calendar.books, [])

    def test_uncertain_old_audio_blocks_pending_action_and_status_without_state_change(self):
        self.add(text='continuar')
        self.worker.tick()
        self.add(action='SELECT', kind='offer')
        self.add(text='status')
        before = deepcopy(self.store.view)
        processed = self.store.processed.copy()
        sent = len(self.transport.calls)
        self.media.blocked = 'AUDIO_ATTEMPT_REQUIRES_REVIEW'
        self.assertEqual(self.make(self.media).tick(), 'AUDIO_ATTEMPT_REQUIRES_REVIEW')
        self.assertEqual(self.store.view, before)
        self.assertEqual(self.store.processed, processed)
        self.assertEqual(len(self.transport.calls), sent)
        self.assertEqual(self.calendar.books, [])

    def test_missing_audio_configuration_does_not_consume_real_input(self):
        self.add(text='continuar')
        before = deepcopy(self.store.view)
        self.assertEqual(self.make(None).tick(), 'AUDIO_CONFIGURATION_REQUIRED')
        self.assertEqual(self.store.view, before)
        self.assertEqual(self.store.processed, set())
        self.assertEqual((self.calendar.reads, self.transport.calls), (0, []))

    def test_professional_prompt_waits_for_patient_pending_audio_delivery(self):
        self.add(text='continuar'); self.worker.tick()
        self.add(action='SELECT', kind='offer'); self.worker.tick()
        self.add(action='CONFIRM', kind='patient_review')
        self.media.status = 'WAIT_AUDIO_DELIVERY'
        self.assertEqual(self.worker.tick(), 'WAIT_AUDIO_DELIVERY')
        self.assertFalse(any(kind == 'professional_review' for kind, _ in self.transport.calls))
        self.assertEqual(self.calendar.books, [])
        self.media.status = 'READY'
        self.worker.tick()
        self.assertEqual([kind for kind, _ in self.transport.calls][-2:],
                         ['patient_pending', 'professional_review'])
        self.assertNotIn('professional_review', self.media.calls)
        self.assertEqual(self.calendar.books, [])

    def test_text_session_does_not_require_audio_configuration(self):
        self.store.view['audio_enabled'] = False
        self.store.view.pop('audio_protocol_version')
        self.add(text='continuar')
        self.assertEqual(self.make(None).tick(), 'OFFERED')
        self.assertEqual(self.calendar.reads, 1)
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume', 'offer'])


class ModeActivationTests(unittest.TestCase):
    def test_incomplete_approved_voice_release_prevents_intake_creation_before_database(self):
        env = dict(RENDER_SERVICE_ID=WORKER, NEXUS_V8_FRESH_INTAKE_PREPARATION_APPROVED='YES',
            NEXUS_V8_SESSION_SELF_REVIEW_APPROVED='YES', NEXUS_V8_SESSION_IMAGE_ENABLED='YES',
            NEXUS_V8_INTAKE_MODE_ENABLED='YES')
        with patch('scripts.v8_intake_bootstrap.owner_connection', side_effect=AssertionError('No DB')), \
                patch('scripts.v8_intake_bootstrap.configuration', side_effect=AssertionError('No config')):
            self.assertEqual(prepare(env, request_ref='mode-preflight-fixture',
                expires_at='2026-11-21T10:00:00Z', protocol_version=2),
                {'status': 'APPROVED_COMPLETE_VOICE_RELEASE_REQUIRED'})


if __name__ == '__main__':
    unittest.main()
