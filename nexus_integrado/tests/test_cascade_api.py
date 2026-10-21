"""Real HTTP/SQLite integration; all patients fictitious and localhost only."""
import http.client
import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from threading import Thread

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler
from test_cascade import NOW, original


class CascadeHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.base=Path(cls.tmp.name)
        cls.db=cls.base/'agenda.sqlite'
        cls.access=AccessStore(cls.base/'tokens.sqlite')
        cls.service=SchedulingService(cls.db,lambda a,now:None)
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),
            make_handler(cls.service,cls.access,clock=lambda:NOW))
        cls.thread=Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join()
        cls.tmp.cleanup()

    def setUp(self):
        clinic='api-'+self._testMethodName
        self.clinic=clinic
        DurableAgenda.create(self.db,clinic,original())
        self.token=self.access.issue(clinic,role='operator',now=NOW).secret

    def post(self,endpoint,body,token=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=10)
        headers={'Content-Type':'application/json', 'Authorization':'Bearer '+(token or self.token)}
        conn.request('POST','/api/'+endpoint,json.dumps(body),headers)
        response=conn.getresponse()
        data=json.loads(response.read());status=response.status;conn.close()
        return status,data

    def test_cancel_then_confirm_triggers_next_offer(self):
        status,first=self.post('cancel',{'booking_id':'ba'})
        self.assertEqual(status,200)
        self.assertFalse(first['google_written'])
        offer=first['newly_prepared'][0]
        self.assertEqual(offer['patient_token'],'b')
        code,clicked=self.post('click',{'patient':'b','offer_id':offer['offer_id'],'option_id':'d1'})
        self.assertEqual(code,200)
        self.assertEqual(clicked['status'],'local_confirmed')
        self.assertEqual(clicked['cascade_prepared_count'],1)
        self.assertNotIn('patient_token',clicked)
        _,queue=self.post('cascade',{})
        self.assertEqual(next(x for x in queue['queue'] if x['slot_id']=='d2')['status'],'prepared')
        self.assertEqual(queue['newly_prepared'],[])
        self.assertEqual(self.post('cancel',{'booking_id':'ba'})[1]['newly_prepared'],[])

    def test_decline_then_next_candidate(self):
        _,first=self.post('cancel',{'booking_id':'ba'})
        offer=first['newly_prepared'][0]
        _,second=self.post('decline',{'patient':'b','offer_id':offer['offer_id']})
        self.assertEqual(second['status'],'declined')
        self.assertEqual(second['cascade_prepared_count'],1)
        self.assertEqual(DurableAgenda.open(self.db,self.clinic).bookings['bb'].slot_id,'d2')

    def test_expired_or_unavailable_never_confirmed(self):
        _,first=self.post('cancel',{'booking_id':'ba'})
        offer=first['newly_prepared'][0]
        agenda=DurableAgenda.open(self.db,self.clinic)
        with agenda.lock:
            agenda.slots['d1'] = __import__('dataclasses').replace(agenda.slots['d1'],status='blocked')
        status,result=self.post('click',{'patient':'b','offer_id':offer['offer_id'],'option_id':'d1'})
        self.assertEqual(status,200)
        self.assertEqual(result['status'],'rejected')
        self.assertEqual(DurableAgenda.open(self.db,self.clinic).bookings['bb'].slot_id,'d2')

    def test_patient_cannot_choose_anothers_offer(self):
        _,first=self.post('cancel',{'booking_id':'ba'})
        offer=first['newly_prepared'][0]
        self.assertEqual(self.post('click',{'patient':'c','offer_id':offer['offer_id'],'option_id':'d1'})[0],404)
        self.assertEqual(self.post('decline',{'patient':'c','offer_id':offer['offer_id']})[0],404)

    def test_viewer_cannot_cancel_or_pump(self):
        readonly=self.access.issue(self.clinic,role='viewer',now=NOW).secret
        self.assertEqual(self.post('cancel',{'booking_id':'ba'},readonly)[0],403)
        self.assertEqual(self.post('cascade',{},readonly)[0],403)

    def test_dynamic_day_time_filter_options(self):
        # Waiting patient d can select an actually free vacancy d4.
        code,days=self.post('filters',{'patient':'d','mode':'day'})
        self.assertEqual(code,200)
        self.assertTrue(days['options'])
        self.assertTrue(all(x['id'].startswith('2031-05-') for x in days['options']))
        code,times=self.post('filters',{'patient':'d','mode':'time'})
        self.assertEqual(code,200)
        self.assertEqual(times['options'][0]['id'],'07:00')  # 10 UTC => 07 Sao Paulo

    def test_filter_rejects_unsupported_mode(self):
        self.assertEqual(self.post('filters',{'patient':'b','mode':'month'})[0],400)


if __name__=='__main__': unittest.main()
