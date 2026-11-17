import base64
from datetime import datetime,timezone
import json
from types import SimpleNamespace
import unittest
from scripts.v6_private_credential_preflight import configuration, inspect, main


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.binding={k:k for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id','enrollment_reference')}
        self.env={'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([self.binding]),
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'a'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'b'*32).decode()}
        self.policy=SimpleNamespace(credential_ref='ref',clinic_write_consented=True,write_enrollment_authorized=True,
            paused=False,revoked=False,create_authorized=False)
        self.vault=SimpleNamespace(_load_access_binding=lambda *a:SimpleNamespace(credential_ref='ref'))
        self.policies=SimpleNamespace(_load_binding=lambda *a:self.policy)
    def test_disabled_does_not_require_secrets_or_connect(self):
        self.assertEqual(main({}),'V6_PREFLIGHT_DISABLED')
    def test_configuration_single_binding_independent_keys(self):
        self.assertEqual(configuration(self.env)[0],self.binding)
        self.env['NEXUS_GOOGLE_INDEX_KEY_B64']=self.env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64']
        with self.assertRaises(ValueError):configuration(self.env)
    def test_create_closed_and_present_never_claim_e2e(self):
        kw=dict(now=datetime.now(timezone.utc))
        self.assertEqual(inspect(self.binding,self.vault,self.policies,**kw),'V6_ACCESS_READY_CREATE_STILL_CLOSED')
        self.policy.create_authorized=True
        self.assertEqual(inspect(self.binding,self.vault,self.policies,**kw),'V6_ACCESS_AND_POLICY_PRESENT_NOT_E2E')
        self.policy.credential_ref='foreign'
        self.assertEqual(inspect(self.binding,self.vault,self.policies,**kw),'V6_CREDENTIAL_POLICY_MISMATCH')
    def test_expired_or_unavailable_token_no_refresh_or_fallback(self):
        def expired(*a):raise PermissionError('secret is never printed')
        self.vault._load_access_binding=expired
        self.assertEqual(inspect(self.binding,self.vault,self.policies,now=datetime.now(timezone.utc)),
                         'V6_CREDENTIAL_UNAVAILABLE_OR_EXPIRED')


if __name__=='__main__':unittest.main()
