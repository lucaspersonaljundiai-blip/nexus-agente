"""Aggregate calendar disputes on the operator safety panel, without PII.

Offline fixtures only; no production patient, Google or WhatsApp operations.
"""
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.operational_safety import OperationalSafety
from test_booking_bridge import fixture, NOW


class CalendarDisputeVisibilityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'nexus-agenda.sqlite'
        self.agenda=DurableAgenda.create(self.path,'clinic-a',fixture())
        DurableAgenda.create(self.path,'clinic-b',fixture())
        self.provider=SQLiteMockCalendar(Path(tmp.name)/'external.sqlite')
        saga=CalendarSaga(Path(tmp.name)/'saga.sqlite',self.provider)
        self.bridge=BookingBridge(self.path,'clinic-a',saga)
        self.safety=OperationalSafety(self.path,'clinic-a')
        self.other=OperationalSafety(self.path,'clinic-b')

    def status(self):
        return self.safety.status()

    def offer_stage(self,patient,slot,request):
        offer=self.agenda.create_offer(patient,now=NOW)
        self.assertIsNotNone(offer)
        self.assertEqual(self.bridge.stage(offer.offer_id,slot,request,now=NOW).status,
                         'pending_external')
        return offer

    def test_01_all_review_counts_zero_initially(self):
        data=self.status()
        for k in ('booking_review_count','advancement_review_count',
                  'cancellation_review_count','calendar_review_count'):
            self.assertEqual(data[k],0)
        self.assertFalse(data['admin_attention_required'])

    def test_02_held_unconfirmed_booking_is_not_called_disputed(self):
        self.offer_stage('patient-a','slot10','request-a')
        data=self.status()
        self.assertEqual(data['booking_review_count'],0)
        self.assertEqual(data['calendar_review_count'],0)
        self.assertFalse(data['admin_attention_required'])

    def test_03_revoked_consent_creates_visible_review_without_external_booking(self):
        self.offer_stage('patient-a','slot10','request-a')
        with self.agenda.lock:
            current=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(
                current,contact_authorized=False)
        outcome=self.bridge.process('request-a')
        self.assertEqual(outcome.status,'review_required')
        data=self.status()
        self.assertEqual(data['booking_review_count'],1)
        self.assertEqual(data['calendar_review_count'],1)
        self.assertTrue(data['admin_attention_required'])
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.bridge.saga.summary('clinic-a'),{})

    def test_04_disputed_booking_is_visible_only_in_own_clinic(self):
        self.offer_stage('patient-a','slot10','request-a')
        self.bridge._set_review('request-a','OPERATOR_REVIEW')
        self.assertEqual(self.status()['calendar_review_count'],1)
        other=self.other.status()
        self.assertEqual(other['calendar_review_count'],0)
        self.assertFalse(other['admin_attention_required'])

    def test_05_two_disputed_bookings_are_counted_without_identities(self):
        self.offer_stage('patient-a','slot10','request-a')
        self.offer_stage('patient-b','slot11','request-b')
        self.bridge._set_review('request-a','OPERATOR_REVIEW')
        self.bridge._set_review('request-b','OPERATOR_REVIEW')
        data=self.status()
        self.assertEqual(data['booking_review_count'],2)
        self.assertEqual(data['calendar_review_count'],2)
        self.assertNotIn('patient-a',json.dumps(data))
        self.assertNotIn('patient-b',json.dumps(data))
        self.assertNotIn('slot10',json.dumps(data))

    def test_06_cancellation_and_advancement_disputes_are_visible(self):
        # Legacy/specialty bridges share this same table contract. Only the
        # aggregate review statuses matter here; never fabricate patient data.
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE advance_bridge (
                clinic_id TEXT, status TEXT)''')
            db.execute('''CREATE TABLE cancel_bridge (
                clinic_id TEXT, status TEXT)''')
            db.executemany('INSERT INTO advance_bridge VALUES (?,?)',[
                ('clinic-a','review_required'),('clinic-a','pending_external'),
                ('clinic-b','review_required')])
            db.executemany('INSERT INTO cancel_bridge VALUES (?,?)',[
                ('clinic-a','review_required'),('clinic-a','confirmed'),
                ('clinic-b','review_required')])
        data=self.status()
        self.assertEqual(data['booking_review_count'],0)
        self.assertEqual(data['advancement_review_count'],1)
        self.assertEqual(data['cancellation_review_count'],1)
        self.assertEqual(data['calendar_review_count'],2)
        self.assertTrue(data['admin_attention_required'])
        self.assertEqual(self.other.status()['calendar_review_count'],2)

    def test_07_repeat_status_does_not_duplicate_incident(self):
        self.offer_stage('patient-a','slot10','request-a')
        self.bridge._set_review('request-a','OPERATOR_REVIEW')
        self.assertEqual(self.status(),self.status())
        self.assertEqual(self.status()['calendar_review_count'],1)

    def test_08_review_alert_stays_after_restart(self):
        self.offer_stage('patient-a','slot10','request-a')
        self.bridge._set_review('request-a','OPERATOR_REVIEW')
        reopened=OperationalSafety(self.path,'clinic-a').status()
        self.assertTrue(reopened['admin_attention_required'])
        self.assertEqual(reopened['booking_review_count'],1)
        self.assertFalse(reopened['external_workers_covered'])


if __name__=='__main__':
    unittest.main()
