"""Synthetic encrypted WRITE policy/vault rows, real factory and journal.

Translated SQLite/fake rows and fake provider transport; no PostgreSQL/network.
"""
import json,unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
import test_family_supervised_renewal as renewal
from nexus_adaptacao.family_operator_write_factory import build_operator_write_pilot
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_adaptacao.calendar_write_candidate import HttpResponse

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=renewal.Tests('runTest')
        if hasattr(self,'fixture_contact'):self.f.fixture_contact=self.fixture_contact
        if hasattr(self,'fixture_source'):self.f.fixture_source=self.fixture_source
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;ctx=f.a.context;key=f.a.key;cipher=f.a.cipher;clock=lambda:f.f.now
        self.policies=PostgresWritePolicyRepository(f.connect,cipher,index_key=key,clock=clock)
        self.vault=PostgresWriteCredentialVault(f.connect,cipher,index_key=key,clock=clock)
        fields=dict(operator_id=ctx.operator_id,clinic_id=ctx.clinic_id,calendar_id=ctx.calendar_id,
                    google_account=ctx.expected_google_account,professional_id='professional',unit_id='unit')
        ph=_digest(key,'google-write-policy-binding-v1',list(fields.values()))
        binding=self.vault._binding(ctx);enrollment=_digest(key,'write-enrollment-metadata-v1',['synthetic'])
        ref=_digest(key,'write-credential-reference-v1',[binding.hex(),enrollment.hex()])
        seal=lambda p,a,v:cipher.seal(p,a,json.dumps(v,sort_keys=True,separators=(',',':')).encode())
        self.policy=[1,f.f.now+timedelta(hours=1),True,True,True,False,False,False,
            *seal('google-write-policy-v1',ph,fields|dict(policy_ref='policy',consent_ref='consent',credential_ref=ref.hex()))]
        token=dict(operator_id=ctx.operator_id,clinic_id=ctx.clinic_id,calendar_id=ctx.calendar_id,
            google_account=ctx.expected_google_account,access_token='synthetic-access-'+'a'*40,
            refresh_token='synthetic-refresh-'+'r'*40,expires_at=(f.f.now+timedelta(hours=1)).isoformat(),
            granted_scopes=WRITE_SCOPES,enrollment_reference='synthetic')
        self.vaultrow=[ref,enrollment,*seal('google-write-credential-v1',binding+ref,token)]
        original=renewal.Cursor.execute
        def execute(cur,sql,args=()):
            if sql=='SELECT clock_timestamp()':cur.special=(f.f.now,);return
            if 'FROM nexus_google_write_policy_v1.policies' in sql:
                if args!=(ph,):raise AssertionError('wrong policy binding')
                cur.special=tuple(self.policy);return
            if 'FROM nexus_google_write_oauth_v1.credentials c' in sql:
                if args!=(binding,):raise AssertionError('wrong vault binding')
                cur.special=tuple(self.vaultrow);return
            return original(cur,sql,args)
        self.p=patch.object(renewal.Cursor,'execute',execute);self.p.start();self.addCleanup(self.p.stop)
        def transport_factory(grant):
            def transport(request):
                self.assertEqual(f.f.active,0)
                f.calls.append(request.method)
                if request.method=='GET':return HttpResponse(404)
                data=dict(request.body);data['etag']='"fixture"';return HttpResponse(201,data)
            return transport
        f.composition,f.worker=build_operator_write_pilot(provider=f.provider,authority=f.authority,snapshot_reader=f.snapshot,
            policies=self.policies,vault=self.vault,transport_factory=transport_factory,clock=clock,enabled=True)
        f.adapter=f.composition._adapter
        self.factory=f.adapter._candidate
        if not getattr(self,'skip_stage',False):
            f.f.now+=timedelta(seconds=1);f.renew();self.binding=f.stage()
    def test_journal_runs_concrete_factory_with_encrypted_records(self):
        result=self.f.worker.run_once(clinic_id='nexus-piloto',operation_id=self.binding.intent.operation_id)
        self.assertEqual(result.state,'applied');self.assertEqual(self.f.calls.count('POST'),1)
    def test_revoked_policy_blocks_all_provider_requests(self):
        self.policy[6]=True
        result=self.f.worker.run_once(clinic_id='nexus-piloto',operation_id=self.binding.intent.operation_id)
        self.assertNotEqual(result.state,'applied')
        self.assertNotIn('POST',self.f.calls)
    def test_factory_rejects_policy_and_binding_failures(self):
        for index,value in ((3,False),(4,False),(5,True),(6,True),(1,self.f.f.now)):
            old=self.policy[index];self.policy[index]=value
            with self.subTest(index=index),self.assertRaises(PermissionError):self.factory(self.binding,lambda _:True)
            self.policy[index]=old
        foreign=replace(self.binding,intent=replace(self.binding.intent,calendar_id='foreign'))
        with self.assertRaises(PermissionError):self.factory(foreign,lambda _:True)
        old=self.vaultrow[-1];self.vaultrow[-1]=b'tampered'
        with self.assertRaises(PermissionError):self.factory(self.binding,lambda _:True)
        self.vaultrow[-1]=old

    def test_revocation_after_get_blocks_post(self):
        def transport_factory(_):
            def transport(request):
                self.f.calls.append(request.method)
                if request.method=='GET':self.policy[6]=True;return HttpResponse(404)
                raise AssertionError('WRITE policy was revoked')
            return transport
        self.factory._transport=transport_factory
        result=self.f.worker.run_once(clinic_id='nexus-piloto',operation_id=self.binding.intent.operation_id)
        self.assertNotEqual(result.state,'applied');self.assertNotIn('POST',self.f.calls)
