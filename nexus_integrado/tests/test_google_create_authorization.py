"""Actual policy/vault adapters with synthetic DBAPI rows, plus pinned PR64 types.

No Google/PG/admin approval exercised. PR integration skips without explicit
NEXUS_CREATE_DEPENDENCY_FIXTURE; never loads a default or invented dependency.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository,WritePolicyRejected,SCHEMA_SQL
from nexus_adaptacao.google_create_authorization import GoogleCurrentCreateAuthorizationVerifier,CreateAuthorizationRejected
from nexus_adaptacao.google_create_booking import ConfirmedCreate,CurrentCreateAuthorization
import test_google_oauth_write_vault_pg as vault_fixture
import test_google_create_booking as create_fixture

HAS_DEPENDENCY=bool(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'))


class PolicyDatabase:
    def __init__(self,clock):self.clock=clock;self.rows={};self.calls=[];self.fail=False
    def connect(self):return PolicyConnection(self)


class PolicyConnection:
    autocommit=False
    def __init__(self,db):self.db=db;self.result=None
    def cursor(self):return self
    def fetchone(self):return self.result
    def close(self):pass
    def commit(self):pass
    def rollback(self):pass
    def execute(self,sql,params=()):
        self.db.calls.append((sql,params))
        if self.db.fail:raise RuntimeError('synthetic-secret-driver-error')
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif sql=='SELECT clock_timestamp()':self.result=(self.db.clock(),)
        elif sql.startswith('SELECT revision,valid_until,write_enrollment_authorized'):
            self.result=self.db.rows.get(params[0])
        else:raise AssertionError(sql)


class CurrentCreateAuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous={name:sys.modules.get(name) for name,_,_ in create_fixture.PINS}
        if HAS_DEPENDENCY:
            cls.modules=create_fixture.dependencies(Path(os.environ['NEXUS_CREATE_DEPENDENCY_FIXTURE']))
            cls.w=cls.modules['nexus_adaptacao.calendar_write_candidate']
    @classmethod
    def tearDownClass(cls):
        for name,old in cls.previous.items():
            if old is None:sys.modules.pop(name,None)
            else:sys.modules[name]=old
    def setUp(self):
        self.v=vault_fixture.WriteVaultTests();self.v.setUp();self.addCleanup(self.v.doCleanups)
        receipt=self.v.store();self.ctx=self.v.ctx
        self.data=dict(operator_id=self.ctx.operator_id,clinic_id=self.ctx.clinic_id,
            calendar_id=self.ctx.calendar_id,google_account=self.ctx.expected_google_account,
            professional_id='professional',unit_id='unit',policy_ref='synthetic-policy',
            consent_ref='admin-owned-synthetic-consent',credential_ref=receipt.credential_ref)
        self.locator=_digest(b'i'*32,'google-write-policy-binding-v1',list(self.data.values())[:6])
        self.db=PolicyDatabase(lambda:self.v.now)
        self.repo=PostgresWritePolicyRepository(self.db.connect,self.v.cipher,index_key=b'i'*32,clock=lambda:self.v.now)
        self.seal();self.verifier=GoogleCurrentCreateAuthorizationVerifier(policy_repository=self.repo,
            credential_vault=self.v.vault,clock=lambda:self.v.now,enabled=True)
        if HAS_DEPENDENCY:
            intent=self.w.WriteIntent(self.ctx.clinic_id,self.ctx.calendar_id,'professional','unit',
                'booking','operation','create',self.v.now+timedelta(hours=1),self.v.now+timedelta(hours=1,minutes=30))
            self.command=ConfirmedCreate(intent,self.ctx.operator_id,'synthetic-patient',
                self.ctx.expected_google_account,'service','slot','America/Sao_Paulo','schedule','confirmed','idempotency')
    def seal(self,*,revision=1,flags=(False,True,True,False,False)):
        envelope=self.v.cipher.seal('google-write-policy-v1',self.locator,json.dumps(self.data).encode())
        self.db.rows[self.locator]=(revision,self.v.now+timedelta(minutes=20),*flags,False,*envelope)
    def load(self):return self.repo.load_policy(self.ctx,professional_id='professional',unit_id='unit')
    def test_repository_exact_encrypted_snapshot_and_deny_defaults(self):
        policy=self.load();self.assertFalse(policy.refresh_authorized);self.assertTrue(policy.create_authorized);self.assertFalse(policy.write_enrollment_authorized)
        self.assertEqual(self.data['credential_ref'],policy.credential_ref)
        self.assertTrue(all(sql.startswith(('SELECT ','SHOW ')) for sql,_ in self.db.calls))
        self.assertIn('create_authorized BOOLEAN NOT NULL DEFAULT FALSE',SCHEMA_SQL)
        self.assertIn('BEFORE INSERT OR UPDATE',SCHEMA_SQL)
    def test_refresh_permission_requires_new_explicit_boolean_column(self):
        row=self.db.rows[self.locator]
        self.db.rows[self.locator]=row[:7]+(True,)+row[8:]
        self.assertTrue(self.load().refresh_authorized)
        for invalid in (row[:7]+row[8:],row[:7]+(1,)+row[8:]):
            self.db.rows[self.locator]=invalid
            with self.assertRaises(WritePolicyRejected):self.load()

    def test_repository_foreign_tampered_expired_and_driver_rejected(self):
        with self.assertRaises(WritePolicyRejected):self.repo.load_policy(self.ctx,professional_id='foreign',unit_id='unit')
        original=dict(self.data)
        for changes in ({'google_account':'foreign'},{'extra':True},{'credential_ref':'not-a-vault-ref'}):
            self.data=original|changes;self.seal()
            with self.assertRaises(WritePolicyRejected):self.load()
        self.data=original;self.seal();self.v.now+=timedelta(minutes=20)
        with self.assertRaises(WritePolicyRejected):self.load()
        self.db.fail=True
        with self.assertRaisesRegex(WritePolicyRejected,'^Current WRITE policy unavailable$'):self.load()
    def test_default_off_and_missing_dependency_never_query_policy_or_vault(self):
        disabled=GoogleCurrentCreateAuthorizationVerifier(policy_repository=self.repo,credential_vault=self.v.vault,
            clock=Mock(side_effect=AssertionError()),enabled=False)
        with self.assertRaises(CreateAuthorizationRejected):disabled(None,None)
        before=len(self.v.db.calls)
        with patch.dict(sys.modules,{'nexus_adaptacao.calendar_write_candidate':None}):
            with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,None)
        self.assertEqual([],self.db.calls);self.assertEqual(before,len(self.v.db.calls))
    @unittest.skipUnless(HAS_DEPENDENCY,'Pinned PR64/65 fixture required')
    def test_actual_repository_and_vault_compose_exact_pinned_grant(self):
        result=self.verifier(self.ctx,self.command)
        self.assertIs(type(result),CurrentCreateAuthorization);self.assertIs(type(result.grant),self.w.TestCalendarGrant)
        self.assertEqual((self.w.WRITE_SCOPE,),result.grant.scopes)
        self.assertEqual(self.data['credential_ref'],result.credential_ref)
        self.assertEqual(self.data['consent_ref'],result.consent_ref)
        self.assertTrue(result.write_authorized and result.explicit_write_consent)
        self.assertEqual(2,sum(sql.startswith('SELECT revision,') for sql,_ in self.db.calls))
        self.assertNotIn(self.v.tokens.access_token,repr(result))
    @unittest.skipUnless(HAS_DEPENDENCY,'Pinned PR64/65 fixture required')
    def test_enrollment_permission_never_substitutes_create_or_consent(self):
        for flags in ((True,True,False,False,False),(True,False,True,False,False),
                      (True,True,True,True,False),(True,True,True,False,True)):
            self.seal(flags=flags);before=len(self.v.db.calls)
            with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,self.command)
            self.assertEqual(before,len(self.v.db.calls))
        self.seal(flags=(False,True,True,False,False))
        self.assertTrue(self.verifier(self.ctx,self.command).write_authorized)
    @unittest.skipUnless(HAS_DEPENDENCY,'Pinned PR64/65 fixture required')
    def test_policy_change_during_vault_and_expiry_discard_authorization(self):
        load=self.v.vault.load_access_snapshot
        def changing(context):
            value=load(context);self.seal(revision=2);return value
        with patch.object(self.v.vault,'load_access_snapshot',side_effect=changing):
            with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,self.command)
        self.v.now+=timedelta(hours=1)
        with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,self.command)
    @unittest.skipUnless(HAS_DEPENDENCY,'Pinned PR64/65 fixture required')
    def test_exact_credential_ref_scope_and_create_only_binding_required(self):
        original=self.data['credential_ref'];self.data['credential_ref']='f'*64;self.seal()
        with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,self.command)
        self.data['credential_ref']=original;self.seal()
        snapshot=self.v.vault.load_access_snapshot(self.ctx)
        for value in (replace(snapshot,granted_scopes=(self.w.WRITE_SCOPE+'.readonly','openid')),
                      replace(snapshot,expires_at=self.v.now+timedelta(minutes=2))):
            with patch.object(self.v.vault,'load_access_snapshot',return_value=value):
                with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,self.command)
        for change in ({'operation':'cancel'},{'professional_id':'foreign'}):
            command=replace(self.command,intent=replace(self.command.intent,**change))
            with self.assertRaises(CreateAuthorizationRejected):self.verifier(self.ctx,command)


if __name__=='__main__':unittest.main()
