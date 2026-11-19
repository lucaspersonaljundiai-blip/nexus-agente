"""Image transport boundaries only; all provider operations are fixtures."""
from copy import deepcopy
from datetime import timedelta
import json
import unittest
from unittest.mock import patch

from scripts.v6_exclusive_meta_line import PHONE, V6ExclusiveMetaLine
from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v8_session_image import SessionImageAuthority
from scripts.v8_session_protocol import build_message
from tests.test_v8_session_protocol import KEY, NOW, RECIPIENT, snapshot, booked_snapshot


TOKEN = 'private-transport-fixture-token-32'
PRESENTATION = {
    'version': 1,
    'asset_sha256': 'b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1',
    'media_id': '123456789012345',
    'expires_at': '2026-12-10T00:00:00.000000Z',
}


def no_connection():
    raise AssertionError('Unexpected database I/O')


class Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _):
        return b'{"messages":[{"id":"wamid.image-fixture"}]}'


class SessionImageTransportTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.authority = SessionImageAuthority(connect=no_connection,
            access_token=TOKEN, phone_id=PHONE, enabled=True, clock=lambda: NOW)
        self.line = V6ExclusiveMetaLine(access_token=TOKEN, graph_version='v27.0', enabled=True)
        self.line_patch = patch.object(V6ExclusiveMetaLine, 'verify', return_value=True)
        self.line_verify = self.line_patch.start()
        self.addCleanup(self.line_patch.stop)
        self.image_patch = patch.object(SessionImageAuthority, 'verify', return_value=True)
        self.image_verify = self.image_patch.start()
        self.addCleanup(self.image_patch.stop)
        self.transport = self.make_transport(self.authority)

    def opener(self, request, timeout):
        self.calls.append(request)
        return Response()

    def make_transport(self, authority):
        return V6MetaTestTransport(access_token=TOKEN, graph_version='v27.0',
            test_phone_number_id=PHONE, allowed_recipient=RECIPIENT, enabled=True,
            opener=self.opener, exclusive_line_authority=self.line,
            session_image_authority=authority)

    def send(self, *, kind='offer', session=None, payload=None, presentation=PRESENTATION):
        session = session or snapshot()
        if payload is None:
            payload = build_message(session, kind, KEY, RECIPIENT,
                                    presentation=presentation)['payload']
        return self.transport.send_session_once(payload, session=session, kind=kind,
            digest_key=KEY, presentation=presentation)

    def test_constructor_has_no_provider_or_database_effect(self):
        self.assertEqual(self.calls, [])
        self.image_verify.assert_not_called()
        self.line_verify.assert_not_called()

    def test_buttons_and_caption_each_use_one_post_with_same_image(self):
        for kind, session in (('offer', snapshot()), ('confirmed', booked_snapshot())):
            with self.subTest(kind=kind):
                self.calls.clear()
                outcome = self.send(kind=kind, session=session)
                self.assertEqual((outcome.state, outcome.provider_id),
                                 ('ACCEPTED', 'wamid.image-fixture'))
                self.assertEqual(len(self.calls), 1)
                request = self.calls[0]
                self.assertEqual(request.method, 'POST')
                self.assertEqual(request.full_url,
                                 'https://graph.facebook.com/v27.0/' + PHONE + '/messages')
                payload = json.loads(request.data)
                image = (payload['image'] if kind == 'confirmed'
                         else payload['interactive']['header']['image'])
                self.assertEqual(image['id'], PRESENTATION['media_id'])
                if kind == 'confirmed':
                    self.assertIn('Agendamento confirmado', image['caption'])
                else:
                    self.assertEqual(len(payload['interactive']['action']['buttons']), 3)
        self.assertEqual(self.image_verify.call_count, 2)

    def test_missing_or_unavailable_media_authority_never_posts(self):
        self.transport = self.make_transport(None)
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.calls, [])
        self.line_verify.assert_not_called()
        self.transport = self.make_transport(self.authority)
        self.image_verify.return_value = False
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_media_expiring_during_line_checks_is_rejected_before_post(self):
        current = [NOW]
        expires = NOW + timedelta(seconds=2)
        order = []
        def line_check(**_):
            order.append('line')
            current[0] += timedelta(seconds=3)
            return True
        def image_check(_):
            order.append('image')
            return current[0] < expires
        self.line_verify.side_effect = line_check
        self.image_verify.side_effect = image_check
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(order, ['line', 'image'])
        self.assertEqual(self.calls, [])

    def test_canonical_payload_rejects_wrong_image_url_caption_and_token(self):
        for kind, change in (('offer', 'id'), ('offer', 'url'), ('offer', 'token'),
                             ('confirmed', 'caption'), ('confirmed', 'extra')):
            with self.subTest(kind=kind, change=change):
                session = booked_snapshot() if kind == 'confirmed' else snapshot()
                payload = build_message(session, kind, KEY, RECIPIENT,
                                        presentation=PRESENTATION)['payload']
                image = payload['image'] if kind == 'confirmed' else payload['interactive']['header']['image']
                if change == 'id':
                    image['id'] = '9988776655'
                elif change == 'url':
                    image['link'] = 'https://example.com/unapproved.png'
                elif change == 'token':
                    payload['interactive']['action']['buttons'][0]['reply']['id'] = 'NXS8S.' + 'f' * 64
                elif change == 'caption':
                    image['caption'] = 'Unapproved replacement'
                else:
                    image['filename'] = 'unapproved.png'
                self.assertEqual(self.send(kind=kind, session=session, payload=payload).state, 'UNKNOWN')
                self.assertEqual(self.calls, [])
        self.image_verify.assert_not_called()

    def test_legacy_payload_remains_sendable_without_image_lookup(self):
        legacy = build_message(snapshot(), 'offer', KEY, RECIPIENT)['payload']
        self.assertEqual(self.send(payload=legacy, presentation=None).state, 'ACCEPTED')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0].data), legacy)
        self.image_verify.assert_not_called()

    def test_legacy_method_and_missing_presentation_reject_new_media_payload(self):
        payload = build_message(snapshot(), 'offer', KEY, RECIPIENT,
                                presentation=PRESENTATION)['payload']
        self.assertEqual(self.transport.send_once(payload).state, 'UNKNOWN')
        self.assertEqual(self.send(payload=payload, presentation=None).state, 'UNKNOWN')
        self.assertEqual(self.calls, [])

    def test_wrong_asset_and_authority_binding_are_rejected(self):
        descriptor = deepcopy(PRESENTATION)
        descriptor['asset_sha256'] = '0' * 64
        payload = build_message(snapshot(), 'offer', KEY, RECIPIENT,
                                presentation=PRESENTATION)['payload']
        self.assertEqual(self.send(payload=payload, presentation=descriptor).state, 'UNKNOWN')
        foreign = SessionImageAuthority(connect=no_connection,
            access_token='a-different-private-token-32-bytes', phone_id=PHONE, enabled=True)
        with self.assertRaises(PermissionError):
            self.make_transport(foreign)
        self.assertEqual(self.calls, [])

    def test_timeout_is_one_attempt_and_no_retry_or_plain_text_fallback(self):
        def timeout(request, timeout):
            self.calls.append(request)
            raise TimeoutError()
        self.transport._opener = timeout
        self.assertEqual(self.send().state, 'UNKNOWN')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0].data)['interactive']['header']['type'], 'image')


if __name__ == '__main__':
    unittest.main()
