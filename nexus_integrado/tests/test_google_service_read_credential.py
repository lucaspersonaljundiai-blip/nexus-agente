"""Actual repository composition + synthetic AEAD/DBAPI, no PG/provider proof."""
from datetime import datetime,timedelta,timezone
import json
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,PostgresOAuthStorage,_digest
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_service_delegation_pg import PostgresDatabaseServiceDelegationReader,_PURPOSE
from nexus_adaptacao.google_service_read_credential import GoogleServiceReadCredentialReader,ServiceReadCredentialUnavailable,_READ
from test_google_service_delegation_pg import DB,Connection
from test_meta_authenticated_ingress_pg import Keys

class ReadDB(DB):
    def __init__(self,clock):
        super().__init__(clock);self.policies={};self.tokens={};self.lock=False;self.reads=0
        self.vault_hook=lambda:None;self.policy_hook=lambda:None;self.connection_hook=lambda:None;self.acl_hook=lambda sql,params:None
    def connect(self):
        self.connections+=1;self.connection_hook();return ReadConnection(self)
class ReadConnection(Connection):
    def execute(self,sql,params=()):
        if sql.startswith(('SELECT n.nspowner=', 'SELECT t.relowner=')):
            self.db.calls.append((sql,params))
            self.row=self.db.acl_hook(sql,params)
            if self.row is None:self.row=(False,False) if sql.startswith('SELECT n.') else (False,False,False)
        elif sql.startswith('SELECT revision,valid_until,read_authorized'):
            self.db.calls.append((sql,params));self.db.policy_hook();self.row=self.db.policies.get(params[0])
        elif sql.startswith('SELECT t.key_id,t.nonce,t.ciphertext'):
            self.db.calls.append((sql,params));self.db.reads+=1;self.db.vault_hook()
            self.row=None if self.db.lock else self.db.tokens.get(params[0])
        else:super().execute(sql,params)

class ServiceReadTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc)
        self.clock=Mock(side_effect=lambda:self.now);self.db=ReadDB(self.clock)
        self.cipher=EnvelopeCipher(Keys());self.connect=self.db.connect
        kw=dict(connect=self.connect,cipher=self.cipher,index_key=b'i'*32,clock=self.clock)
        self.delegations=PostgresDatabaseServiceDelegationReader(**kw,enabled=True)
        self.policies=PostgresCalendarReadPolicyRepository(**kw)
        self.vault=PostgresOAuthStorage(**kw,identity_profile_enabled=True)
        self.reader=GoogleServiceReadCredentialReader(delegations=self.delegations,
            policies=self.policies,vault=self.vault,clock=self.clock,enabled=True)
        self.scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id='calendar',
            google_account='subject',service_id='service',professional_id='professional',unit_id='unit')
        self.account=VerifiedAccountBinding('clinic','calendar','subject');self.locator=self.vault._binding(self.account)
        self.token=dict(clinic_id='clinic',calendar_id='calendar',google_account='subject',
            access_token='synthetic-access-'*4,refresh_token='synthetic-refresh-'*4,
            expires_at=(self.now+timedelta(hours=1)).isoformat(),granted_scopes=[_READ,'openid'])
        self.seal_token()
        self.ref=self.vault.load_read_credential(self.account).read_envelope_ref
        self.scope['credential_ref']=self.ref
        binding=dict(database_oid=42,database_name='nexus',role_oid=1234,role_name='service')|self.scope|{'purpose':'calendar_read'}
        loc=self.delegations._store._index(_PURPOSE,binding);self.grant_loc=loc
        self.db.rows[loc]=(1,self.now-timedelta(minutes=1),self.now+timedelta(minutes=20),True,False,
            *self.delegations._store._seal(_PURPOSE,loc,binding|{'grant_ref':'approved'}))
        self.policy_data=dict(operator_id='operator',clinic_id='clinic',calendar_id='calendar',google_account='subject',
            professional_id='professional',unit_id='unit',calendar_timezone='UTC')
        self.policy_loc=_digest(b'i'*32,'calendar-read-policy-binding',['operator','clinic','calendar','subject'])
        self.seal_policy();self.db.calls.clear();self.db.connections=0;self.db.reads=0;self.clock.reset_mock()
        self.addCleanup(patch.stopall);patch('socket.socket',side_effect=AssertionError('No network')).start()
    def seal_token(self):self.db.tokens[self.locator]=self.cipher.seal('tokens',self.locator,json.dumps(self.token).encode())
    def seal_policy(self):
        self.db.policies[self.policy_loc]=(1,self.now+timedelta(minutes=15),True,True,False,False,
            *self.cipher.seal('calendar-read-policy',self.policy_loc,json.dumps(self.policy_data).encode()),self.now)
    def read(self,**changes):return self.reader.read(**(self.scope|changes))
    def denied(self,**changes):
        with self.assertRaisesRegex(ServiceReadCredentialUnavailable,'^Service READ credential unavailable$') as e:self.read(**changes)
        self.assertTrue(e.exception.__suppress_context__)
    def test_valid_actual_authorities_and_exact_envelope_ref(self):
        value=self.read();self.assertEqual(self.ref,value.read_envelope_ref)
        self.assertEqual(14,self.db.role_reads);self.assertEqual(4,self.db.grant_reads)
        self.assertEqual(2,self.db.reads);self.assertEqual(self.token['access_token'],value.access_token)
        row=self.db.tokens[self.locator]
        self.assertEqual(self.ref,_digest(b'i'*32,'calendar-read-envelope-reference-v1',
            [self.locator.hex(),row[0],row[1].hex(),row[2].hex()]).hex())
        self.assertNotIn(value.access_token,repr(value));self.assertFalse(hasattr(value,'refresh_token'))
        self.assertFalse(hasattr(value,'csrf_token'))
        self.assertTrue(all(s.startswith(('SELECT','SHOW')) for s,_ in self.db.calls))
    def test_disabled_and_legacy_profile_before_io(self):
        self.reader._enabled=False;self.denied();self.clock.assert_not_called()
        self.reader._enabled=True;self.vault.identity_profile_enabled=False;self.denied()
        self.assertEqual(0,self.db.connections)
    def test_wrong_scope_or_sponsor_never_caller_authority(self):
        for key in self.scope:self.denied(**{key:'b'*64 if key=='credential_ref' else 'foreign'})
        self.assertEqual(0,self.db.reads)
    def test_policy_consent_flags_and_professional_exact(self):
        original=self.db.policies[self.policy_loc]
        for i,v in ((2,False),(3,False),(4,True),(5,True)):
            row=list(original);row[i]=v;self.db.policies[self.policy_loc]=tuple(row);self.denied()
        self.policy_data['professional_id']='foreign';self.seal_policy();self.denied()
    def test_rotation_tamper_wrong_profile_and_enrollment_lock(self):
        original=self.db.tokens[self.locator]
        self.seal_token();self.denied() # Same plaintext, different encrypted envelope.
        self.db.tokens[self.locator]=(original[0],original[1],b'tampered');self.denied()
        for scopes in ([_READ],['https://www.googleapis.com/auth/calendar.events','openid']):
            self.token['granted_scopes']=scopes;self.seal_token();self.denied()
        self.db.tokens[self.locator]=original;self.db.lock=True;self.denied()
    def test_role_policy_grant_changes_and_final_lock_deny(self):
        row=self.db.policies[self.policy_loc]
        def policy_change():
            if self.db.reads:self.db.policies[self.policy_loc]=(2,*row[1:])
        self.db.policy_hook=policy_change;self.denied()
        self.db.policy_hook=lambda:None;self.db.policies[self.policy_loc]=row;self.db.reads=0
        original=self.db.rows[self.grant_loc]
        def grant_change():
            if self.db.reads:self.db.rows[self.grant_loc]=(2,*original[1:])
        self.db.grant_hook=grant_change;self.denied()
        self.db.grant_hook=lambda:None;self.db.rows[self.grant_loc]=original;self.db.reads=0
        def role_change():
            if self.db.reads:
                p=list(self.db.principal);p[5]=999;self.db.principal=tuple(p)
        self.db.role_hook=role_change;self.denied()
    def test_final_vault_lock_expiry_and_unknown_commit(self):
        def lock():
            if self.db.reads==2:self.db.lock=True
        self.db.vault_hook=lock;self.denied()
        self.db.lock=False;self.db.reads=0
        def expire():
            if self.db.reads==2:self.now+=timedelta(hours=1)
        self.db.vault_hook=expire;self.denied()
        self.db.vault_hook=lambda:None;self.now-=timedelta(hours=1)
        self.db.lose_commit=True;self.denied()
    def test_clock_rollback_during_final_read_denied(self):
        def rollback():
            if self.db.reads==2:self.now-=timedelta(seconds=1)
        self.db.vault_hook=rollback;self.denied()
    def test_different_database_or_role_on_policy_or_vault_connection_denied(self):
        original=self.db.principal
        for transaction in (2,3,4,6): # Both policy/vault reads, same callable.
            for position in (3,4,5,6):
                self.db.principal=original;self.db.connections=0;self.db.reads=0
                def swap():
                    if self.db.connections==transaction:
                        row=list(original)
                        row[position]=9999 if position in (3,5) else 'other'
                        if position==6:
                            row[0]=row[1]='other';row[2]='scram-sha-256:other'
                        self.db.principal=tuple(row)
                self.db.connection_hook=swap
                self.denied()
        self.db.connection_hook=lambda:None

    def test_protected_source_ownership_and_mutation_privileges_deny(self):
        for schema,table in (('nexus_calendar_policy_v1',None),('nexus_calendar_policy_v1','policies'),
                ('nexus_calendar_policy_v1','revision_seq'),('nexus_oauth_v1',None),
                ('nexus_oauth_v1','tokens'),('nexus_oauth_v1','enrollment_locks')):
            for flag in range(2 if table is None else 3):
                def acl(sql,params):
                    match=params[-1]==schema if table is None else params[-2:]==(schema,table)
                    if match:
                        row=[False]*(2 if table is None else 3);row[flag]=True;return tuple(row)
                self.db.acl_hook=acl;self.denied()

    def test_arbitrary_authority_and_split_custody_rejected(self):
        for changes in ({'delegations':Mock()},{'policies':Mock()},{'vault':Mock()}):
            with self.assertRaises(ValueError):GoogleServiceReadCredentialReader(**(
                dict(delegations=self.delegations,policies=self.policies,vault=self.vault,clock=self.clock)|changes))
        self.policies._connect=lambda:None
        with self.assertRaises(ValueError):GoogleServiceReadCredentialReader(delegations=self.delegations,
            policies=self.policies,vault=self.vault,clock=self.clock)

if __name__=='__main__':unittest.main()
