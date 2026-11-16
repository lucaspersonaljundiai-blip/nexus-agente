import unittest
from unittest.mock import patch
import test_google_operator_login as fixtures
from nexus_adaptacao.google_operator_login import LoginRejected

class SafeLoginStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.GoogleLoginTests.setUpClass()
    def fixture(self):
        case=fixtures.GoogleLoginTests('test_success_bootstrap_signed_login_has_no_calendar_grant')
        case.setUp()
        return case
    def test_failures_log_only_fixed_stage_without_sensitive_values(self):
        for change,stage in [('transport','token_exchange'),('scopes','login_scope_contract'),
                             ('identity','identity_verification'),('commit','session_commit')]:
            with self.subTest(change=change):
                case=self.fixture()
                if change=='transport': case.transport_error=True
                if change=='scopes': case.scopes=['openid','synthetic-secret-scope']
                if change=='identity': case.claim_remove=('at_hash',)
                if change=='commit': case.repo.unknown_outcome=True
                started=case.begin()
                with self.assertLogs('nexus_adaptacao.google_operator_login',level='WARNING') as logs:
                    with self.assertRaises(LoginRejected): case.finish(started)
                self.assertEqual(logs.records[0].getMessage(),'operator_login_failed stage='+stage)
                self.assertEqual(len(logs.records),1)
                self.assertIsNone(logs.records[0].exc_info)
                for secret in (started[1],started[2],started[0].csrf_token,
                               'synthetic-confidential-secret','RAW SECRET PROVIDER CODE',
                               'synthetic-secret-scope','SECRET OUTCOME DO NOT ECHO'):
                    self.assertNotIn(secret,logs.output[0])
    def test_logging_failure_does_not_change_public_rejection(self):
        case=self.fixture();case.transport_error=True;started=case.begin()
        with patch('nexus_adaptacao.google_operator_login.logging.getLogger',side_effect=RuntimeError('synthetic secret')):
            with self.assertRaisesRegex(LoginRejected,'Operator login rejected; restart or reconcile'):
                case.finish(started)
    def test_success_does_not_emit_failure_log(self):
        case=self.fixture();started=case.begin()
        with self.assertNoLogs('nexus_adaptacao.google_operator_login',level='WARNING'):
            case.finish(started)

if __name__=='__main__':unittest.main()
