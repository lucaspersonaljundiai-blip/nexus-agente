"""Offline host wiring only; shared WSGI fixture, no real database/provider."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import test_meta_webhook_wsgi as host_fixture
from test_meta_test_pg_inbox import data, SENDER
from test_meta_sandbox_receipt_correlation import Database
from nexus_adaptacao import meta_test_pg_inbox as inbox


class ReceiptCorrelationHostTests(unittest.TestCase):
    def call(self, flag=None, headers=None):
        overrides = {'NEXUS_META_SANDBOX_ACK': '1',
            'NEXUS_META_POSTGRES_DSN': 'postgresql://synthetic.invalid/test',
            'NEXUS_META_EVENT_DIGEST_KEY': 'synthetic-index-key-at-least-thirty-two-bytes',
            'NEXUS_META_TEST_PHONE_NUMBER_ID': host_fixture.PHONE,
            'NEXUS_META_ALLOWED_TEST_SENDER': SENDER}
        if flag is not None:
            overrides['NEXUS_META_TEST_RECEIPT_CORRELATION_ENABLED'] = flag
        return host_fixture.MetaWebhookWSGITests.call(self, method='POST',
            raw=data(messages=False, phone=host_fixture.PHONE), overrides=overrides, headers=headers)

    def test_default_off_and_nonliteral_flag_use_legacy_persistence(self):
        for flag in (None, '0', 'true', 'yes', '01'):
            with self.subTest(flag=flag), patch.object(inbox, 'persist_test_events',
                    return_value={'ack_authorized': True}) as legacy, \
                    patch.object(inbox, '_persist_correlated_test_events') as correlated, \
                    patch.object(inbox, 'ingest_test_message', wraps=inbox.ingest_test_message) as ingest:
                status, _, body = self.call(flag)
                self.assertEqual((status, body), ('200 OK', b'ok'))
                self.assertIs(ingest.call_args.kwargs['correlate_receipts'], False)
                self.assertEqual(len(legacy.call_args.args[1][0]), 7)
                correlated.assert_not_called()

    def test_exact_on_passes_bool_to_actual_parser_and_correlated_store(self):
        with patch.object(inbox, '_persist_correlated_test_events',
                return_value={'ack_authorized': True}) as correlated, \
                patch.object(inbox, 'persist_test_events') as legacy, \
                patch.object(inbox, 'ingest_test_message', wraps=inbox.ingest_test_message) as ingest:
            status, _, body = self.call('1')
            self.assertEqual((status, body), ('200 OK', b'ok'))
            self.assertIs(ingest.call_args.kwargs['correlate_receipts'], True)
            self.assertEqual(len(correlated.call_args.args[1][0]), 8)
            self.assertEqual(len(correlated.call_args.args[1][0][7]), 64)
            legacy.assert_not_called()

    def test_invalid_signature_never_calls_ingest_even_when_enabled(self):
        with patch.object(inbox, 'ingest_test_message') as ingest:
            status, _, _ = self.call('1', {'HTTP_X_HUB_SIGNATURE_256': 'sha256'+'0'*64})
            self.assertEqual(status, '403 Forbidden')
            ingest.assert_not_called()

    def test_missing_schema_or_unknown_commit_never_acknowledged(self):
        for missing_schema in (True, False):
            db = Database()
            db.schema = not missing_schema
            db.commit_unknown = not missing_schema
            with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=db.connect)}):
                status, _, body = self.call('1')
            self.assertEqual((status, body), ('503 Service Unavailable', b'inbox_unavailable'))
            self.assertFalse(db.committed)
            self.assertFalse(any('CREATE ' in q or 'ALTER ' in q for q, _ in db.operations))


if __name__ == '__main__': unittest.main()
