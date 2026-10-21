"""Fictitious tests for atomic stop of leased, uncertain message handoffs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import http.client
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.incident_review import IncidentInbox
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler
from test_cascade import NOW, original


class PausedHandoffTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db=Path(folder.name)/'agenda.sqlite'
        self.access=AccessStore(Path(folder.name)/'auth.sqlite')
        self.agenda=DurableAgenda.create(self.db,'clinic-a',original())
        self.second=DurableAgenda.create(self.db,'clinic-b',original())
        self.engine=CascadeEngine(self.agenda,refresh=lambda n:None)
        self.service=SchedulingService(self.db,lambda a,n:None)
        self.admin=self.login('clinic-a','clinic_admin')
        self.other=self.login('clinic-b','clinic_admin')
        self.operator=self.login('clinic-a','operator')
        self.guard=OperationalSafety(self.db,'clinic-a')

    def login(self,clinic,role):
        secret=self.access.issue(clinic,role=role,now=NOW).secret
        return self.access.authenticate(secret,now=NOW)

    def call(self,cmd,data=None,identity=None,now=NOW):
        return self.service.execute(identity or self.admin,cmd,data if data is not None else {},now=now)

    def claimed(self):
        self.engine.cancel('ba',now=NOW)
        return self.engine.claim_outbox(now=NOW)[0]

    def paused(self):
        return self.call('safety_pause',{'reason':'manual_pause'})

    def test_pause_quarantines_lease_atomically(self):
        item=self.claimed()
        self.paused()
        self.assertEqual(self.engine.outbox_status(now=NOW),{'review_required':1})
        with sqlite3.connect(self.db) as db:
            lease=db.execute('SELECT claim_token,lease_until,next_attempt_at FROM cascade_outbox WHERE clinic_id=? AND offer_id=?',
                            ('clinic-a',item.offer_id)).fetchone()
        self.assertEqual(lease,(None,None,None))

    def test_resume_does_not_reactivate_old_token(self):
        item=self.claimed()
        self.paused()
        with self.assertRaises(OperationsPaused):
            self.call('safety_resume',{'review_acknowledged':True})
        self.call('safety_discard_handoff',{
            'offer_id':item.offer_id,'review_acknowledged':True})
        self.call('safety_resume',{'review_acknowledged':True})
        with self.assertRaises(ValueError):
            self.engine.acknowledge_handoff(item.offer_id,item.claim_token,now=NOW)
        with self.assertRaises(ValueError):
            self.engine.release_handoff(item.offer_id,item.claim_token,now=NOW)
        self.assertEqual(self.engine.claim_outbox(now=NOW),())

    def test_no_silent_retry_even_after_lease_expiration_and_restart(self):
        item=self.claimed()
        self.paused()
        with self.assertRaises(OperationsPaused):
            self.call('safety_resume',{'review_acknowledged':True})
        reopened=CascadeEngine(DurableAgenda.open(self.db,'clinic-a'),refresh=lambda n:None)
        future=NOW+timedelta(minutes=3)
        with self.assertRaises(OperationsPaused):
            reopened.claim_outbox(now=future)
        self.assertEqual(reopened.outbox_status(now=future),{'review_required':1})
        self.call('safety_discard_handoff',{
            'offer_id':item.offer_id,'review_acknowledged':True})
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(reopened.claim_outbox(now=future),())
        self.assertEqual(reopened.outbox_status(now=future),
                         {'discarded_after_pause':1})

    def test_queued_offer_is_preserved_while_only_leased_is_quarantined(self):
        self.engine.cancel('ba',now=NOW)
        self.paused()
        self.assertEqual(self.engine.outbox_status(now=NOW),{'queued':1})
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(len(self.engine.claim_outbox(now=NOW)),1)

    def test_repeat_pause_does_not_alter_quarantined_item(self):
        self.claimed()
        self.paused()
        self.call('safety_pause',{'reason':'provider_conflict'})
        self.assertEqual(self.guard.status()['changes'],1)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'review_required':1})

    def test_admin_can_list_held_without_contact_details(self):
        self.claimed()
        self.paused()
        out=self.call('safety_held_handoffs')
        self.assertEqual(out['count'],1)
        self.assertEqual(out['messages_sent'],0)
        self.assertEqual(set(out['handoffs'][0]),{'offer_id','attempts','held_since'})
        self.assertNotIn('patient_token',json.dumps(out))

    def test_operator_cannot_list_or_discard_held(self):
        item=self.claimed()
        self.paused()
        with self.assertRaises(PermissionError):
            self.call('safety_held_handoffs',identity=self.operator)
        with self.assertRaises(PermissionError):
            self.call('safety_discard_handoff',{'offer_id':item.offer_id,'review_acknowledged':True},self.operator)

    def test_manual_discard_is_idempotent_and_does_not_restart_sends(self):
        item=self.claimed()
        self.paused()
        payload={'offer_id':item.offer_id,'review_acknowledged':True}
        first=self.call('safety_discard_handoff',payload)
        again=self.call('safety_discard_handoff',payload)
        self.assertEqual(first,again)
        self.assertEqual(first['was_sent_externally'],'unknown')
        self.assertEqual(self.call('safety_held_handoffs')['count'],0)
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.engine.claim_outbox(now=NOW),())
        self.assertEqual(self.engine.outbox_status(now=NOW),{'discarded_after_pause':1})

    def test_discard_does_not_unpause_or_free_booking(self):
        item=self.claimed()
        self.paused()
        self.call('safety_discard_handoff',{'offer_id':item.offer_id,'review_acknowledged':True})
        self.assertEqual(self.guard.status()['state'],'paused')
        with self.assertRaises(OperationsPaused):
            self.call('begin',{'patient':'d'})
        self.assertEqual(DurableAgenda.open(self.db,'clinic-a').bookings['bb'].status,'confirmed')

    def test_cross_clinic_isolation_when_ids_collide(self):
        item=self.claimed()
        b=CascadeEngine(self.second,refresh=lambda n:None)
        b.cancel('ba',now=NOW)
        bclaim=b.claim_outbox(now=NOW)[0]
        self.assertEqual(item.offer_id,bclaim.offer_id)
        self.paused()
        self.assertEqual(self.engine.outbox_status(now=NOW),{'review_required':1})
        self.assertEqual(b.outbox_status(now=NOW),{'leased':1})
        self.assertEqual(self.call('safety_held_handoffs',identity=self.other)['count'],0)
        with self.assertRaises(LookupError):
            self.call('safety_discard_handoff',{'offer_id':item.offer_id,'review_acknowledged':True},self.other)
        self.assertEqual(b.acknowledge_handoff(bclaim.offer_id,bclaim.claim_token,now=NOW)['status'],'local_handoff_recorded')

    def test_invalid_discard_cannot_modify_live_leases(self):
        item=self.claimed()
        for ack in (False,0,'true',None):
            with self.subTest(ack=ack),self.assertRaises(ValueError):
                self.call('safety_discard_handoff',{'offer_id':item.offer_id,'review_acknowledged':ack})
        with self.assertRaises(LookupError):
            self.call('safety_discard_handoff',{'offer_id':item.offer_id,'review_acknowledged':True})
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})

    def test_invalid_list_limit_rejected(self):
        for value in (0,101,True,'10',None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.call('safety_held_handoffs',{'limit':value})
        with self.assertRaises(ValueError):
            self.call('safety_held_handoffs',{'patient':'example'})

    def test_pause_ticket_failure_rolls_back_quarantine(self):
        item=self.claimed()
        with patch.object(IncidentInbox,'_opened',side_effect=RuntimeError('simulated disk write failure')):
            with self.assertRaises(RuntimeError):
                self.paused()
        self.assertEqual(self.guard.status()['state'],'running')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})
        self.assertEqual(self.engine.acknowledge_handoff(item.offer_id,item.claim_token,now=NOW)['status'],'local_handoff_recorded')

    def test_concurrent_pause_preserves_single_review_row(self):
        self.claimed()
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(lambda _:OperationalSafety(self.db,'clinic-a').pause(reason='manual_pause',now=NOW),range(6)))
        self.assertTrue(all(row['state']=='paused' for row in rows))
        self.assertEqual(self.call('safety_held_handoffs')['count'],1)
        self.assertEqual(self.guard.status()['changes'],1)

    def test_no_outbox_yet_remains_compatible(self):
        self.paused()
        self.assertEqual(self.call('safety_held_handoffs')['count'],0)
        self.assertEqual(self.guard.status()['state'],'paused')

    def test_preflight_approves_valid_live_lease_without_sending(self):
        item=self.claimed()
        result=self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token})
        self.assertTrue(result['permitted_now'])
        self.assertFalse(result['external_fencing_guaranteed'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})

    def test_preflight_rejects_paused_handoff(self):
        item=self.claimed()
        self.paused()
        with self.assertRaises(OperationsPaused):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token})

    def test_preflight_rejects_stale_token_after_resuming(self):
        item=self.claimed()
        self.paused()
        with self.assertRaises(OperationsPaused):
            self.call('safety_resume',{'review_acknowledged':True})
        self.call('safety_discard_handoff',{
            'offer_id':item.offer_id,'review_acknowledged':True})
        self.call('safety_resume',{'review_acknowledged':True})
        with self.assertRaises(ValueError):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token})

    def test_preflight_rejects_invalid_claim_token(self):
        item=self.claimed()
        with self.assertRaises(ValueError):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':'other-claim'})
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})

    def test_preflight_rejects_expired_lease(self):
        item=self.claimed()
        with self.assertRaises(ValueError):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token},
                      now=NOW+timedelta(seconds=130))

    def test_preflight_rejects_revoked_consent(self):
        from dataclasses import replace
        item=self.claimed()
        with self.agenda.lock:
            profile=self.agenda.patients[item.patient_token]
            self.agenda.patients[item.patient_token]=replace(profile,contact_authorized=False)
        with self.assertRaises(ValueError):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token})

    def test_preflight_rejects_previous_handoff_after_ack(self):
        item=self.claimed()
        self.call('outbox_ack',{'offer_id':item.offer_id,'claim_token':item.claim_token})
        with self.assertRaises(ValueError):
            self.call('outbox_preflight',{'offer_id':item.offer_id,'claim_token':item.claim_token})

    def test_local_http_endpoints_admin_only(self):
        self.claimed(); self.paused()
        server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.service,self.access,clock=lambda:NOW))
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join()))
        admin_secret=self.access.issue('clinic-a',role='clinic_admin',now=NOW).secret
        op_secret=self.access.issue('clinic-a',role='operator',now=NOW).secret
        def api(cmd,payload,secret):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            conn.request('POST','/api/'+cmd,json.dumps(payload),
                         {'Authorization':'Bearer '+secret,'Content-Type':'application/json'})
            response=conn.getresponse();status=response.status;content=json.loads(response.read());conn.close()
            return status,content
        self.assertEqual(api('safety_held_handoffs',{},op_secret)[0],403)
        status,out=api('safety_held_handoffs',{},admin_secret)
        self.assertEqual(status,200)
        self.assertEqual(out['count'],1)
        offer_id=out['handoffs'][0]['offer_id']
        self.assertEqual(api('safety_discard_handoff',{'offer_id':offer_id,'review_acknowledged':True},admin_secret)[0],200)
        self.assertEqual(api('safety_held_handoffs',{},admin_secret)[1]['count'],0)

if __name__=='__main__': unittest.main()
