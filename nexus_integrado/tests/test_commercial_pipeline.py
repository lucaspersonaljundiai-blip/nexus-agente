"""Commercial agent offline CRM tests, no contacts sent or accounts accessed."""
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from nexus_adaptacao.commercial_pipeline import Prospect,ProspectStore,_domain


def sample(n=1,kind='clinic',domain=None):
    domain=domain or f'clinic{n}.example.com'
    return Prospect(f'p{n}',kind,f'Clínica Simulada {n}',f'https://{domain}/',
                    'SP','https://example.org/clinic-directory','Agenda com alto volume de remarcações',
                    '2026-10-20')

class CommercialTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.db=Path(self.t.name)/'leads.sqlite';self.store=ProspectStore(self.db)
    def test_add(self):
        self.assertEqual(self.store.add(sample())['stage'],'identified')
        self.assertEqual(self.store.summary()['stages']['identified'],1)
    def test_dedupe_by_domain(self):
        self.store.add(sample())
        with self.assertRaises(Exception):self.store.add(sample(2,domain='www.clinic1.example.com'))
    def test_reject_invalid_url(self):
        for url in ['file:///private','http://user:pass@clinic.com','http://localhost','https://clinic.invalid']:
            with self.assertRaises(ValueError):_domain(url)
    def test_two_kinds(self):
        self.store.add(sample());self.store.add(sample(2,kind='affiliate'))
        self.assertEqual(self.store.summary()['affiliate_candidates'],1)
    def test_no_authorization_no_contact(self):
        self.store.add(sample())
        with self.assertRaises(PermissionError):self.store.change_stage('p1','responded')
    def test_authorize_contact(self):
        self.store.add(sample());self.store.change_stage('p1','contact_authorized',contact_authorized=True)
        self.store.change_stage('p1','responded')
        self.assertEqual(self.store.summary()['stages']['responded'],1)
    def test_unsubscribe_blocks(self):
        self.store.add(sample());self.store.change_stage('p1','do_not_contact')
        with self.assertRaises(PermissionError):self.store.change_stage('p1','contact_authorized',contact_authorized=True)
    def test_founder_needs_interest(self):
        self.store.add(sample())
        with self.assertRaises(PermissionError):self.store.select_founder('p1')
    def test_affiliate_never_founder(self):
        self.store.add(sample(kind='affiliate'))
        self.store.change_stage('p1','interested',contact_authorized=True)
        with self.assertRaises(PermissionError):self.store.select_founder('p1')
    def test_three_founders_max(self):
        for n in range(1,5):
            self.store.add(sample(n));self.store.change_stage(f'p{n}','interested',contact_authorized=True)
        for n in range(1,4):self.store.select_founder(f'p{n}')
        with self.assertRaises(ValueError):self.store.select_founder('p4')
        self.assertEqual(self.store.summary()['founder_slots_remaining'],0)
    def test_founder_retry_idempotent(self):
        self.store.add(sample());self.store.change_stage('p1','interested',contact_authorized=True)
        self.store.select_founder('p1')
        self.assertTrue(self.store.select_founder('p1')['already_selected'])
    def test_concurrent_founders_limited(self):
        for n in range(1,8):
            self.store.add(sample(n));self.store.change_stage(f'p{n}','interested',contact_authorized=True)
        def go(n):
            try:self.store.select_founder(f'p{n}');return True
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=7) as pool:
            results=list(pool.map(go,range(1,8)))
        self.assertEqual(sum(results),3)
        self.assertEqual(self.store.summary()['founders_selected'],3)
    def test_no_messages_no_revenue(self):
        self.store.add(sample())
        x=self.store.summary();self.assertEqual(x['outbound_messages'],0)
        self.assertEqual(x['verified_revenue_brl'],'0.00')
    def test_unknown(self):
        with self.assertRaises(LookupError):self.store.select_founder('unknown')
        with self.assertRaises(LookupError):self.store.change_stage('unknown','qualified')
    def test_cannot_manual_select(self):
        self.store.add(sample())
        with self.assertRaises(ValueError):self.store.change_stage('p1','selected')
    def test_after_restart(self):
        self.store.add(sample())
        other=ProspectStore(self.db)
        self.assertEqual(other.summary()['stages']['identified'],1)
    def test_release_founder_frees_slot(self):
        for n in range(1,5):
            self.store.add(sample(n));self.store.change_stage(f'p{n}','interested',contact_authorized=True)
        for n in range(1,4):self.store.select_founder(f'p{n}')
        self.store.release_founder('p2')
        self.assertEqual(self.store.summary()['founder_slots_remaining'],1)
        self.store.select_founder('p4')
        self.assertEqual(self.store.summary()['founders_selected'],3)

    def test_release_non_founder_denied(self):
        self.store.add(sample())
        with self.assertRaises(LookupError):self.store.release_founder('p1')

    def test_withdraw_do_not_contact(self):
        self.store.add(sample());self.store.change_stage('p1','interested',contact_authorized=True)
        self.store.select_founder('p1')
        self.store.release_founder('p1',do_not_contact=True)
        with self.assertRaises(PermissionError):self.store.change_stage('p1','contact_authorized',contact_authorized=True)

    def test_prioritized_queue(self):
        self.store.add(sample(1));self.store.add(sample(2,kind='affiliate'))
        self.store.change_stage('p2','qualified')
        first=self.store.prioritized_queue()[0]
        self.assertEqual(first['lead_id'],'p2')
        self.assertEqual(first['messages_sent'],0)

    def test_reject_queue_limit(self):
        with self.assertRaises(ValueError):self.store.prioritized_queue(1000)

    def test_bad_kind(self):
        with self.assertRaises(ValueError):sample(kind='medico-pessoa-fisica')
    def test_bad_reference(self):
        with self.assertRaises(ValueError):Prospect('id /', 'clinic','name','https://a.com','SP','https://b.com','info','2026-10-20')

if __name__=='__main__':unittest.main()