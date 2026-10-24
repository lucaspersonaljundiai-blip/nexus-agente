"""Offline factory construction/dispatch only; no refresh execution or real I/O."""
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao.google_write_refresh_runtime import build_write_credential_refresh
from nexus_adaptacao.google_oauth_write_refresh import GoogleWriteCredentialRefresh,WriteRefreshRejected
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault


class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.connect=Mock(side_effect=AssertionError('No database allowed'))
        self.clock=Mock(side_effect=AssertionError('No clock allowed'))
        self.post=Mock(side_effect=AssertionError('No provider allowed'))
        self.binding=('operator','clinic','calendar@example.invalid','subject')
        self.row=dict(zip(('operator_id','clinic_id','calendar_id','google_account'),self.binding))|dict(
            professional_id='professional',unit_id='unit',enrollment_reference='synthetic-reference')
        self.env=dict(NEXUS_GOOGLE_WRITE_REFRESH_ENABLED='1',NEXUS_GOOGLE_ORIGIN='https://nexus.example.invalid',
            NEXUS_GOOGLE_CLIENT_ID='synthetic.apps.googleusercontent.com',NEXUS_GOOGLE_CLIENT_SECRET='synthetic-secret',
            NEXUS_GOOGLE_ENCRYPTION_KEY_B64=base64.b64encode(b'e'*32).decode(),
            NEXUS_GOOGLE_INDEX_KEY_B64=base64.b64encode(b'i'*32).decode(),
            NEXUS_META_POSTGRES_DSN='postgresql://synthetic.invalid/unreachable',
            NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON=json.dumps([self.row]))
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('No socket allowed')).start()
    def build(self,env=None,**kwargs):
        return build_write_credential_refresh(self.env if env is None else env,connect=self.connect,
            clock=self.clock,post=self.post,**({'enabled':True}|kwargs))
    def test_default_gates_before_secrets_or_dependencies(self):
        for env,flag in (({},True),(self.env,False),(self.env,1),
                         (self.env|{'NEXUS_GOOGLE_WRITE_REFRESH_ENABLED':'0'},True)):
            with patch('nexus_adaptacao.google_write_refresh_runtime._write_custody',side_effect=AssertionError()) as custody:
                with self.assertRaisesRegex(ValueError,'^WRITE refresh configuration unavailable$'):
                    self.build(env,enabled=flag)
                custody.assert_not_called()
        self.connect.assert_not_called();self.clock.assert_not_called();self.post.assert_not_called()
    def test_constructor_reuses_exact_custody_without_enrollment_or_create_gate(self):
        host=self.build();core=host._cores[self.binding]
        self.assertIs(type(core),GoogleWriteCredentialRefresh)
        self.assertIs(type(core._resolve),GoogleOAuthOperatorSessionResolver)
        self.assertIs(type(core._policy),PostgresWritePolicyRepository)
        self.assertIs(type(core._vault),PostgresWriteCredentialVault)
        self.assertIs(core._resolve,host._resolve)
        self.assertIs(core._vault._cipher,core._policy._cipher)
        self.assertIs(core._vault._db._connect,self.connect)
        self.assertIs(core._post,self.post);self.assertEqual(self.binding,core._binding)
        self.env['NEXUS_GOOGLE_CLIENT_ID']='changed';self.env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON']='[]'
        self.assertEqual('synthetic.apps.googleusercontent.com',core._client.client_id)
        self.assertEqual(1,len(host._cores))
        with self.assertRaises(TypeError):host._cores[self.binding]=None
        self.connect.assert_not_called();self.clock.assert_not_called();self.post.assert_not_called()
        self.assertNotIn('synthetic-secret',repr(host))
    def test_invalid_config_duplicate_binding_and_missing_key_denied_no_io(self):
        for change in ({'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([self.row,self.row|{'unit_id':'other'}])},
                       {'NEXUS_GOOGLE_CLIENT_SECRET':''},{'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':'invalid'},
                       {'NEXUS_GOOGLE_ORIGIN':'http://nexus.example.invalid'}):
            with self.assertRaises(ValueError):self.build(self.env|change)
        self.connect.assert_not_called();self.clock.assert_not_called();self.post.assert_not_called()
    def test_dispatch_calls_reviewed_core_once_without_executing_refresh(self):
        host=self.build();context=SimpleNamespace(**dict(zip(
            ('operator_id','clinic_id','calendar_id','expected_google_account'),self.binding)))
        marker=object()
        with patch.object(GoogleOAuthOperatorSessionResolver,'__call__',return_value=context), \
                patch.object(GoogleWriteCredentialRefresh,'refresh',return_value=marker) as operation:
            self.assertIs(marker,host.refresh({'synthetic':'environ'}))
            operation.assert_called_once_with({'synthetic':'environ'})
        context.clinic_id='foreign'
        with patch.object(GoogleOAuthOperatorSessionResolver,'__call__',return_value=context), \
                patch.object(GoogleWriteCredentialRefresh,'refresh') as operation:
            with self.assertRaises(WriteRefreshRejected):host.refresh({})
            operation.assert_not_called()
        self.connect.assert_not_called();self.clock.assert_not_called();self.post.assert_not_called()
