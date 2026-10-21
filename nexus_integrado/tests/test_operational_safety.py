"""Safety-control regression tests; all patients, clinics and times are fictitious."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import http.client
import json
from pathlib import Path
import tempfile
from threading import Thread
from http.server import ThreadingHTTPServer
import unittest

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler
from test_cascade import NOW, original


class OperationalSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'agenda.sqlite'
        self.clinic='clinica-1'
        self.agenda=DurableAgenda.create(self.db,self.clinic,original())
        self.other=DurableAgenda.create(self.db,'clinica-2',original())
        self.access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        self.admin=self.ident(self.clinic,'clinic_admin')
        self.op=self.ident(self.clinic,'operator')
        self.viewer=self.ident(self.clinic,'viewer')
        self.other_admin=self.ident('clinica-2','clinic_admin')
        self.service=SchedulingService(self.db,lambda agenda, now: None)
        self.safety=OperationalSafety(self.db,self.clinic)

    def ident(self,clinic,role):
        token=self.access.issue(clinic,role=role,now=NOW).secret
        return self.access.authenticate(token,now=NOW)

    def call(self,action,payload=None,identity=None):
        return self.service.execute(identity or self.admin,action,{} if payload is None else payload,now=NOW)

    def test_initial_state_is_running_and_contains_no_pii(self):
        data=self.call('safety_status')
        self.assertEqual(data['state'],'running')
        self.assertEqual(data['changes'],0)
        self.assertEqual(data['external_workers_covered'],False)
        self.assertNotIn('patient_token',json.dumps(data))  # no patient fields or records

    def test_manual_pause_blocks_mutations_but_not_diagnostics(self):
        self.call('safety_pause',{'reason':'manual_pause'})
        for action, data in [('begin',{'patient':'d'}),('cascade',{}),
                             ('outbox_claim',{}),('cancel',{'booking_id':'ba'}),
                             ('retry_vacancy',{'slot_id':'d1'})]:
            with self.subTest(action=action),self.assertRaises(OperationsPaused):
                self.call(action,data)
        self.assertIn('status',self.call('integrity'))
        self.assertIn('counts',self.call('outbox_status'))
        self.assertEqual(self.call('safety_status')['state'],'paused')
        self.assertEqual(DurableAgenda.open(self.db,self.clinic).bookings['ba'].status,'confirmed')

    def test_operator_may_read_but_not_pause_or_resume(self):
        self.assertEqual(self.call('safety_status',identity=self.op)['state'],'running')
        with self.assertRaises(PermissionError):
            self.call('safety_pause',{'reason':'manual_pause'},self.op)
        with self.assertRaises(PermissionError):
            self.call('safety_resume',{'review_acknowledged':True},self.op)
        with self.assertRaises(PermissionError):
            self.call('safety_status',identity=self.viewer)

    def test_repeated_pause_preserves_initial_cause(self):
        self.call('safety_pause',{'reason':'manual_pause'})
        self.call('safety_pause',{'reason':'calendar_unavailable'})
        data=self.call('safety_status')
        self.assertEqual(data['reason'],'manual_pause')
        self.assertEqual(data['changes'],1)
        self.assertEqual(len(self.call('safety_history')['events']),1)

    def test_resume_requires_review_acknowledgement(self):
        self.call('safety_pause',{'reason':'operator_review'})
        with self.assertRaises(ValueError):
            self.call('safety_resume',{'review_acknowledged':False})
        self.assertEqual(self.call('safety_status')['state'],'paused')
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('safety_status')['state'],'running')
        self.assertEqual(self.call('safety_status')['changes'],2)

    def test_resume_rejected_while_inconsistent(self):
        with self.agenda.lock:
            self.agenda.bookings['bc']=replace(self.agenda.bookings['bc'],slot_id='d2')
        self.call('safety_pause',{'reason':'integrity_issue'})
        with self.assertRaises(OperationsPaused):
            self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('safety_status')['state'],'paused')
        with self.agenda.lock:
            self.agenda.bookings['bc']=replace(self.agenda.bookings['bc'],slot_id='d3')
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('safety_status')['state'],'running')

    def test_automatic_integrity_trip_commits_and_persists_after_reboot(self):
        with self.agenda.lock:
            self.agenda.bookings['bc']=replace(self.agenda.bookings['bc'],slot_id='d2')
        with self.assertRaises(OperationsPaused):
            self.call('begin',{'patient':'d'})
        self.assertEqual(OperationalSafety(self.db,self.clinic).status()['reason'],'integrity_issue')
        restarted=SchedulingService(self.db,lambda agenda,now:None)
        with self.assertRaises(OperationsPaused):
            restarted.execute(self.op,'cascade',{},now=NOW)

    def test_calendar_failure_stops_future_operations(self):
        def fail(_agenda,_now):
            raise CalendarReadOnlyError('fictional provider unavailable')
        service=SchedulingService(self.db,fail)
        with self.assertRaises(CalendarReadOnlyError):
            service.execute(self.op,'begin',{'patient':'d'},now=NOW)
        self.assertEqual(self.safety.status()['reason'],'calendar_unavailable')
        with self.assertRaises(OperationsPaused):
            self.call('begin',{'patient':'d'})

    def test_separate_clinic_unaffected(self):
        self.call('safety_pause',{'reason':'manual_pause'})
        self.assertEqual(self.call('safety_status',identity=self.other_admin)['state'],'running')
        self.assertEqual(self.call('integrity',identity=self.other_admin)['issues'],{})
        self.assertIn('options',self.call('begin',{'patient':'d'},self.other_admin))

    def test_no_arbitrary_text_or_patient_data_saved_in_reason(self):
        with self.assertRaises(ValueError):
            self.call('safety_pause',{'reason':'Paciente a CPF 123'})
        self.assertEqual(self.call('safety_history')['events'],[])

    def test_concurrent_pause_is_idempotent(self):
        def worker(_):
            return OperationalSafety(self.db,self.clinic).pause(reason='manual_pause',now=NOW)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(worker,range(12)))
        self.assertTrue(all(x['state']=='paused' for x in results))
        self.assertEqual(self.safety.status()['changes'],1)

    def test_direct_cascade_respects_pause(self):
        engine=CascadeEngine(self.agenda,refresh=lambda now:None)
        self.call('safety_pause',{'reason':'manual_pause'})
        with self.assertRaises(OperationsPaused):
            engine.cancel('ba',now=NOW)
        with self.assertRaises(OperationsPaused):
            engine.tick(now=NOW)
        self.assertEqual(DurableAgenda.open(self.db,self.clinic).bookings['ba'].status,'confirmed')

    def test_admin_history_contains_only_codes(self):
        self.call('safety_pause',{'reason':'operator_review'})
        self.call('safety_resume',{'review_acknowledged':True})
        history=self.call('safety_history',{'limit':1})['events']
        self.assertEqual(len(history),1)
        self.assertEqual(history[0]['reason'],'review_completed')
        self.assertEqual(history[0]['event'],'running')
        self.assertNotIn('patient_token',json.dumps(history))

    def test_rejects_unknown_or_extra_payload(self):
        with self.assertRaises(ValueError):
            self.call('safety_status',{'anything':True})
        with self.assertRaises(ValueError):
            self.call('safety_pause',{'reason':'manual_pause','comment':'x'})
        with self.assertRaises(ValueError):
            self.call('safety_history',{'limit':-1})
        with self.assertRaises(ValueError):
            self.call('safety_resume',{'review_acknowledged':'true'})

    def test_local_http_status_pause_and_resume(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(
            self.service,self.access,clock=lambda:NOW))
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join()))
        secret=self.access.issue(self.clinic,role='clinic_admin',now=NOW).secret
        viewer=self.access.issue(self.clinic,role='viewer',now=NOW).secret
        def api(action,body,token):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            conn.request('POST','/api/'+action,json.dumps(body),
                         {'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            resp=conn.getresponse(); status=resp.status; data=json.loads(resp.read());conn.close()
            return status,data
        self.assertEqual(api('safety_status',{},viewer)[0],403)
        self.assertEqual(api('safety_pause',{'reason':'manual_pause'},secret)[0],200)
        self.assertEqual(api('begin',{'patient':'d'},secret)[0],503)
        self.assertEqual(api('safety_status',{},secret)[1]['state'],'paused')
        self.assertEqual(api('safety_resume',{'review_acknowledged':True},secret)[0],200)
        self.assertEqual(api('safety_status',{},secret)[1]['state'],'running')


    def test_direct_booking_bridge_does_not_write_when_paused(self):
        from nexus_adaptacao.booking_bridge import BookingBridge
        from nexus_adaptacao.calendar_saga import CalendarSaga
        from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
        from test_booking_bridge import fixture, NOW as at
        folder=Path(self.tmp.name)
        local=folder/'booking.sqlite'
        agenda=DurableAgenda.create(local,'fictional-a',fixture())
        provider=SQLiteMockCalendar(folder/'provider.sqlite')
        saga=CalendarSaga(folder/'saga.sqlite',provider)
        bridge=BookingBridge(local,'fictional-a',saga)
        offer=agenda.create_offer('patient-a',now=at)
        safety=OperationalSafety(local,'fictional-a')
        safety.pause(reason='manual_pause',now=at)
        with self.assertRaises(OperationsPaused):
            bridge.stage(offer.offer_id,'slot10','req-x',now=at)
        self.assertEqual(provider.revision('cal-not-used'),0)
        self.assertEqual(agenda.active_count(),0)

    def test_booking_bridge_pending_operation_stays_pending_when_paused(self):
        from nexus_adaptacao.booking_bridge import BookingBridge
        from nexus_adaptacao.calendar_saga import CalendarSaga
        from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
        from test_booking_bridge import fixture, NOW as at
        folder=Path(self.tmp.name)
        local=folder/'booking.sqlite'
        agenda=DurableAgenda.create(local,'fictional-a',fixture())
        provider=SQLiteMockCalendar(folder/'provider.sqlite')
        saga=CalendarSaga(folder/'saga.sqlite',provider)
        bridge=BookingBridge(local,'fictional-a',saga)
        offer=agenda.create_offer('patient-a',now=at)
        self.assertEqual(bridge.stage(offer.offer_id,'slot10','req-x',now=at).status,'pending_external')
        OperationalSafety(local,'fictional-a').pause(reason='manual_pause',now=at)
        with self.assertRaises(OperationsPaused):
            bridge.process('req-x')
        self.assertEqual(bridge.status('req-x').status,'pending_external')

    def test_direct_advance_bridge_ignores_no_manual_pause(self):
        from nexus_adaptacao.booking_bridge import BookingBridge
        from nexus_adaptacao.advance_bridge import AdvanceBridge
        from nexus_adaptacao.calendar_saga import CalendarSaga
        from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
        from test_advance_bridge import fixture, NOW as at
        folder=Path(self.tmp.name)
        local=folder/'advance.sqlite'
        agenda=DurableAgenda.create(local,'a',fixture())
        provider=SQLiteMockCalendar(folder/'provider.sqlite')
        saga=CalendarSaga(folder/'saga.sqlite',provider)
        booking=BookingBridge(local,'a',saga)
        advance=AdvanceBridge(local,'a',saga)
        offer=agenda.create_offer('p0',now=at)
        booking.submit(offer.offer_id,'s3','orig',now=at)
        advance_offer=agenda.create_offer('p0',now=at)
        self.assertEqual(advance.stage(advance_offer.offer_id,'s0','adv',now=at).status,'pending_external')
        OperationalSafety(local,'a').pause(reason='manual_pause',now=at)
        with self.assertRaises(OperationsPaused):
            advance.process('adv')
        self.assertEqual(advance.status('adv').status,'pending_external')

    def test_direct_cancel_bridge_keeps_original_booking_when_paused(self):
        from nexus_adaptacao.booking_bridge import BookingBridge
        from nexus_adaptacao.cancel_bridge import CancelBridge
        from nexus_adaptacao.calendar_saga import CalendarSaga
        from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
        from test_cancel_bridge import fixture, NOW as at
        folder=Path(self.tmp.name)
        local=folder/'cancel.sqlite'
        agenda=DurableAgenda.create(local,'clinic',fixture())
        provider=SQLiteMockCalendar(folder/'provider.sqlite')
        saga=CalendarSaga(folder/'saga.sqlite',provider)
        booking=BookingBridge(local,'clinic',saga)
        cancel=CancelBridge(local,'clinic',saga)
        offer=agenda.create_offer('p0',now=at)
        original_booking=booking.submit(offer.offer_id,'s2','orig',now=at).booking_id
        self.assertEqual(cancel.stage(original_booking,'cancel-x',now=at).status,'pending_external')
        OperationalSafety(local,'clinic').pause(reason='manual_pause',now=at)
        with self.assertRaises(OperationsPaused):
            cancel.process('cancel-x')
        self.assertEqual(cancel.status('cancel-x').status,'pending_external')
        self.assertEqual(DurableAgenda.open(local,'clinic').bookings[original_booking].status,'pending_cancel')


if __name__=='__main__':
    unittest.main()
