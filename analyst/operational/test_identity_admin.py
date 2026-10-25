"""Offline signed route tests. RFC8032 public fixture only, no sockets/server."""
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from analyst.operational import identity_admin as admin
from analyst.operational.github_bridge import GitHubHTTP
from analyst.operational.runtime import canonical
from analyst.operational.test_github_bridge import TEST_SEED, TEST_PUBLIC


class IdentityAdminTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.header = Mock(return_value='Bearer PUBLIC-FIXTURE')
        self.app = admin.IdentityAdmin(enabled=True,
            trust=admin.Trust('fixture-service','fixture-user',42,TEST_PUBLIC),
            authorization_header=self.header,capability_kind='github_user',clock=lambda:self.now,max_attempts=2)
        self.key = Ed25519PrivateKey.from_private_bytes(TEST_SEED)
        self.auth = dict(operation='github_identity_read',audience='fixture-service',
            account_login='fixture-user',account_id=42,authorization_id='auth-1',
            issued_at=1000,expires_at=1060)

    def invoke(self, auth=None, *, app=None, signature=None, raw=None, path=admin.PATH, method='POST'):
        auth = self.auth if auth is None else auth
        if raw is None:
            signature = signature or self.key.sign(admin.DOMAIN+canonical(auth).encode()).hex()
            raw = canonical(dict(authorization=auth,signature_hex=signature)).encode()
        env = dict(PATH_INFO=path,REQUEST_METHOD=method,CONTENT_TYPE='application/json',
                   CONTENT_LENGTH=str(len(raw)),QUERY_STRING='',**{'wsgi.input':io.BytesIO(raw)})
        captured=[]
        output=(app or self.app)(env,lambda status,headers:captured.append((status,dict(headers))))
        self.assertEqual(captured[0][1]['Cache-Control'],'no-store')
        result=json.loads(b''.join(output))
        self.assertNotIn('PUBLIC-FIXTURE',str(result))
        return captured[0][0],result

    def test_off_health_and_invalid_authorization_never_reach_client(self):
        with patch.object(GitHubHTTP,'request') as request:
            self.assertEqual(self.invoke(app=admin.IdentityAdmin())[1]['status'],'disabled')
            self.assertEqual(self.invoke(app=admin.IdentityAdmin(enabled=True))[1]['status'],'disabled')
            for kind in (None, 'github_installation', 'unknown'):
                disabled=admin.IdentityAdmin(enabled=True,trust=self.app.trust,
                    authorization_header=self.header,capability_kind=kind)
                self.assertEqual(self.invoke(app=disabled)[1]['status'],'disabled')
            self.assertEqual(self.invoke(path='/health',method='GET')[1],{'status':'ok'})
            for change in ({'operation':'execute'}, {'audience':'other'}, {'account_id':True},
                           {'account_login':'other'}, {'issued_at':1001}, {'expires_at':1000},
                           {'expires_at':1061}, {'token':'PUBLIC-FIXTURE'}):
                self.assertEqual(self.invoke(self.auth|change)[0],'403 Forbidden')
            self.assertEqual(self.invoke(signature='00'*64)[0],'403 Forbidden')
            self.assertEqual(self.invoke(raw=b' '*4097)[0],'403 Forbidden')
            self.assertEqual(self.invoke(raw=b'{"authorization":{},"authorization":{}}')[0],'403 Forbidden')
            self.header.assert_not_called()
            request.assert_not_called()

    def test_fixed_get_sanitized_dedup_conflict_and_attempt_limit(self):
        def response(client,method,url,body,**options):
            self.assertEqual((method,url,body),('GET','https://api.github.com/user',None))
            self.assertEqual(options,dict(timeout=5,max_bytes=8192))
            self.assertFalse(client.managed_proxy)
            client.authorization_header()
            return 200,b'{"login":"fixture-user","id":42,"private":"HIDDEN"}'
        with patch.object(GitHubHTTP,'request',autospec=True,side_effect=response) as request:
            first=self.invoke()[1]
            self.assertEqual(first,dict(status='verified',http_status=200,account_matches=True))
            self.assertEqual(self.invoke()[1],first)
            self.assertEqual(self.invoke(self.auth|{'expires_at':1059})[0],'409 Conflict')
            self.assertEqual(request.call_count,1)
            self.invoke(self.auth|{'authorization_id':'auth-2'})
            self.assertEqual(self.invoke(self.auth|{'authorization_id':'auth-3'})[1]['status'],'attempt_limit')
            self.assertEqual(request.call_count,2)
            self.now=1060
            self.assertEqual(self.invoke()[0],'403 Forbidden')

    def test_concurrency_one_and_recheck_time_before_client(self):
        entered,release=threading.Event(),threading.Event()
        def blocked(**kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError('test wait expired')
            return dict(status='unverified')
        with patch.object(admin.identity_preflight,'run_once',side_effect=blocked) as client:
            thread=threading.Thread(target=self.invoke)
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.invoke(self.auth|{'authorization_id':'auth-2'})[1]['status'],'busy')
            finally:
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            client.assert_called_once()
        verifier=self.app.verifier
        def expiring(*args):
            verifier(*args)
            self.now=1060
        self.app.verifier=expiring
        with patch.object(admin.identity_preflight,'run_once') as client:
            self.assertEqual(self.invoke()[0],'403 Forbidden')
            client.assert_not_called()

    def test_failure_cached_but_restart_can_repeat_read(self):
        with patch.object(admin.identity_preflight,'run_once',side_effect=RuntimeError('HIDDEN')) as client:
            self.assertEqual(self.invoke()[1]['status'],'unverified')
            self.invoke()
            client.assert_called_once()
            restarted=admin.IdentityAdmin(enabled=True,trust=self.app.trust,
                authorization_header=self.header,capability_kind='github_user',clock=lambda:self.now)
            self.invoke(app=restarted)
            self.assertEqual(client.call_count,2)


if __name__ == '__main__':
    unittest.main()
