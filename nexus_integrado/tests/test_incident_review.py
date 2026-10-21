"""Incident triage regression: fictitious clinics only, no real notifications."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch
from pathlib import Path
import http.client
import json
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.incident_review import IncidentInbox
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService
from scheduling_server import make_handler
from test_cascade import NOW, original


class IncidentReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'agenda.sqlite'
        self.a=DurableAgenda.create(self.path,'clinic-a',original())
        self.b=DurableAgenda.create(self.path,'clinic-b',original())
        self.access=AccessStore(Path(self.temp.name)/'access.sqlite')
        self.admin=self.ident('clinic-a','clinic_admin')
        self.operator=self.ident('clinic-a','operator')
        self.viewer=self.ident('clinic-a','viewer')
        self.admin_b=self.ident('clinic-b','clinic_admin')
        self.service=SchedulingService(self.path,lambda a,n:None)
        self.inbox=IncidentInbox(self.path,'clinic-a')

    def ident(self,clinic,role):
        token=self.access.issue(clinic,role=role,now=NOW).secret
        return self.access.authenticate(token,now=NOW)

    def call(self,action,payload=None,identity=None):
        return self.service.execute(identity or self.admin,action,
                                    {} if payload is None else payload,now=NOW)

    def pause(self,reason='integrity_issue'):
        return self.call('safety_pause',{'reason':reason})

    def test_empty_inbox_does_not_invent_incidents(self):
        result=self.call('incident_queue')
        self.assertEqual(result['incidents'],[])
        self.assertEqual(result['active_count'],0)
        self.assertFalse(result['admin_attention_required'])
        self.assertEqual(result['doctor_notifications_sent'],0)
        self.assertTrue(result['demo_only'])

    def test_manual_pause_low_priority_no_unnecessary_alert(self):
        self.pause('manual_pause')
        info=self.call('incident_queue')
        self.assertEqual(info['active_count'],1)
        self.assertEqual(info['unacknowledged_urgent_count'],0)
        self.assertFalse(info['admin_attention_required'])
        self.assertEqual(info['incidents'][0]['next_action'],'review_manual_pause')
        self.assertEqual(info['incidents'][0]['priority'],'low')

    def test_calendar_incident_urgent_without_doctor_push(self):
        self.pause('calendar_unavailable')
        info=self.call('incident_queue')
        self.assertEqual(info['unacknowledged_urgent_count'],1)
        self.assertTrue(info['admin_attention_required'])
        self.assertFalse(info['incidents'][0]['doctor_notification_scheduled'])
        self.assertEqual(info['messages_sent'],0)

    def test_one_incident_per_pause_even_after_repeated_errors(self):
        self.pause('integrity_issue')
        self.pause('provider_conflict')
        self.pause('integrity_issue')
        info=self.call('incident_queue')
        self.assertEqual(info['active_count'],1)
        self.assertEqual(info['incidents'][0]['reason'],'integrity_issue')
        self.assertEqual(self.call('incident_audit',{'pause_sequence':1})['events'][0]['action'],'opened')

    def test_operator_can_read_but_cannot_ack(self):
        self.pause('integrity_issue')
        self.assertEqual(self.call('incident_queue',identity=self.operator)['active_count'],1)
        with self.assertRaises(PermissionError):
            self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True},self.operator)
        with self.assertRaises(PermissionError):
            self.call('incident_queue',identity=self.viewer)

    def test_clinic_isolation_even_if_sequence_is_same(self):
        self.pause('integrity_issue')
        info=self.call('incident_queue',identity=self.admin_b)
        self.assertEqual(info['active_count'],0)
        with self.assertRaises(LookupError):
            self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True},self.admin_b)
        with self.assertRaises(LookupError):
            self.call('incident_audit',{'pause_sequence':1},self.admin_b)

    def test_acknowledge_does_not_resume_scheduling(self):
        self.pause('provider_conflict')
        ticket=self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True})
        self.assertEqual(ticket['state'],'acknowledged')
        self.assertEqual(self.call('safety_status')['state'],'paused')
        with self.assertRaises(OperationsPaused):
            self.call('begin',{'patient':'d'})

    def test_acknowledgement_idempotent_no_duplicate_audit(self):
        self.pause('calendar_unavailable')
        ack={'pause_sequence':1,'review_acknowledged':True}
        first=self.call('incident_ack',ack)
        second=self.call('incident_ack',ack)
        self.assertEqual(first,second)
        self.assertEqual([e['action'] for e in self.call('incident_audit',{'pause_sequence':1})['events']],
                         ['opened','acknowledged'])
        self.assertEqual(self.call('incident_queue')['unacknowledged_urgent_count'],0)

    def test_old_incident_cannot_be_acknowledged_after_next_pause(self):
        self.pause('manual_pause')
        self.call('safety_resume',{'review_acknowledged':True})
        self.pause('integrity_issue')
        with self.assertRaises(LookupError):
            self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True})
        self.assertEqual(self.call('incident_queue')['incidents'][0]['pause_sequence'],3)

    def test_resume_closes_incident_atomically(self):
        self.pause('operator_review')
        self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True})
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('incident_queue')['active_count'],0)
        ticket=self.call('incident_queue',{'include_resolved':True})['incidents'][0]
        self.assertEqual(ticket['state'],'resolved')
        self.assertIsNotNone(ticket['resolved_at'])
        self.assertEqual([x['action'] for x in self.call('incident_audit',{'pause_sequence':1})['events']],
                         ['opened','acknowledged','resolved'])

    def test_resume_without_explicit_ack_record_still_audits_review(self):
        self.pause('manual_pause')
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('incident_queue',{'include_resolved':True})['incidents'][0]['state'],
                         'resolved')
        self.assertEqual([x['action'] for x in self.call('incident_audit',{'pause_sequence':1})['events']],
                         ['opened','resolved'])

    def test_unresolved_integrity_blocks_resume_without_losing_incident(self):
        with self.a.lock:
            self.a.bookings['bc']=replace(self.a.bookings['bc'],slot_id='nonexistent')
        self.pause('integrity_issue')
        with self.assertRaises(OperationsPaused):
            self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('incident_queue')['active_count'],1)
        self.assertEqual(self.call('incident_queue')['incidents'][0]['state'],'open')

    def test_history_survives_database_reopen(self):
        self.pause('integrity_issue')
        self.call('incident_ack',{'pause_sequence':1,'review_acknowledged':True})
        new=IncidentInbox(self.path,'clinic-a')
        self.assertEqual(new.list()['incidents'][0]['state'],'acknowledged')
        self.assertEqual(len(new.audit(pause_sequence=1)['events']),2)

    def test_legacy_paused_database_is_backfilled_once(self):
        with self.a.lock:
            db=self.a.lock.db
            db.execute('''CREATE TABLE operational_safety (
                clinic_id TEXT PRIMARY KEY, state TEXT NOT NULL,
                reason TEXT, changed_at TEXT NOT NULL, changes INTEGER NOT NULL)''')
            db.execute('''INSERT INTO operational_safety VALUES (?,?,?,?,?)''',
                       ('clinic-a','paused','calendar_unavailable',NOW.isoformat(),7))
        info=self.call('incident_queue')
        self.assertEqual(info['active_count'],1)
        self.assertEqual(info['incidents'][0]['pause_sequence'],7)
        self.assertEqual(self.call('incident_queue')['active_count'],1)
        self.call('safety_resume',{'review_acknowledged':True})
        self.assertEqual(self.call('incident_queue')['active_count'],0)

    def test_invalid_inputs_never_change_ticket(self):
        self.pause('operator_review')
        for payload in ({'pause_sequence':1,'review_acknowledged':False},
                        {'pause_sequence':True,'review_acknowledged':True},
                        {'pause_sequence':'1','review_acknowledged':True},
                        {'pause_sequence':1,'review_acknowledged':True,'comment':'patient-a'}):
            with self.subTest(payload=payload),self.assertRaises(ValueError):
                self.call('incident_ack',payload)
        for payload in ({'limit':0},{'limit':True},{'include_resolved':'yes'},
                        {'patient':'patient-a'}):
            with self.subTest(payload=payload),self.assertRaises(ValueError):
                self.call('incident_queue',payload)
        self.assertEqual(self.call('incident_queue')['incidents'][0]['state'],'open')

    def test_audit_limits_and_types(self):
        self.pause('manual_pause')
        for invalid in (0,-1,True,'1',1.0):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.call('incident_audit',{'pause_sequence':invalid})
        self.assertEqual(len(self.call('incident_audit',{'pause_sequence':1})['events']),1)

    def test_no_patient_identifiers_in_incident_tables(self):
        self.pause('integrity_issue')
        with sqlite3.connect(self.path) as db:
            for table in ('incident_reviews','incident_review_events'):
                raw=str(db.execute(f'SELECT * FROM {table}').fetchall())
                self.assertNotIn('patient',raw)
                self.assertNotIn('booking',raw)
                self.assertNotIn('d1',raw)

    def test_ticket_open_is_atomic_with_pause(self):
        with patch.object(IncidentInbox,'_opened',side_effect=RuntimeError('forced failure')):
            with self.assertRaises(RuntimeError):
                self.pause('manual_pause')
        self.assertEqual(self.call('safety_status')['state'],'running')
        self.assertEqual(self.call('incident_queue')['active_count'],0)

    def test_concurrent_ack_single_transition(self):
        self.pause('integrity_issue')
        def ack(_):
            return IncidentInbox(self.path,'clinic-a').acknowledge(pause_sequence=1,now=NOW)['state']
        with ThreadPoolExecutor(max_workers=8) as pool:
            got=list(pool.map(ack,range(16)))
        self.assertEqual(set(got),{'acknowledged'})
        self.assertEqual(len(self.call('incident_audit',{'pause_sequence':1})['events']),2)

    def test_priority_sorting_across_history(self):
        for reason in ('manual_pause','calendar_unavailable','integrity_issue'):
            self.pause(reason)
            self.call('safety_resume',{'review_acknowledged':True})
        tickets=self.call('incident_queue',{'include_resolved':True})['incidents']
        self.assertEqual([t['priority'] for t in tickets],['critical','high','low'])
        self.assertEqual(len(tickets),3)

    def test_http_routes_authenticated_and_admin_only(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(
            self.service,self.access,clock=lambda:NOW))
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join()))
        def call(action,body,who):
            token=self.access.issue(who.clinic_id,role=who.role,now=NOW).secret
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            connection.request('POST','/api/'+action,json.dumps(body),{
                'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            response=connection.getresponse()
            status=response.status
            result=json.loads(response.read())
            connection.close()
            return status,result
        self.pause('provider_conflict')
        self.assertEqual(call('incident_queue',{},self.operator)[0],200)
        self.assertEqual(call('incident_ack',{'pause_sequence':1,'review_acknowledged':True},self.operator)[0],403)
        self.assertEqual(call('incident_ack',{'pause_sequence':1,'review_acknowledged':True},self.admin)[0],200)
        self.assertEqual(call('incident_audit',{'pause_sequence':1},self.operator)[0],200)
        self.assertEqual(call('incident_queue',{},self.viewer)[0],403)

    def test_no_public_routes_for_patient_identifiers_or_note(self):
        self.pause('integrity_issue')
        response=self.call('incident_queue')
        assert 'patient_token' not in json.dumps(response)
        assert 'diagnosis' not in json.dumps(response)
        self.assertEqual(response['incidents'][0]['reason'],'integrity_issue')


if __name__=='__main__':
    unittest.main()
