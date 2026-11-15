import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from plan_existing_five_minute_pilot import preview
from datetime import datetime,timedelta,timezone
class FiveMinutePreview(unittest.TestCase):
    def test_short_coverage_is_not_misrepresented_as_integrated_support(self):
        n=datetime(2030,1,1,12,tzinfo=timezone.utc)
        r=preview(opens_at=n,configuration_until=n+timedelta(hours=1),session_until=n+timedelta(hours=1),policy_until=n+timedelta(hours=1),scope_until=n+timedelta(hours=1))
        self.assertTrue(r['coverage_sufficient']);self.assertFalse(r['integrated_supported']);self.assertFalse(r['scheduled']);self.assertEqual(r['duration_seconds'],300)
    def test_shortened_authority_still_refused(self):
        n=datetime(2030,1,1,12,tzinfo=timezone.utc);short=n+timedelta(minutes=5)
        self.assertFalse(preview(opens_at=n,configuration_until=short,session_until=short,policy_until=short,scope_until=short)['coverage_sufficient'])
if __name__=='__main__':unittest.main()
