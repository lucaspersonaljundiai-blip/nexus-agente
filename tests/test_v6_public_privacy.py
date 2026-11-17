"""Public static route boundaries; never construct provider/DB ingress."""
import io
from pathlib import Path
import unittest
from unittest.mock import patch
from scripts.v6_meta_ingress_host_wsgi import V6MetaWebhookApplication,HOST,SERVICE
from scripts import v6_public_privacy as privacy


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.env={'NEXUS_V6_PUBLIC_PRIVACY_APPROVED':'YES','RENDER_SERVICE_ID':SERVICE,
                  'NEXUS_V6_META_APP_SECRET':'PRIVATE_SECRET_MUST_NOT_APPEAR'}
        self.calls=[]
        def factory(env):self.calls.append(1);raise AssertionError('No provider/DB route')
        self.app=V6MetaWebhookApplication(self.env,ingress_factory=factory)
    def request(self,**extra):
        request={'PATH_INFO':'/privacidade','REQUEST_METHOD':'GET','HTTP_HOST':HOST,
                 'wsgi.url_scheme':'https','wsgi.input':io.BytesIO(b'')}
        request.update(extra);response=[]
        body=b''.join(self.app(request,lambda status,headers:response.append((status,dict(headers)))))
        return *response[0],body
    def test_default_off_and_wrong_surface_cannot_read_page(self):
        for setting,value in (('NEXUS_V6_PUBLIC_PRIVACY_APPROVED','NO'),('RENDER_SERVICE_ID','other')):
            old=self.env[setting];self.env[setting]=value
            with patch.object(Path,'open',side_effect=AssertionError('No file read')):
                self.assertEqual(self.request()[0],'404 Not Found')
            self.env[setting]=old
        for kwargs in ({'HTTP_HOST':'other.example'},{'wsgi.url_scheme':'http'}):
            self.assertEqual(self.request(**kwargs)[0],'404 Not Found')
        self.assertEqual(self.calls,[])
    def test_static_page_contains_confirmed_contact_without_env_or_query_leak(self):
        status,headers,body=self.request(QUERY_STRING='token=QUERY_SECRET')
        self.assertEqual(status,'200 OK')
        self.assertIn('Lucas Felipe Sanguino',body.decode())
        self.assertIn(b'mailto:nexusia69@gmail.com',body)
        self.assertNotIn(b'PRIVATE_SECRET',body);self.assertNotIn(b'QUERY_SECRET',body)
        self.assertEqual(headers['Content-Type'],'text/html; charset=utf-8')
        self.assertEqual(headers['Referrer-Policy'],'no-referrer')
        self.assertEqual(self.calls,[])
    def test_head_has_same_length_without_body(self):
        _,get_headers,body=self.request()
        status,headers,head=self.request(REQUEST_METHOD='HEAD')
        self.assertEqual(status,'200 OK');self.assertEqual(head,b'')
        self.assertEqual(headers['Content-Length'],str(len(body)))
        self.assertEqual(headers,get_headers)
    def test_post_and_other_paths_cannot_reach_private_ingress(self):
        self.assertEqual(self.request(REQUEST_METHOD='POST')[0],'405 Method Not Allowed')
        self.assertEqual(self.request(PATH_INFO='/privacidade/../admin')[0],'404 Not Found')
        self.assertEqual(self.calls,[])
    def test_missing_file_or_incomplete_draft_fail_closed(self):
        for data in (b'Rascunho',b'<!doctype html>[ANTES DE PUBLICAR]',b'x'*65537):
            with patch.object(Path,'open',return_value=io.BytesIO(data)):
                self.assertEqual(self.request()[0],'503 Service Unavailable')
        with patch.object(Path,'open',side_effect=OSError('PRIVATE_ERROR')):
            status,_,body=self.request()
            self.assertEqual(status,'503 Service Unavailable');self.assertEqual(body,b'PRIVACY_UNAVAILABLE')


if __name__=='__main__':unittest.main()
