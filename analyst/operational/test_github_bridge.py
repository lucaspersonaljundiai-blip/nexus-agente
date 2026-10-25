"""Offline HTTP composition. RFC8032 PUBLIC test key, NEVER a deployment key."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from analyst.command_contract import AnalystCommand
from analyst.operational import github_bridge as bridge, runtime
from analyst.operational.storage import Store, initialize
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER, policy_task

# RFC 8032 section 7.1 public test vector. No real credential or generated key.
TEST_SEED = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
TEST_PUBLIC = bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')


class FakeHTTP:
    """GitHub issue-comment routes/status/body shapes, no network socket."""
    def __init__(self, source):
        self.source = source
        self.comments = []
        self.calls = []
        self.mode = None

    def request(self, method, url, body, *, timeout, max_bytes):
        assert timeout == 5 and max_bytes == 65536
        self.calls.append((method, url))
        base = 'https://api.github.com/repos/fixture/repository'
        if method == 'GET' and url == base + '/issues/comments/11':
            return 200, json.dumps(self.source).encode()
        if method == 'POST' and url == base + '/issues/128/comments':
            if self.mode == 'before_post':
                raise TimeoutError('untrusted error detail')
            payload = json.loads(body)
            assert set(payload) == {'body'}
            comment = dict(id=200 + len(self.comments), body=payload['body'],
                           issue_url=base + '/issues/128', user={'id':99})
            self.comments.append(comment)
            if self.mode == 'after_post':
                raise TimeoutError('untrusted error detail')
            return 201, json.dumps(comment).encode()
        if method == 'GET' and url.startswith(base + '/issues/128/comments?'):
            return 200, json.dumps(self.comments).encode()
        if method == 'GET':
            for comment in self.comments:
                if url == base + '/issues/comments/' + str(comment['id']):
                    return 200, json.dumps(comment).encode()
        return 404, b'{"message":"Not Found"}'


class GitHubBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'bridge.sqlite'
        initialize(self.path)
        self.store = Store(self.path)
        now = int(time.time())
        self.command = AnalystCommand('signed-1','signed-correlation',ANALYST,WORKER,
                                      policy_task('signed-1'),now,now+120)
        self.statement = dict(version=1, repository='fixture/repository',issue_number=128,
            source_comment_id=11, issuer='test-host-authority',sender_id=ANALYST,
            recipient_id=WORKER,command_sha256=runtime.digest(runtime.canonical(asdict(self.command))),
            valid_from=now,valid_until=now+120)
        self.key = Ed25519PrivateKey.from_private_bytes(TEST_SEED)
        self.signature = self.sign(self.statement)
        self.policy = bridge.Policy('fixture/repository',128,'test-host-authority',99,
                                    bridge.Ed25519Verifier(TEST_PUBLIC))
        self.http = FakeHTTP(dict(id=11,body=runtime.canonical(asdict(self.command)),
            issue_url='https://api.github.com/repos/fixture/repository/issues/128',
            user={'id':99}))  # Shared author is deliberately NOT agent authority.

    def sign(self, statement):
        return self.key.sign(bridge.DOMAIN + runtime.canonical(statement).encode())

    def run_bridge(self, **changes):
        args = dict(store=self.store,policy=self.policy,transport=self.http,source_comment_id=11,
                    authorization=self.statement,signature=self.signature,enabled=True)
        args.update(changes)
        return bridge.run_once(**args)

    def test_disabled_and_missing_policy_touch_nothing(self):
        http = Mock()
        self.assertEqual(bridge.run_once(transport=http), {'status':'disabled'})
        with self.assertRaisesRegex(ContractError,'^bridge_policy_required$'):
            bridge.run_once(enabled=True,transport=http)
        self.assertEqual(bridge.reconcile(transport=http), {'status':'disabled'})
        http.request.assert_not_called()

    def test_signed_http_to_runtime_and_confirmed_return_replays_once(self):
        self.assertEqual(self.run_bridge()['status'],'publication_confirmed')
        first = runtime.status(Store(self.path),'signed-1')
        self.assertTrue(first['analyst_ack'])
        self.assertEqual(self.run_bridge()['status'],'publication_confirmed')
        self.assertEqual(runtime.status(Store(self.path),'signed-1')['result'],first['result'])
        self.assertEqual(len(self.http.comments),1)
        other = replace(self.command, message_id='signed-2', task=policy_task('signed-2'))
        self.http.source['body'] = runtime.canonical(asdict(other))
        authority = self.statement | {'command_sha256':runtime.digest(self.http.source['body'])}
        with self.assertRaisesRegex(ContractError,'^source_command_conflict$'):
            self.run_bridge(authorization=authority,signature=self.sign(authority))
        self.assertEqual(runtime.status(Store(self.path),'signed-2')['status'],'not_found')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT state FROM external_delivery').fetchone()[0],'confirmed')
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts WHERE consumed_by IS NOT NULL').fetchone()[0],0)

    def test_invalid_signature_binding_expiry_and_source_fail_before_enqueue(self):
        variants = [dict(signature=b'0'*64)]
        for change in ({'issuer':'other'},{'source_comment_id':12},
                       {'valid_until':self.command.valid_from-1}):
            statement = self.statement | change
            variants.append(dict(authorization=statement,signature=self.sign(statement)))
        with patch.object(runtime,'enqueue') as enqueue:
            for changes in variants:
                with self.subTest(changes=changes), self.assertRaises(ContractError):
                    self.run_bridge(**changes)
            self.http.source['body'] = runtime.canonical(asdict(replace(self.command,correlation_id='changed')))
            with self.assertRaisesRegex(ContractError,'^authorization_binding_mismatch$'):
                self.run_bridge()
            enqueue.assert_not_called()

    def test_publication_timeout_reconciles_by_read_never_reposts(self):
        self.http.mode = 'after_post'
        self.assertEqual(self.run_bridge()['status'],'publication_uncertain')
        first = runtime.status(Store(self.path),'signed-1')['result']
        self.assertEqual(self.run_bridge()['status'],'publication_confirmed')
        self.assertEqual(runtime.status(Store(self.path),'signed-1')['result'],first)
        self.assertEqual(sum(method == 'POST' for method,_ in self.http.calls),1)
        # Receipt must match the configured technical publisher, not just its text.
        self.http.comments[0]['user']['id'] = 100
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE external_delivery SET state='posting',comment_id=NULL")
        self.assertEqual(self.run_bridge()['status'],'publication_uncertain')
        self.assertEqual(sum(method == 'POST' for method,_ in self.http.calls),1)

    def test_missing_publication_stays_uncertain_and_body_limit_rejects(self):
        self.http.mode = 'before_post'
        self.assertEqual(self.run_bridge()['status'],'publication_uncertain')
        self.assertEqual(self.run_bridge()['status'],'publication_uncertain')
        self.assertEqual(sum(method == 'POST' for method,_ in self.http.calls),1)
        oversized = Mock()
        oversized.request.return_value = (200,b' ' * (bridge.MAX_RESPONSE+1))
        with self.assertRaises(ContractError):
            self.run_bridge(transport=oversized)

    def test_execution_uncertainty_never_publishes_or_reinvokes(self):
        with patch.object(runtime,'apply_terminal',side_effect=ContractError('interruption')):
            with self.assertRaises(runtime.ReconciliationRequired):
                self.run_bridge()
        with patch.object(runtime,'worker',side_effect=AssertionError('no reinvocation')):
            self.assertEqual(self.run_bridge()['status'],'reconciliation_required')
        self.assertFalse(any(method == 'POST' for method,_ in self.http.calls))


if __name__ == '__main__':
    unittest.main()
