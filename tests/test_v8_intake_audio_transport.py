"""Audio transport gates use fake Meta HTTP; no live send or credentials."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.v6_exclusive_meta_line import V6ExclusiveMetaLine
from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v8_intake_audio import IntakeAudioAuthority
from scripts.v8_media_contract import audio_payload, media_context
from tests.test_v8_intake_audio import descriptor
from tests.test_v8_intake_mode import versioned
from tests.test_v8_intake_protocol import NOW, PATIENT, PHONE, iso
from tests.test_v8_session_image_transport import Response, TOKEN, no_connection


class IntakeAudioTransportTests(unittest.TestCase):
    def setUp(self):
        self.now, self.calls, self.order = NOW, [], []
        self.authority = IntakeAudioAuthority(connect=no_connection, access_token=TOKEN,
            phone_id=PHONE, root=Path(__file__).resolve().parents[1], enabled=True,
            clock=lambda: self.now)
        self.line = V6ExclusiveMetaLine(access_token=TOKEN, graph_version='v27.0', enabled=True)
        self.transport = self.make(self.authority)
        for cls, name in ((V6ExclusiveMetaLine, 'line'), (IntakeAudioAuthority, 'audio')):
            def verify(*args, _name=name, **kwargs):
                self.order.append(_name)
                return True
            mocked = patch.object(cls, 'verify', side_effect=verify)
            setattr(self, name + '_verify', mocked.start())
            self.addCleanup(mocked.stop)

    def make(self, authority):
        return V6MetaTestTransport(access_token=TOKEN, graph_version='v27.0',
            test_phone_number_id=PHONE, allowed_recipient=PATIENT, enabled=True,
            exclusive_line_authority=self.line, session_audio_authority=authority,
            opener=self.opener, clock=lambda: self.now)

    def opener(self, request, timeout):
        self.order.append('post')
        self.calls.append(request)
        return Response()

    def send(self, *, value=None, desc=None, payload=None, purpose='OPENING',
             stage=None, context=None):
        value = versioned('MODE') if value is None else value
        desc = descriptor() if desc is None else desc
        stage = value['state']['stage'] if stage is None else stage
        context = (media_context(value, purpose=purpose, stage=stage)
                   if context is None else context)
        payload = audio_payload(value, desc) if payload is None else payload
        return self.transport.send_audio_once(payload, snapshot=value, descriptor=desc,
            scope='INTAKE', purpose=purpose, stage=stage, context_sha256=context)

    def test_exact_approved_opening_checks_line_then_audio_then_one_post(self):
        self.assertEqual(self.calls, [])
        result = self.send()
        self.assertEqual(result.state, 'ACCEPTED')
        self.assertEqual(self.order, ['line', 'audio', 'post'])
        self.assertEqual(len(self.calls), 1)
        request = self.calls[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(json.loads(request.data), audio_payload(versioned('MODE'), descriptor()))

    def test_wrong_recipient_media_or_added_text_never_posts(self):
        for change in ('recipient', 'media', 'text'):
            with self.subTest(change=change):
                payload = audio_payload(versioned('MODE'), descriptor())
                if change == 'recipient': payload['to'] = '5511888888888'
                elif change == 'media': payload['audio']['id'] = '999999999999'
                else: payload['audio']['caption'] = 'unapproved'
                self.assertEqual(self.send(payload=payload).state, 'REJECTED')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.order, [])

    def test_wrong_context_or_snapshot_binding_never_posts(self):
        self.assertEqual(self.send(context='0' * 64).state, 'REJECTED')
        for field, value in (('phone_id', '9999999999'), ('patient_sender', '5511888888888')):
            changed = versioned('MODE'); changed[field] = value
            self.assertEqual(self.send(value=changed).state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_question_cannot_substitute_opening_or_different_stage(self):
        question = versioned('MOTIVE')
        self.assertEqual(self.send(value=question, purpose='PROMPT').state, 'REJECTED')
        self.assertEqual(self.send(value=question, desc=descriptor('VISIT'), purpose='PROMPT').state,
                         'REJECTED')
        self.assertEqual(self.calls, [])

    def test_review_cannot_substitute_a_static_question(self):
        review = versioned('REVIEW_MOTIVE')
        self.assertEqual(self.send(value=review, desc=descriptor('MOTIVE'), purpose='PROMPT').state,
                         'REJECTED')
        self.assertEqual(self.calls, [])

    def test_no_authority_or_failed_media_verification_never_posts(self):
        self.transport = self.make(None)
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.order, [])
        self.transport = self.make(self.authority)
        self.audio_verify.side_effect = None
        self.audio_verify.return_value = False
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_expired_missing_or_future_user_window_never_posts(self):
        for last in (None, iso(NOW - timedelta(hours=24)), iso(NOW + timedelta(seconds=1))):
            changed = versioned('MODE'); changed['state']['last_user_at'] = last
            # The exact raw timestamp still belongs to the context; transport
            # separately prevents its use outside the current real user window.
            payload = audio_payload(changed, descriptor())
            try: context = media_context(changed, purpose='OPENING', stage='MODE')
            except PermissionError: continue
            self.assertEqual(self.send(value=changed, payload=payload, context=context).state, 'REJECTED')
        self.assertEqual(self.calls, [])

    def test_window_expiring_during_authority_network_reads_never_posts(self):
        changed = versioned('MODE')
        changed['state']['last_user_at'] = iso(NOW - timedelta(hours=24) + timedelta(seconds=2))
        changed['created_at'] = changed['state']['last_user_at']
        changed['expires_at'] = iso(NOW + timedelta(seconds=2))
        def verify(_descriptor):
            self.order.append('audio')
            self.now += timedelta(seconds=3)
            return True
        self.audio_verify.side_effect = verify
        self.assertEqual(self.send(value=changed).state, 'REJECTED')
        self.assertEqual(self.order, ['line', 'audio'])
        self.assertEqual(self.calls, [])

    def test_timeout_records_uncertainty_without_a_second_post(self):
        def timeout(request, timeout):
            self.calls.append(request)
            raise TimeoutError('fixture')
        self.transport._opener = timeout
        self.assertEqual(self.send().state, 'UNKNOWN')
        self.assertEqual(len(self.calls), 1)

    def test_disabled_transport_never_checks_or_posts(self):
        self.transport._enabled = False
        self.assertEqual(self.send().state, 'REJECTED')
        self.assertEqual(self.order, [])


if __name__ == '__main__':
    unittest.main()
