"""Actual WRITE repositories and AEAD, synthetic DBAPI only; no provider/PG."""
from datetime import datetime,timedelta,timezone
import json
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,_digest
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_adaptacao.google_service_delegation_pg import PostgresDatabaseServiceDelegationReader,_PURPOSE
from nexus_adaptacao.google_service_write_credential import GoogleServiceWriteCredentialReader,ServiceWriteCredentialUnavailable
from test_google_service_read_credential import ReadDB,ReadConnection
from test_meta_authenticated_ingress_pg import Keys

class WriteDB(ReadDB):
    def connect(self):
        self.connections+=1;self.connection_hook();return WriteConnection(self)
class WriteConnection(ReadConnection):
    def execute(self,sql,params=()):
        if sql=='SELECT clock_timestamp()':self.row=(self.db.clock(),)
        elif sql.startswith('SELECT revision,valid_until,write_enrollment_authorized'):
            self.db.calls.append((sql,params));self.db.policy_hook();self.row=self.db.policies.get(params[0])
        elif sql.startswith('SELECT c.credential_ref'):
            self.db.calls.append((sql,params));self.db.reads+=1;self.db.vault_hook()
            self.row=None if self.db.lock else self.db.tokens.get(params[0])
        else:super().execute(sql,params)

class ServiceWriteTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc);self.clock=Mock(side_effect=lambda:self.now)
        self.db=WriteDB(self.clock);self.cipher=EnvelopeCipher(Keys());self.connect=self.db.connect
        kw=dict(connect=self.connect,cipher=self.cipher,index_key=b'i'*32,clock=self.clock)
        self.delegations=PostgresDatabaseServiceDelegationReader(**kw,enabled=True)
        self.policies=PostgresWritePolicyRepository(**kw);self.vault=PostgresWriteCredentialVault(**kw)
        self.reader=GoogleServiceWriteCredentialReader(delegations=self.delegations,policies=self.policies,
            vault=self.vault,clock=self.clock,enabled=True)
        self.binding=dict(operator_id='operator',clinic_id='clinic',calendar_id='calendar',google_account='subject')
        self.locator=self.vault._binding_fields(self.binding)
        self.enrollment=_digest(b'i'*32,'write-enrollment-metadata-v1',['enrollment'])
        self.ref=_digest(b'i'*32,'write-credential-reference-v1',[self.locator.hex(),self.enrollment.hex()]).hex()
        self.token=self.binding|dict(access_token='synthetic-access-'*4,refresh_token='synthetic-refresh-'*4,
            expires_at=(self.now+timedelta(hours=1)).isoformat(),granted_scopes=list(WRITE_SCOPES),
            enrollment_reference='enrollment',oauth_client_id='original-client.apps.googleusercontent.com')
        self.seal_token()
        self.scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id='calendar',google_account='subject',
            service_id='service',professional_id='professional',unit_id='unit',credential_ref=self.ref)
        binding=dict(database_oid=42,database_name='nexus',role_oid=1234,role_name='service')|self.scope|{'purpose':'calendar_create'}
        self.grant_loc=self.delegations._store._index(_PURPOSE,binding)
        self.db.rows[self.grant_loc]=(1,self.now-timedelta(minutes=1),self.now+timedelta(minutes=20),True,False,
            *self.delegations._store._seal(_PURPOSE,self.grant_loc,binding|{'grant_ref':'approved'}))
        self.policy_data=self.binding|dict(professional_id='professional',unit_id='unit',
            policy_ref='policy',consent_ref='consent',credential_ref=self.ref)
        self.policy_loc=_digest(b'i'*32,'google-write-policy-binding-v1',list(self.policy_data.values())[:6])
        self.seal_policy();self.clock.reset_mock()
        self.addCleanup(patch.stopall);patch('socket.socket',side_effect=AssertionError('No network')).start()
    def seal_token(self):
        self.db.tokens[self.locator]=(bytes.fromhex(self.ref),self.enrollment,
            *self.cipher.seal('google-write-credential-v1',self.locator+bytes.fromhex(self.ref),json.dumps(self.token).encode()))
    def seal_policy(self):
        self.db.policies[self.policy_loc]=(1,self.now+timedelta(minutes=15),False,True,True,False,False,False,
            *self.cipher.seal('google-write-policy-v1',self.policy_loc,json.dumps(self.policy_data).encode()))
    def read(self,**changes):return self.reader.read(**(self.scope|changes))
    def denied(self,**changes):
        with self.assertRaisesRegex(ServiceWriteCredentialUnavailable,'^Service WRITE credential unavailable$') as e:self.read(**changes)
        self.assertTrue(e.exception.__suppress_context__)
    def test_valid_actual_write_sources_no_grant_or_refresh_output(self):
        value=self.read();self.assertEqual(self.ref,value.credential_ref)
        self.assertEqual(WRITE_SCOPES,value.granted_scopes);self.assertEqual(self.token['access_token'],value.access_token)
        self.assertEqual(14,self.db.role_reads);self.assertEqual(2,self.db.reads)
        self.assertFalse(hasattr(value,'refresh_token'));self.assertFalse(hasattr(value,'csrf_token'))
        self.assertFalse(hasattr(value,'write_grant'));self.assertNotIn(value.access_token,repr(value))
        self.assertTrue(all(sql.startswith(('SELECT','SHOW')) for sql,_ in self.db.calls))
    def test_default_off_and_exact_dependency_types(self):
        self.reader._enabled=False;self.denied();self.clock.assert_not_called();self.assertEqual(0,self.db.connections)
        with self.assertRaises(ValueError):GoogleServiceWriteCredentialReader(delegations=Mock(),policies=self.policies,vault=self.vault,clock=self.clock)
    def test_enrollment_or_refresh_only_consent_pause_revoke_denied(self):
        original=self.db.policies[self.policy_loc]
        for changes in ({2:True,4:False},{7:True,4:False},{3:False},{5:True},{6:True}):
            row=list(original)
            for key,value in changes.items():row[key]=value
            self.db.policies[self.policy_loc]=tuple(row);self.denied()
        self.assertEqual(0,self.db.reads)
    def test_exact_selector_and_actual_stored_operator_profile(self):
        for key in self.scope:self.denied(**{key:'b'*64 if key=='credential_ref' else 'foreign'})
        original=dict(self.token)
        for change in ({'operator_id':'foreign'}, {'google_account':'foreign'},
                {'granted_scopes':['https://www.googleapis.com/auth/calendar.events.readonly','openid']}):
            self.token=original|change;self.seal_token();self.denied()
    def test_lock_wrong_reference_tamper_and_postio_expiry(self):
        self.db.lock=True;self.denied();self.db.lock=False
        original=self.db.tokens[self.locator]
        self.db.tokens[self.locator]=(b'x'*32,*original[1:]);self.denied()
        self.db.tokens[self.locator]=(*original[:-1],b'tampered');self.denied()
        self.db.tokens[self.locator]=original
        self.db.vault_hook=lambda:setattr(self,'now',self.now+timedelta(hours=1));self.denied()
    def test_policy_grant_changes_and_final_token_rotation_discard_snapshot(self):
        original=self.db.policies[self.policy_loc]
        def change_policy():
            if self.db.reads:self.db.policies[self.policy_loc]=(2,*original[1:])
        self.db.policy_hook=change_policy;self.denied()
        self.db.policy_hook=lambda:None;self.db.policies[self.policy_loc]=original;self.db.reads=0
        original_grant=self.db.rows[self.grant_loc]
        def change_grant():
            if self.db.reads:self.db.rows[self.grant_loc]=(2,*original_grant[1:])
        self.db.grant_hook=change_grant;self.denied()
        self.db.grant_hook=lambda:None;self.db.rows[self.grant_loc]=original_grant;self.db.reads=0
        def rotate():
            if self.db.reads==2:self.token['access_token']='changed-access-'*4;self.seal_token()
        self.db.vault_hook=rotate;self.denied()
    def test_policy_ref_and_final_lock_or_clockrollback_and_unknown_commit(self):
        self.policy_data['credential_ref']='b'*64;self.seal_policy();self.denied()
        self.policy_data['credential_ref']=self.ref;self.seal_policy()
        def lock():
            if self.db.reads==2:self.db.lock=True
        self.db.vault_hook=lock;self.denied();self.db.lock=False;self.db.reads=0
        def rollback():
            if self.db.reads==2:self.now-=timedelta(seconds=1)
        self.db.vault_hook=rollback;self.denied()
        self.db.vault_hook=lambda:None;self.db.lose_commit=True;self.denied()
    def test_every_policy_vault_connection_actual_principal_matches(self):
        original=self.db.principal
        for transaction in (2,3,4,6):
            for pos in (3,4,5,6):
                self.db.principal=original;self.db.connections=0;self.db.reads=0
                def swap():
                    if self.db.connections==transaction:
                        row=list(original);row[pos]=999 if pos in (3,5) else 'foreign'
                        if pos==6:row[0]=row[1]='foreign';row[2]='scram-sha-256:foreign'
                        self.db.principal=tuple(row)
                self.db.connection_hook=swap;self.denied()
    def test_fixed_write_source_acl_mutation_or_ownership_denied(self):
        for schema,table in (('nexus_google_write_policy_v1',None),('nexus_google_write_policy_v1','policies'),
                ('nexus_google_write_policy_v1','revision_seq'),('nexus_google_write_oauth_v1',None),
                ('nexus_google_write_oauth_v1','credentials'),('nexus_google_write_oauth_v1','credential_locks')):
            for flag in range(2 if table is None else 3):
                def acl(sql,params):
                    match=params[-1]==schema if table is None else params[-2:]==(schema,table)
                    if match:
                        row=[False]*(2 if table is None else 3);row[flag]=True;return tuple(row)
                self.db.acl_hook=acl;self.denied()

if __name__=='__main__':unittest.main()
