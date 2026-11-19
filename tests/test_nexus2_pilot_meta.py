import hashlib
import hmac
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from nexus_integrado.nexus_adaptacao.nia_welcome_image import MetaImageTransport
from scripts.nexus2_whatsapp import PilotMetaBinding
from scripts.v6_exclusive_meta_line import LEGACY_META, V6ExclusiveMetaLine
from scripts.v6_meta_test_transport import V6MetaTestTransport, booking_receipt_payload
from scripts.v7_meta_host_wsgi import V7HostApplication
from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_questionnaire_wsgi import V7QuestionnaireIngress


PILOT = {
    'NEXUS_META_PILOT_ENABLED': 'YES',
    'NEXUS_META_WABA_ID': '10000000001',
    'NEXUS_META_PHONE_NUMBER_ID': '10000000002',
    'NEXUS_META_APP_ID': '10000000003',
    'NEXUS_META_GRAPH_VERSION': 'v26.0',
    'NEXUS_META_TEST_RECIPIENT': '15550000001',
    'NEXUS_META_CALLBACK_URL': 'https://pilot.example.test/webhooks/whatsapp/v7',
}


class Response(BytesIO):
    status = 200


class PilotMetaTests(unittest.TestCase):
    def setUp(self):
        self.binding = PilotMetaBinding.from_env(PILOT)
        self.token = 'fictitious-access-token-' + 'x' * 32
        self.secret = 'fictitious-app-secret-' + 'x' * 32
        self.verify_token = 'fictitious-verify-token-' + 'x' * 32

    def test_configured_line_checks_only_new_assets_and_rejects_legacy_callback(self):
        binding = self.binding
        app = {'whatsapp_business_api_data': {'id': binding.app_id},
               'override_callback_uri': binding.callback}
        rows = {'subscribed_apps': [app], 'phone_numbers': [{'id': binding.phone_id}]}

        def graph(request, *, timeout):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.get_header('Authorization'), 'Bearer ' + self.token)
            prefix, edge = request.full_url.rsplit('/', 1)
            self.assertEqual(prefix, 'https://graph.facebook.com/v26.0/' + binding.waba_id)
            return Response(json.dumps({'data': rows[edge]}).encode())

        line = V6ExclusiveMetaLine(access_token=self.token, graph_version=binding.version,
                                   binding=binding, opener=graph, enabled=True)
        self.assertTrue(line.verify_configured())
        app['override_callback_uri'] = LEGACY_META.callback
        self.assertFalse(line.verify_configured())
        app['override_callback_uri'] = binding.callback
        rows['subscribed_apps'].append({'whatsapp_business_api_data': {'id': LEGACY_META.app_id}})
        self.assertFalse(line.verify_configured())

    def test_partial_opt_in_cannot_reuse_legacy_credentials(self):
        env = {'NEXUS_V6_META_ACCESS_TOKEN': self.token, **PILOT}
        with self.assertRaises(KeyError):
            V6ExclusiveMetaLine.from_env(env)
        del env['NEXUS_META_WABA_ID']
        with self.assertRaises(PermissionError):
            V6ExclusiveMetaLine.from_env(env)

    def test_signed_opening_receipt_uses_new_account_and_rejects_old_route(self):
        binding = self.binding
        env = dict(PILOT, NEXUS_V7_META_INGRESS_ENABLED='YES',
                   NEXUS_META_APP_SECRET=self.secret, NEXUS_META_VERIFY_TOKEN=self.verify_token,
                   RENDER_SERVICE_ID='srv-test12345678', NEXUS_META_INGRESS_SERVICE_ID='srv-test12345678')
        app = V7HostApplication(env)
        store = V7PgConversation(Mock(), run_id='nia-v6-v7-v8-test', clinic_id='clinic-test',
                                 sender_digest='a' * 64, digest_key=b'd' * 32,
                                 current_authority=lambda: True, enabled=True)
        store.record_audio_delivery = Mock(return_value='STATUS_COMMITTED')
        ingress = V7QuestionnaireIngress(store=store, app_secret=self.secret.encode(),
                                         phone_id=binding.phone_id, sender=binding.recipient,
                                         meta_binding=binding)
        offer = Mock()
        base = {'PATH_INFO': '/webhooks/whatsapp/v7', 'HTTP_HOST': binding.host,
                'wsgi.url_scheme': 'https'}
        query = urlencode({'hub.mode': 'subscribe', 'hub.verify_token': self.verify_token,
                           'hub.challenge': 'test-challenge'})
        self.assertEqual(app(dict(base, REQUEST_METHOD='GET', QUERY_STRING=query), offer),
                         [b'test-challenge'])

        def receipt(waba, phone, secret):
            raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [
                {'id': waba, 'changes': [{'field': 'messages', 'value': {
                    'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': phone},
                    'statuses': [{'id': 'wamid.PILOT.1', 'timestamp': '1795000000',
                                  'recipient_id': binding.recipient, 'status': 'delivered'}],
                }}]},
            ]}).encode()
            sig = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return {**base, 'REQUEST_METHOD': 'POST', 'CONTENT_TYPE': 'application/json',
                    'CONTENT_LENGTH': str(len(raw)), 'HTTP_X_HUB_SIGNATURE_256': sig,
                    'wsgi.input': BytesIO(raw)}

        with patch('scripts.v7_questionnaire_wsgi.build_ingress', return_value=ingress):
            good = receipt(binding.waba_id, binding.phone_id, self.secret)
            self.assertEqual(app(good, offer), [b'EVENT_COMMITTED'])
            for waba, phone, secret in (
                (LEGACY_META.waba_id, binding.phone_id, self.secret),
                (binding.waba_id, LEGACY_META.phone_id, self.secret),
                (binding.waba_id, binding.phone_id, 'wrong-secret'),
            ):
                self.assertEqual(app(receipt(waba, phone, secret), offer), [b'NOT_COMMITTED'])
        store.record_audio_delivery.assert_called_once_with((('wamid.PILOT.1', 'DELIVERED'),))

    def test_audio_post_and_final_receipt_use_bound_phone(self):
        from datetime import datetime, timezone

        line = V6ExclusiveMetaLine.from_env(dict(PILOT, NEXUS_META_ACCESS_TOKEN=self.token))
        wire = MetaImageTransport(line.transport_config(), enabled=True,
                                  allowed_phone_id=self.binding.phone_id)
        with patch('nexus_integrado.nexus_adaptacao.nia_audio.http.client.HTTPSConnection') as https:
            conn = https.return_value
            conn.getresponse.return_value = Response(b'{"messages":[{"id":"wamid.PILOT.1"}]}')
            result = wire.send_audio(self.binding.recipient, '200001')
            self.assertEqual(result.state, 'accepted')
            self.assertEqual(conn.request.call_args.args[:2],
                             ('POST', '/v26.0/10000000002/messages'))
        network = Mock(return_value=Response(b'{"messages":[{"id":"wamid.PILOT.2"}]}'))
        transport = V6MetaTestTransport(access_token=self.token, graph_version=self.binding.version,
                                       test_phone_number_id=self.binding.phone_id,
                                       allowed_recipient=self.binding.recipient, enabled=True,
                                       opener=network, exclusive_line_authority=line)
        receipt = booking_receipt_payload(datetime(2026, 11, 20, 12, tzinfo=timezone.utc),
                                         recipient=self.binding.recipient)
        with patch.object(line, 'verify', side_effect=(False, True)):
            self.assertEqual(transport.send_receipt_once(receipt).state, 'REJECTED')
            network.assert_not_called()
            self.assertEqual(transport.send_receipt_once(receipt).state, 'ACCEPTED')
        self.assertEqual(network.call_args.args[0].full_url,
                         'https://graph.facebook.com/v26.0/10000000002/messages')
