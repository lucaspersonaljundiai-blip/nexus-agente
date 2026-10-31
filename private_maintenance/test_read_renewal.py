"""Actual supplied READ run with synthetic transaction state and AEAD."""
import json,unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import Mock,patch
import renew_read_once as r
from read_decoder import READ
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,_binding
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from test_adapters import Keys

class Fake:
    def __init__(self,offset=-180):
        self.now=datetime(2026,10,29,18,tzinfo=timezone.utc)
        self.payload=dict(clinic_id='clinic',calendar_id='calendar',google_account='123')
        self.deps=SimpleNamespace(cipher=EnvelopeCipher(Keys()),index_key=b'i'*32)
        self.loc=_binding(VerifiedAccountBinding(**self.payload),self.deps.index_key)
        self.old=dict(self.payload,access_token='a'*40,refresh_token='r'*40,
            expires_at=(self.now+timedelta(seconds=offset)).isoformat(),granted_scopes=[READ,'openid'])
        self.row=self.deps.cipher.seal('tokens',self.loc,json.dumps(self.old).encode())
        self.committed_row=self.row;self.marker=None;self.pending_marker=None
        self.calls=[];self.commits=0;self.fail_commit=0;self.casfail=False
    def cursor(self):return self
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def execute(self,sql,args=()):
        self.calls.append(sql);self.sql=sql;self.args=args
        if sql.startswith('UPDATE') and not self.casfail:
            assert args[3]==self.loc and tuple(args[4:])==self.row
            self.row=tuple(args[:3])
        if sql.startswith('INSERT'):self.pending_marker=args[1]
        if sql.startswith('DELETE'):
            assert args==(self.loc,self.marker);self.pending_marker=None
    def fetchone(self):
        if self.sql.startswith('SELECT key_id'):return self.row
        if self.sql.startswith('SELECT owner_hash'):return (self.marker,)
        if self.sql.startswith('UPDATE') and self.casfail:return None
        if self.sql.startswith(('INSERT','UPDATE','DELETE')):return (self.loc,)
        raise AssertionError(self.sql)
    def commit(self):
        self.commits+=1
        if self.commits==self.fail_commit:raise RuntimeError('lost acknowledgement')
        self.marker=self.pending_marker;self.committed_row=self.row
    def rollback(self):self.row=self.committed_row;self.pending_marker=self.marker

class Tests(unittest.TestCase):
    def invoke(self,f,provider):
        with patch('socket.socket',side_effect=AssertionError('network forbidden')), \
             patch.object(r,'custody',return_value=('unchanged',)), \
             patch.object(r,'authorize',return_value=f.now):
            return r.run(f,'private-owner',f.deps,f.payload,None,provider)
    def updated(self,f,old):return dict(old,access_token='n'*40,refresh_token='z'*40,
        expires_at=(f.now+timedelta(hours=1)).isoformat())
    def test_success_within_read_margin_preserves_identity_and_clears_owned_marker(self):
        f=Fake(90)
        def provider(old):
            self.assertEqual(f.commits,1);self.assertIsNotNone(f.marker)
            return self.updated(f,old)
        self.assertEqual(self.invoke(f,provider),'COMMITTED_EXACT_READ_RENEWAL')
        self.assertEqual(f.commits,2);self.assertIsNone(f.marker)
    def test_fresh_read_no_exchange(self):
        f=Fake(3600);p=Mock()
        self.assertEqual(self.invoke(f,p),'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED')
        p.assert_not_called();self.assertEqual(f.commits,0)
    def test_provider_unknown_keeps_durable_marker(self):
        f=Fake();p=Mock(side_effect=TimeoutError())
        self.assertEqual(self.invoke(f,p),'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY')
        self.assertIsNotNone(f.marker);self.assertEqual(f.row,f.committed_row);self.assertEqual(p.call_count,1)
    def test_scope_change_or_cas_conflict_does_not_remove_durable_marker(self):
        for conflict in (False,True):
            f=Fake();f.casfail=conflict
            def p(old):return self.updated(f,old) if conflict else dict(self.updated(f,old),granted_scopes=['broad'])
            self.assertEqual(self.invoke(f,p),'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY')
            self.assertIsNotNone(f.marker)
    def test_unknown_final_commit_is_not_reported_as_success(self):
        f=Fake();f.fail_commit=2
        self.assertEqual(self.invoke(f,lambda old:self.updated(f,old)),
            'COMMIT_UNCERTAIN_DO_NOT_RETRY_PRIVATE_RECONCILIATION')

if __name__=='__main__':unittest.main()
