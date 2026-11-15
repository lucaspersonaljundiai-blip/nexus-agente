import sys,unittest,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao import family_consent_only as consent
from datetime import datetime,timedelta,timezone
class SoloConsent(unittest.TestCase):
    def env(self):
        n=datetime.now(timezone.utc)
        return n,{consent.ENABLE:'1',consent.OPEN:(n-timedelta(minutes=1)).isoformat(),consent.CLOSE:(n+timedelta(minutes=5)).isoformat(),'NEXUS_FAMILY_CONSENT_PROFILE':'solo-current-v1','NEXUS_META_TEST_PHONE_NUMBER_ID':consent.PHONE,'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({consent.CLINIC:consent.PHONE}),'NEXUS_META_EVENT_DIGEST_KEY':'k'*32,'NEXUS_META_APP_SECRET':'s'*32}
    def test_explicit_single_role_profile_supported(self):
        n,e=self.env();consent.configuration(e,n)
    def test_default_does_not_silently_switch_to_solo(self):
        n,e=self.env();del e['NEXUS_FAMILY_CONSENT_PROFILE']
        with self.assertRaises(PermissionError):consent.configuration(e,n)
    def test_supervisor_cannot_be_enabled_with_consent_only(self):
        n,e=self.env();e['NEXUS_OPERATOR_SUPERVISOR_ENABLED']='1'
        with self.assertRaises(PermissionError):consent.configuration(e,n)
    def test_unknown_profile_refused(self):
        n,e=self.env();e['NEXUS_FAMILY_CONSENT_PROFILE']='arbitrary'
        with self.assertRaises(PermissionError):consent.configuration(e,n)
if __name__=='__main__':unittest.main()
