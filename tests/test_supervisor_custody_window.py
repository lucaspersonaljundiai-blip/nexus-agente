import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from plan_supervisor_custody_window import preview
from datetime import datetime,timedelta,timezone
class CustodyWindow(unittest.TestCase):
    def params(self):
        n=datetime(2030,1,1,12,tzinfo=timezone.utc)
        return dict(opens_at=n,configuration_until=n+timedelta(hours=3),session_until=n+timedelta(hours=3),policy_until=n+timedelta(hours=3),scope_until=n+timedelta(hours=3))
    def test_short_authority_is_refused_not_extended(self):
        p=self.params();p['policy_until']=p['opens_at']+timedelta(minutes=80)
        r=preview(**p);self.assertEqual(r['insufficient'],('write_policy',));self.assertFalse(r['scheduled']);self.assertFalse(r['pilot_started'])
    def test_full_two_hours_without_margin_is_insufficient(self):
        p=self.params();p['scope_until']=p['opens_at']+timedelta(hours=2)
        self.assertEqual(preview(**p)['insufficient'],('operator_scope',))
    def test_all_authorities_sufficient_still_does_not_approve(self):
        r=preview(**self.params());self.assertEqual(r['status'],'FIXED_TWOHOUR_COVERAGE_AVAILABLE');self.assertFalse(r['approved'])
    def test_naive_time_refused(self):
        p=self.params();p['opens_at']=datetime(2030,1,1)
        with self.assertRaises(ValueError):preview(**p)
if __name__=='__main__':unittest.main()
