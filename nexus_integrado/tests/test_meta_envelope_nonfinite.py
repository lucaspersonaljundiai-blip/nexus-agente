"""Offline regressions: signed JSON must not admit non-finite constants."""
import hashlib
import hmac
import json
from unittest import TestCase
from unittest.mock import patch

from nexus_adaptacao.integration_envelope import inspect_signed_webhook
import test_meta_webhook_wsgi as wsgi_fixtures

PHONE, SECRET, payload = wsgi_fixtures.PHONE, wsgi_fixtures.SECRET, wsgi_fixtures.payload


def signed(raw):
    return 'sha256=' + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def inspect(raw, signature=None):
    return inspect_signed_webhook(raw, signature or signed(raw),
                                  app_secret=SECRET.encode(),
                                  clinic_phone_ids={'clinic-test': PHONE})


def with_extra(value, location):
    doc = json.loads(payload())
    if location == 'root':
        doc['extra'] = value
    elif location == 'nested':
        doc['entry'][0]['changes'][0]['value']['metadata']['extra'] = value
    else:
        doc['entry'][0]['changes'][0]['value']['extra'] = [value]
    return json.dumps(doc, separators=(',', ':')).encode()


class MetaEnvelopeNonfiniteTests(TestCase):
    def test_nonfinite_constants_rejected_at_every_depth(self):
        for value in (float('nan'), float('inf'), -float('inf')):
            for location in ('root', 'nested', 'array'):
                with self.subTest(value=value, location=location):
                    raw = with_extra(value, location)
                    with self.assertRaisesRegex(ValueError, '^Webhook com constante JSON não finita$'):
                        inspect(raw)

    def test_valid_finite_numbers_remain_accepted(self):
        for value in (0, -1, 1.25, 1e100):
            with self.subTest(value=value):
                self.assertTrue(inspect(with_extra(value, 'nested'))['signature_verified'])

    def test_constant_names_in_strings_remain_accepted(self):
        for value in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(value=value):
                self.assertTrue(inspect(with_extra(value, 'array'))['signature_verified'])

    def test_signature_is_checked_before_nonfinite_json(self):
        with self.assertRaisesRegex(PermissionError, '^Assinatura incorreta$'):
            inspect(with_extra(float('nan'), 'nested'), 'sha256=' + '0' * 64)

    def test_duplicate_fields_still_rejected(self):
        raw = payload().replace(b'"object":', b'"object":"ignored","object":', 1)
        with self.assertRaisesRegex(ValueError, 'chave JSON duplicada'):
            inspect(raw)

    def test_wsgi_rejects_nonfinite_before_any_handler(self):
        handler_paths = (
            'nexus_adaptacao.family_contacts_pg.ingest_owner_command',
            'nexus_adaptacao.family_pilot_pg.ingest_pilot_message',
            'nexus_adaptacao.meta_test_pg_inbox.ingest_test_message',
            'nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',
        )
        from contextlib import ExitStack
        overrides = {key: '1' for key in (
            'NEXUS_META_FAMILY_CONTACTS_ENABLED', 'NEXUS_META_FAMILY_PILOT_ENABLED',
            'NEXUS_META_SANDBOX_ACK', 'NEXUS_META_FAMILY_PILOT_SEND_ENABLED',
            'NEXUS_META_FAMILY_SEND_APPROVED')}
        for value in (float('nan'), float('inf'), -float('inf')):
            with self.subTest(value=value), ExitStack() as stack:
                handlers = [stack.enter_context(patch(path)) for path in handler_paths]
                raw = with_extra(value, 'nested')
                with self.assertLogs('nexus.meta.lab', level='WARNING') as logs:
                    status, _, body = wsgi_fixtures.MetaWebhookWSGITests().call(
                        method='POST', raw=raw, overrides=overrides)
                self.assertEqual(status, '400 Bad Request')
                self.assertEqual(body, b'bad_request')
                for handler in handlers:
                    handler.assert_not_called()
                self.assertNotIn(SECRET, ''.join(logs.output))
                self.assertNotIn(PHONE, ''.join(logs.output))
                self.assertNotIn(raw.decode(), ''.join(logs.output))
