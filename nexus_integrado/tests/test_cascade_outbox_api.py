"""Contract coverage for local operator outbox HTTP API (no delivery)."""
import http.client
import json
import tempfile
import unittest
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler
from test_cascade import NOW, original


class CascadeOutboxHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.tmp.name)
        cls.agenda_db=cls.root/'schedule.sqlite'
        cls.access=AccessStore(cls.root/'access.sqlite')
        cls.service=SchedulingService(cls.agenda_db,lambda agenda,now:None)
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),
            make_handler(cls.service,cls.access,clock=lambda:NOW))
        cls.worker=Thread(target=cls.http.serve_forever,daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.worker.join();cls.tmp.cleanup()

    def setUp(self):
        self.clinic='clinic-'+self._testMethodName
        DurableAgenda.create(self.agenda_db,self.clinic,original())
        self.operator=self.access.issue(self.clinic,role='operator',now=NOW).secret
        self.viewer=self.access.issue(self.clinic,role='viewer',now=NOW).secret

    def post(self,action,data,*,token=None,origin=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=10)
        headers={'Authorization':'Bearer '+(token or self.operator),
                 'Content-Type':'application/json'}
        if origin:headers['Origin']=origin
        conn.request('POST','/api/'+action,json.dumps(data),headers)
        res=conn.getresponse();result=json.loads(res.read());code=res.status
        conn.close()
        return code,result

    def test_offer_is_queued_claimed_acknowledged(self):
        code,created=self.post('cancel',{'booking_id':'ba'})
        self.assertEqual(code,200)
        offer_id=created['newly_prepared'][0]['offer_id']
        code,status=self.post('outbox_status',{})
        self.assertEqual(code,200)
        self.assertEqual(status['counts'],{'queued':1})
        _,leases=self.post('outbox_claim',{'max_items':1,'lease_seconds':30})
        claimed=leases['handoffs'][0]
        self.assertEqual(claimed['offer_id'],offer_id)
        self.assertTrue(leases['demo_only'])
        self.assertEqual(leases['messages_sent'],0)
        self.assertFalse(leases['google_written'])
        self.assertEqual(self.post('outbox_claim',{})[1]['handoffs'],[])
        _,response=self.post('outbox_ack',{'offer_id':offer_id,
                                         'claim_token':claimed['claim_token']})
        self.assertEqual(response['status'],'local_handoff_recorded')
        self.assertEqual(response['messages_sent'],0)
        self.assertEqual(self.post('outbox_status',{})[1]['counts'],{'handed_off':1})
        self.assertEqual(self.post('outbox_ack',{'offer_id':offer_id,
                                               'claim_token':claimed['claim_token']})[1]['status'],
                         'already_handed_off')

    def test_release_then_reclaim(self):
        self.post('cancel',{'booking_id':'ba'})
        _,first=self.post('outbox_claim',{})
        offer=first['handoffs'][0]
        status,done=self.post('outbox_release',{'offer_id':offer['offer_id'],
                                                 'claim_token':offer['claim_token']})
        self.assertEqual(status,200)
        self.assertEqual(done['status'],'queued_again')
        _,second=self.post('outbox_claim',{})
        self.assertEqual(second['handoffs'][0]['attempts'],2)
        self.assertNotEqual(offer['claim_token'],second['handoffs'][0]['claim_token'])

    def test_viewer_cannot_claim_or_ack(self):
        self.post('cancel',{'booking_id':'ba'})
        self.assertEqual(self.post('outbox_claim',{},token=self.viewer)[0],403)
        self.assertEqual(self.post('outbox_status',{},token=self.viewer)[0],403)
        self.assertEqual(self.post('outbox_ack',{'offer_id':'x','claim_token':'y'},token=self.viewer)[0],403)

    def test_invalid_lease_argument_and_unknown_token(self):
        self.post('cancel',{'booking_id':'ba'})
        self.assertEqual(self.post('outbox_claim',{'max_items':-1})[0],400)
        self.assertEqual(self.post('outbox_claim',{'lease_seconds':1000})[0],400)
        self.assertEqual(self.post('outbox_claim',{'extra':'not allowed'})[0],400)
        self.assertEqual(self.post('outbox_ack',{'offer_id':'oferta-1','claim_token':'guess'})[0],400)

    def test_reject_cross_origin_and_do_not_change_database(self):
        self.post('cancel',{'booking_id':'ba'})
        status,_=self.post('outbox_claim',{},origin='https://malicious.example')
        self.assertEqual(status,403)
        self.assertEqual(self.post('outbox_status',{})[1]['counts'],{'queued':1})

    def test_isolation_between_two_authenticated_operators(self):
        other='second-'+self._testMethodName
        DurableAgenda.create(self.agenda_db,other,original())
        other_token=self.access.issue(other,role='operator',now=NOW).secret
        self.post('cancel',{'booking_id':'ba'})
        self.assertEqual(self.post('outbox_status',{},token=other_token)[1]['counts'],{})
        self.assertEqual(self.post('outbox_claim',{},token=other_token)[1]['handoffs'],[])
        self.post('cancel',{'booking_id':'ba'},token=other_token)
        self.assertEqual(self.post('outbox_status',{},token=other_token)[1]['counts'],{'queued':1})
        self.assertEqual(self.post('outbox_status',{})[1]['counts'],{'queued':1})

if __name__=='__main__':unittest.main()
