"""Local financial simulation only, no delivery, contract changes or runtime PG."""
import unittest
from decimal import Decimal
from pathlib import Path
import test_billing as fixture
from nexus_adaptacao.billing import franchise_notice,ClinicPlan
from nexus_adaptacao.billing_close import preview_month_close
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger

class NoticeTests(unittest.TestCase):
    def test_exact_thresholds_small_limits_and_rounding(self):
        for count,limit,state in ((0,5,'below_80'),(3,5,'below_80'),(4,5,'reached_80'),(5,5,'reached_100'),(6,5,'exceeded'),(0,1,'below_80'),(1,1,'reached_100'),(2,1,'exceeded'),(799999,1000000,'below_80'),(999999,1000000,'reached_80')):
            with self.subTest(count=count,limit=limit):self.assertEqual(franchise_notice(count,limit)['state'],state)
    def test_missing_and_invalid_configuration_never_select_plan(self):
        notice=franchise_notice(7,None)
        self.assertEqual(notice['state'],'unconfigured');self.assertIsNone(notice['excess_patients'])
        for count,limit in ((True,5),(1,False),(-1,5),(1,0),(1,-1),(1,Decimal(5)),(1.5,5)):
            with self.assertRaises(ValueError):franchise_notice(count,limit)
    def test_existing_summary_preview_unique_people_clinic_and_month(self):
        f=fixture.TestLedger();f.setUp();self.addCleanup(f.tearDown)
        plan=ClinicPlan('synthetic',Decimal('10'),5,Decimal('1'))
        f.ledger.lock_month('clinic1','2026-10',plan,observation=True)
        f.ledger.lock_month('clinic2','2026-10',plan)
        receipts=ProviderReceiptLedger(Path(f.tmp.name)/'receipts.sqlite',digest_key=b'z'*32)
        for i in range(6):
            f.record(patient=f'p{i}',msg=f'm{i}')
            if i>=3:
                summary=f.ledger.monthly_summary('clinic1','2026-10')
                state=('reached_80','reached_100','exceeded')[i-3]
                self.assertEqual(summary['franchise_notice']['state'],state)
                result=preview_month_close(clinic_id='clinic1',month='2026-10',billing=f.ledger,receipts=receipts,cost_review={'simulation_only':True,'review_required':False},month_complete=True,disputes_resolved=True)
                self.assertEqual(result['franchise_notice'],summary['franchise_notice'])
                self.assertFalse(result['charged']);self.assertFalse(result['invoice_issued']);self.assertEqual(result['estimated_total_brl'],'0.00')
        before=f.ledger.monthly_summary('clinic1','2026-10')
        f.record(patient='p0',msg='another-message');f.record(patient='ignored',msg='not-delivered',status='sent')
        self.assertEqual(f.ledger.monthly_summary('clinic1','2026-10'),before)
        self.assertEqual(f.ledger.monthly_summary('clinic2','2026-10')['franchise_notice']['state'],'below_80')
        with self.assertRaises(LookupError):f.ledger.monthly_summary('clinic1','2026-11')
        with self.assertRaises(LookupError):preview_month_close(clinic_id='clinic1',month='2026-11',billing=f.ledger,receipts=receipts,cost_review={'simulation_only':True,'review_required':False},month_complete=False,disputes_resolved=False)
        self.assertFalse(before['franchise_notice']['notification_sent'])
        self.assertIn('não é cobrança',before['franchise_notice']['text'])
