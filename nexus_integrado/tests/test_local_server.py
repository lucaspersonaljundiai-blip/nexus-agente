"""Verifica endpoints HTTP somente leitura e separação por clínica."""
from __future__ import annotations
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from nexus_adaptacao.dashboard import OperationalEvent
from nexus_adaptacao.persistence import NexusStore
from local_server import make_handler


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=NexusStore(Path(tmp.name)/'demo.sqlite')
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.store,'horizonte'))
        worker=Thread(target=self.server.serve_forever,daemon=True)
        worker.start()
        self.addCleanup(worker.join,3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self,path='/',method='GET',host=None):
        connection=HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        if host:
            connection.putrequest(method,path,skip_host=True)
            connection.putheader('Host',host)
            connection.endheaders()
        else:connection.request(method,path)
        res=connection.getresponse()
        result=(res.status,dict(res.getheaders()),res.read())
        connection.close()
        return result

    def test_html_200(self):
        status,h,body=self.req()
        self.assertEqual(status,200)
        self.assertIn(b'NEXUS',body)
    def test_html_no_external_script(self):
        _,_,body=self.req()
        self.assertNotIn(b'http://cdn',body)
    def test_html_not_patient_details(self):
        _,_,body=self.req()
        self.assertNotIn(b'numero do paciente',body.lower())
    def test_html_content_type(self):
        _,h,_=self.req()
        self.assertTrue(h['Content-Type'].startswith('text/html'))
    def test_health_demo_status(self):
        status,_,data=self.req('/healthz')
        self.assertEqual(status,200)
        self.assertFalse(json.loads(data)['google_sync'])
    def test_meta_own_clinic(self):
        _,_,data=self.req('/api/meta')
        self.assertEqual(json.loads(data)['clinic_id'],'horizonte')
    def test_meta_specialty_scoped(self):
        self.store.append_event(OperationalEvent('e','movimento',datetime.now(timezone.utc),'offer_prepared','Estética'))
        _,_,data=self.req('/api/meta')
        self.assertNotIn('Estética',json.loads(data)['specialties'])
    def test_report_own_clinic_only(self):
        self.store.append_event(OperationalEvent('e','movimento',datetime.now(timezone.utc),'new_booking_confirmed','Estética','b','cascata','100'))
        _,_,data=self.req('/api/report')
        self.assertEqual(json.loads(data)['new_bookings'],0)
    def test_query_cannot_switch_clinic(self):
        self.store.append_event(OperationalEvent('e','movimento',datetime.now(timezone.utc),'new_booking_confirmed','Estética','b','cascata','100'))
        _,_,data=self.req('/api/report?clinic_id=movimento')
        self.assertEqual(json.loads(data)['clinic_id'],'horizonte')
    def test_record_visible_after_append_without_restart(self):
        _,_,data=self.req('/api/report')
        before=json.loads(data)['new_bookings']
        self.store.append_event(OperationalEvent('new','horizonte',datetime.now(timezone.utc),'new_booking_confirmed','Medicina','b','cancelamento','200'))
        _,_,data2=self.req('/api/report')
        self.assertEqual(json.loads(data2)['new_bookings'],before+1)
    def test_specialty_filter(self):
        self.store.append_event(OperationalEvent('e','horizonte',datetime.now(timezone.utc),'new_booking_confirmed','Medicina','b','cancelamento','200'))
        _,_,data=self.req('/api/report?days=7&specialty=Medicina')
        self.assertEqual(json.loads(data)['new_bookings'],1)
    def test_unknown_specialty_rejected(self):
        status,_,_=self.req('/api/report?specialty=Outra')
        self.assertEqual(status,400)
    def test_days_invalid_rejected(self):
        status,_,_=self.req('/api/report?days=500000')
        self.assertEqual(status,400)
    def test_days_non_number_rejected(self):
        status,_,_=self.req('/api/report?days=abc')
        self.assertEqual(status,400)
    def test_post_disallowed(self):
        status,_,_=self.req('/api/report',method='POST')
        self.assertEqual(status,405)
    def test_put_disallowed(self):
        status,_,_=self.req('/api/report',method='PUT')
        self.assertEqual(status,405)
    def test_delete_disallowed(self):
        status,_,_=self.req('/api/report',method='DELETE')
        self.assertEqual(status,405)
    def test_unknown_route_404(self):
        status,_,_=self.req('/api/private')
        self.assertEqual(status,404)
    def test_dns_rebinding_host_rejected(self):
        status,_,_=self.req('/api/report',host='attacker.example')
        self.assertEqual(status,403)
    def test_127_host_accepted(self):
        status,_,_=self.req('/api/meta',host=f'127.0.0.1:{self.server.server_port}')
        self.assertEqual(status,200)
    def test_localhost_host_accepted(self):
        status,_,_=self.req('/api/meta',host=f'localhost:{self.server.server_port}')
        self.assertEqual(status,200)
    def test_security_headers(self):
        _,h,_=self.req('/api/meta')
        self.assertIn('no-store',h['Cache-Control'])
        self.assertEqual(h['X-Content-Type-Options'],'nosniff')
        self.assertEqual(h['X-Frame-Options'],'DENY')
        self.assertIn('connect-src',h['Content-Security-Policy'])
    def test_cors_no_wildcard(self):
        _,h,_=self.req('/api/meta')
        self.assertNotIn('Access-Control-Allow-Origin',h)
    def test_report_demo_true(self):
        _,_,data=self.req('/api/report')
        self.assertTrue(json.loads(data)['demo_only'])


if __name__=='__main__':unittest.main()
