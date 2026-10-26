"""Synthetic signed callbacks + scripted DBAPI; no SQL/provider execution."""
import hashlib
import hmac
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import meta_test_pg_inbox as inbox
from nexus_adaptacao import meta_test_reply_once as reply
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from test_meta_test_pg_inbox import data, envelope, KEY, CLINIC, PHONE, SENDER, MSG_ID

APP_SECRET = b'synthetic-app-signing-secret-long-enough'


class Database:
    def __init__(self):
        self.events = {}
        self.attempts = {}
        self.operations = []
        self.schema = True
        self.commit_unknown = False
        self.committed = False

    def connect(self, *_args, **_kwargs):
        db = self
        class Connection:
            def __enter__(self): return self
            def cursor(self): return Cursor(db)
            def __exit__(self, typ, *_):
                if typ is None:
                    if db.commit_unknown: raise OSError('synthetic uncertain commit')
                    db.committed = True
                return False
        return Connection()


class Cursor:
    def __init__(self, db):
        self.db, self.result, self.rowcount = db, None, 0
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def execute(self, sql, params):
        self.db.operations.append((sql, params))
        if not self.db.schema and 'provider_id_digest' in sql:
            raise RuntimeError('synthetic missing column')
        if sql.startswith('INSERT'):
            key = params[:2]
            self.rowcount = int(key not in self.db.events)
            if self.rowcount: self.db.events[key] = params
        elif sql.startswith('SELECT fingerprint'):
            row = self.db.events.get(params)
            self.result = (row[5], row[7]) if row else None
        elif sql.startswith('SELECT state'):
            self.result = self.db.attempts.get(params)
        elif sql.startswith('SELECT inbound_event_key'):
            clinic, digest = params
            self.result = [(key,) for (tenant, key), row in self.db.attempts.items()
                           if tenant == clinic and row[1] == digest][:2]
        elif sql.startswith('SELECT delivery_state'):
            clinic, digest = params
            self.result = [(row[3],) for row in self.db.events.values()
                if row[0] == clinic and row[2] == 'status' and row[7] == digest][:101]
        else:
            raise AssertionError('unexpected SQL')
    def fetchone(self): return self.result
    def fetchall(self): return self.result


class ReceiptCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.patcher = patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=self.db.connect)})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.digest = hmac.new(KEY, ('outbound\0'+CLINIC+'\0'+MSG_ID).encode(),
                               hashlib.sha256).hexdigest()
        self.db.attempts[CLINIC, 'private-test-run-v1:synthetic'] = ('accepted', self.digest)

    def ingest(self, raw=None, signature=None):
        raw = raw if raw is not None else data(messages=False)
        signature = signature or 'sha256='+hmac.new(APP_SECRET, raw, hashlib.sha256).hexdigest()
        # Same mandatory authentication boundary as host; no caller verified flag.
        route = inspect_signed_webhook(raw, signature, app_secret=APP_SECRET,
            clinic_phone_ids={CLINIC: PHONE})
        return inbox.ingest_test_message(raw, clinic_id=route['clinic_id'], digest_key=KEY,
            test_phone_number_id=PHONE, allowed_test_sender=SENDER,
            dsn='postgresql://synthetic.invalid/test', correlate_receipts=True)

    def inspect(self):
        return reply.inspect_private_test_receipts(Cursor(self.db), clinic_id=CLINIC,
                                                   approval_id='synthetic')

    def test_same_id_links_signed_status_without_raw_id_or_recipient(self):
        result = self.ingest()
        self.assertTrue(result['ack_authorized'])
        self.assertTrue(self.db.committed)
        self.assertEqual(next(iter(self.db.events.values()))[7], self.digest)
        observed = self.inspect()
        self.assertEqual(observed['observed_states'], ('delivered',))
        self.assertTrue(observed['provider_delivered_or_read'])
        self.assertFalse(observed['retry_allowed'])
        self.assertNotIn(MSG_ID, repr(self.db.operations))
        self.assertNotIn(SENDER, repr(self.db.operations))
        self.assertFalse(any('CREATE ' in q or 'ALTER ' in q or 'UPDATE ' in q
                             for q, _ in self.db.operations))

    def test_sent_is_not_delivery_read_is_delivery_and_idempotent(self):
        self.ingest(data(messages=False, status='sent'))
        self.assertFalse(self.inspect()['provider_delivered_or_read'])
        self.ingest(data(messages=False, status='read'))
        duplicate = self.ingest(data(messages=False, status='read'))
        self.assertEqual(duplicate['duplicates'], 1)
        self.assertEqual(len(self.db.events), 2)
        self.assertTrue(self.inspect()['provider_read_reported'])

    def test_other_tenant_id_or_key_cannot_link(self):
        raw = envelope(messages=False)
        raw['entry'][0]['changes'][0]['value']['statuses'][0]['id'] = 'wamid.other.synthetic'
        self.ingest(json.dumps(raw).encode())
        self.assertEqual(self.inspect()['observed_states'], ())
        self.assertNotEqual(inbox._outbound_provider_digest(KEY, CLINIC+'-other', MSG_ID), self.digest)
        self.assertNotEqual(inbox._outbound_provider_digest(b'other-synthetic-key'*3, CLINIC, MSG_ID), self.digest)

    def test_legacy_tuple_api_and_optout_unchanged(self):
        args = dict(clinic_id=CLINIC, digest_key=KEY, test_phone_number_id=PHONE,
                    allowed_test_sender=SENDER)
        for raw in (data(), data(messages=False)):
            old = inbox.parse_test_events(raw, **args)
            enriched = inbox._parse_test_events(raw, correlate_receipts=True, **args)
            self.assertEqual(old, [r[:7] for r in enriched])
            self.assertTrue(all(len(row) == 7 for row in old))
        with patch.object(inbox, 'persist_test_events', return_value={'legacy': True}) as persist:
            self.assertEqual(inbox.ingest_test_message(data(), dsn='synthetic', **args), {'legacy': True})
            self.assertEqual(len(persist.call_args.args[1][0]), 7)

    def test_old_null_duplicate_remains_uncorrelated_no_backfill(self):
        self.ingest()
        key, row = next(iter(self.db.events.items()))
        self.db.events[key] = row[:7] + (None,) + row[8:]
        duplicate = self.ingest()
        self.assertEqual(duplicate['legacy_uncorrelated'], 1)
        self.assertIsNone(self.db.events[key][7])
        self.assertFalse(self.inspect()['provider_delivered_or_read'])
        self.assertFalse(self.inspect()['correlation_available'])

    def test_duplicate_conflicting_hash_or_fingerprint_rejects(self):
        self.ingest()
        key, original = next(iter(self.db.events.items()))
        for index, value in ((5, '0'*64), (7, '1'*64)):
            row = list(original)
            row[index] = value
            self.db.events[key] = tuple(row)
            with self.assertRaises(ValueError): self.ingest()

    def test_bad_signature_wrong_recipient_schema_missing_and_commit_unknown_no_ack(self):
        with self.assertRaises(PermissionError): self.ingest(signature='sha256='+'0'*64)
        with self.assertRaises(PermissionError): self.ingest(data(messages=False, recipient='15550000000'))
        self.assertEqual(self.db.operations, [])
        self.db.schema = False
        with self.assertRaises(RuntimeError): self.ingest()
        self.db.schema = True
        self.db.commit_unknown = True
        with self.assertRaises(OSError): self.ingest()
        self.assertFalse(self.db.committed)

    def test_unknown_null_ambiguous_attempts_and_bad_states_fail_closed(self):
        key = (CLINIC, 'private-test-run-v1:synthetic')
        for attempt in (('unknown', None), ('accepted', None)):
            self.db.attempts[key] = attempt
            with self.assertRaises(ValueError): self.inspect()
        self.db.attempts[key] = ('accepted', self.digest)
        self.db.attempts[CLINIC, 'private-test-run-v1:other'] = ('accepted', self.digest)
        with self.assertRaises(ValueError): self.inspect()
        del self.db.attempts[CLINIC, 'private-test-run-v1:other']
        self.ingest()
        event_key, row = next(iter(self.db.events.items()))
        row = list(row)
        row[3] = 'unexpected'
        self.db.events[event_key] = tuple(row)
        with self.assertRaises(ValueError): self.inspect()

    def test_read_cap_and_attempt_change_discard_entire_observation(self):
        self.ingest()
        class ChangedCursor(Cursor):
            def execute(inner, sql, params):
                super().execute(sql, params)
                if sql.startswith('SELECT delivery_state'):
                    inner.db.attempts[CLINIC, 'private-test-run-v1:synthetic'] = ('unknown', None)
        with self.assertRaises(ValueError):
            reply.inspect_private_test_receipts(ChangedCursor(self.db), clinic_id=CLINIC,
                                                approval_id='synthetic')
        self.db.attempts[CLINIC, 'private-test-run-v1:synthetic'] = ('accepted', self.digest)
        original = next(iter(self.db.events.values()))
        for i in range(101):
            self.db.events[CLINIC, str(i)] = original
        with self.assertRaises(ValueError): self.inspect()


if __name__ == '__main__': unittest.main()
