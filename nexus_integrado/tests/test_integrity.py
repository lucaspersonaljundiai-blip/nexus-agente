"""Read-only, aggregate consistency audit; all identifiers are fictitious."""
from dataclasses import replace
from datetime import timedelta
import json
import tempfile
import unittest
from pathlib import Path

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.access import AccessStore
from test_cascade import NOW, original


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.db,'clinica',original())
        self.engine=CascadeEngine(self.agenda,refresh=lambda _:None)

    def test_healthy_original_and_after_cascade(self):
        self.assertEqual(inspect_agenda(self.agenda)['status'],'consistent_local_state')
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        self.engine.respond(offer.offer_id,'d1',now=NOW)
        result=inspect_agenda(self.agenda)
        self.assertEqual(result['issues'],{})
        self.assertEqual(result['status'],'consistent_local_state')
        self.assertFalse(result['checks_external_google'])

    def test_duplicate_active_patient_is_detected(self):
        with self.agenda.lock:
            orig=self.agenda.bookings['bb']
            self.agenda.bookings['unsafe']=replace(orig,booking_id='unsafe',slot_id='d4')
        result=inspect_agenda(self.agenda)
        self.assertEqual(result['issues']['duplicate_active_patient'],1)

    def test_same_slot_double_booked_and_professional_overlap_detected(self):
        with self.agenda.lock:
            original_booking=self.agenda.bookings['bc']
            self.agenda.bookings['bc']=replace(original_booking,slot_id='d2')
        issues=inspect_agenda(self.agenda)['issues']
        self.assertEqual(issues['duplicate_active_slot'],1)
        self.assertEqual(issues['professional_overlap'],1)
        self.assertEqual(issues.get('resource_overlap',0),0)  # fictitious slots contain no resource IDs

    def test_blocked_slot_and_required_time_insufficiency(self):
        with self.agenda.lock:
            s=self.agenda.slots['d2']
            self.agenda.slots['d2']=replace(s,status='blocked',end=s.start + timedelta(minutes=15))
        result=inspect_agenda(self.agenda)['issues']
        self.assertEqual(result['booked_slot_now_blocked'],1)
        self.assertEqual(result['booking_slot_too_short'],1)

    def test_missing_cascade_offer_detected(self):
        self.engine.cancel('ba',now=NOW)
        with self.agenda.lock:
            self.agenda.lock.db.execute("UPDATE cascade_jobs SET offer_id='missing' WHERE clinic_id=?",('clinica',))
        self.assertEqual(inspect_agenda(self.agenda)['issues']['cascade_pending_offer_invalid'],1)

    def test_outbox_bad_lease_detected(self):
        self.engine.cancel('ba',now=NOW)
        with self.agenda.lock:
            self.agenda.lock.db.execute("UPDATE cascade_outbox SET status='leased',claim_token=NULL WHERE clinic_id=?",('clinica',))
        self.assertEqual(inspect_agenda(self.agenda)['issues']['outbox_lease_missing'],1)

    def test_isolated_to_own_clinic(self):
        other=DurableAgenda.create(self.db,'other',original())
        with self.agenda.lock:
            self.agenda.bookings['bc']=replace(self.agenda.bookings['bc'],slot_id='d2')
        self.assertEqual(inspect_agenda(other)['status'],'consistent_local_state')
        self.assertEqual(inspect_agenda(self.agenda)['status'],'attention_required')

    def test_return_contains_no_patient_identifiers_or_sensitive_details(self):
        self.engine.cancel('ba',now=NOW)
        result=inspect_agenda(self.agenda)
        rendered=json.dumps(result)
        for identifier in ('ba','bb','bc','oferta-1','d1','clinica'):
            self.assertNotIn('"'+identifier+'"',rendered)
        self.assertEqual(result['messages_sent'],0)

    def test_inspection_does_not_create_event_or_offer(self):
        before=(len(self.agenda.bookings),len(self.agenda.offers),len(self.agenda.audit))
        inspect_agenda(self.agenda)
        after=(len(self.agenda.bookings),len(self.agenda.offers),len(self.agenda.audit))
        self.assertEqual(before,after)

    def test_service_exposes_aggregate_only_to_authorized_operator(self):
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        token=access.issue('clinica',role='operator',now=NOW).secret
        operator=access.authenticate(token,now=NOW)
        svc=SchedulingService(self.db,lambda agenda,now:None)
        result=svc.execute(operator,'integrity',{},now=NOW)
        self.assertEqual(result['status'],'consistent_local_state')
        other=access.authenticate(access.issue('clinica',role='viewer',now=NOW).secret,now=NOW)
        with self.assertRaises(PermissionError):
            svc.execute(other,'integrity',{},now=NOW)
        with self.assertRaises(ValueError):
            svc.execute(operator,'integrity',{'patient':'b'},now=NOW)

if __name__=='__main__': unittest.main()

class IntegrityFailClosedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.db,'clinica',original())
        self.engine=CascadeEngine(self.agenda,refresh=lambda _:None)

    def test_corrupted_state_blocks_new_confirmation_atomically(self):
        from nexus_adaptacao.integrity import LocalIntegrityError
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        with self.agenda.lock:
            booking=self.agenda.bookings['bc']
            self.agenda.bookings['bc']=replace(booking,slot_id='d2')
        with self.assertRaises(LocalIntegrityError):
            self.engine.respond(offer.offer_id,'d1',now=NOW)
        fresh=DurableAgenda.open(self.db,'clinica')
        self.assertEqual(fresh.bookings['bb'].slot_id,'d2')
        self.assertEqual(fresh.offers[offer.offer_id].status,'pending')

    def test_broken_state_allows_decline_for_recovery(self):
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        with self.agenda.lock:
            self.agenda.bookings['bc']=replace(self.agenda.bookings['bc'],slot_id='d2')
        result=self.engine.respond(offer.offer_id,None,now=NOW)
        self.assertEqual(result.decision['status'],'declined')

class IntegrityHttpTests(unittest.TestCase):
    def test_operator_diagnostic_and_viewer_rejection_over_http(self):
        import http.client
        from threading import Thread
        from http.server import ThreadingHTTPServer
        from scheduling_server import make_handler
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            db=base/'agenda.sqlite'
            DurableAgenda.create(db,'clinica',original())
            access=AccessStore(base/'access.sqlite')
            svc=SchedulingService(db,lambda agenda,now:None)
            server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(svc,access,clock=lambda:NOW))
            worker=Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                def request(token):
                    conn=__import__('http.client',fromlist=['HTTPConnection']).HTTPConnection(
                        '127.0.0.1',server.server_port,timeout=5)
                    conn.request('POST','/api/integrity','{}',{
                        'Content-Type':'application/json','Authorization':'Bearer '+token})
                    r=conn.getresponse()
                    status=r.status
                    payload=json.loads(r.read())
                    conn.close()
                    return status,payload
                op=access.issue('clinica',role='operator',now=NOW).secret
                viewer=access.issue('clinica',role='viewer',now=NOW).secret
                self.assertEqual(request(viewer)[0],403)
                status,result=request(op)
                self.assertEqual(status,200)
                self.assertEqual(result['status'],'consistent_local_state')
                self.assertEqual(result['messages_sent'],0)
            finally:
                server.shutdown()
                server.server_close()
                worker.join()


class GuardrailDemonstrationTests(unittest.TestCase):
    def test_full_guardrail_demo_fails_closed_and_never_sends(self):
        from demo_guardrails import run
        with tempfile.TemporaryDirectory() as tmp:
            result=run(Path(tmp),NOW)
            self.assertTrue(result['confirmation_blocked_for_review'])
            self.assertTrue(result['backoff_prevented_immediate_retry'])
            self.assertFalse(result['real_patients_used'])
            self.assertEqual(result['messages_sent'],0)
