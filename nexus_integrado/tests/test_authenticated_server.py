"""Testes HTTP: credenciais por clínica, escopo, bloqueios e apenas leitura."""
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.dashboard import OperationalEvent
from nexus_adaptacao.persistence import NexusStore
from authenticated_server import make_handler, HTML


class AuthServerTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=NexusStore(Path(tmp.name)/'report.sqlite')
        self.access=AccessStore(Path(tmp.name)/'auth.sqlite')
        self.alice=self.access.issue('horizonte',role='clinic_admin')
        self.bob=self.access.issue('movimento',role='viewer')
        t=datetime.now(timezone.utc)
        self.store.append_events([
            OperationalEvent('eh','horizonte',t,'new_booking_confirmed','Medicina','bh','cascata','200'),
            OperationalEvent('em','movimento',t,'new_booking_confirmed','Fisioterapia','bm','cancelamento','180')
        ])
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.store,self.access))
        worker=Thread(target=lambda: self.server.serve_forever(poll_interval=0.01),daemon=True)
        worker.start()
        self.addCleanup(worker.join,3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self,path='/api/report',method='GET',token=None,headers=None):
        conn=HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        hdr=dict(headers or {})
        if token is not None:hdr['Authorization']='Bearer '+token
        conn.request(method,path,headers=hdr)
        res=conn.getresponse();data=res.read();response=(res.status,dict(res.getheaders()),data)
        conn.close();return response

    def report(self,token,path='/api/report'):
        status,_,data=self.req(path,token=token)
        return status,json.loads(data)

    def test_health_unauthed_minimal(self):
        code,_,body=self.req('/healthz')
        self.assertEqual(code,200)
        self.assertNotIn(b'horizonte',body)
    def test_html_served_without_embedded_secret(self):
        code,_,body=self.req('/')
        self.assertEqual(code,200)
        self.assertIn(b'Credencial',body)
        self.assertNotIn(self.alice.secret.encode(),body)
    def test_api_unauthenticated_is_401(self):
        code,_,_=self.req('/api/report')
        self.assertEqual(code,401)
    def test_meta_unauthenticated_is_401(self):
        self.assertEqual(self.req('/api/meta')[0],401)
    def test_whoami_unauthenticated_is_401(self):
        self.assertEqual(self.req('/api/whoami')[0],401)
    def test_bearer_challenge_present(self):
        _,h,_=self.req('/api/report')
        self.assertIn('Bearer',h['WWW-Authenticate'])
    def test_invalid_token_is_401(self):
        self.assertEqual(self.req(token='nx_'+'x'*43)[0],401)
    def test_own_clinic_horizonte(self):
        code,data=self.report(self.alice.secret)
        self.assertEqual(code,200);self.assertEqual(data['clinic_id'],'horizonte')
        self.assertEqual(data['new_bookings'],1)
    def test_own_clinic_movimento(self):
        code,data=self.report(self.bob.secret)
        self.assertEqual(code,200);self.assertEqual(data['clinic_id'],'movimento')
        self.assertEqual(data['new_bookings'],1)
    def test_no_other_specialty(self):
        _,_,body=self.req('/api/meta',token=self.alice.secret)
        self.assertNotIn(b'Fisioterapia',body)
    def test_no_other_clinic_in_report(self):
        _,_,body=self.req('/api/report',token=self.bob.secret)
        self.assertNotIn(b'horizonte',body)
        self.assertNotIn(b'Medicina',body)
    def test_cannot_set_clinic_id(self):
        self.assertEqual(self.req('/api/report?clinic_id=movimento',token=self.alice.secret)[0],403)
    def test_cannot_set_clinic(self):
        self.assertEqual(self.req('/api/report?clinic=movimento',token=self.alice.secret)[0],403)
    def test_cannot_set_clinic_meta(self):
        self.assertEqual(self.req('/api/meta?clinic_id=movimento',token=self.alice.secret)[0],403)
    def test_cannot_inject_duplicate_days(self):
        self.assertEqual(self.req('/api/report?days=7&days=30',token=self.alice.secret)[0],403)
    def test_cannot_inject_unknown_param(self):
        self.assertEqual(self.req('/api/report?role=admin',token=self.bob.secret)[0],403)
    def test_unknown_specialty_rejected(self):
        self.assertEqual(self.req('/api/report?specialty=Fisioterapia',token=self.alice.secret)[0],400)
    def test_own_specialty_accepted(self):
        self.assertEqual(self.req('/api/report?specialty=Medicina',token=self.alice.secret)[0],200)
    def test_days_7_supported(self):
        self.assertEqual(self.req('/api/report?days=7',token=self.alice.secret)[0],200)
    def test_days_14_supported(self):
        self.assertEqual(self.req('/api/report?days=14',token=self.alice.secret)[0],200)
    def test_days_30_supported(self):
        self.assertEqual(self.req('/api/report?days=30',token=self.alice.secret)[0],200)
    def test_days_999_rejected(self):
        self.assertEqual(self.req('/api/report?days=999',token=self.alice.secret)[0],400)
    def test_non_numeric_days_rejected(self):
        self.assertEqual(self.req('/api/report?days=abc',token=self.alice.secret)[0],400)
    def test_whoami_role_not_overrideable(self):
        code,_,body=self.req('/api/whoami',token=self.bob.secret)
        self.assertEqual(code,200)
        self.assertEqual(json.loads(body)['role'],'viewer')
    def test_revoked_token_blocked(self):
        self.access.revoke(self.alice.credential_id)
        self.assertEqual(self.req(token=self.alice.secret)[0],401)
    def test_revoked_doesnt_block_other_clinic(self):
        self.access.revoke(self.alice.credential_id)
        self.assertEqual(self.req(token=self.bob.secret)[0],200)
    def test_wrong_host_blocked(self):
        self.assertEqual(self.req(token=self.alice.secret,headers={'Host':'evil.example'})[0],403)
    def test_cross_site_origin_rejected(self):
        self.assertEqual(self.req(token=self.alice.secret,headers={'Origin':'https://evil.example'})[0],403)
    def test_null_origin_rejected(self):
        self.assertEqual(self.req(token=self.alice.secret,headers={'Origin':'null'})[0],403)
    def test_same_origin_allowed(self):
        host=f'http://localhost:{self.server.server_port}'
        self.assertEqual(self.req(token=self.alice.secret,headers={'Origin':host})[0],200)
    def test_no_cors_header(self):
        _,headers,_=self.req(token=self.alice.secret)
        self.assertNotIn('Access-Control-Allow-Origin',headers)
    def test_security_headers(self):
        _,headers,_=self.req(token=self.alice.secret)
        self.assertIn('no-store',headers['Cache-Control'])
        self.assertEqual(headers['X-Frame-Options'],'DENY')
        self.assertIn('frame-ancestors',headers['Content-Security-Policy'])
    def test_token_not_echoed_in_response(self):
        _,_,body=self.req(token=self.alice.secret)
        self.assertNotIn(self.alice.secret.encode(),body)
    def test_post_denied(self):
        self.assertEqual(self.req('/api/report',method='POST',token=self.alice.secret)[0],405)
    def test_put_denied(self):
        self.assertEqual(self.req('/api/report',method='PUT',token=self.alice.secret)[0],405)
    def test_patch_denied(self):
        self.assertEqual(self.req('/api/report',method='PATCH',token=self.alice.secret)[0],405)
    def test_delete_denied(self):
        self.assertEqual(self.req('/api/report',method='DELETE',token=self.alice.secret)[0],405)
    def test_options_denied(self):
        self.assertEqual(self.req('/api/report',method='OPTIONS')[0],405)
    def test_unknown_route_doesnt_leak(self):
        self.assertEqual(self.req('/api/administration',token=self.alice.secret)[0],404)
    def test_visible_while_store_updates(self):
        before=self.report(self.alice.secret)[1]['new_bookings']
        self.store.append_event(OperationalEvent('extra','horizonte',datetime.now(timezone.utc),
                                'new_booking_confirmed','Medicina','booking-extra','cascata','280'))
        after=self.report(self.alice.secret)[1]['new_bookings']
        self.assertEqual(after,before+1)
    def test_unauthenticated_never_returns_data(self):
        for path in ('/api/report','/api/meta','/api/whoami'):
            with self.subTest(path=path):
                code,_,body=self.req(path)
                self.assertEqual(code,401)
                self.assertNotIn(b'Medicina',body)
    def test_public_html_has_no_token_storage(self):
        text=HTML.read_text(encoding='utf-8')
        self.assertNotIn('localStorage',text)
        self.assertNotIn('sessionStorage',text)
        self.assertNotIn('document.cookie',text)
    def test_public_html_has_logout(self):
        self.assertIn('id="logout"',HTML.read_text(encoding='utf-8'))
    def test_public_html_uses_bearer(self):
        self.assertIn("'Authorization':'Bearer '+token",HTML.read_text(encoding='utf-8'))
    def test_report_still_demo(self):
        self.assertTrue(self.report(self.alice.secret)[1]['demo_only'])

if __name__=='__main__':unittest.main()
