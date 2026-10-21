"""Admin-only read-only dispute triage for NEXUS' local mock pilot.

All records here are fictional. The queue never writes provider events, releases
holds, resolves disputes, or exposes patient identifiers, timestamps or messages.
"""
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.operational_safety import OperationalSafety
from nexus_adaptacao.scheduling_service import SchedulingService
from test_booking_bridge import fixture, NOW


class ReadOnlyReconciliationQueueTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        self.path=base/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.path,'clinic-a',fixture())
        DurableAgenda.create(self.path,'clinic-b',fixture())
        self.mock=SQLiteMockCalendar(base/'provider.sqlite')
        self.saga=CalendarSaga(base/'saga.sqlite',self.mock)
        self.bridge=BookingBridge(self.path,'clinic-a',self.saga)
        self.safety=OperationalSafety(self.path,'clinic-a')
        self.auth=AccessStore(base/'auth.sqlite')
        self.service=SchedulingService(self.path,lambda agenda,now:None,
                                       confirmation_bridge=self.bridge)
        self.admin=self._login('clinic-a','clinic_admin')
        self.operator=self._login('clinic-a','operator')
        self.other=self._login('clinic-b','clinic_admin')

    def _login(self,clinic,role):
        secret=self.auth.issue(clinic,role=role,now=NOW).secret
        return self.auth.authenticate(secret,now=NOW)

    def _call(self,payload=None,identity=None):
        return self.service.execute(identity or self.admin,'safety_review_queue',
                                    {} if payload is None else payload,now=NOW)

    def _review_booking(self,request='patient-private-rq'):
        offer=self.agenda.create_offer('patient-a',now=NOW)
        self.bridge.stage(offer.offer_id,'slot10',request,now=NOW)
        self.bridge._set_review(request,'REASON_MAY_CONTAIN_PRIVATE_TEXT')
        return request,offer.offer_id

    def _insert_fake_review_tables(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS advance_bridge (clinic_id TEXT,request_id TEXT,status TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS cancel_bridge (clinic_id TEXT,request_id TEXT,status TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS cascade_outbox (clinic_id TEXT,offer_id TEXT,status TEXT)')
            db.execute('INSERT INTO advance_bridge VALUES (?,?,?)',
                       ('clinic-a','adv-secret','review_required'))
            db.execute('INSERT INTO cancel_bridge VALUES (?,?,?)',
                       ('clinic-a','cancel-secret','review_required'))
            db.execute('INSERT INTO cascade_outbox VALUES (?,?,?)',
                       ('clinic-a','message-secret','review_required'))

    def test_01_empty_queue_is_read_only(self):
        before=self.safety.status()
        result=self._call()
        self.assertEqual(result['count'],0)
        self.assertEqual(result['cases'],[])
        self.assertFalse(result['more_cases'])
        self.assertTrue(result['review_only'])
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(self.safety.status(),before)

    def test_02_reviewed_booking_has_only_opaque_case_ref(self):
        rq,offer=self._review_booking()
        result=self._call()
        self.assertEqual(result['count'],1)
        row=result['cases'][0]
        self.assertEqual(row['kind'],'booking')
        self.assertRegex(row['case_ref'],r'^nexus-case-[a-f0-9]{24}$')
        self.assertEqual(row['next_action'],'verify_external_create_and_local_hold')
        self.assertFalse(row['automatic_retry_allowed'])
        self.assertFalse(row['automatic_slot_release_allowed'])
        self.assertFalse(row['external_outcome_verified'])
        encoded=json.dumps(result)
        for secret in (rq,offer,'patient-a','slot10','REASON_MAY_CONTAIN_PRIVATE_TEXT'):
            self.assertNotIn(secret,encoded)

    def test_03_repeated_reads_stable_across_restart(self):
        self._review_booking()
        before=self._call()
        after=OperationalSafety(self.path,'clinic-a').review_queue()
        self.assertEqual(before,after)
        self.assertEqual(self.bridge.status('patient-private-rq').status,'review_required')
        self.assertTrue(DurableAgenda.open(self.path,'clinic-a').internal_holds)
        self.assertEqual(self.saga.summary('clinic-a'),{})

    def test_04_other_clinic_does_not_see_reviews(self):
        self._review_booking()
        result=self._call(identity=self.other)
        self.assertEqual(result['count'],0)
        self.assertFalse(result['cases'])
        self.assertEqual(self._call()['count'],1)

    def test_05_operator_without_admin_role_is_rejected(self):
        self._review_booking()
        with self.assertRaises(PermissionError):
            self._call(identity=self.operator)

    def test_06_extra_fields_or_wrong_limit_are_rejected(self):
        for payload in ({'patient':'patient-a'},{'limit':True},
                        {'limit':0},{'limit':101},{'limit':'20'},
                        {'limit':None},{'limit':1,'clinic_id':'clinic-b'}):
            with self.subTest(payload=payload),self.assertRaises(ValueError):
                self._call(payload)

    def test_07_all_four_dispute_types_show_without_identifiers(self):
        self._review_booking()
        self._insert_fake_review_tables()
        result=self._call()
        self.assertEqual(result['count'],4)
        self.assertEqual({c['kind'] for c in result['cases']},
                         {'booking','advancement','cancellation','message_handoff'})
        self.assertEqual(len({c['case_ref'] for c in result['cases']}),4)
        self.assertTrue(all(not c['external_outcome_verified']
                            for c in result['cases']))
        secret=json.dumps(result)
        for value in ('adv-secret','cancel-secret','message-secret',
                      'patient-private-rq','patient-a'):
            self.assertNotIn(value,secret)

    def test_08_in_progress_and_confirmed_are_not_disputes(self):
        offer=self.agenda.create_offer('patient-a',now=NOW)
        self.bridge.stage(offer.offer_id,'slot10','pending-rq',now=NOW)
        self.assertEqual(self._call()['count'],0)
        self.assertEqual(self.bridge.process('pending-rq').status,'confirmed')
        self.assertEqual(self._call()['count'],0)

    def test_09_limit_and_total_are_safe_for_large_queue(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE cascade_outbox (clinic_id TEXT,offer_id TEXT,status TEXT)')
            db.executemany('INSERT INTO cascade_outbox VALUES (?,?,?)',
                [('clinic-a',f'private-rq-{i:04}','review_required') for i in range(120)])
        limited=self._call({'limit':7})
        self.assertEqual(limited['count'],120)
        self.assertEqual(len(limited['cases']),7)
        self.assertTrue(limited['more_cases'])
        full=self._call({'limit':100})
        self.assertEqual(full['count'],120)
        self.assertEqual(len(full['cases']),100)
        self.assertEqual(len({c['case_ref'] for c in full['cases']}),100)

    def test_10_different_clinic_same_identifier_yields_separate_case(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE cascade_outbox (clinic_id TEXT,offer_id TEXT,status TEXT)')
            db.executemany('INSERT INTO cascade_outbox VALUES (?,?,?)',[
                ('clinic-a','same-offer','review_required'),
                ('clinic-b','same-offer','review_required')])
        a=self._call()
        b=self._call(identity=self.other)
        self.assertEqual(a['count'],1)
        self.assertEqual(b['count'],1)
        self.assertNotEqual(a['cases'][0]['case_ref'],b['cases'][0]['case_ref'])

    def test_11_status_queries_work_while_clinic_is_paused(self):
        self._review_booking()
        self.safety.pause(reason='manual_pause',now=NOW)
        self.assertEqual(self._call()['count'],1)
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_12_queue_never_resolves_review_or_changes_provider_revision(self):
        rq,_=self._review_booking()
        for _ in range(4):
            self._call()
        self.assertEqual(self.bridge.status(rq).status,'review_required')
        self.assertEqual(self.saga.summary('clinic-a'),{})
        self.assertEqual(self.mock.revision('cal-nothing'),0)
        self.assertEqual(len(DurableAgenda.open(self.path,'clinic-a').internal_holds),1)

    def test_13_malformed_private_identifier_is_omitted_but_counted(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE cascade_outbox (clinic_id TEXT,offer_id TEXT,status TEXT)')
            db.execute('INSERT INTO cascade_outbox VALUES (?,?,?)',
                       ('clinic-a',None,'review_required'))
        result=self._call()
        self.assertEqual(result['count'],1)
        self.assertEqual(result['cases'],[])
        self.assertTrue(result['more_cases'])


    def _evidence(self,reference,identity=None):
        return self.service.execute(identity or self.admin,
            'safety_review_evidence',{'case_ref':reference},now=NOW)

    def _booking_ref(self):
        request,_=self._review_booking()
        return request,self._call()['cases'][0]['case_ref']

    def _saga_command(self,request):
        with sqlite3.connect(self.path) as db:
            raw=db.execute('''SELECT command_json FROM booking_bridge
                WHERE clinic_id=? AND request_id=?''',
                ('clinic-a',request)).fetchone()[0]
        return self.saga._deserialize(raw)

    def test_14_booking_evidence_is_conservative_without_saga_intent(self):
        request,ref=self._booking_ref()
        result=self._evidence(ref)
        self.assertEqual(result['case_ref'],ref)
        self.assertEqual(result['kind'],'booking')
        self.assertTrue(result['local_protection_intact'])
        self.assertEqual(result['mock_journal_status'],'absent')
        self.assertFalse(result['mock_receipt_recorded'])
        self.assertFalse(result['external_outcome_verified'])
        self.assertTrue(result['independent_external_verification_required'])
        self.assertFalse(result['automatic_confirmation_allowed'])
        self.assertFalse(result['automatic_retry_allowed'])
        self.assertFalse(result['automatic_slot_release_allowed'])
        self.assertEqual(self.bridge.status(request).status,'review_required')

    def test_15_no_identifying_data_even_if_review_reason_contains_pii(self):
        request,ref=self._booking_ref()
        data=json.dumps(self._evidence(ref))
        for secret in ('patient-a','slot10',request,'REASON_MAY_CONTAIN_PRIVATE_TEXT',
                       'clinic-a','2026-', 'offer-'):
            self.assertNotIn(secret,data)

    def test_16_evidence_is_repeatable_without_writes(self):
        request,ref=self._booking_ref()
        before=self.bridge.status(request)
        a=self._evidence(ref)
        b=self._evidence(ref)
        self.assertEqual(a,b)
        self.assertEqual(self.bridge.status(request),before)
        self.assertEqual(self.saga.summary('clinic-a'),{})
        self.assertEqual(self.mock.revision('unused-provider'),0)
        self.assertEqual(len(DurableAgenda.open(self.path,'clinic-a').internal_holds),1)

    def test_17_mock_pending_intent_does_not_prove_external_write(self):
        request,ref=self._booking_ref()
        cmd=self._saga_command(request)
        self.saga.prepare(cmd)
        result=self._evidence(ref)
        self.assertEqual(result['mock_journal_status'],'pending')
        self.assertFalse(result['mock_receipt_recorded'])
        self.assertFalse(result['external_outcome_verified'])
        self.assertEqual(self.mock.revision(cmd.calendar_id),0)

    def test_18_mock_committed_intent_still_requires_independent_check(self):
        request,ref=self._booking_ref()
        cmd=self._saga_command(request)
        self.assertEqual(self.saga.submit(cmd).status,'committed')
        original_revision=self.mock.revision(cmd.calendar_id)
        result=self._evidence(ref)
        self.assertEqual(result['mock_journal_status'],'committed')
        self.assertTrue(result['mock_receipt_recorded'])
        self.assertTrue(result['local_protection_intact'])
        self.assertFalse(result['external_outcome_verified'])
        self.assertFalse(result['automatic_confirmation_allowed'])
        self.assertEqual(self.mock.revision(cmd.calendar_id),original_revision)
        self.assertEqual(self.bridge.status(request).status,'review_required')

    def test_19_deleted_hold_is_detected_but_never_restored_by_read(self):
        request,ref=self._booking_ref()
        agenda=DurableAgenda.open(self.path,'clinic-a')
        with agenda.lock:
            agenda.internal_holds.clear()
        evidence=self._evidence(ref)
        self.assertFalse(evidence['local_protection_intact'])
        self.assertFalse(DurableAgenda.open(self.path,'clinic-a').internal_holds)
        self.assertEqual(self.bridge.status(request).status,'review_required')

    def test_20_other_clinic_cannot_read_case_reference(self):
        _,ref=self._booking_ref()
        with self.assertRaises(LookupError):
            self._evidence(ref,identity=self.other)
        self.assertEqual(self._evidence(ref)['kind'],'booking')

    def test_21_operator_cannot_read_admin_evidence(self):
        _,ref=self._booking_ref()
        with self.assertRaises(PermissionError):
            self._evidence(ref,identity=self.operator)

    def test_22_malformed_or_cross_tenant_probes_are_rejected(self):
        for ref in (None,'','patient-private-rq','nexus-case-123',
                    'nexus-case-'+'X'*24, 'nexus-case-'+'0'*25,
                    1, [], {}, True):
            with self.subTest(ref=ref),self.assertRaises(ValueError):
                self._evidence(ref)
        with self.assertRaises(LookupError):
            self._evidence('nexus-case-'+'0'*24)
        with self.assertRaises(ValueError):
            self.service.execute(self.admin,'safety_review_evidence',
                                 {'case_ref':'nexus-case-'+'0'*24,
                                  'patient':'patient-a'},now=NOW)

    def test_23_resolved_case_reference_cannot_be_replayed(self):
        request,ref=self._booking_ref()
        with sqlite3.connect(self.path) as db:
            db.execute('''UPDATE booking_bridge SET status='confirmed'
                WHERE clinic_id=? AND request_id=?''',('clinic-a',request))
        with self.assertRaises(LookupError):
            self._evidence(ref)
        self.assertEqual(self._call()['cases'],[])

    def test_24_message_handoff_evidence_is_not_delivery_receipt(self):
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE cascade_outbox (
                clinic_id TEXT,offer_id TEXT,status TEXT,
                claim_token TEXT,lease_until TEXT)''')
            db.execute('''INSERT INTO cascade_outbox VALUES (?,?,?,?,?)''',
                       ('clinic-a','private-offer','review_required',None,None))
        ref=self._call()['cases'][0]['case_ref']
        e=self._evidence(ref)
        self.assertEqual(e['kind'],'message_handoff')
        self.assertTrue(e['local_protection_intact'])
        self.assertEqual(e['mock_journal_status'],'not_configured')
        self.assertFalse(e['external_outcome_verified'])
        self.assertFalse(e['automatic_retry_allowed'])
        self.assertNotIn('private-offer',json.dumps(e))

    def test_25_unreleased_message_claim_is_reported_not_touched(self):
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE cascade_outbox (
                clinic_id TEXT,offer_id TEXT,status TEXT,
                claim_token TEXT,lease_until TEXT)''')
            db.execute('''INSERT INTO cascade_outbox VALUES (?,?,?,?,?)''',
                       ('clinic-a','private-offer','review_required','stale-token','past'))
        ref=self._call()['cases'][0]['case_ref']
        self.assertFalse(self._evidence(ref)['local_protection_intact'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('''SELECT claim_token,lease_until
                FROM cascade_outbox''').fetchone(),('stale-token','past'))

    def test_26_all_four_kinds_have_only_manual_actions(self):
        self._review_booking()
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE advance_bridge (
                clinic_id TEXT,request_id TEXT,offer_id TEXT,booking_id TEXT,
                patient_token TEXT,from_slot TEXT,to_slot TEXT,status TEXT)''')
            db.execute('''CREATE TABLE cancel_bridge (
                clinic_id TEXT,request_id TEXT,booking_id TEXT,patient_token TEXT,
                slot_id TEXT,status TEXT)''')
            db.execute('''CREATE TABLE cascade_outbox (
                clinic_id TEXT,offer_id TEXT,status TEXT,
                claim_token TEXT,lease_until TEXT)''')
            db.execute('INSERT INTO advance_bridge VALUES (?,?,?,?,?,?,?,?)',
                ('clinic-a','advance1','offer1','book1','patient-a','slot10','slot11',
                 'review_required'))
            db.execute('INSERT INTO cancel_bridge VALUES (?,?,?,?,?,?)',
                ('clinic-a','cancel1','book1','patient-a','slot10','review_required'))
            db.execute('INSERT INTO cascade_outbox VALUES (?,?,?,?,?)',
                ('clinic-a','msg1','review_required',None,None))
        refs=[x['case_ref'] for x in self._call()['cases']]
        self.assertEqual(len(refs),4)
        details=[self._evidence(ref) for ref in refs]
        self.assertEqual({x['kind'] for x in details},
            {'booking','advancement','cancellation','message_handoff'})
        self.assertTrue(all(not d['external_outcome_verified'] for d in details))
        self.assertTrue(all(not d['automatic_slot_release_allowed'] for d in details))
        self.assertTrue(all(d['review_only'] for d in details))
        self.assertTrue(all(d['manual_next_action'] for d in details))

    def test_27_evidence_read_remains_available_during_pause(self):
        _,ref=self._booking_ref()
        self.safety.pause(reason='manual_pause',now=NOW)
        e=self._evidence(ref)
        self.assertEqual(e['kind'],'booking')
        self.assertTrue(e['review_only'])
        self.assertEqual(self.safety.status()['state'],'paused')

    def test_28_case_reference_is_stable_across_restart(self):
        request,ref=self._booking_ref()
        reopened=OperationalSafety(self.path,'clinic-a')
        e=reopened.review_evidence(ref,mock_saga=self.saga)
        self.assertEqual(e,self._evidence(ref))
        self.assertEqual(self.bridge.status(request).status,'review_required')



if __name__=='__main__':
    unittest.main()
