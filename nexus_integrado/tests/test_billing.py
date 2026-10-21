"""Isolated billing prototype tests: no Meta/Google/real patients."""
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.billing import ClinicPlan, SIMULATION_PLANS, BillingLedger, quote, suggest_plan

BR = ZoneInfo("America/Sao_Paulo")
DAY = datetime(2026, 10, 20, 9, 30, tzinfo=BR)


class TestQuote(unittest.TestCase):
    def test_basic_inside_allowance(self):
        self.assertEqual(quote(SIMULATION_PLANS['essencial'], 300)['total_brl'], '697.00')
    def test_one_overage(self):
        self.assertEqual(quote(SIMULATION_PLANS['essencial'], 301)['total_brl'], '699.50')
    def test_many_overage(self):
        self.assertEqual(quote(SIMULATION_PLANS['avancado'], 1000)['total_brl'], '1557.00')
    def test_no_doctor_count_in_plan(self):
        self.assertEqual(quote(SIMULATION_PLANS['essencial'], 20)['total_brl'], '697.00')
    def test_founder_discount_base_only(self):
        self.assertEqual(quote(SIMULATION_PLANS['essencial'], 301, base_discount=Decimal('.50'))['total_brl'], '351.00')
    def test_observation_free_even_above_limit(self):
        self.assertEqual(quote(SIMULATION_PLANS['essencial'], 900, observation=True)['total_brl'], '0.00')
    def test_decimal_precision_rejected(self):
        with self.assertRaises(ValueError): ClinicPlan('x', Decimal('2.001'), 2, Decimal('0.1'))
    def test_non_finite_rejected(self):
        with self.assertRaises(ValueError): ClinicPlan('x', Decimal('NaN'), 2, Decimal('0.1'))
    def test_bad_allowance_rejected(self):
        with self.assertRaises(ValueError): ClinicPlan('x', Decimal('2'), True, Decimal('0.1'))
    def test_negative_count_rejected(self):
        with self.assertRaises(ValueError): quote(SIMULATION_PLANS['essencial'], -1)
    def test_plan_adviser_below_threshold(self):
        self.assertEqual(suggest_plan(300)['suggested_plan'], 'essencial')

    def test_plan_adviser_above_threshold(self):
        self.assertEqual(suggest_plan(600)['suggested_plan'], 'avancado')

    def test_plan_adviser_at_same_price_prefers_lower_base(self):
        self.assertEqual(suggest_plan(500)['suggested_plan'], 'essencial')

    def test_plan_adviser_respects_founder_discount(self):
        self.assertEqual(suggest_plan(450, base_discount=Decimal('.5'))['suggested_plan'], 'avancado')

    def test_plan_adviser_never_changes_contract(self):
        self.assertFalse(suggest_plan(1000)['changes_contract'])

    def test_bad_discount_rejected(self):
        with self.assertRaises(ValueError): quote(SIMULATION_PLANS['essencial'], 1, base_discount=Decimal('1.01'))


class TestLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'billing.sqlite'
        self.secret = b'x' * 32
        self.ledger = BillingLedger(self.path, hmac_key=self.secret)

    def tearDown(self): self.tmp.cleanup()

    def record(self, patient='p1', msg='m1', clinic='clinic1', at=DAY, status='delivered', kind='patient_service_reply'):
        return self.ledger.record_delivery(clinic_id=clinic, patient_external_id=patient,
                                           message_id=msg, delivered_at=at,
                                           status=status, message_kind=kind)

    def test_first_delivered_counts(self):
        self.assertTrue(self.record()['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'), 1)

    def test_repeat_message_no_extra_charge(self):
        self.record()
        self.assertEqual(self.record()['reason'], 'duplicate_message')
        self.assertEqual(self.ledger.count('clinic1','2026-10'), 1)

    def test_more_messages_same_patient_no_extra_charge(self):
        self.record()
        self.assertEqual(self.record(msg='m2')['reason'], 'already_served')
        self.assertEqual(self.ledger.count('clinic1','2026-10'), 1)

    def test_patient_without_booking_is_billable_if_served(self):
        self.assertTrue(self.record(patient='not_booked')['counted'])

    def test_received_message_alone_does_not_count(self):
        self.record(status='received')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)

    def test_sent_not_delivered_does_not_count(self):
        self.record(status='sent')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)

    def test_failed_does_not_count(self):
        self.record(status='failed')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)

    def test_advertising_does_not_count(self):
        self.record(kind='marketing')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)

    def test_reminder_does_not_count(self):
        self.record(kind='reminder')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)

    def test_different_patient_billed(self):
        self.record()
        self.record(patient='p2',msg='m2')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),2)

    def test_different_clinic_counts_independently(self):
        self.record()
        self.record(clinic='clinic2')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)
        self.assertEqual(self.ledger.count('clinic2','2026-10'),1)

    def test_month_boundary_brazil(self):
        self.record(at=datetime(2026,11,1,2,0,tzinfo=timezone.utc)) # Oct 31 at 23:00
        self.record(msg='m2',at=datetime(2026,11,1,4,0,tzinfo=timezone.utc)) # Nov 1 at 01:00
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)
        self.assertEqual(self.ledger.count('clinic1','2026-11'),1)

    def test_repeated_id_different_person_rejected(self):
        self.record()
        with self.assertRaises(ValueError): self.record(patient='p2')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)

    def test_repeated_id_different_month_rejected(self):
        self.record()
        with self.assertRaises(ValueError): self.record(at=DAY.replace(month=11))

    def test_no_raw_patient_identifier_in_database(self):
        self.record(patient='+55119988887777')
        data=' '.join(str(row) for row in sqlite3.connect(self.path).execute('select * from patients_served'))
        self.assertNotIn('+55119988887777', data)
        self.assertEqual(len(data.split("'",2)[-1]) > 0, True)

    def test_restart_persistence(self):
        self.record()
        other=BillingLedger(self.path,hmac_key=self.secret)
        self.assertEqual(other.count('clinic1','2026-10'),1)
        self.assertFalse(other.record_delivery(clinic_id='clinic1',patient_external_id='p1',
                           message_id='m2',delivered_at=DAY,status='read',
                           message_kind='patient_service_reply')['counted'])

    def test_concurrent_same_patient_one_count(self):
        def send(i): return self.record(msg=f'm{i}')
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(send,range(25)))
        self.assertEqual(sum(x['counted'] for x in results),1)
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)

    def test_locks_month_terms(self):
        self.ledger.lock_month('clinic1','2026-10',SIMULATION_PLANS['essencial'])
        self.ledger.lock_month('clinic1','2026-10',SIMULATION_PLANS['essencial'])
        with self.assertRaises(ValueError):
            self.ledger.lock_month('clinic1','2026-10',SIMULATION_PLANS['avancado'])

    def test_monthly_summary_overage_and_discount(self):
        plan=ClinicPlan('example',Decimal('100'),2,Decimal('3'))
        self.ledger.lock_month('clinic1','2026-10',plan,founder_base_discount=Decimal('.5'))
        for i in range(3): self.record(patient=f'p{i}', msg=f'm{i}')
        report=self.ledger.monthly_summary('clinic1','2026-10')
        self.assertEqual(report['patients_served'],3)
        self.assertEqual(report['excess_patients'],1)
        self.assertEqual(report['total_brl'],'53.00')
        self.assertTrue(report['approaching_limit'])

    def test_observer_month_never_invoices(self):
        self.ledger.lock_month('clinic1','2026-10',SIMULATION_PLANS['essencial'],observation=True)
        self.record()
        self.assertEqual(self.ledger.monthly_summary('clinic1','2026-10')['total_brl'],'0.00')

    def test_missing_contract_fails_closed(self):
        with self.assertRaises(LookupError):self.ledger.monthly_summary('clinic1','2026-10')

    def test_bad_key(self):
        with self.assertRaises(ValueError): BillingLedger(self.path,hmac_key=b'short')

    def test_naive_date_rejected(self):
        with self.assertRaises(ValueError): self.record(at=datetime(2026,10,20,1))

    def test_bad_ids_rejected(self):
        with self.assertRaises(ValueError):self.record(clinic='')
        with self.assertRaises(ValueError):self.record(msg='bad/id')

    def test_invalid_month_rejected(self):
        with self.assertRaises(ValueError):self.ledger.count('clinic1','2026-13')

if __name__ == '__main__': unittest.main()
