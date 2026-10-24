"""Synthetic DBAPI/AES-GCM evidence only, no PostgreSQL/Google/access changes."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import unittest
import json
from unittest.mock import patch
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_adaptacao.google_oauth_write_exchange import VerifiedPendingWriteTokens,WRITE_SCOPES
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault,WriteVaultRejected
from test_google_oauth_pg_storage import FixtureKeys


class Database:
    def __init__(self,clock):
        self.clock=clock;self.locks={};self.tokens={};self.calls=[];self.commits=0
        self.fail_commit_at=None;self.fail_unlock=False
    def connect(self):return Connection(self)


class Connection:
    autocommit=False
    def __init__(self,db):
        self.db=db;self.locks=deepcopy(db.locks);self.tokens=deepcopy(db.tokens);self.result=None
    def cursor(self):return self
    def close(self):pass
    def rollback(self):pass
    def fetchone(self):return self.result
    def commit(self):
        self.db.locks=self.locks;self.db.tokens=self.tokens;self.db.commits+=1
        if self.db.commits==self.db.fail_commit_at:raise RuntimeError('synthetic-secret-commit')
    def execute(self,sql,params=()):
        self.db.calls.append((sql,params));self.result=None
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif sql=='SELECT clock_timestamp()':self.result=(self.db.clock(),)
        elif sql.startswith('INSERT INTO nexus_google_write_oauth_v1.credential_locks'):
            binding,owner,again=params;assert binding==again
            if binding not in self.locks and binding not in self.tokens:
                self.locks[binding]=owner;self.result=(binding,)
        elif sql.startswith('INSERT INTO nexus_google_write_oauth_v1.credentials'):
            binding,ref,enrollment,key,nonce,ciphertext,again,owner=params
            assert binding==again
            if binding in self.tokens or any(row[1]==enrollment for row in self.tokens.values()):raise ValueError('duplicate')
            if self.locks.get(binding)==owner:
                self.tokens[binding]=(ref,enrollment,key,nonce,ciphertext);self.result=(ref,)
        elif sql.startswith('DELETE FROM nexus_google_write_oauth_v1.credential_locks'):
            if self.db.fail_unlock:raise RuntimeError('synthetic-secret-unlock')
            binding,owner=params
            if self.locks.get(binding)==owner:del self.locks[binding];self.result=(binding,)
        elif sql.startswith('SELECT c.credential_ref'):
            binding,=params
            if binding not in self.locks:self.result=self.tokens.get(binding)
        else:raise AssertionError(sql)


class WriteVaultTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('Network forbidden')).start()
        self.now=datetime(2026,10,24,12,tzinfo=timezone.utc)
        self.ctx=OperatorContext('s'*48,'operator','clinic','calendar@example.invalid','subject',
            'c'*48,self.now+timedelta(hours=2))
        self.tokens=VerifiedPendingWriteTokens('operator','clinic',self.ctx.calendar_id,'subject',
            'synthetic-access-'+'a'*40,'synthetic-refresh-'+'r'*40,
            self.now+timedelta(hours=1),WRITE_SCOPES)
        self.db=Database(lambda:self.now);self.cipher=EnvelopeCipher(FixtureKeys())
        self.vault=PostgresWriteCredentialVault(self.db.connect,self.cipher,index_key=b'i'*32,clock=lambda:self.now)
    def store(self,**changes):
        return self.vault.store_verified(self.tokens,**(dict(context=self.ctx,enrollment_reference='synthetic-enrollment-1')|changes))
    def load(self):return self.vault.load_access_snapshot(self.ctx)
    def test_roundtrip_access_only_ack_not_consent_and_no_readonly_namespace(self):
        self.assertEqual([],self.db.calls);receipt=self.store()
        self.assertTrue(receipt.storage_acknowledged);self.assertFalse(receipt.reconciliation_required)
        self.assertEqual(3,self.db.commits);self.assertEqual({},self.db.locks)
        value=self.load();self.assertEqual(self.tokens.access_token,value.access_token)
        self.assertEqual(receipt.credential_ref,value.credential_ref);self.assertEqual(WRITE_SCOPES,value.granted_scopes)
        self.assertFalse(hasattr(value,'refresh_token'));self.assertFalse(hasattr(value,'consent_ref'))
        for obj in (receipt,value,self.vault):
            for secret in (self.tokens.access_token,self.tokens.refresh_token,'synthetic-enrollment-1'):
                self.assertNotIn(secret,repr(obj))
        self.assertTrue(all('nexus_oauth_v1.' not in sql for sql,_ in self.db.calls))
    def test_original_client_metadata_preserved_without_breaking_legacy_access(self):
        self.tokens=replace(self.tokens,oauth_client_id='original-client.apps.googleusercontent.com')
        self.store();binding=self.vault._binding(self.ctx);row=self.db.tokens[binding]
        payload=json.loads(self.cipher.open('google-write-credential-v1',binding+row[0],row[2:]))
        self.assertEqual(self.tokens.oauth_client_id,payload['oauth_client_id'])
        self.assertEqual(self.tokens.access_token,self.load().access_token)

    def test_duplicate_and_existing_reconciliation_lock_never_overwrite(self):
        self.store();before=deepcopy(self.db.tokens)
        with self.assertRaises(WriteVaultRejected):self.store(enrollment_reference='different')
        self.assertEqual(before,self.db.tokens)
        self.db.tokens={};self.db.locks[self.vault._binding(self.ctx)]=b'x'*32
        with self.assertRaises(WriteVaultRejected):self.store()
        self.assertEqual({},self.db.tokens)
    def test_uncertain_insert_retains_lock_and_blocks_access(self):
        self.db.fail_commit_at=2
        with self.assertRaisesRegex(WriteVaultRejected,'^WRITE credential unavailable; reconcile before retry$'):self.store()
        self.assertEqual(1,len(self.db.tokens));self.assertEqual(1,len(self.db.locks))
        with self.assertRaises(WriteVaultRejected):self.load()
        with self.assertRaises(WriteVaultRejected):self.store()
        self.assertEqual(1,len(self.db.tokens))
    def test_unlock_failure_does_not_mislabel_known_storage_ack(self):
        self.db.fail_unlock=True;receipt=self.store()
        self.assertTrue(receipt.storage_acknowledged and receipt.reconciliation_required)
        self.assertEqual(1,len(self.db.tokens));self.assertEqual(1,len(self.db.locks))
        with self.assertRaises(WriteVaultRejected):self.load()
    def test_unknown_unlock_ack_reports_reconciliation_even_if_released(self):
        self.db.fail_commit_at=3;receipt=self.store()
        self.assertTrue(receipt.storage_acknowledged and receipt.reconciliation_required)
        self.assertEqual({},self.db.locks);self.assertEqual(self.tokens.access_token,self.load().access_token)
        # Snapshot is not authority: known token storage can coexist with unknown
        # unlock acknowledgement; no policy/consent/grant is fabricated.
    def test_wrong_binding_profile_type_and_expiry_rejected(self):
        original=self.tokens
        for changes in ({'operator_id':'other'},{'google_account':'other'},
                        {'granted_scopes':(WRITE_SCOPES[0]+'.readonly','openid')},
                        {'expires_at':self.now+timedelta(minutes=5)}):
            self.tokens=replace(original,**changes)
            with self.assertRaises(WriteVaultRejected):self.store()
        self.assertEqual({},self.db.tokens);self.assertEqual({},self.db.locks)
    def test_wrong_context_and_tamper_cannot_load(self):
        self.store();original=self.ctx
        for field in ('operator_id','clinic_id','calendar_id','expected_google_account'):
            self.ctx=replace(original,**{field:'other'})
            with self.assertRaises(WriteVaultRejected):self.load()
        self.ctx=original;key=next(iter(self.db.tokens));row=list(self.db.tokens[key]);row[-1]=b'tampered';self.db.tokens[key]=tuple(row)
        with self.assertRaises(WriteVaultRejected):self.load()
    def test_post_io_expiry_and_clock_rollback_denied(self):
        self.store();before=self.now
        times=iter([before,before,self.tokens.expires_at-timedelta(minutes=2)])
        self.vault._clock=lambda:next(times)
        with self.assertRaises(WriteVaultRejected):self.load()
        times=iter([before,before,before-timedelta(seconds=1)])
        with self.assertRaises(WriteVaultRejected):self.load()


if __name__=='__main__':unittest.main()
