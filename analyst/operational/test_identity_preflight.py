"""Identity-only host contract; all HTTP is simulated, no credentials loaded."""
import json
import unittest
from unittest.mock import Mock, patch
import urllib.error

from analyst.operational import identity_preflight as preflight


class IdentityPreflightTests(unittest.TestCase):
    def call(self, **changes):
        options = dict(enabled=True, authorization_header=lambda:'Bearer PUBLIC-FIXTURE',
                       expected_login='fixture-user', expected_id=42)
        options.update(changes)
        return preflight.run_once(**options)

    def test_default_off_and_invalid_host_policy_do_not_touch_auth_or_http(self):
        auth = Mock()
        with patch.object(preflight.GitHubHTTP,'request') as request:
            self.assertEqual(preflight.run_once(authorization_header=auth),{'status':'disabled'})
            self.assertEqual(self.call(authorization_header=auth,expected_id=True),
                             {'status':'invalid_host_policy'})
            auth.assert_not_called()
            request.assert_not_called()

    def test_fixed_get_checks_both_identity_fields_and_omits_other_profile_data(self):
        def response(client, method, url, body, *, timeout, max_bytes):
            self.assertEqual((method,url,body),('GET','https://api.github.com/user',None))
            self.assertEqual((timeout,max_bytes),(5,8192))
            self.assertFalse(client.managed_proxy)
            self.assertEqual(client.authorization_header(),'Bearer PUBLIC-FIXTURE')
            return 200,b'{"login":"fixture-user","id":42,"email":"DO-NOT-EMIT"}'
        with patch.object(preflight.GitHubHTTP,'request',autospec=True,side_effect=response) as request:
            result=self.call()
            request.assert_called_once()
        self.assertEqual(result,dict(status='verified',http_status=200,
            account_matches=True,login='fixture-user',id=42))

    def test_mismatch_duplicate_oversize_and_invalid_header_fail_closed(self):
        for raw in (b'{"login":"other","id":42}',b'{"login":"fixture-user","id":43}',
                    b'{"login":"fixture-user","id":true}',b'{"login":"fixture-user","id":1,"id":42}',
                    b' '*8193):
            with patch.object(preflight.GitHubHTTP,'request',return_value=(200,raw)):
                result=self.call()
                self.assertFalse(result['account_matches'])
                self.assertNotIn('login',result)
        def read_header(client,*args,**kwargs):
            client.authorization_header()
            self.fail('invalid header accepted')
        with patch.object(preflight.GitHubHTTP,'request',autospec=True,side_effect=read_header):
            self.assertEqual(self.call(authorization_header=lambda:'Bearer x\r\nPRIVATE')['status'],'unverified')

    def test_http_denial_and_transport_error_are_sanitized_without_retry(self):
        for error in (urllib.error.HTTPError('https://api.github.com/user',401,'PRIVATE',{},None),
                      urllib.error.URLError('PRIVATE-PROXY')):
            with patch.object(preflight.GitHubHTTP,'request',side_effect=error) as request:
                result=self.call()
                request.assert_called_once()
                self.assertEqual(result['status'],'unverified')
                self.assertNotIn('PRIVATE',json.dumps(result))
                self.assertEqual(result['http_status'],401 if isinstance(error,urllib.error.HTTPError) else None)


if __name__ == '__main__':
    unittest.main()
