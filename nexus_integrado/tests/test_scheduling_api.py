import http.client
import json
from pathlib import Path
import tempfile
from threading import Thread
from http.server import ThreadingHTTPServer
import unittest
from test_google_flow import scenario, NOW
from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from scheduling_server import make_handler


class SchedulingApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.temp.name)
        cls.access=AccessStore(cls.path/'access.sqlite')
        cls.service=SchedulingService(cls.path/'agenda.sqlite',lambda a,n:None)
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(cls.service,cls.access,clock=lambda:NOW))
        cls.thread=Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.temp.cleanup()

    def setUp(self):
        self.clinic='clinic-'+self._testMethodName.replace('_','-')[:40]
        DurableAgenda.create(self.path/'agenda.sqlite',self.clinic,scenario([]))
        self.token=self.access.issue(self.clinic,role='operator',now=NOW).secret
        self.service.refresh=lambda a,n:None
        self.patient={'patient':'paciente-ficticio'}

    def post(self,action,body,token=None,extra=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        headers={'Content-Type':'application/json','Authorization':'Bearer '+(token or self.token)}
        headers.update(extra or {})
        conn.request('POST','/api/'+action,json.dumps(body),headers)
        response=conn.getresponse();status=response.status;result=json.loads(response.read());conn.close()
        return status,result

    def test_complete_flow_and_restart(self):
        self.assertEqual(self.post('begin',self.patient)[0],200)
        code,poll=self.post('options',dict(self.patient,time='10:00'))
        self.assertEqual(code,200)
        click=dict(self.patient,offer_id=poll['offer_id'],option_id='10h')
        self.assertEqual(self.post('click',click)[1]['status'],'local_confirmed')
        self.service.db_path=self.path/'agenda.sqlite'
        self.assertEqual(self.post('click',click)[1]['status'],'local_already_confirmed')
        self.assertEqual(DurableAgenda.open(self.service.db_path,self.clinic).bookings['reserva'].slot_id,'10h')

    def test_invalid_authentication(self):
        self.assertEqual(self.post('begin',self.patient,token='invalid')[0],401)

    def test_viewer_cannot_schedule(self):
        token=self.access.issue(self.clinic,role='viewer',now=NOW).secret
        self.assertEqual(self.post('begin',self.patient,token=token)[0],403)

    def test_cross_clinic_offer_inaccessible(self):
        poll=self.post('options',self.patient)[1]
        other='other-clinic'
        DurableAgenda.create(self.service.db_path,other,scenario([]))
        token=self.access.issue(other,role='operator',now=NOW).secret
        self.assertEqual(self.post('click',dict(self.patient,offer_id=poll['offer_id'],option_id='10h'),token=token)[0],404)

    def test_clinic_in_body_rejected(self):
        self.assertEqual(self.post('begin',dict(self.patient,clinic_id='other'))[0],400)

    def test_other_origin_rejected(self):
        self.assertEqual(self.post('begin',self.patient,extra={'Origin':'https://other.example'})[0],403)

    def test_forged_option_rejected(self):
        poll=self.post('options',dict(self.patient,time='10:00'))[1]
        self.assertEqual(self.post('click',dict(self.patient,offer_id=poll['offer_id'],option_id='9h'))[0],400)

    def test_failed_refresh_keeps_original(self):
        poll=self.post('options',dict(self.patient,time='10:00'))[1]
        def fail(a,n):raise CalendarReadOnlyError('unavailable')
        self.service.refresh=fail
        self.assertEqual(self.post('click',dict(self.patient,offer_id=poll['offer_id'],option_id='10h'))[0],503)
        self.assertEqual(DurableAgenda.open(self.service.db_path,self.clinic).bookings['reserva'].slot_id,'original')

    def test_revoked_credential(self):
        issued=self.access.issue(self.clinic,role='operator',now=NOW)
        self.access.revoke(issued.credential_id,now=NOW)
        self.assertEqual(self.post('begin',self.patient,token=issued.secret)[0],401)

    def test_ui_assets_and_strict_csp(self):
        for path,mime in [('/', 'text/html'),('/assets/app.js','text/javascript'),('/assets/app.css','text/css')]:
            conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
            conn.request('GET',path)
            response=conn.getresponse()
            self.assertEqual(response.status,200)
            self.assertIn(mime,response.getheader('Content-Type'))
            self.assertNotIn('unsafe-inline',response.getheader('Content-Security-Policy'))
            self.assertNotIn(self.token.encode(),response.read())
            conn.close()

    def test_static_routes_do_not_expose_database(self):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        conn.request('GET','/assets/../agenda.sqlite')
        response=conn.getresponse()
        self.assertEqual(response.status,404)
        response.read();conn.close()
