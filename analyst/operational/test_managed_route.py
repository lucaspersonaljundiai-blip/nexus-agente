"""Route selection only: no real HTTP, credential or environment configuration."""
from contextlib import redirect_stdout
import io
import json
import ssl
import unittest
from unittest.mock import Mock, patch

from analyst.operational import github_bridge as bridge, github_cli as cli
from link.worker_contract import ContractError


class ManagedRouteTests(unittest.TestCase):
    def test_explicit_route_tunnels_to_fixed_host_with_tls_and_no_redirect(self):
        for enabled in (False, True):
            with self.subTest(managed_proxy=enabled):
                response = Mock(status=200)
                response.read.return_value = b'{}'
                opener = Mock()
                opener.open.return_value.__enter__ = Mock(return_value=response)
                opener.open.return_value.__exit__ = Mock(return_value=False)
                with patch.object(bridge.urllib.request,'build_opener',return_value=opener) as build:
                    client = bridge.GitHubHTTP(lambda:'Bearer PUBLIC-FIXTURE',managed_proxy=enabled)
                    self.assertEqual(client.request('GET',bridge.API+'/user',None,
                        timeout=5,max_bytes=65536),(200,b'{}'))
                route, redirects, https = build.call_args.args
                self.assertEqual(route.proxies,{'https':'http://proxy:8080'} if enabled else {})
                self.assertIsNone(redirects.redirect_request(None,None,None,None,None,None))
                self.assertEqual(https._context.verify_mode,ssl.CERT_REQUIRED)
                self.assertTrue(https._context.check_hostname)
                request = opener.open.call_args.args[0]
                if enabled:
                    # Ambient bypass cannot turn explicit managed routing into direct.
                    with patch.object(bridge.urllib.request,'proxy_bypass',side_effect=AssertionError('ambient bypass')):
                        route.https_open(request)
                    self.assertEqual(request.host,'proxy:8080')
                    self.assertEqual(request._tunnel_host,'api.github.com')
                    self.assertEqual(request.type,'https')
                opener.open.assert_called_once_with(request,timeout=5)
                response.read.assert_called_once_with(65537)

    def test_destination_rejected_before_auth_and_no_fallback_on_failure(self):
        header = Mock(return_value='Bearer PUBLIC-FIXTURE')
        client = bridge.GitHubHTTP(header,managed_proxy=True)
        for url in ('http://api.github.com/user','https://other.example/user',
                    'https://api.github.com@other.example/user','https://api.github.com/user#fragment'):
            with self.assertRaises(ContractError):
                client.request('GET',url,None,timeout=5,max_bytes=65536)
        header.assert_not_called()
        opener = Mock()
        opener.open.side_effect = TimeoutError('PUBLIC-SENTINEL-NOT-FOR-LOGS')
        with patch.object(bridge.urllib.request,'build_opener',return_value=opener):
            with self.assertRaisesRegex(ContractError,'^transport_unavailable$'):
                bridge._request(client,'GET',bridge.API+'/user')
        opener.open.assert_called_once()
        with self.assertRaises(ContractError):
            bridge.GitHubHTTP(header,managed_proxy='http://arbitrary.example')

    def test_cli_optin_is_not_enable_and_passes_only_boolean_route(self):
        out = io.StringIO()
        with redirect_stdout(out), patch.object(cli,'read_auth_pipe') as read:
            self.assertEqual(cli.main(['run-once','--managed-proxy']),0)
            read.assert_not_called()
        self.assertEqual(json.loads(out.getvalue()),{'status':'disabled'})
        policy = bridge.Policy('fixture/repository',128,'fixture-issuer',99,lambda *args:None)
        self.assertFalse(cli.AccountCheckedHTTP(policy,'PUBLIC-FIXTURE').http.managed_proxy)
        self.assertTrue(cli.AccountCheckedHTTP(policy,'PUBLIC-FIXTURE',managed_proxy=True).http.managed_proxy)


if __name__ == '__main__':
    unittest.main()
