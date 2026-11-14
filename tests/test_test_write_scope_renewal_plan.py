import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from plan_test_write_scope_renewal import *
from nexus_adaptacao.google_approved_service_config_pg import ServiceConfigContent
from datetime import timezone
from dataclasses import replace
import unittest

class RenewalPlan(unittest.TestCase):
    def setUp(self):
        n=datetime(2030,1,1,12,tzinfo=timezone.utc)
        f=dict(operator_id='operator-test',clinic_id='clinic-test',calendar_id='calendar-test',google_account='123',professional_id='profissional-piloto',unit_id='unidade-piloto')
        p=CurrentWritePolicy(**f,policy_ref='old-policy',consent_ref='real-consent',credential_ref=(b'c'*32).hex(),revision=2,valid_until=n-timedelta(minutes=1),write_enrollment_authorized=True,clinic_write_consented=True,paused=False,revoked=False)
        c=ServiceConfigContent('consulta-piloto',f['professional_id'],f['unit_id'],15,0,0,'America/Sao_Paulo',n,n+timedelta(hours=3))
        a=ApprovedServiceConfig('real-source',3,'a'*64,f['clinic_id'],f['calendar_id'],c,'event','approver','123','grant',1,n,None)
        self.args=dict(fields=f,policy=p,approved=a,credential_ref=b'c'*32,now=n,session_expires_at=n+timedelta(hours=3))
    def test_two_hour_cap_and_real_provenance_preserved(self):
        r=plan_renewal(**self.args)
        self.assertEqual(r['expires_at'],self.args['now']+timedelta(hours=2))
        self.assertEqual(r['preserved_policy_payload']['consent_ref'],'real-consent')
        self.assertEqual(r['scope_payload']['config_revision'],3)
        self.assertEqual(r['scope_payload']['config_digest'],'a'*64)
    def test_session_bounds_coverage(self):
        self.args['session_expires_at']=self.args['now']+timedelta(minutes=30)
        self.assertEqual(plan_renewal(**self.args)['expires_at'],self.args['session_expires_at'])
    def test_foreign_credential_and_policy_refused(self):
        for changes in ({'credential_ref':b'x'*32},{'policy':replace(self.args['policy'],clinic_id='foreign')},{'policy':replace(self.args['policy'],revoked=True)},{'policy':replace(self.args['policy'],create_authorized=True)}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):plan_renewal(**(self.args|changes))
    def test_future_config_and_short_session_refused(self):
        for changes in ({'now':self.args['now']-timedelta(seconds=1)},{'session_expires_at':self.args['now']+timedelta(minutes=14)}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):plan_renewal(**(self.args|changes))
    def test_malformed_revision_digest_and_live_policy_refused(self):
        for changes in ({'approved':replace(self.args['approved'],config_digest='bad')},{'policy':replace(self.args['policy'],revision=True)},{'policy':replace(self.args['policy'],valid_until=self.args['now']+timedelta(minutes=1))}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):plan_renewal(**(self.args|changes))

if __name__=='__main__':unittest.main()
