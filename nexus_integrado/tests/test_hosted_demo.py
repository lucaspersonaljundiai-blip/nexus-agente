"""Deployment boundary checks; no duplication of the engine regression suite."""
import io
import json
import unittest
from hosted_demo import application


class HostedDemoTests(unittest.TestCase):
    def request(self, path='/', method='GET', query=''):
        response = {}
        def start(status, headers):
            response.update(status=status, headers=dict(headers))
        response['body'] = b''.join(application({'PATH_INFO':path,
            'REQUEST_METHOD':method,'QUERY_STRING':query,'wsgi.input':io.BytesIO(b'patient data')},start))
        return response

    def test_health_does_not_claim_integrations(self):
        r=self.request('/healthz'); data=json.loads(r['body'])
        self.assertEqual(r['status'],'200 OK')
        for key in ('google_connected','whatsapp_connected','writes_enabled','production_ready'):
            self.assertFalse(data[key])

    def test_all_mutations_rejected(self):
        for method in ('POST','PUT','PATCH','DELETE','OPTIONS','TRACE'):
            for path in ('/','/api/demo','/healthz','/webhook'):
                self.assertEqual(self.request(path,method)['status'],'405 Method Not Allowed')

    def test_files_and_unknown_routes_are_never_served(self):
        for path in ('/.env','/../README.md','/authenticated_server.py','/api/report','/oauth/callback'):
            self.assertEqual(self.request(path)['status'],'404 Not Found')

    def test_query_parameters_are_rejected(self):
        self.assertEqual(self.request('/api/demo',query='clinic=real')['status'],'400 Bad Request')

    def test_demo_is_immutable_and_has_no_side_effects(self):
        first=self.request('/api/demo'); second=self.request('/api/demo')
        self.assertEqual(first['body'],second['body'])
        data=json.loads(first['body'])
        for key in ('messages_sent','google_events_written','patients_confirmed','invoices_issued','external_api_calls'):
            self.assertEqual(data[key],0)

    def test_meta_webhook_get_never_mounted_on_fictional_demo(self):
        query='hub.mode=subscribe&hub.verify_token=dummy&hub.challenge=123'
        response=self.request('/integrations/meta/webhook',
                              method='GET',query=query)
        self.assertNotEqual(response['status'],'200 OK')
        self.assertEqual(response['status'],'400 Bad Request')
        clean=self.request('/integrations/meta/webhook',method='GET')
        self.assertEqual(clean['status'],'404 Not Found')

    def test_meta_webhook_post_never_mounted_on_fictional_demo(self):
        response=self.request('/integrations/meta/webhook',method='POST')
        self.assertEqual(response['status'],'405 Method Not Allowed')
        self.assertNotIn(b'accepted',response['body'])
        self.assertNotIn(b'inbound_not_ready',response['body'])

    def test_security_headers_and_head(self):
        r=self.request('/',method='HEAD')
        self.assertEqual(r['body'],b'')
        self.assertNotIn('unsafe-inline',r['headers']['Content-Security-Policy'])
        self.assertEqual(r['headers']['Cache-Control'],'no-store')
        self.assertNotIn('Access-Control-Allow-Origin',r['headers'])


if __name__ == '__main__':
    unittest.main()
