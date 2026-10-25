"""Offline diagnostics checks: no sockets or HTTP requests are performed."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('probe', ROOT / 'scripts/diagnostics/render_github_egress_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProbeTests(unittest.TestCase):
    def invoke(self, *, status=200, url=None, error=None):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.status = status
        response.geturl.return_value = url or probe.URL
        if error:
            opener.open.side_effect = error
        output = io.StringIO()
        with patch.object(probe.socket, 'getaddrinfo', return_value=[]), \
             patch.object(probe.urllib.request, 'getproxies', return_value={'https': 'http://secret:password@proxy.invalid:80'}), \
             patch.object(probe.urllib.request, 'build_opener', return_value=opener) as build, \
             contextlib.redirect_stdout(output):
            probe.main()
        self.assertNotIn('secret', output.getvalue())
        self.assertNotIn('password', output.getvalue())
        self.assertNotIn('proxy.invalid', output.getvalue())
        self.assertTrue(any(isinstance(h, probe.NoRedirect) for h in build.call_args.args))
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, probe.URL)
        self.assertIsNone(request.get_header('Authorization'))
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 12)
        return json.loads(output.getvalue())

    def test_redirect_handler_rejects_redirects_without_opening_destination(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), probe.NoRedirect())
        request = urllib.request.Request(probe.URL)
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    opener.error('http', request, io.BytesIO(), code, 'move', {'location':'https://other.invalid/'})
                self.assertEqual(caught.exception.code, code)

    def test_target_success_is_not_authentication(self):
        report = self.invoke()
        self.assertEqual(report['https'], 200)
        self.assertFalse(report['authenticated'])
        self.assertTrue(report['https_proxy_configured'])

    def test_changed_final_url_is_not_success(self):
        self.assertEqual(self.invoke(url='https://other.invalid/')['https'], 'unexpected_response_url')

    def test_http_error_and_redirect_do_not_claim_api_origin(self):
        for code in (302, 403):
            with self.subTest(code=code):
                report = self.invoke(error=urllib.error.HTTPError(probe.URL, code, 'secret', {}, None))
                self.assertEqual(report['http_status'], code)
                self.assertEqual(report['error_origin'], 'unverified')
                self.assertEqual(report['https'], 'redirect_blocked' if code == 302 else 'http_error')

    def test_connect_error_does_not_expose_reason_or_retry(self):
        report = self.invoke(error=urllib.error.URLError('secret proxy CONNECT 403'))
        self.assertEqual(report['https'], 'URLError')
        self.assertNotIn('http_status', report)


if __name__ == '__main__':
    unittest.main()
