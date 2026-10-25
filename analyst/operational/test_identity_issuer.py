"""New issuer tests only; RFC8032 PUBLIC fixture, no generated/operational key."""
import contextlib
import io
import json
import pickle
import threading
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from analyst.operational import identity_admin as admin, identity_issuer as issuer
from analyst.operational.github_bridge import GitHubHTTP
from analyst.operational.runtime import canonical

# Public RFC8032 section 7.1 vector, NEVER an operational key.
SEED = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
PUBLIC = 'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a'


class IssuerTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.generator = self.stack.enter_context(patch.object(issuer, '_new_private_key',
            return_value=Ed25519PrivateKey.from_private_bytes(SEED)))
        self.mono = self.stack.enter_context(patch.object(issuer.time, 'monotonic', return_value=10.0))
        self.wall = self.stack.enter_context(patch.object(issuer.time, 'time', return_value=1000.5))

    def make(self, **changes):
        args = dict(enabled=True, audience='fixture-service', account_login='fixture-user', account_id=42)
        obj = issuer.IdentityReadIssuer(**(args | changes))
        self.addCleanup(obj.close)
        return obj

    def invoke(self, app, raw):
        capture = []
        env = dict(PATH_INFO=admin.PATH, REQUEST_METHOD='POST', CONTENT_TYPE='application/json',
            CONTENT_LENGTH=str(len(raw)), QUERY_STRING='', **{'wsgi.input': io.BytesIO(raw)})
        result = app(env, lambda status, headers: capture.append(status))
        return capture[0], json.loads(b''.join(result))

    def test_disabled_and_invalid_policy_never_generate(self):
        for change in ({'enabled':False}, {'enabled':1}, {'account_id':True},
                       {'account_id':0}, {'account_login':'bad/user'}, {'audience':'https://bad'}):
            with self.assertRaises(issuer.IssuerError):
                self.make(**change)
        self.generator.assert_not_called()

    def test_real_signature_interoperates_with_current_admin_and_binds_target(self):
        signer = self.make()
        policy = signer.public_policy()
        self.assertEqual(policy['public_key_hex'], PUBLIC)
        policy['audience'] = 'mutated-copy'
        app = admin.IdentityAdmin(enabled=True, trust=admin.Trust('fixture-service',
            'fixture-user', 42, bytes.fromhex(PUBLIC)), capability_kind='github_user',
            authorization_header=lambda:'Bearer PUBLIC-FIXTURE', clock=lambda:1000.5)
        raw = signer.issue(authorization_id='issuer-test')
        envelope = json.loads(raw)
        self.assertEqual(set(envelope), {'authorization','signature_hex'})
        self.assertEqual(issuer.DOMAIN, admin.DOMAIN)
        self.assertEqual(raw, canonical(envelope).encode())
        response = b'{"login":"fixture-user","id":42}'
        with patch.object(GitHubHTTP, 'request', return_value=(200, response)) as request:
            self.assertEqual(self.invoke(app, raw), ('200 OK',
                dict(status='verified', http_status=200, account_matches=True)))
            request.assert_called_once()
            for field, value in (('operation','execute'), ('audience','other'),
                                 ('account_login','other'), ('account_id',43)):
                changed = json.loads(raw)
                changed['authorization'][field] = value
                self.assertEqual(self.invoke(app, canonical(changed).encode())[0], '403 Forbidden')
            self.assertEqual(request.call_count, 1)
        with self.assertRaises(issuer.IssuerError):
            signer.issue(authorization_id='second')

    def test_invalid_requests_and_clock_expiry_consume_session(self):
        for change in ({'ttl_seconds':0}, {'ttl_seconds':61}, {'ttl_seconds':True},
                       {'authorization_id':'bad id'}):
            obj = self.make()
            with self.assertRaises(issuer.IssuerError):
                obj.issue(**({'authorization_id':'id'} | change))
            with self.assertRaises(issuer.IssuerError):
                obj.issue(authorization_id='valid')
        expired = self.make()
        self.mono.return_value = 610.0
        with self.assertRaisesRegex(issuer.IssuerError, 'issuer_expired'):
            expired.issue(authorization_id='id')
        invalid_clock = self.make()
        self.wall.return_value = float('nan')
        with self.assertRaisesRegex(issuer.IssuerError, 'invalid_issuer_clock'):
            invalid_clock.issue(authorization_id='id')

    def test_one_emission_under_concurrency(self):
        obj = self.make()
        results, barrier = [], threading.Barrier(2)
        def run():
            barrier.wait(timeout=2)
            try:
                obj.issue(authorization_id='concurrent')
                results.append('issued')
            except issuer.IssuerError:
                results.append('rejected')
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(results, ['issued','rejected'])

    def test_close_and_no_serialization_output_or_files(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                patch('builtins.open', side_effect=AssertionError('unexpected file I/O')):
            with self.make() as obj:
                self.assertEqual(repr(obj), '<IdentityReadIssuer>')
                with self.assertRaisesRegex(TypeError, 'issuer_not_serializable'):
                    pickle.dumps(obj)
                obj.issue(authorization_id='public-fixture-only')
            with self.assertRaises(issuer.IssuerError):
                obj.issue(authorization_id='closed')
            with self.make() as unused:
                pass
            with self.assertRaises(issuer.IssuerError):
                unused.issue(authorization_id='closed-unused')
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')

    def test_sign_failure_sanitized_without_second_attempt(self):
        class FailingKey:
            def public_key(self):
                return Ed25519PrivateKey.from_private_bytes(SEED).public_key()
            def sign(self, message):
                raise RuntimeError('DO-NOT-LOG-PRIVATE-DATA')
        self.generator.return_value = FailingKey()
        obj = self.make()
        with self.assertRaisesRegex(issuer.IssuerError, '^issuer_failed$'):
            obj.issue(authorization_id='id')
        with self.assertRaisesRegex(issuer.IssuerError, '^issuer_unavailable$'):
            obj.issue(authorization_id='next')


if __name__ == '__main__':
    unittest.main()
