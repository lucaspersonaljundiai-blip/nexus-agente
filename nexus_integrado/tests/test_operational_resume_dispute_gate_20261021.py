"""Fail-closed reopening after unresolved operational handoffs and calendar disputes.

All clinics/slots below are fictional local SQLite fixtures; no provider calls.
"""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from test_booking_bridge import fixture, NOW


class PausedClinicUnresolvedReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        self.path=folder/'clinic-agenda.sqlite'
        self.agenda=DurableAgenda.create(self.path,'clinic-a',fixture())
        self.other_agenda=DurableAgenda.create(self.path,'clinic-b',fixture())
        provider=SQLiteMockCalendar(folder/'mock-provider.sqlite')
        saga=CalendarSaga(folder/'saga.sqlite',provider)
        self.bridge=BookingBridge(self.path,'clinic-a',saga)
        self.safety=OperationalSafety(self.path,'clinic-a')
        self.other_safety=OperationalSafety(self.path,'clinic-b')

    def disputed_booking(self):
        offer=self.agenda.create_offer('patient-a',now=NOW)
        self.bridge.stage(offer.offer_id,'slot10','r1',now=NOW)
        self.bridge._set_review('r1','OPERATOR_REVIEW')
        self.assertEqual(inspect_agenda(self.agenda)['issues'],{})
        return offer

    def create_outbox(self,*,clinic='clinic-a',status='review_required'):
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_outbox (
                clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
                status TEXT NOT NULL, claim_token TEXT, lease_until TEXT,
                next_attempt_at TEXT, updated_at TEXT, attempts INTEGER NOT NULL)''')
            db.execute('''INSERT INTO cascade_outbox VALUES (?,?,?,?,?,?,?,?)''',
                (clinic,'fictional-not-sent',status,
                 'lease-token' if status=='leased' else None,
                 NOW.isoformat() if status=='leased' else None,
                 None,NOW.isoformat(),1))

    def pause(self):
        result=self.safety.pause(reason='manual_pause',now=NOW)
        self.assertEqual(result['state'],'paused')

    def assert_held(self):
        with self.assertRaisesRegex(OperationsPaused,
                                   'Unresolved operational dispute'):
            self.safety.resume(now=NOW,review_acknowledged=True)
        state=self.safety.status()
        self.assertEqual((state['state'],state['reason'],state['changes']),
                         ('paused','manual_pause',1))
        self.assertTrue(state['admin_attention_required'])

    def test_01_paused_without_review_can_resume_with_ack(self):
        self.pause()
        self.assertEqual(self.safety.resume(
            now=NOW,review_acknowledged=True)['state'],'running')

    def test_02_booking_review_blocks_even_with_consistent_local_state(self):
        self.disputed_booking()
        self.pause()
        self.assert_held()
        self.assertEqual(self.bridge.status('r1').status,'review_required')
        self.assertEqual(len(self.agenda.internal_holds),1)

    def test_03_acknowledgement_does_not_resolve_external_dispute(self):
        self.disputed_booking()
        self.pause()
        self.assert_held()
        self.assert_held()
        self.assertEqual(len(self.safety.history()),1)

    def test_04_other_clinic_may_resume_while_this_one_is_disputed(self):
        self.disputed_booking()
        self.pause()
        self.other_safety.pause(reason='manual_pause',now=NOW)
        self.assertEqual(self.other_safety.resume(
            now=NOW,review_acknowledged=True)['state'],'running')
        self.assert_held()

    def test_05_other_clinic_review_never_blocks_clean_clinic(self):
        self.disputed_booking()
        self.other_safety.pause(reason='manual_pause',now=NOW)
        self.assertEqual(self.other_safety.resume(
            now=NOW,review_acknowledged=True)['state'],'running')

    def test_06_uncertain_message_blocks_resume_even_without_bookings(self):
        self.create_outbox()
        self.pause()
        self.assert_held()
        self.assertEqual(self.safety.status()['held_handoff_count'],1)

    def test_07_expired_or_leased_handoff_is_quarantined_by_pause(self):
        self.create_outbox(status='leased')
        self.pause()
        with sqlite3.connect(self.path) as db:
            row=db.execute('''SELECT status,claim_token,lease_until FROM
                cascade_outbox WHERE clinic_id='clinic-a' ''').fetchone()
        self.assertEqual(row,('review_required',None,None))
        self.assert_held()

    def test_08_explicit_outbox_discard_allows_resume_without_resending(self):
        self.create_outbox()
        self.pause()
        self.assert_held()
        closed=self.safety.discard_held_handoff(
            'fictional-not-sent',review_acknowledged=True,now=NOW)
        self.assertEqual(closed['status'],'discarded_after_pause')
        self.assertFalse(closed['retry_scheduled'])
        self.assertEqual(closed['was_sent_externally'],'unknown')
        self.assertEqual(self.safety.resume(
            now=NOW,review_acknowledged=True)['state'],'running')
        self.assertFalse(self.safety.status()['admin_attention_required'])

    def test_09_advance_dispute_gate_is_before_integrity_or_external_reads(self):
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE advance_bridge(
                clinic_id TEXT, status TEXT)''')
            db.execute('''INSERT INTO advance_bridge VALUES (?,?)''',
                       ('clinic-a','review_required'))
        self.pause()
        self.assert_held()

    def test_10_cancel_dispute_gate_is_before_integrity_or_external_reads(self):
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE cancel_bridge(
                clinic_id TEXT, status TEXT)''')
            db.execute('''INSERT INTO cancel_bridge VALUES (?,?)''',
                       ('clinic-a','review_required'))
        self.pause()
        self.assert_held()

    def test_11_review_error_and_status_contain_no_patient_identifier(self):
        self.disputed_booking()
        self.pause()
        try:
            self.safety.resume(now=NOW,review_acknowledged=True)
        except OperationsPaused as exc:
            self.assertNotIn('patient-a',str(exc))
            self.assertNotIn('slot10',str(exc))
        self.assertNotIn('patient-a',json.dumps(self.safety.status()))


if __name__=='__main__':
    unittest.main()
