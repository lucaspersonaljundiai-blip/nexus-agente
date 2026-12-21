"""Receiver boundaries: signed original bytes, exact pilot and durable ACK.

No provider or database is contacted. The fake persistence boundary explicitly
models committed, replayed, rejected and uncertain outcomes before HTTP ACK.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_wsgi import (
    HOST, PATIENT, PHONE, RECEIVER, V8SessionApplication, V8SessionIngress,
    build_session_application, session_binding,
)


NOW = datetime(2026, 11, 19, 18, tzinfo=timezone.utc)
SECRET = b'a'*32
KEY = b'd'*32
VERIFY = 'v'*32
BINDING = dict(session_id='v8s-durable-test-20261119', clinic_id='clinic-test',
               calendar_id='isolated-test-calendar', sender=PATIENT, phone_id=PHONE)


def packet(*, sender=PATIENT, phone=PHONE, status=None):
    if status is not None:
        event = dict(id='wamid.prompt', recipient_id=sender,
                     timestamp=str(int(NOW.timestamp())), status=status)
    else:
        event = dict(id='wamid.user', **{'from': sender}, type='text',
                     timestamp=str(int(NOW.timestamp())), text={'body': 'continuar'})
    value = dict(messaging_product='whatsapp', metadata={'phone_number_id': phone})
    value['statuses' if status is not None else 'messages'] = [event]
    return {'object':'whatsapp_business_account', 'entry':[{'changes':[
        {'field':'messages', 'value':value}]}]}


def sign(raw):
    return 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


class FakeStore:
    def __init__(self, timeline):
        self.timeline = timeline
        self.document = dict(session_id=BINDING['session_id'], clinic_id=BINDING['clinic_id'],
            calendar_id=BINDING['calendar_id'], patient_sender=PATIENT,
            professional_sender=PATIENT, phone_id=PHONE, self_review_approved=True,
            sender_digest=sender_digest(digest_key=KEY, clinic_id=BINDING['clinic_id'], sender=PATIENT))
        self.status = 'ENQUEUED'
        self.error = None
        self.queued = []

    def snapshot(self, session_id):
        self.timeline.append(('snapshot', session_id))
        return deepcopy(self.document)

    def enqueue_raw(self, session_id, **data):
        self.timeline.append(('enqueue_enter', session_id))
        self.queued.append((session_id, data))
        if self.error is not None:
            raise self.error
        if self.status in ('ENQUEUED', 'ALREADY_ENQUEUED'):
            self.timeline.append(('durable', self.status))
        return {'status':self.status}


class SessionReceiverTests(unittest.TestCase):
    def setUp(self):
        self.timeline = []
        self.store = FakeStore(self.timeline)
        self.factory_calls = 0
        self.ingress = V8SessionIngress(store=self.store, binding=BINDING,
            app_secret=SECRET, digest_key=KEY, clock=lambda: NOW)

        def factory():
            self.factory_calls += 1
            return self.ingress

        self.app = V8SessionApplication(factory=factory, enabled=True, verify_token=VERIFY)

    def call(self, *, raw=None, signature=None, app=None, changes=None):
        raw = json.dumps(packet(), indent=2).encode() if raw is None else raw
        environ = {'PATH_INFO':'/webhooks/whatsapp/v8', 'REQUEST_METHOD':'POST',
            'HTTP_HOST':HOST, 'wsgi.url_scheme':'https', 'QUERY_STRING':'',
            'CONTENT_TYPE':'application/json', 'CONTENT_LENGTH':str(len(raw)),
            'HTTP_X_HUB_SIGNATURE_256':sign(raw) if signature is None else signature,
            'wsgi.input':io.BytesIO(raw)}
        if changes:
            environ.update(changes)
        response = {}

        def start(status, headers):
            self.timeline.append(('http', status))
            response.update(status=status, headers=dict(headers))

        response['body'] = b''.join((app or self.app)(environ, start))
        return response

    def test_ack_is_after_durable_enqueue_and_preserves_signed_original_bytes(self):
        raw = json.dumps(packet(), indent=3, ensure_ascii=False).encode()
        signature = sign(raw)
        result = self.call(raw=raw, signature=signature)
        self.assertEqual(result['status'], '200 OK')
        self.assertEqual(result['body'], b'EVENT_COMMITTED')
        self.assertLess(self.timeline.index(('durable','ENQUEUED')),
                        self.timeline.index(('http','200 OK')))
        session_id, stored = self.store.queued[0]
        self.assertEqual(session_id, BINDING['session_id'])
        self.assertEqual(stored['raw'], raw)
        self.assertEqual(stored['signature'], signature)
        self.assertRegex(stored['event_digest'], r'^[0-9a-f]{64}$')
        self.assertEqual(result['headers']['Cache-Control'], 'no-store')
        self.assertNotIn(PATIENT.encode(), result['body'])

    def test_exact_durable_replay_is_acknowledged(self):
        self.store.status = 'ALREADY_ENQUEUED'
        result = self.call()
        self.assertEqual(result['status'], '200 OK')
        self.assertLess(self.timeline.index(('durable','ALREADY_ENQUEUED')),
                        self.timeline.index(('http','200 OK')))

    def test_permanently_invalid_payload_is_dropped_with_200_not_retried(self):
        self.ingress.receive = lambda raw, signature: 'DROPPED_INVALID'
        result = self.call()
        self.assertEqual(result['status'], '200 OK')
        self.assertEqual(result['body'], b'EVENT_DROPPED')
        self.assertEqual(self.store.queued, [])

    def test_old_orphan_delivery_status_is_dropped_with_200(self):
        self.ingress.receive = lambda raw, signature: 'DROPPED_ORPHAN_STATUS'
        result = self.call()
        self.assertEqual(result['status'], '200 OK')
        self.assertEqual(result['body'], b'EVENT_DROPPED')
        self.assertEqual(self.store.queued, [])

    def test_rejected_or_uncertain_persistence_never_gets_success_ack(self):
        for outcome in ('NOT_COMMITTED', 'COMMIT_UNKNOWN_NO_RETRY', 'CONFLICT', 'DENIED',
                        'COMMITTED', 'ALREADY_COMMITTED', None):
            self.store.status = outcome
            with self.subTest(outcome=outcome):
                result = self.call()
                self.assertEqual(result['status'], '503 Service Unavailable')
                self.assertEqual(result['body'], b'NOT_COMMITTED')
        self.store.error = RuntimeError('private database failure details')
        result = self.call()
        self.assertEqual(result['status'], '503 Service Unavailable')
        self.assertNotIn(b'private database', result['body'])
        self.assertFalse(any(item == ('http','200 OK') for item in self.timeline))

    def test_signature_is_verified_before_reading_private_session_or_enqueuing(self):
        result = self.call(signature='sha256='+'0'*64)
        self.assertEqual(result['status'], '403 Forbidden')
        self.assertEqual(self.store.queued, [])
        self.assertEqual([item for item in self.timeline if item[0] != 'http'], [])

    def test_signed_malformed_duplicate_or_batched_raw_is_not_acknowledged(self):
        good = json.dumps(packet()).encode()
        duplicate = good.replace(b'"object":', b'"object":"invalid","object":')
        batched = packet()
        value = batched['entry'][0]['changes'][0]['value']
        value['messages'].append(deepcopy(value['messages'][0]))
        for raw in (b'{', duplicate, json.dumps(batched).encode()):
            with self.subTest(raw_kind=len(raw)):
                self.assertEqual(self.call(raw=raw)['status'], '403 Forbidden')
        self.assertEqual(self.store.queued, [])
        self.assertFalse(any(item[0] == 'snapshot' for item in self.timeline))

    def test_webhook_sender_and_phone_must_match_exact_pilot(self):
        for body in (packet(sender='5511888888888'), packet(phone='9999999999999999')):
            with self.subTest(changed=body['entry'][0]['changes'][0]['value']['metadata']):
                self.assertEqual(self.call(raw=json.dumps(body).encode())['status'], '403 Forbidden')
        self.assertEqual(self.store.queued, [])

    def test_stored_session_binding_and_role_opt_in_are_all_required(self):
        original = deepcopy(self.store.document)
        changes = ({'session_id':'v8s-another-session'}, {'clinic_id':'other-clinic'},
            {'calendar_id':'other-calendar'}, {'patient_sender':None}, {'professional_sender':None},
            {'patient_sender':'5511888888888'}, {'professional_sender':'5511888888888'},
            {'phone_id':'9999999999999999'}, {'sender_digest':'0'*64},
            {'self_review_approved':False}, {'self_review_approved':1})
        for change in changes:
            self.store.document = original | change
            with self.subTest(fields=list(change)):
                self.assertNotEqual(self.call()['status'], '200 OK')
        self.store.document = None
        self.assertNotEqual(self.call()['status'], '200 OK')
        self.assertEqual(self.store.queued, [])

    def test_status_and_unknown_token_are_only_durably_queued_not_applied(self):
        body = packet()
        event = body['entry'][0]['changes'][0]['value']['messages'][0]
        event.pop('text')
        event.update(type='interactive', interactive={
            'type':'button_reply', 'button_reply':{'id':'NXS7.'+'f'*64, 'title':'Aprovar'}})
        for payload in (packet(status='delivered'), body):
            with self.subTest(kind=list(payload['entry'][0]['changes'][0]['value'])):
                self.assertEqual(self.call(raw=json.dumps(payload).encode())['status'], '200 OK')
        self.assertEqual(len(self.store.queued), 2)
        # This fake has no transition, approval or send API: only enqueue can run.
        self.assertEqual([item[0] for item in self.timeline].count('enqueue_enter'), 2)

    def test_request_shape_guards_precede_factory(self):
        cases = (
            {'QUERY_STRING':'x=1'}, {'HTTP_TRANSFER_ENCODING':'chunked'},
            {'CONTENT_TYPE':'text/plain'}, {'CONTENT_LENGTH':'0'}, {'CONTENT_LENGTH':'32769'},
            {'CONTENT_LENGTH':'-1'}, {'CONTENT_LENGTH':'999'},
            {'HTTP_X_HUB_SIGNATURE_256':''},
        )
        for changes in cases:
            before = self.factory_calls
            with self.subTest(changes=changes):
                self.assertEqual(self.call(changes=changes)['status'], '403 Forbidden')
                self.assertEqual(self.factory_calls, before)
        self.assertEqual(self.store.queued, [])

    def test_host_https_path_method_and_enable_guards(self):
        for changes, status in (
            ({'HTTP_HOST':'other.example'}, '503 Service Unavailable'),
            ({'wsgi.url_scheme':'http'}, '503 Service Unavailable'),
            ({'PATH_INFO':'/other'}, '404 Not Found'),
            ({'REQUEST_METHOD':'PUT'}, '405 Method Not Allowed')):
            with self.subTest(changes=changes):
                self.assertEqual(self.call(changes=changes)['status'], status)
        self.app.enabled = False
        self.assertEqual(self.call()['status'], '503 Service Unavailable')
        self.assertEqual(self.factory_calls, 0)

    def test_get_challenge_keeps_original_strict_parser_and_does_not_touch_store(self):
        query = urlencode({'hub.mode':'subscribe', 'hub.verify_token':VERIFY,
                           'hub.challenge':'challenge-proof'})
        result = self.call(raw=b'', changes={'REQUEST_METHOD':'GET','QUERY_STRING':query})
        self.assertEqual((result['status'],result['body']), ('200 OK',b'challenge-proof'))
        for invalid in (query+'&hub.mode=subscribe', query.replace(VERIFY,'wrong')):
            self.assertEqual(self.call(raw=b'', changes={'REQUEST_METHOD':'GET',
                'QUERY_STRING':invalid})['status'], '403 Forbidden')
        self.assertEqual(self.factory_calls, 0)
        self.assertEqual(self.store.queued, [])

    def test_only_session_flag_and_exact_service_enable_application(self):
        for env in ({}, {'RENDER_SERVICE_ID':RECEIVER, 'NEXUS_V7_META_INGRESS_ENABLED':'YES'},
                {'RENDER_SERVICE_ID':RECEIVER,'NEXUS_V8_SESSION_INGRESS_ENABLED':'NO'},
                {'RENDER_SERVICE_ID':'another-service','NEXUS_V8_SESSION_INGRESS_ENABLED':'YES'}):
            with self.subTest(flags=env), patch('scripts.v8_session_wsgi.build_session_ingress') as factory:
                result = self.call(app=build_session_application(env))
                self.assertEqual(result['status'], '503 Service Unavailable')
                factory.assert_not_called()
        env = {'RENDER_SERVICE_ID':RECEIVER,'NEXUS_V8_SESSION_INGRESS_ENABLED':'YES',
               'NEXUS_V7_META_INGRESS_ENABLED':'NO'}
        with patch('scripts.v8_session_wsgi.build_session_ingress', return_value=self.ingress) as factory:
            self.assertEqual(self.call(app=build_session_application(env))['status'], '200 OK')
            factory.assert_called_once_with(env)

    def test_existing_callback_routes_session_with_legacy_flag_off_without_changing_host(self):
        with patch.dict(os.environ, {}, clear=True):
            from scripts.v7_meta_host_wsgi import V7HostApplication
        host = V7HostApplication({'RENDER_SERVICE_ID':RECEIVER,
            'NEXUS_V8_SESSION_INGRESS_ENABLED':'YES','NEXUS_V7_META_INGRESS_ENABLED':'NO'})
        host.v8_session = self.app
        host.v7 = Mock(side_effect=AssertionError('Legacy V7 must not receive session action'))
        host.v6 = Mock(side_effect=AssertionError('Legacy V6 must not receive session action'))
        result = self.call(app=host, changes={'PATH_INFO':'/webhooks/whatsapp/v6'})
        self.assertEqual(result['status'], '200 OK')
        host.v7.assert_not_called()
        host.v6.assert_not_called()
        self.assertEqual(len(self.store.queued), 1)


class SessionBindingTests(unittest.TestCase):
    def test_binding_requires_exact_fields_and_no_duplicate_keys(self):
        self.assertEqual(session_binding({'NEXUS_V8_SESSION_BINDING_JSON':json.dumps(BINDING)}), BINDING)
        for change in ({'sender':'5511888888888'}, {'phone_id':'9999999999999999'},
                {'calendar_id':'primary'}, {'calendar_id':'bad calendar'}, {'clinic_id':'bad\nclinic'},
                {'session_id':'other-session'}, {'extra':'unexpected'}):
            with self.subTest(fields=list(change)), self.assertRaises(PermissionError):
                session_binding({'NEXUS_V8_SESSION_BINDING_JSON':json.dumps(BINDING | change)})
        raw = json.dumps(BINDING).replace('"sender":', '"sender":"untrusted","sender":')
        with self.assertRaises(ValueError):
            session_binding({'NEXUS_V8_SESSION_BINDING_JSON':raw})

    def test_ingress_validates_and_copies_binding_and_requires_private_auth_keys(self):
        source = dict(BINDING)
        store = FakeStore([])
        ingress = V8SessionIngress(store=store, binding=source,
            app_secret=SECRET, digest_key=KEY, clock=lambda: NOW)
        source['sender'] = '5511888888888'
        self.assertEqual(ingress.binding['sender'], PATIENT)
        for values in ({'binding':source}, {'app_secret':b'short'},
                       {'digest_key':b'short'}, {'clock':None}):
            args = dict(store=store, binding=BINDING, app_secret=SECRET, digest_key=KEY, clock=lambda: NOW)
            args.update(values)
            with self.subTest(fields=list(values)), self.assertRaises(PermissionError):
                V8SessionIngress(**args)


if __name__ == '__main__':
    unittest.main()
