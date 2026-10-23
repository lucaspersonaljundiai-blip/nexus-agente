"""Opt-in PG boundary suite; pre-created marked loopback lab only, no transport.

Reuses the original receipt runner's non-root/marker/server/durability guards.
Does not start a database, accept a DSN or dispatch CI. Seven cases prepared;
collection/offline guards do not establish PostgreSQL execution.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import threading
import unittest
import uuid

from scripts import morpheus_receipt_pg_review as base

RECIPIENT = '5511000000001'
SECRET = b'fictional-receipt-pg-signing-secret-123456'
CASE_COUNT = 7


def boundary_suite(database):
    from nexus_adaptacao.family_pilot_reply_binding import persist_accepted_reply, ReplyBindingError
    from nexus_adaptacao.family_pilot_receipt_ingress import persist_signed_receipt
    from nexus_adaptacao import family_pilot_receipts as ledger

    class BoundaryPostgresTests(unittest.TestCase):
        def setUp(self):
            self.quoted = base.schema_sql('morpheus_receipt_' + uuid.uuid4().hex)
            self.digest = hmac.new(base.ARGS['digest_key'],
                ('family_contact\0fixture\0' + RECIPIENT).encode(), hashlib.sha256).hexdigest()
            with database.open() as db:
                db.execute('CREATE SCHEMA ' + self.quoted)
                db.execute('SET LOCAL search_path TO ' + self.quoted)
                db.execute('''CREATE TABLE nexus_family_pilot_events (
                    clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
                    sender_digest TEXT NOT NULL, delivery_state TEXT NOT NULL,
                    PRIMARY KEY (clinic_id,event_digest))''')
                ledger.install_schema(db.cursor())
                db.execute('INSERT INTO nexus_family_pilot_events VALUES (%s,%s,%s,%s)',
                           ('fixture', base.EVENT, self.digest, 'attempted'))
            self.addCleanup(self.drop_schema)

        def drop_schema(self):
            with database.open() as db:
                db.execute('DROP SCHEMA ' + self.quoted + ' CASCADE')

        def open(self):
            db = database.open()
            try:
                db.execute('SET LOCAL search_path TO ' + self.quoted)
                return db
            except BaseException:
                db.close()
                raise

        def bind(self, provider=None, factory=None):
            body = {'messaging_product': 'whatsapp',
                'contacts': [{'input': RECIPIENT, 'wa_id': RECIPIENT}],
                'messages': [{'id': provider or base.ARGS['provider_id']}]}
            return persist_accepted_reply(factory or self.open, http_status=200,
                response_body=json.dumps(body).encode(), clinic_id='fixture',
                phone_id=base.ARGS['phone_id'], recipient=RECIPIENT,
                event_digest=base.EVENT, digest_key=base.ARGS['digest_key'])

        def receipt(self):
            raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{
                'field': 'messages', 'value': {'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': base.ARGS['phone_id']},
                'statuses': [{'id': base.ARGS['provider_id'], 'recipient_id': RECIPIENT,
                              'status': 'delivered'}]}}]}]}).encode()
            signature = 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
            return persist_signed_receipt(self.open, raw=raw, signature=signature,
                app_secret=SECRET, clinic_phone_ids={'fixture': base.ARGS['phone_id']},
                clinic_id='fixture', digest_key=base.ARGS['digest_key'])

        def snapshot(self):
            with self.open() as db:
                state = db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()[0]
                refs = db.execute('SELECT COUNT(*) FROM nexus_family_reply_refs').fetchone()[0]
                result = ledger.inspect_reply_receipts(db.cursor(), clinic_id='fixture', event_digest=base.EVENT)
            return state, refs, result

        def race(self, operations):
            barrier = threading.Barrier(len(operations), timeout=10)
            def worker(op):
                barrier.wait()
                return op()
            with ThreadPoolExecutor(max_workers=len(operations)) as pool:
                futures = [pool.submit(worker, op) for op in operations]
                return [f.result(timeout=20) for f in futures]

        def test_response_and_receipt_visible_after_each_commit(self):
            self.assertFalse(self.bind()['delivery_confirmed'])
            self.assertEqual(self.snapshot()[:2], ('accepted', 1))
            self.assertTrue(self.receipt()['delivery_confirmed'])
            self.assertTrue(self.snapshot()[2]['delivery_confirmed'])

        def test_receipt_first_reconciles_on_later_connection(self):
            self.assertFalse(self.receipt()['delivery_confirmed'])
            self.assertTrue(self.bind()['delivery_confirmed'])
            self.assertTrue(self.snapshot()[2]['delivery_confirmed'])

        def test_failed_reference_insert_rolls_back_accepted_state(self):
            with self.open() as db:
                db.execute('ALTER TABLE nexus_family_reply_refs ADD CONSTRAINT reject_fixture CHECK (FALSE)')
            with self.assertRaises(ReplyBindingError):
                self.bind()
            self.assertEqual(self.snapshot()[:2], ('attempted', 0))

        def test_actual_commit_lost_ack_is_idempotent_without_retry(self):
            calls = []
            owner = self
            class LostAck:
                def __enter__(self):
                    calls.append(1)
                    self.db = owner.open()
                    return self.db.__enter__()
                def __exit__(self, kind, value, trace):
                    result = self.db.__exit__(kind, value, trace)
                    if kind is None:
                        raise OSError('synthetic lost commit ack')
                    return result
            with self.assertRaises(ReplyBindingError):
                self.bind(factory=LostAck)
            self.assertEqual(calls, [1])
            self.assertEqual(self.snapshot()[:2], ('accepted', 1))
            self.assertTrue(self.bind()['committed'])
            self.assertEqual(self.snapshot()[1], 1)

        def test_four_duplicate_response_transactions_converge(self):
            results = self.race([self.bind] * 4)
            self.assertTrue(all(r['committed'] for r in results))
            self.assertEqual(self.snapshot()[:2], ('accepted', 1))

        def test_competing_provider_responses_have_one_winner(self):
            def attempt(provider):
                try:
                    self.bind(provider)
                    return 'bound'
                except ReplyBindingError:
                    return 'conflict'
            results = self.race([lambda: attempt('wamid.FIRST'), lambda: attempt('wamid.SECOND')])
            self.assertCountEqual(results, ['bound', 'conflict'])
            self.assertEqual(self.snapshot()[:2], ('accepted', 1))

        def test_binding_racing_signed_receipt_converges(self):
            self.race([self.bind, self.receipt])
            self.assertTrue(self.snapshot()[2]['delivery_confirmed'])

    return unittest.defaultTestLoader.loadTestsFromTestCase(BoundaryPostgresTests)


def successful(result):
    return result.wasSuccessful() and result.testsRun == CASE_COUNT and not result.skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lab-root', required=True)
    parser.add_argument('--opt-in', required=True)
    args = parser.parse_args(argv)
    root = base.validate_local_opt_in(args.lab_root, opt_in=args.opt_in,
                                      uid=os.geteuid(), env=os.environ)
    import psycopg
    database = base.LocalDatabase(root, psycopg.connect)
    with database.open():
        pass
    result = unittest.TextTestRunner(verbosity=2).run(boundary_suite(database))
    return 0 if successful(result) else 1


if __name__ == '__main__':
    raise SystemExit(main())
