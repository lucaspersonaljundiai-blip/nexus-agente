"""Deterministic image rendering and historical attestations; no provider I/O."""
from copy import deepcopy
from datetime import datetime, timedelta
import unittest

from scripts.v8_session_image import IMAGE_SHA
from scripts.v8_session_presentation import resolve_presentation
from scripts.v8_session_protocol import build_message, validate_session_payload
from tests.test_v8_session_protocol import KEY, RECIPIENT, NOW, snapshot, booked_snapshot


PRESENTATION = dict(version=1, asset_sha256=IMAGE_SHA, media_id='123456789012345',
                    expires_at='2026-12-10T00:00:00.000000Z')


class SessionPresentationTests(unittest.TestCase):
    def test_all_eight_kinds_keep_exact_text_actions_keys_and_logical_deadlines(self):
        for kind, phase in (('resume', 'NEEDS_OFFER'), ('offer', 'OFFERED'),
                ('patient_review', 'SELECTED'), ('patient_pending', 'AWAITING_PROFESSIONAL'),
                ('professional_review', 'AWAITING_PROFESSIONAL'), ('renew', 'NEEDS_REOFFER'),
                ('confirmed', 'BOOKED'), ('status', 'BOOKED')):
            with self.subTest(kind=kind):
                session = booked_snapshot() if phase == 'BOOKED' else snapshot(phase)
                if kind == 'status':
                    session['state']['status_event_digest'] = 'e' * 64
                original = deepcopy(session)
                legacy = build_message(session, kind, KEY, RECIPIENT)
                media = build_message(session, kind, KEY, RECIPIENT, presentation=PRESENTATION)
                self.assertEqual(set(legacy), {'payload', 'actions', 'message_key', 'expires_at'})
                for field in ('actions', 'message_key', 'expires_at'):
                    self.assertEqual(media[field], legacy[field])
                if legacy['payload']['type'] == 'text':
                    self.assertEqual(media['payload']['type'], 'image')
                    caption = media['payload']['image']['caption']
                    self.assertEqual(caption, legacy['payload']['text']['body'])
                    self.assertTrue(0 < len(caption) <= 1024)
                    self.assertEqual(media['payload']['image']['id'], PRESENTATION['media_id'])
                else:
                    content = deepcopy(media['payload']['interactive'])
                    self.assertEqual(content.pop('header'),
                        {'type': 'image', 'image': {'id': PRESENTATION['media_id']}})
                    self.assertEqual(content, legacy['payload']['interactive'])
                    self.assertLessEqual(len(content['body']['text']), 1024)
                self.assertEqual(resolve_presentation(media, session_id=session['session_id'],
                    digest_key=KEY), PRESENTATION)
                self.assertEqual(validate_session_payload(media['payload'], session=session,
                    kind=kind, digest_key=KEY, recipient=RECIPIENT, presentation=PRESENTATION),
                    media['payload'])
                self.assertEqual(session, original)
                self.assertEqual(build_message(session, kind, KEY, RECIPIENT), legacy)

    def test_media_changes_do_not_change_semantic_tokens_or_action_authority(self):
        session = snapshot()
        first = build_message(session, 'offer', KEY, RECIPIENT, presentation=PRESENTATION)
        second_descriptor = {**PRESENTATION, 'media_id': '998877665544332'}
        second = build_message(session, 'offer', KEY, RECIPIENT, presentation=second_descriptor)
        self.assertEqual(first['message_key'], second['message_key'])
        self.assertEqual(first['actions'], second['actions'])
        self.assertNotEqual(first['presentation_hmac'], second['presentation_hmac'])

    def test_seal_binds_session_message_descriptor_payload_actions_and_deadline(self):
        session = snapshot()
        original = build_message(session, 'offer', KEY, RECIPIENT, presentation=PRESENTATION)
        for change in ('session', 'key', 'descriptor', 'payload', 'actions', 'deadline', 'seal', 'partial'):
            with self.subTest(change=change):
                receipt = deepcopy(original)
                sid = session['session_id']
                if change == 'session': sid += '-other'
                elif change == 'key': receipt['message_key'] += '-other'
                elif change == 'descriptor': receipt['presentation']['media_id'] = '998877665544332'
                elif change == 'payload': receipt['payload']['interactive']['header']['image']['id'] = '998877665544332'
                elif change == 'actions': receipt['actions'][0]['choice'] = 'slot-1'
                elif change == 'deadline': receipt['expires_at'] = (NOW + timedelta(minutes=4)).isoformat()
                elif change == 'seal': receipt['presentation_hmac'] = '0' * 64
                elif change == 'partial': receipt.pop('presentation_hmac')
                with self.assertRaises(PermissionError):
                    resolve_presentation(receipt, session_id=sid, digest_key=KEY)

    def test_historical_media_expiry_and_database_timestamp_format_do_not_expire_proof(self):
        session = snapshot()
        old = {**PRESENTATION, 'expires_at': '2006-01-01T00:00:00.000000Z'}
        receipt = build_message(session, 'offer', KEY, RECIPIENT, presentation=old)
        for deadline in (datetime.fromisoformat(receipt['expires_at']),
                         datetime.fromisoformat(receipt['expires_at']).isoformat()):
            stored = {**receipt, 'expires_at': deadline}
            self.assertEqual(resolve_presentation(stored, session_id=session['session_id'],
                digest_key=KEY), old)

    def test_legacy_and_media_payloads_cannot_substitute_each_other(self):
        session = snapshot()
        legacy = build_message(session, 'offer', KEY, RECIPIENT)
        media = build_message(session, 'offer', KEY, RECIPIENT, presentation=PRESENTATION)
        self.assertIsNone(resolve_presentation(legacy, session_id=session['session_id'], digest_key=KEY))
        for payload, descriptor in ((media['payload'], None), (legacy['payload'], PRESENTATION)):
            with self.assertRaises(PermissionError):
                validate_session_payload(payload, session=session, kind='offer', digest_key=KEY,
                    recipient=RECIPIENT, presentation=descriptor)


if __name__ == '__main__':
    unittest.main()
