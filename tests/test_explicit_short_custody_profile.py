import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'private_maintenance'))
from finite_refresh import FiniteRefreshApproval
from datetime import datetime,timedelta,timezone
from dataclasses import replace

class ExplicitDuration(unittest.TestCase):
    def approval(self):
        n=datetime(2030,1,1,12,tzinfo=timezone.utc)
        return n,FiniteRefreshApproval('fixture',b'g'*32,'run','a'*64,'b'*64,b'p'*32,b'g'*32,b'w'*32,n,n+timedelta(hours=2),n+timedelta(hours=2),n,True,True)
    def test_twohour_default_preserved(self):
        n,a=self.approval();a.check(n);self.assertEqual(a.duration_seconds,7200)
    def test_short_requires_explicit_profile(self):
        n,a=self.approval();a=replace(a,until=n+timedelta(minutes=5),run_closes_at=n+timedelta(minutes=5))
        with self.assertRaises(PermissionError):a.check(n)
        replace(a,duration_seconds=300).check(n)
    def test_arbitrary_durations_and_boolean_refused(self):
        n,a=self.approval()
        for duration in (True,0,-1,301,1800,7201,'300'):
            with self.subTest(duration=duration),self.assertRaises(PermissionError):replace(a,duration_seconds=duration).check(n)
    def test_short_expired_and_foreign_binding_still_refused(self):
        n,a=self.approval();a=replace(a,until=n+timedelta(minutes=5),run_closes_at=n+timedelta(minutes=5),duration_seconds=300)
        with self.assertRaises(PermissionError):a.check(a.until)
        with self.assertRaises(PermissionError):a.check(n,kind='read',locator=b'x'*32)
    def test_short_still_requires_both_authorizations(self):
        n,a=self.approval();a=replace(a,until=n+timedelta(minutes=5),run_closes_at=n+timedelta(minutes=5),duration_seconds=300,write_authorized=False)
        with self.assertRaises(PermissionError):a.check(n)
if __name__=='__main__':unittest.main()

class ExplicitPolicyProfile(unittest.TestCase):
    def test_short_preparation_and_margin_are_bounded(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'private_maintenance/supplied'))
        from policy_profile import PrivatePolicyProfile
        n=datetime(2030,1,1,12,tzinfo=timezone.utc)
        profile=PrivatePolicyProfile('fixture','a'*64,n,n+timedelta(minutes=5),n+timedelta(minutes=6,seconds=30),'source',1,'b'*64,300)
        profile.validate();profile.check_time(n)
        for changes in ({'authority_until':n+timedelta(minutes=6)},{'duration_seconds':True},{'valid_from':n-timedelta(minutes=16)}):
            with self.subTest(changes=changes),self.assertRaises(PermissionError):replace(profile,**changes).validate()
