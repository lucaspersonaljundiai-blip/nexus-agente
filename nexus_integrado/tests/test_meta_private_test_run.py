"""Synthetic DBAPI/HTTP only. No authority, credentials or network provisioned."""
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import meta_test_reply_once as one
from test_meta_test_reply_once import fake_config, CLINIC, SENDER

NOW = 1792600000


class Database:
    def __init__(self):
        self.rows = {}
        self.source = ('synthetic-event', NOW, NOW)
        self.claim_commit_unknown = False
        self.result_commit_unknown = False
        self.operations = []
        self.claim_committed = False

    def connect(self, *args, **kwargs):
        db = self
        class Connection:
            def __enter__(self):
                self.cur = Cursor(db)
                return self
            def cursor(self):
                return self.cur
            def __exit__(self, typ, *_):
                if typ is None:
                    if self.cur.inserted:
                        db.claim_committed = True
                        if db.claim_commit_unknown:
                            raise OSError('synthetic commit acknowledgement lost')
                    if self.cur.updated and db.result_commit_unknown:
                        raise OSError('synthetic result acknowledgement lost')
                return False
        return Connection()


class Cursor:
    def __init__(self, db):
        self.db, self.rowcount, self.inserted, self.updated = db, 0, False, False
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def execute(self, sql, values):
        self.db.operations.append((sql, values))
        if 'INSERT INTO' in sql:
            clinic, key, now, binding, expiry, source = values
            if (clinic, key) in self.db.rows or any(v[3] == source for v in self.db.rows.values()):
                self.rowcount = 0
            else:
                self.db.rows[clinic, key] = [binding, expiry, 'attempted', source]
                self.rowcount, self.inserted = 1, True
        elif 'UPDATE' in sql:
            state, digest, clinic, key, binding = values
            row = self.db.rows.get((clinic, key))
            if row and row[0] == binding and row[2] == 'attempted':
                row[2] = state
                self.rowcount, self.updated = 1, True
    def fetchone(self): return self.db.source


class PrivateRunTests(unittest.TestCase):
    def setUp(self):
        self.env = fake_config()
        self.env['NEXUS_META_PRIVATE_TEST_RUN_ENABLED'] = '1'
        self.approval = one.PrivateTestReplyApproval('synthetic-run', 'synthetic-operator',
            CLINIC, SENDER, NOW-1, NOW+300)
        self.db = Database()
        self.calls = 0
        self.psycopg = patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=lambda *a, **kw: self.db.connect(*a, **kw))})
        self.psycopg.start()
        self.addCleanup(self.psycopg.stop)

    def post(self, config, body, **kwargs):
        self.assertTrue(self.db.claim_committed)
        self.calls += 1
        self.assertEqual(json.loads(body)['text']['body'], 'NEXUS TESTE OK')
        return 'a'*64

    def invoke(self, approval=None, **kwargs):
        with patch.object(one, '_private_test_post', side_effect=self.post):
            return one.send_private_approved_test_reply(self.env, approval or self.approval,
                clock=kwargs.get('clock', lambda: NOW))

    def test_committed_once_legacy_key_untouched_replay_and_conflict_denied(self):
        legacy = (CLINIC, 'lab-single-reply-user-approved-2026-10-22')
        self.db.rows[legacy] = ['legacy', NOW-1000, 'accepted', 'legacy-source']
        result = self.invoke()
        self.assertTrue(result['provider_accepted'])
        self.assertTrue(result['result_persisted'])
        self.assertFalse(result['delivery_confirmed'])
        for approval in (self.approval, replace(self.approval, operator_id='other')):
            with self.assertRaises(PermissionError): self.invoke(approval)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.db.rows[legacy], ['legacy', NOW-1000, 'accepted', 'legacy-source'])
        self.assertFalse(any('CREATE ' in sql or 'ALTER ' in sql for sql, _ in self.db.operations))
        self.assertNotIn(SENDER, repr(self.db.operations))

    def test_new_id_cannot_reuse_same_inbound(self):
        self.invoke()
        with self.assertRaises(PermissionError):
            self.invoke(replace(self.approval, approval_id='different-run'))
        self.assertEqual(self.calls, 1)

    def test_expiry_recipient_payload_and_disabled_deny_before_db(self):
        for approval in (replace(self.approval, expires_at=NOW),
                replace(self.approval, recipient='15550000000'),
                replace(self.approval, payload='different')):
            with self.assertRaises(PermissionError): self.invoke(approval)
        self.env['NEXUS_META_PRIVATE_TEST_RUN_ENABLED'] = '0'
        with self.assertRaises(PermissionError): self.invoke()
        self.assertEqual(self.db.operations, [])
        self.assertEqual(self.calls, 0)

    def test_missing_or_stale_provider_receipt_never_claims(self):
        for row in (None, ('stale', NOW-900, NOW), ('future', NOW+1, NOW)):
            self.db.source = row
            with self.assertRaises(PermissionError): self.invoke()
        self.assertEqual(self.db.rows, {})
        self.assertEqual(self.calls, 0)

    def test_unknown_claim_commit_never_calls_provider_or_retries(self):
        self.db.claim_commit_unknown = True
        with self.assertRaises(PermissionError): self.invoke()
        self.db.claim_commit_unknown = False
        with self.assertRaises(PermissionError): self.invoke()
        self.assertEqual(self.calls, 0)

    def test_timeout_consumes_approval_and_requires_reconciliation(self):
        with patch.object(one, '_private_test_post', side_effect=TimeoutError('private detail')) as post:
            result = one.send_private_approved_test_reply(self.env, self.approval, clock=lambda: NOW)
            self.assertEqual(post.call_count, 1)
        self.assertFalse(result['provider_accepted'])
        self.assertTrue(result['reconciliation_required'])
        self.assertFalse(result['retry_allowed'])
        with self.assertRaises(PermissionError): self.invoke()

    def test_result_commit_unknown_reports_acceptance_without_ack(self):
        self.db.result_commit_unknown = True
        result = self.invoke()
        self.assertTrue(result['provider_accepted'])
        self.assertFalse(result['result_persisted'])
        self.assertTrue(result['reconciliation_required'])

    def test_expired_after_claim_or_clock_rollback_burns_without_post(self):
        for fresh in (NOW+300, NOW-1):
            self.db = Database()
            clock = iter((NOW, fresh))
            with self.assertRaises(PermissionError): self.invoke(clock=lambda: next(clock))
            self.assertTrue(self.db.claim_committed)
        self.assertEqual(self.calls, 0)

    def test_transport_isolated_and_deadline_checked_after_construction(self):
        import http.client
        config = one.preflight(self.env)
        _, _, body = one._private_run_binding(config, self.approval, NOW)
        opener = SimpleNamespace(open=lambda *a, **kw: self.fail('expired request sent'))
        with patch.dict('os.environ', {'HTTPS_PROXY': 'http://invalid.invalid',
                'SSLKEYLOGFILE': '/unwritable/should-never-open'}), \
                patch.object(http.client.HTTPConnection, 'debuglevel', 1), \
                patch.object(one.urllib.request, 'build_opener', return_value=opener) as build:
            with self.assertRaises(ValueError):
                one._private_test_post(config, body, clock=lambda: NOW+300,
                    earliest=NOW, deadline=NOW+300)
        handlers = build.call_args.args
        self.assertEqual(handlers[0].proxies, {})
        self.assertEqual(handlers[2]._debuglevel, 0)
        self.assertIsNone(handlers[2]._context.keylog_filename)

    def test_transport_single_bounded_response_and_duplicate_json_denial(self):
        config = one.preflight(self.env)
        _, _, body = one._private_run_binding(config, self.approval, NOW)
        class Response:
            status = 200
            raw = b'{"messages":[{"id":"wamid.synthetic"}]}'
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, n):
                assert n == 4097
                return self.raw
        response = Response()
        opener = SimpleNamespace(open=lambda *a, **kw: response)
        with patch.object(one.urllib.request, 'build_opener', return_value=opener):
            digest = one._private_test_post(config, body, clock=lambda: NOW,
                earliest=NOW, deadline=NOW+300)
            self.assertEqual(len(digest), 64)
            response.raw = b'{"messages":[],"messages":[{"id":"wamid.synthetic"}]}'
            with self.assertRaises(ValueError):
                one._private_test_post(config, body, clock=lambda: NOW,
                    earliest=NOW, deadline=NOW+300)

    def test_private_cli_hidden_recipient_and_no_send_default(self):
        import io
        from contextlib import redirect_stdout
        from nexus_adaptacao import meta_test_operator_cli as cli
        with patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
                patch.object(one, 'send_private_approved_test_reply') as send, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['--private-test-run'], env=self.env), 0)
            send.assert_not_called()
        self.env['NEXUS_META_PROBE_ENABLED'] = '1'
        class PrivateOutput(io.StringIO):
            def isatty(self): return True
        values = ['synthetic-run', 'synthetic-operator', CLINIC, str(NOW-1),
                  str(NOW+300), 'SEND_THIS_NEW_APPROVED_FIXED_TEST']
        with patch('sys.stdin.isatty', return_value=True), \
                patch('sys.stdout.isatty', return_value=True), \
                patch('builtins.input', side_effect=values), \
                patch('getpass.getpass', return_value=SENDER) as hidden, \
                patch.object(one, 'send_private_approved_test_reply', return_value={
                    'provider_accepted': True, 'reconciliation_required': False}) as send, \
                redirect_stdout(PrivateOutput()) as output:
            self.assertEqual(cli.main(['--send', '--private-test-run', '--confirm', cli._CONFIRM],
                env=self.env), 0)
            hidden.assert_called_once()
            self.assertEqual(send.call_args.args[1], self.approval)
            self.assertNotIn(SENDER, output.getvalue())


if __name__ == '__main__': unittest.main()
