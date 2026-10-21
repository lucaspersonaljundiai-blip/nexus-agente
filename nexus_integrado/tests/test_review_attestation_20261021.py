"""Operator-attested checks are NOT real Google/Meta verification.

All fixtures are synthetic; no network, sending, patient or external booking.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.review_attestation import ReviewAttestationLedger
from nexus_adaptacao.scheduling_service import SchedulingService
from test_booking_bridge import fixture, NOW

PROOF_A='a'*64
PROOF_B='b'*64
_ABSENT=object()


class ReviewAttestationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        self.db=base/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.db,'clinic-a',fixture())
        DurableAgenda.create(self.db,'clinic-b',fixture())
        self.provider=SQLiteMockCalendar(base/'mock-calendar.sqlite')
        self.saga=CalendarSaga(base/'saga.sqlite',self.provider)
        self.bridge=BookingBridge(self.db,'clinic-a',self.saga)
        self.service=SchedulingService(self.db,lambda agenda,now:None,
                                       confirmation_bridge=self.bridge)
        auth=AccessStore(base/'auth.sqlite')
        self.admin=auth.authenticate(
            auth.issue('clinic-a',role='clinic_admin',now=NOW).secret,now=NOW)
        self.other=auth.authenticate(
            auth.issue('clinic-b',role='clinic_admin',now=NOW).secret,now=NOW)
        self.operator=auth.authenticate(
            auth.issue('clinic-a',role='operator',now=NOW).secret,now=NOW)
        offer=self.agenda.create_offer('patient-a',now=NOW)
        self.bridge.stage(offer.offer_id,'slot10','private-request-a',now=NOW)
        self.bridge._set_review('private-request-a','REVIEW_MAY_CONTAIN_PRIVATE_DATA')
        self.case_ref=OperationalSafety(self.db,'clinic-a').review_queue()['cases'][0]['case_ref']

    def call(self,action,body,identity=None):
        return self.service.execute(identity or self.admin,action,body,now=NOW)

    def status(self,ref=None,identity=None):
        return self.call('safety_review_checklist',
                         {'case_ref':ref or self.case_ref},identity)

    def record(self,code,proof=None,ack=True,ref=_ABSENT,identity=None):
        data={'case_ref':self.case_ref if ref is _ABSENT else ref,'check_code':code,
              'review_acknowledged':ack}
        if proof is not None:
            data['evidence_sha256']=proof
        return self.call('safety_record_review_check',data,identity)

    def count_db(self,clinic='clinic-a'):
        with sqlite3.connect(self.db) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_evidence_attestations'").fetchone():
                return 0
            return db.execute('''SELECT COUNT(*) FROM review_evidence_attestations
                                 WHERE clinic_id=?''',(clinic,)).fetchone()[0]

    def test_01_unchecked_booking_is_not_complete(self):
        s=self.status()
        self.assertEqual(s['recorded_checks'],[])
        self.assertEqual(len(s['missing_checks']),3)
        self.assertFalse(s['checklist_recorded_complete'])
        self.assertTrue(s['requires_independent_manual_reconciliation'])
        self.assertFalse(s['external_outcome_verified'])
        self.assertFalse(s['dispute_resolved'])

    def test_02_local_check_does_not_mark_provider_verified(self):
        s=self.record('local_hold_inspected')
        self.assertEqual(s['recorded_checks'],['local_hold_inspected'])
        self.assertEqual(len(s['missing_checks']),2)
        self.assertFalse(s['automatic_slot_release_allowed'])
        self.assertFalse(s['provider_evidence_verified_by_nexus'])

    def test_03_review_acknowledged_must_be_literal_true(self):
        for ack in (None,False,0,1,'true',[],{}):
            with self.subTest(ack=ack), self.assertRaises(ValueError):
                self.record('local_hold_inspected',ack=ack)
        self.assertEqual(self.count_db(),0)

    def test_04_external_proof_digest_is_mandatory(self):
        with self.assertRaises(ValueError):
            self.record('independent_calendar_evidence_recorded')
        self.assertEqual(self.count_db(),0)

    def test_05_external_digest_format_is_strict(self):
        for bad in ('b'*63,'A'*64,'not-a-digest','patient-identity',
                    '0'*65,1,False,[],{}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.record('independent_calendar_evidence_recorded',proof=bad)
        self.assertEqual(self.count_db(),0)

    def test_06_local_check_does_not_accept_arbitrary_proof(self):
        with self.assertRaises(ValueError):
            self.record('local_hold_inspected',proof=PROOF_A)
        self.assertEqual(self.count_db(),0)

    def test_07_complete_attestations_never_resolve_the_case(self):
        self.record('local_hold_inspected')
        self.record('mock_journal_inspected')
        result=self.record('independent_calendar_evidence_recorded',proof=PROOF_A)
        self.assertTrue(result['checklist_recorded_complete'])
        self.assertFalse(result['external_outcome_verified'])
        self.assertFalse(result['provider_evidence_verified_by_nexus'])
        self.assertFalse(result['automatic_confirmation_allowed'])
        self.assertFalse(result['automatic_retry_allowed'])
        self.assertFalse(result['automatic_slot_release_allowed'])
        self.assertFalse(result['dispute_resolved'])
        self.assertEqual(self.bridge.status('private-request-a').status,'review_required')
        self.assertEqual(len(DurableAgenda.open(self.db,'clinic-a').internal_holds),1)
        safety=OperationalSafety(self.db,'clinic-a')
        safety.pause(reason='manual_pause',now=NOW)
        with self.assertRaises(OperationsPaused):
            safety.resume(now=NOW,review_acknowledged=True)
        self.assertEqual(safety.status()['state'],'paused')

    def test_08_repeated_same_check_is_idempotent_and_immutable(self):
        a=self.record('independent_calendar_evidence_recorded',proof=PROOF_A)
        b=self.record('independent_calendar_evidence_recorded',proof=PROOF_A)
        self.assertEqual(a,b)
        self.assertEqual(self.count_db(),1)
        with sqlite3.connect(self.db) as db:
            row=db.execute('''SELECT evidence_sha256,actor_digest,recorded_at
               FROM review_evidence_attestations''').fetchone()
        self.assertEqual(row[0],PROOF_A)
        self.assertEqual(len(row[1]),64)
        self.assertEqual(row[2],NOW.isoformat())

    def test_09_conflicting_proof_cannot_override_existing_entry(self):
        self.record('independent_calendar_evidence_recorded',proof=PROOF_A)
        with self.assertRaises(ValueError):
            self.record('independent_calendar_evidence_recorded',proof=PROOF_B)
        self.assertEqual(self.count_db(),1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('''SELECT evidence_sha256
               FROM review_evidence_attestations''').fetchone()[0],PROOF_A)

    def test_10_actor_credentials_are_not_stored_in_clear_text(self):
        self.record('local_hold_inspected')
        with sqlite3.connect(self.db) as db:
            row=db.execute('''SELECT actor_digest FROM review_evidence_attestations''').fetchone()
        self.assertNotEqual(row[0],self.admin.credential_id)
        self.assertNotIn(self.admin.credential_id,json.dumps(self.status()))
        self.assertNotIn('patient-a',json.dumps(self.status()))
        self.assertNotIn('private-request-a',json.dumps(self.status()))

    def test_11_operator_cannot_record_or_read(self):
        with self.assertRaises(PermissionError):
            self.record('local_hold_inspected',identity=self.operator)
        with self.assertRaises(PermissionError):
            self.status(identity=self.operator)
        self.assertEqual(self.count_db(),0)

    def test_12_foreign_clinic_cannot_attest_or_inspect_case(self):
        with self.assertRaises(LookupError):
            self.record('local_hold_inspected',identity=self.other)
        with self.assertRaises(LookupError):
            self.status(identity=self.other)
        self.assertEqual(self.count_db('clinic-b'),0)

    def test_13_closed_case_ref_is_not_reusable(self):
        with sqlite3.connect(self.db) as db:
            db.execute('''UPDATE booking_bridge SET status='confirmed'
                WHERE clinic_id='clinic-a' AND request_id='private-request-a' ''')
        with self.assertRaises(LookupError):
            self.record('local_hold_inspected')
        with self.assertRaises(LookupError):
            self.status()

    def test_14_check_code_must_be_allowed_for_kind(self):
        for code in ('delivery_status_checked','independent_delivery_evidence_recorded',
                     'foo','',None,5,True,'local_hold_inspected;DROP TABLE'):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.record(code)
        self.assertEqual(self.count_db(),0)

    def test_15_concurrent_retries_create_exactly_one_check(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            result=list(pool.map(
                lambda _:self.record('local_hold_inspected'),range(12)))
        self.assertEqual(self.count_db(),1)
        self.assertTrue(all(x==result[0] for x in result))

    def test_16_message_case_requires_delivery_proof_fingerprint(self):
        with sqlite3.connect(self.db) as db:
            db.execute('''CREATE TABLE cascade_outbox (
                clinic_id TEXT,offer_id TEXT,status TEXT)''')
            db.execute('INSERT INTO cascade_outbox VALUES (?,?,?)',
                ('clinic-a','fictional-message','review_required'))
        ref=next(c['case_ref'] for c in
            OperationalSafety(self.db,'clinic-a').review_queue()['cases']
            if c['kind']=='message_handoff')
        self.assertEqual(self.record('handoff_state_inspected',ref=ref)['kind'],
                         'message_handoff')
        with self.assertRaises(ValueError):
            self.record('independent_delivery_evidence_recorded',ref=ref)
        result=self.record('independent_delivery_evidence_recorded',
                           ref=ref,proof=PROOF_B)
        self.assertTrue(result['checklist_recorded_complete'])
        self.assertFalse(result['dispute_resolved'])
        self.assertFalse(result['automatic_retry_allowed'])

    def test_17_same_identifier_other_clinic_has_distinct_case_audit(self):
        with sqlite3.connect(self.db) as db:
            db.execute('''CREATE TABLE cascade_outbox (
                clinic_id TEXT,offer_id TEXT,status TEXT)''')
            db.executemany('INSERT INTO cascade_outbox VALUES (?,?,?)',[
                ('clinic-a','shared-msg','review_required'),
                ('clinic-b','shared-msg','review_required')])
        a=next(x['case_ref'] for x in
            OperationalSafety(self.db,'clinic-a').review_queue()['cases']
            if x['kind']=='message_handoff')
        b=OperationalSafety(self.db,'clinic-b').review_queue()['cases'][0]['case_ref']
        self.record('handoff_state_inspected',ref=a)
        self.record('handoff_state_inspected',ref=b,identity=self.other)
        self.assertNotEqual(a,b)
        self.assertEqual(self.count_db('clinic-a'),1)
        self.assertEqual(self.count_db('clinic-b'),1)

    def test_18_rejects_extra_payload_fields_and_fake_actor(self):
        with self.assertRaises(ValueError):
            self.call('safety_record_review_check',{
                'case_ref':self.case_ref,'check_code':'local_hold_inspected',
                'review_acknowledged':True,'actor_id':'someone-else'})
        with self.assertRaises(ValueError):
            self.call('safety_review_checklist',{
                'case_ref':self.case_ref,'clinic_id':'clinic-b'})
        with self.assertRaises(ValueError):
            ReviewAttestationLedger(self.db,'clinic-a').record(
                self.case_ref,'local_hold_inspected',evidence_sha256=None,
                actor_credential_id='fake',review_acknowledged=True,now=NOW)
        self.assertEqual(self.count_db(),0)

    def test_19_never_calls_mock_provider_or_modifies_hold(self):
        hold_before=DurableAgenda.open(self.db,'clinic-a').internal_holds
        rev_before=self.provider.revision('cal-test')
        for action in ('local_hold_inspected','mock_journal_inspected'):
            self.record(action)
        self.status()
        self.assertEqual(self.provider.revision('cal-test'),rev_before)
        self.assertEqual(DurableAgenda.open(self.db,'clinic-a').internal_holds,hold_before)
        self.assertEqual(self.bridge.status('private-request-a').status,'review_required')

    def test_20_bad_case_reference_cannot_insert_any_row(self):
        for ref in ('nexus-case-'+'0'*24,'private-request-a','',
                    'nexus-case-'+'Q'*24,None,4,{}):
            with self.subTest(ref=ref),self.assertRaises((LookupError,ValueError)):
                self.record('local_hold_inspected',ref=ref)
        self.assertEqual(self.count_db(),0)

    def test_21_recording_remains_allowed_during_local_pause(self):
        safety=OperationalSafety(self.db,'clinic-a')
        safety.pause(reason='manual_pause',now=NOW)
        self.assertEqual(self.record('local_hold_inspected')['attestation_count'],1)
        self.assertEqual(self.status()['attestation_count'],1)
        self.assertEqual(safety.status()['state'],'paused')


if __name__=='__main__':
    unittest.main()
