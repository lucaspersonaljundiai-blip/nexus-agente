"""Native claimed notifications: canonical image, final admission, one POST."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from unittest.mock import patch

from scripts.v6_exclusive_meta_line import V6ExclusiveMetaLine
from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v8_session_image import SessionImageAuthority, IMAGE_SHA
from scripts.v8_session_briefing import build_briefing_message
from scripts.v8_booking_change_protocol import build_message
from tests.test_v8_session_briefing import origin_fixture, job_fixture
from tests.test_v8_booking_changes import fixture, presentation, NOW, KEY
from tests.test_v8_session_image_transport import Response, TOKEN, no_connection


class NativeMetaTransportTests(unittest.TestCase):
    def setUp(self):
        self.origin = origin_fixture()
        self.now = self.origin.starts_at - timedelta(minutes=9)
        descriptor = dict(version=1, asset_sha256=IMAGE_SHA, media_id='123456789012345',
            expires_at=(self.now+timedelta(hours=1)).isoformat(timespec='microseconds').replace('+00:00', 'Z'))
        self.message = build_briefing_message(replace(job_fixture(self.origin, now=self.now),
            state='ATTEMPTED', presentation=descriptor))
        self.calls, self.order = [], []
        self.authority = SessionImageAuthority(no_connection, access_token=TOKEN,
            phone_id=self.origin.phone_id, enabled=True, clock=lambda: self.now)
        self.line = V6ExclusiveMetaLine(access_token=TOKEN, graph_version='v27.0', enabled=True)
        self.line_mock = self.enterContext(patch.object(V6ExclusiveMetaLine, 'verify', return_value=True))
        self.image_mock = self.enterContext(patch.object(SessionImageAuthority, 'verify', return_value=True))
        self.transport = self.make_transport()

    def opener(self, request, timeout):
        self.calls.append(request)
        self.order.append('post')
        return Response()

    def make_transport(self, *, enabled=True):
        return V6MetaTestTransport(access_token=TOKEN, graph_version='v27.0',
            test_phone_number_id=self.origin.phone_id, allowed_recipient=self.origin.professional_sender,
            exclusive_line_authority=self.line, session_image_authority=self.authority,
            enabled=enabled, clock=lambda: self.now, opener=self.opener)

    def send(self, message=None, *, before_post=lambda: True, not_after=None):
        return self.transport.send_briefing_once(message or self.message,
            not_after=not_after or self.now+timedelta(seconds=4), before_post=before_post)

    def test_final_admission_follows_media_and_precedes_exact_one_post(self):
        self.image_mock.side_effect = lambda _: self.order.append('image') or True
        result = self.send(before_post=lambda: self.order.append('admit') or True)
        self.assertEqual(result.state, 'ACCEPTED')
        self.assertEqual(self.order, ['image', 'admit', 'post'])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0].data), self.message.payload)

    def test_revocation_after_media_prevents_post(self):
        self.assertEqual(self.send(before_post=lambda: False).state, 'REJECTED')
        self.assertEqual(self.calls, [])
        self.image_mock.assert_called_once()

    def test_expiry_during_final_database_admission_prevents_post(self):
        deadline = self.now + timedelta(seconds=2)
        def slow_admission():
            self.now += timedelta(seconds=3)
            return True
        self.assertEqual(self.send(before_post=slow_admission, not_after=deadline).state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_disabled_or_missing_deadline_callback_never_checks_media_or_posts(self):
        self.transport = self.make_transport(enabled=False)
        self.assertEqual(self.send().state, 'REJECTED')
        self.transport = self.make_transport()
        self.assertEqual(self.send(before_post=None).state, 'REJECTED')
        self.assertEqual(self.send(not_after=self.now.replace(tzinfo=None)).state, 'REJECTED')
        self.image_mock.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_tampered_caption_recipient_image_and_phone_never_post(self):
        for field in ('caption', 'recipient', 'image', 'phone'):
            message = deepcopy(self.message)
            if field == 'caption': message.payload['image']['caption'] += ' changed'
            if field == 'recipient': message.payload['to'] = '5511000000000'
            if field == 'image': message.presentation['media_id'] = '999999999999'
            if field == 'phone':
                message = replace(message, job=replace(message.job,
                    origin=replace(message.job.origin, phone_id='123456789')))
            with self.subTest(field=field):
                self.assertEqual(self.send(message).state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_native_change_reconstructs_buttons_and_requires_correct_key(self):
        origin, operation, *_ = fixture()
        self.origin, self.now = origin, NOW
        self.authority = SessionImageAuthority(no_connection, access_token=TOKEN,
            phone_id=origin.phone_id, enabled=True, clock=lambda: self.now)
        self.transport = self.make_transport()
        message = build_message(operation, 'cancel_review', KEY, origin.patient_sender,
                                presentation=presentation())
        for key, state in ((b'x'*32, 'REJECTED'), (KEY, 'ACCEPTED')):
            result = self.transport.send_change_once(message, digest_key=key,
                not_after=NOW+timedelta(seconds=3), before_post=lambda: True)
            self.assertEqual(result.state, state)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0].data), message.payload)

    def test_timeout_never_retries_or_removes_the_image(self):
        def timeout(request, timeout):
            self.calls.append(request)
            raise TimeoutError()
        self.transport._opener = timeout
        self.assertEqual(self.send().state, 'UNKNOWN')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(self.calls[0].data)['type'], 'image')


if __name__ == '__main__':
    unittest.main()
