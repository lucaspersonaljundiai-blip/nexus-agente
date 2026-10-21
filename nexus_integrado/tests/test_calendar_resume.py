"""Calendar-linked resumption must be a *new* full read, not a button bypass.

All IDs, people and events are synthetic; no Google / WhatsApp calls.
"""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope, make_scheduling_refresh
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.incident_review import IncidentInbox
from nexus_adaptacao.rules import Appointment
from test_google_gate import NOW, BASE, S1, S2, agenda, fake_snapshot, blocker
from test_google_flow import scenario, NOW as SP_NOW


class CalendarResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'agenda.sqlite'
        self.clinic='calendar-alpha'
        self.saved = DurableAgenda.create(self.path,self.clinic,agenda())
        self.identity = SimpleNamespace(role='clinic_admin',clinic_id=self.clinic)
        self.operator = SimpleNamespace(role='operator',clinic_id=self.clinic)
        self.data = {S1:fake_snapshot(S1), S2:fake_snapshot(S2)}
        self.calls=[]
        self.service=self.make_service()
        self.safety=OperationalSafety(self.path,self.clinic)

    def reader(self,scope,now):
        self.calls.append(scope)
        result=self.data[scope]
        if isinstance(result,Exception): raise result
        return result

    def make_service(self):
        return SchedulingService(self.path,make_scheduling_refresh([S1,S2],self.reader))

    def call(self,action,payload=None,service=None,user=None):
        return (service or self.service).execute(user or self.identity,action,
                payload if payload is not None else {},now=NOW)

    def pause(self,reason='calendar_unavailable'):
        self.call('safety_pause',{'reason':reason})

    def resume(self,service=None):
        return self.call('safety_resume',{'review_acknowledged':True},service)

    def test_01_persistent_registration_without_google_call(self):
        state=self.call('safety_status')
        self.assertEqual(state['state'],'running')
        self.assertTrue(state['calendar_revalidation_required'])
        self.assertEqual(self.calls,[])
        self.assertTrue(self.safety.status()['calendar_revalidation_required'])

    def test_02_success_reads_all_scopes_only_after_pause(self):
        self.call('safety_status')
        self.pause()
        self.assertEqual(self.calls,[])
        result=self.resume()
        self.assertEqual(result['state'],'running')
        self.assertEqual(self.calls,[S1,S2])
        self.assertEqual(self.safety.history()[0]['event'],'running')

    def test_03_restarted_service_without_google_cannot_bypass(self):
        self.pause()
        unsafe=SchedulingService(self.path,lambda *_: None)
        with self.assertRaises(OperationsPaused):self.resume(unsafe)
        self.assertEqual(self.safety.status()['state'],'paused')
        self.assertEqual(self.calls,[])
        self.assertEqual(self.resume()['state'],'running')

    def test_04_direct_safety_resume_requires_typed_reader(self):
        self.pause()
        with self.assertRaises(OperationsPaused):
            self.safety.resume(now=NOW,review_acknowledged=True)
        with self.assertRaises(OperationsPaused):
            self.safety.resume(now=NOW,review_acknowledged=True,
                               calendar_refresh=lambda *_:object())
        self.assertEqual(self.safety.status()['changes'],1)

    def test_05_failed_transport_preserves_pause_and_redacts_secrets(self):
        self.pause()
        self.data[S2]=RuntimeError('FAKE_SECRET_TOKEN for patient-abc')
        with self.assertRaises(OperationsPaused) as cm:self.resume()
        self.assertNotIn('FAKE_SECRET',str(cm.exception))
        self.assertNotIn('patient-abc',str(cm.exception))
        self.assertEqual(self.safety.status()['state'],'paused')
        self.assertEqual(self.safety.history()[0]['event'],'paused')

    def test_06_stale_second_snapshot_rolls_back_entire_round(self):
        self.pause()
        self.data[S1]=fake_snapshot(S1,blocks=[blocker(S1,'changed')])
        self.data[S2]=fake_snapshot(S2,fetched_at=NOW-timedelta(minutes=9))
        with self.assertRaises(OperationsPaused):self.resume()
        with DurableAgenda.open(self.path,self.clinic).lock as lock:
            self.assertFalse(lock.agenda.external_blockers)
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_07_partial_coverage_rejected(self):
        self.pause()
        self.data[S2]=fake_snapshot(S2,end=BASE-timedelta(minutes=1))
        with self.assertRaises(OperationsPaused):self.resume()
        self.assertEqual(self.calls,[S1,S2])
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_08_wrong_calendar_scope_rejected(self):
        self.pause()
        self.data[S2]=replace(fake_snapshot(S2),calendar_id='wrong-calendar')
        with self.assertRaises(OperationsPaused):self.resume()
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_09_current_google_blockers_persist_only_on_success(self):
        self.pause()
        self.data[S1]=fake_snapshot(S1,blocks=[blocker(S1,'busy')])
        self.assertEqual(self.resume()['state'],'running')
        a=DurableAgenda.open(self.path,self.clinic)
        with a.lock:self.assertEqual(set(a.external_blockers),{'google:busy'})

    def test_10_unrelated_manual_blocker_preserved(self):
        manual=Appointment('ics:manual','fakepatient','p1','u1',
                           BASE+timedelta(hours=4),BASE+timedelta(hours=5))
        with self.saved.lock:
            self.saved.replace_external_blockers([manual],now=NOW)
        self.pause('manual_pause')
        self.data[S2]=fake_snapshot(S2,blocks=[blocker(S2,'new')])
        self.resume()
        a=DurableAgenda.open(self.path,self.clinic)
        with a.lock:self.assertEqual(set(a.external_blockers),{'ics:manual','google:new'})

    def test_11_preexisting_google_snapshot_does_not_count_as_resume_read(self):
        self.call('safety_status')
        self.service.refresh(self.saved,NOW)
        self.calls.clear()
        self.pause()
        self.data[S2]=RuntimeError('simulated offline')
        with self.assertRaises(OperationsPaused):self.resume()
        self.assertEqual(self.calls,[S1,S2])
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_12_review_acknowledgement_is_mandatory_before_reading(self):
        self.pause()
        with self.assertRaises(ValueError):
            self.call('safety_resume',{'review_acknowledged':False})
        self.assertEqual(self.calls,[])
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_13_operator_cannot_resume_or_read_calendars(self):
        self.pause()
        with self.assertRaises(PermissionError):
            self.call('safety_resume',{'review_acknowledged':True},user=self.operator)
        self.assertEqual(self.calls,[])

    def test_14_second_resume_idempotent_no_duplicate_read(self):
        self.pause()
        self.resume()
        first=list(self.calls)
        self.resume()
        self.assertEqual(self.calls,first)
        self.assertEqual(self.safety.status()['changes'],2)
        self.assertEqual([x['event'] for x in self.safety.history()],["running","paused"])

    def test_15_one_incident_ticket_closed_on_success(self):
        self.pause()
        self.assertEqual(IncidentInbox(self.path,self.clinic).list()['incidents'][0]['state'],'open')
        self.resume()
        inc=IncidentInbox(self.path,self.clinic).list(include_resolved=True)['incidents']
        self.assertEqual(len(inc),1)
        self.assertEqual(inc[0]['state'],'resolved')

    def test_16_failed_revalidation_keeps_incident_open(self):
        self.pause()
        self.data[S2]=RuntimeError('broken')
        with self.assertRaises(OperationsPaused):self.resume()
        inc=IncidentInbox(self.path,self.clinic).list()['incidents']
        self.assertEqual(len(inc),1)
        self.assertEqual(inc[0]['state'],'open')

    def test_17_isolated_clinic_without_google_flag_can_resume_locally(self):
        second='offline-beta'
        DurableAgenda.create(self.path,second,agenda())
        local=OperationalSafety(self.path,second)
        local.pause(reason='manual_pause',now=NOW)
        self.assertEqual(local.resume(now=NOW,review_acknowledged=True)['state'],'running')
        self.assertFalse(local.status()['calendar_revalidation_required'])
        self.assertEqual(self.calls,[])

    def test_18_external_collision_keeps_old_booking_and_pause(self):
        clinic='collision'
        local=DurableAgenda.create(self.path,clinic,scenario([]))
        scope=CalendarScope('collision@group.calendar.google.com','p','u')
        slot=local.slots['original']
        overlap=Appointment('google:collision','fake','p','u',slot.start,slot.end)
        def reader(scope,now):
            return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,
                    scope.unit_id,SP_NOW-timedelta(days=1),SP_NOW+timedelta(days=45),
                    SP_NOW,(overlap,),'fakefp')
        service=SchedulingService(self.path,make_scheduling_refresh([scope],reader))
        admin=SimpleNamespace(role='clinic_admin',clinic_id=clinic)
        service.execute(admin,'safety_pause',{'reason':'provider_conflict'},now=SP_NOW)
        with self.assertRaises(OperationsPaused):
            service.execute(admin,'safety_resume',{'review_acknowledged':True},now=SP_NOW)
        local=DurableAgenda.open(self.path,clinic)
        with local.lock:
            self.assertEqual(local.bookings['reserva'].slot_id,'original')
            self.assertEqual(local.external_blockers,{})
        self.assertEqual(OperationalSafety(self.path,clinic).status()['state'],'paused')

    def test_19_concurrent_admin_resume_only_one_revalidation(self):
        self.pause()
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda _:self.resume(),range(3)))
        self.assertTrue(all(r['state']=='running' for r in results))
        self.assertEqual(self.calls,[S1,S2])
        self.assertEqual(self.safety.status()['changes'],2)

    def test_20_returns_only_operational_metadata_no_patient_record(self):
        self.pause()
        response=self.resume()
        self.assertNotIn('patient',json.dumps(response))
        self.assertNotIn('calendar_id',json.dumps(response))
        self.assertTrue(response['calendar_revalidation_required'])


    def test_21_recent_but_pre_pause_snapshot_rejected(self):
        self.pause()
        self.data[S1]=fake_snapshot(S1,fetched_at=NOW-timedelta(seconds=10))
        with self.assertRaises(OperationsPaused):self.resume()
        self.assertEqual(self.safety.status()['state'],'paused')
        self.assertEqual(self.calls,[S1])

    def test_22_legacy_google_blocker_without_policy_requires_recheck(self):
        import sqlite3
        older='prior-installation'
        saved=DurableAgenda.create(self.path,older,agenda())
        with saved.lock:
            saved.replace_external_blockers([blocker(S1,'old')],now=NOW)
        old=OperationalSafety(self.path,older)
        old.pause(reason='manual_pause',now=NOW)
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM operational_calendar_policy WHERE clinic_id=?',(older,))
        with self.assertRaises(OperationsPaused):
            old.resume(now=NOW,review_acknowledged=True)
        self.assertEqual(old.status()['state'],'paused')
        # A tipada pode revalidar também este banco antigo.
        connected=SchedulingService(self.path,make_scheduling_refresh([S1,S2],self.reader))
        identity=SimpleNamespace(role='clinic_admin',clinic_id=older)
        result=connected.execute(identity,'safety_resume',{'review_acknowledged':True},now=NOW)
        self.assertEqual(result['state'],'running')
        self.assertEqual(self.calls,[S1,S2])


if __name__=='__main__':unittest.main()
