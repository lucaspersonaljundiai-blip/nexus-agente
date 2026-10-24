"""Prove that all buttons in an outbound poll are live after a complete calendar read.

All data here are fictitious; no OAuth, WhatsApp or real calendar writes.
"""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope, GoogleReadOnlyGate
from nexus_adaptacao.google_readonly import GoogleBusySnapshot, CalendarReadOnlyError
from nexus_adaptacao.rules import Appointment
from test_cascade import NOW, original


SCOPE = CalendarScope('nexus-tests@group.calendar.google.com', 'prof', 'sala')


class DeliveryRevalidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'agenda.sqlite'
        first = original()
        early = first.slots['d1']
        first.slots['extra'] = replace(early, slot_id='extra',
                                        start=early.start + timedelta(hours=2),
                                        end=early.end + timedelta(hours=2))
        self.agenda = DurableAgenda.create(self.path, 'clinica', first)
        self.busy = []
        self.unavailable = False
        self.bad_scope = False
        self.stale = False
        self.calls = 0

        def reader(scope, now):
            self.calls += 1
            if self.unavailable:
                raise CalendarReadOnlyError('Leitura incompleta')
            if self.bad_scope:
                scope = replace(scope, calendar_id='outro-calendario')
            fetched = now - (timedelta(minutes=10) if self.stale else timedelta())
            return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,
                scope.unit_id, NOW-timedelta(days=1), NOW+timedelta(days=6),
                fetched, tuple(self.busy), 'FICTICIO')

        gate = GoogleReadOnlyGate(self.agenda,[SCOPE],reader)
        # Exercise the supported legacy multi-option mode explicitly. The
        # pilot default offers one vacancy, so it has no alternate to stale.
        self.engine = CascadeEngine(self.agenda,refresh=gate,single_slot=False)

    def block(self, slot_id):
        slot = self.agenda.slots[slot_id]
        self.busy.append(Appointment('google:busy-'+slot_id,'ficticio-externo',
            slot.professional_id,slot.unit_id,slot.start,slot.end,
            status='confirmed'))

    def first_offer(self):
        first = self.engine.cancel('ba',now=NOW).newly_prepared[0]
        self.assertEqual(first.patient_token,'b')
        self.assertIn('d1', first.option_ids)
        self.assertIn('extra', first.option_ids)
        return first

    def test_both_options_fresh_can_be_claimed(self):
        first=self.first_offer()
        claimed=self.engine.claim_outbox(now=NOW)
        self.assertEqual([x.offer_id for x in claimed],[first.offer_id])
        self.assertEqual(set(claimed[0].option_ids), {'d1','extra'})

    def test_blocked_alternate_prevents_entire_old_menu_from_claim(self):
        first=self.first_offer()
        self.block('extra')
        self.assertEqual(self.engine.claim_outbox(now=NOW),())
        self.assertEqual(self.agenda.offers[first.offer_id].status,'stale')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1})
        self.assertEqual(self.agenda.bookings['bb'].slot_id,'d2')

    def test_rebuild_after_alternate_block_does_not_send_invalid_button(self):
        first=self.first_offer()
        self.block('extra')
        self.engine.claim_outbox(now=NOW)
        refreshed=self.engine.tick(now=NOW).newly_prepared
        self.assertEqual(len(refreshed),1)
        self.assertNotEqual(refreshed[0].offer_id,first.offer_id)
        self.assertNotIn('extra',refreshed[0].option_ids)
        claimed=self.engine.claim_outbox(now=NOW)
        self.assertEqual(len(claimed),1)
        self.assertNotIn('extra',claimed[0].option_ids)

    def test_blocked_main_vacancy_also_prevents_handoff(self):
        first=self.first_offer()
        self.block('d1')
        self.assertEqual(self.engine.claim_outbox(now=NOW),())
        self.assertEqual(self.agenda.offers[first.offer_id].status,'stale')
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1})
        self.assertEqual(self.agenda.bookings['ba'].status,'cancelled')

    def test_block_after_lease_prevents_its_acknowledgement(self):
        first=self.first_offer()
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.block('extra')
        with self.assertRaises(ValueError):
            self.engine.acknowledge_handoff(first.offer_id,lease.claim_token,now=NOW)
        self.assertEqual(self.engine.outbox_status(now=NOW),{'obsolete':1})

    def test_unrelated_external_block_does_not_expire_poll(self):
        first=self.first_offer()
        # Future appointment not overlapping any of the offered options.
        self.block('d4')
        claimed=self.engine.claim_outbox(now=NOW)
        self.assertEqual([x.offer_id for x in claimed],[first.offer_id])

    def test_reader_failure_does_not_lease_or_invalidate_prior_offer(self):
        first=self.first_offer()
        self.unavailable=True
        with self.assertRaises(CalendarReadOnlyError):
            self.engine.claim_outbox(now=NOW)
        self.unavailable=False
        self.assertEqual(self.engine.outbox_status(now=NOW),{'queued':1})
        self.assertEqual(self.agenda.offers[first.offer_id].status,'pending')
        self.assertEqual(self.engine.claim_outbox(now=NOW)[0].offer_id,first.offer_id)

    def test_reader_failure_during_ack_does_not_confirm_handoff(self):
        first=self.first_offer()
        lease=self.engine.claim_outbox(now=NOW)[0]
        self.unavailable=True
        with self.assertRaises(CalendarReadOnlyError):
            self.engine.acknowledge_handoff(first.offer_id,lease.claim_token,now=NOW)
        self.unavailable=False
        self.assertEqual(self.engine.outbox_status(now=NOW),{'leased':1})
        self.assertEqual(self.engine.acknowledge_handoff(first.offer_id,lease.claim_token,now=NOW)['status'],
                         'local_handoff_recorded')

    def test_wrong_scope_fails_closed_before_claim(self):
        self.first_offer()
        self.bad_scope=True
        with self.assertRaises(CalendarReadOnlyError):
            self.engine.claim_outbox(now=NOW)

    def test_stale_read_fails_closed_before_claim(self):
        self.first_offer()
        self.stale=True
        with self.assertRaises(CalendarReadOnlyError):
            self.engine.claim_outbox(now=NOW)

    def test_after_restart_still_refuses_blocked_alternate(self):
        first=self.first_offer()
        self.block('extra')
        # New process state from persisted DB, same injected fake reader.
        next_agenda=DurableAgenda.open(self.path,'clinica')
        def reader(scope,now):
            return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,scope.unit_id,
                NOW-timedelta(days=1), NOW+timedelta(days=6), now,tuple(self.busy),'NEW')
        restarted=CascadeEngine(next_agenda,
            refresh=GoogleReadOnlyGate(next_agenda,[SCOPE],reader),single_slot=False)
        self.assertEqual(restarted.claim_outbox(now=NOW),())
        with next_agenda.lock:
            self.assertEqual(next_agenda.offers[first.offer_id].status,'stale')

    def test_changed_patient_preference_for_alternate_invalidates_poll(self):
        first=self.first_offer()
        with self.agenda.lock:
            profile=self.agenda.patients['b']
            self.agenda.patients['b']=replace(profile,not_after=self.agenda.slots['d1'].end)
        self.assertEqual(self.engine.claim_outbox(now=NOW),())
        self.assertEqual(self.agenda.offers[first.offer_id].status,'stale')


# HTTP-level regression: the actual internal operator API must take the
# same refreshed path, not accidentally bypass CascadeEngine.claim_outbox.
import http.client
import json
from http.server import ThreadingHTTPServer
from threading import Thread
from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler


class DeliveryHttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.path=root/'nexus.sqlite'
        fixture=original()
        early=fixture.slots['d1']
        fixture.slots['extra']=replace(early,slot_id='extra',
                                       start=early.start+timedelta(hours=2),
                                       end=early.end+timedelta(hours=2))
        DurableAgenda.create(self.path,'clinica',fixture)
        self.busy=[]
        self.offline=False
        def refresh(agenda, now):
            if self.offline: raise CalendarReadOnlyError('Transport offline')
            def read(scope,now):
                return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,
                    scope.unit_id,NOW-timedelta(days=1),NOW+timedelta(days=6),
                    now,tuple(self.busy),'test')
            return GoogleReadOnlyGate(agenda,[SCOPE],read)(now)
        self.service=SchedulingService(self.path,refresh)
        self.auth=AccessStore(root/'access.sqlite')
        self.token=self.auth.issue('clinica',role='operator',now=NOW).secret
        self.viewer=self.auth.issue('clinica',role='viewer',now=NOW).secret
        self.server=ThreadingHTTPServer(('127.0.0.1',0),
            make_handler(self.service,self.auth,clock=lambda:NOW))
        self.thread=Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def api(self,action,payload,*,token=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            connection.request('POST','/api/'+action,json.dumps(payload),
                {'Authorization':'Bearer '+(token or self.token),
                 'Content-Type':'application/json'})
            result=connection.getresponse()
            return result.status,json.loads(result.read())
        finally: connection.close()

    def cancel(self):
        status,data=self.api('cancel',{'booking_id':'ba'})
        self.assertEqual(status,200)
        self.assertEqual(data['newly_prepared'][0]['option_ids'],['d1'])
        return data['newly_prepared'][0]['offer_id']

    def test_rest_claim_excludes_stale_offered_slot(self):
        prior=self.cancel()
        offered=DurableAgenda.open(self.path,'clinica').slots['d1']
        self.busy=[Appointment('google:manual','ficticio','prof','sala',
                                offered.start,offered.end,status='confirmed')]
        status,output=self.api('outbox_claim',{'max_items':5,'lease_seconds':60})
        self.assertEqual(status,200)
        self.assertEqual(output['handoffs'],[])
        self.assertEqual(self.api('outbox_status',{})[1]['counts'],{'obsolete':1})
        self.assertEqual(DurableAgenda.open(self.path,'clinica').offers[prior].status,'stale')

    def test_rest_claim_503_if_freshness_unavailable(self):
        self.cancel()
        self.offline=True
        status,reply=self.api('outbox_claim',{'max_items':5,'lease_seconds':60})
        self.assertEqual(status,503)
        self.assertIn('Agenda indisponível',reply['error'])
        self.offline=False
        self.assertEqual(self.api('outbox_status',{})[1]['counts'],{'queued':1})

    def test_rest_ack_does_not_accept_obsolete_lease(self):
        first=self.cancel()
        claimed=self.api('outbox_claim',{'max_items':1,'lease_seconds':60})[1]['handoffs'][0]
        self.assertEqual(claimed['option_ids'],['d1'])
        offered=DurableAgenda.open(self.path,'clinica').slots['d1']
        self.busy=[Appointment('google:manual','ficticio','prof','sala',
                                offered.start,offered.end,status='confirmed')]
        status,_=self.api('outbox_ack',{'offer_id':first,'claim_token':claimed['claim_token']})
        self.assertEqual(status,400)
        self.assertEqual(self.api('outbox_status',{})[1]['counts'],{'obsolete':1})

    def test_rest_unoffered_alternate_does_not_invalidate_single_slot(self):
        first=self.cancel()
        extra=DurableAgenda.open(self.path,'clinica').slots['extra']
        self.busy=[Appointment('google:manual','ficticio','prof','sala',
                                extra.start,extra.end,status='confirmed')]
        status,output=self.api('outbox_claim',{'max_items':1,'lease_seconds':60})
        self.assertEqual(status,200)
        self.assertEqual(len(output['handoffs']),1)
        claimed=output['handoffs'][0]
        self.assertEqual(claimed['offer_id'],first)
        self.assertEqual(claimed['option_ids'],['d1'])
        status,ack=self.api('outbox_ack',{'offer_id':first,'claim_token':claimed['claim_token']})
        self.assertEqual(status,200)
        self.assertEqual(ack['status'],'local_handoff_recorded')
        self.assertEqual(ack['messages_sent'],0)

    def test_rest_claim_denied_for_viewer(self):
        self.cancel()
        status,_=self.api('outbox_claim',{'max_items':1,'lease_seconds':60},token=self.viewer)
        self.assertEqual(status,403)
        self.assertEqual(self.api('outbox_status',{})[1]['counts'],{'queued':1})


if __name__ == '__main__':
    unittest.main()
