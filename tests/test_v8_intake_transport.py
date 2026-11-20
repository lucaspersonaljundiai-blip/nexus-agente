"""New intake keeps the established exact image/line/one-POST transport gates."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from scripts.v6_exclusive_meta_line import V6ExclusiveMetaLine
from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v8_intake_protocol import build_message
from scripts.v8_session_image import SessionImageAuthority
from tests.test_v8_intake_protocol import KEY, NOW, PATIENT, PHONE, image, snapshot
from tests.test_v8_session_image_transport import Response, TOKEN, no_connection


class FreshIntakeTransportTests(unittest.TestCase):
    def setUp(self):
        self.calls, self.order = [], []
        self.authority = SessionImageAuthority(connect=no_connection, access_token=TOKEN,
            phone_id=PHONE, enabled=True, clock=lambda: NOW)
        self.line = V6ExclusiveMetaLine(access_token=TOKEN, graph_version='v27.0', enabled=True)
        self.transport = self.make(self.authority)
        for cls, name, answer in ((V6ExclusiveMetaLine, 'line', True), (SessionImageAuthority, 'image', True)):
            def check(*args, _name=name, _answer=answer, **kwargs):
                self.order.append(_name)
                return _answer
            patched = patch.object(cls, 'verify', side_effect=check)
            setattr(self, name + '_check', patched.start())
            self.addCleanup(patched.stop)

    def make(self, authority):
        return V6MetaTestTransport(access_token=TOKEN, graph_version='v27.0',
            test_phone_number_id=PHONE, allowed_recipient=PATIENT,
            opener=self.opener, enabled=True, exclusive_line_authority=self.line,
            session_image_authority=authority)

    def opener(self, request, timeout):
        self.order.append('post')
        self.calls.append(request)
        return Response()

    def send(self, *, state=None, payload=None, presentation=None):
        state = state or snapshot()
        presentation = image() if presentation is None else presentation
        payload = payload or build_message(state, digest_key=KEY, recipient=PATIENT,
                                            presentation=presentation)['payload']
        return self.transport.send_intake_once(payload, snapshot=state,
            digest_key=KEY, presentation=presentation)

    def test_each_question_or_summary_uses_one_checked_image_post(self):
        for stage in ('MOTIVE', 'REVIEW_MOTIVE', 'VISIT', 'EXAMS', 'EXAM_KIND', 'FINAL_REVIEW'):
            self.order.clear()
            with self.subTest(stage=stage):
                result = self.send(state=snapshot(stage))
                self.assertEqual(result.state, 'ACCEPTED')
                self.assertEqual(self.order, ['line', 'image', 'post'])
                payload = json.loads(self.calls[-1].data)
                self.assertEqual(payload['interactive']['header']['image']['id'], image()['media_id'])
        self.assertEqual(len(self.calls), 6)

    def test_invalid_payload_cannot_reuse_transport_authority(self):
        original = build_message(snapshot(), digest_key=KEY, recipient=PATIENT,
                                 presentation=image())['payload']
        for field in ('recipient', 'image', 'token', 'body'):
            payload = deepcopy(original)
            if field == 'recipient':
                payload['to'] = '5511888888888'
            elif field == 'image':
                payload['interactive']['header']['image']['id'] = '987654321'
            elif field == 'token':
                payload['interactive']['action']['buttons'][0]['reply']['id'] = 'NXS8S.' + 'a' * 64
            else:
                payload['interactive']['body']['text'] = 'Agendamento confirmado.'
            with self.subTest(field=field):
                self.assertEqual(self.send(payload=payload).state, 'UNKNOWN')
        self.assertEqual(self.calls + self.order, [])

    def test_media_failure_after_line_read_never_posts_or_retries(self):
        self.image_check.side_effect = lambda descriptor: self.order.append('image') or False
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.order, ['line', 'image'])
        self.assertEqual(self.calls, [])

    def test_missing_image_authority_or_wrong_phone_never_posts(self):
        self.transport = self.make(None)
        self.assertEqual(self.send().state, 'REJECTED')
        self.transport = self.make(self.authority)
        current = snapshot()
        current['phone_id'] = '999999999999'
        self.assertEqual(self.transport.send_intake_once({}, snapshot=current,
            digest_key=KEY, presentation=image()).state, 'REJECTED')
        self.assertEqual(self.calls + self.order, [])


if __name__ == '__main__':
    unittest.main()
