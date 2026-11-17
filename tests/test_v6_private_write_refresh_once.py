import copy
from datetime import datetime,timezone,timedelta
import json
from types import SimpleNamespace
import unittest
from scripts.v6_private_write_refresh_once import V6PrivateWriteRefreshOnce,updated_payload
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES


class DB:
    def __init__(self):
        self.now=datetime.now(timezone.utc);self.rev=1;self.refresh=False;self.lock=None;self.commits=0
        self.active=False;self.corrupt_readback=False;self.fail_commit=0
        self.fields={k:k for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')}
        self.old=self.fields|dict(access_token='old-access-'+'x'*30,refresh_token='refresh-'+'r'*30,
            expires_at=(self.now-timedelta(hours=2)).isoformat(),granted_scopes=list(WRITE_SCOPES),
            oauth_client_id='1234567890-test.apps.googleusercontent.com')
        self.row=(b'r'*32,b'e'*32,'key',b'n'*12,json.dumps(self.old).encode())
    def connect(self):
        db=self
        class Connection:
            autocommit=False
            def __init__(self):self.snapshot=copy.deepcopy((db.rev,db.refresh,db.lock,db.row));self.done=False
            def cursor(self):return Cursor(db)
            def commit(self):
                db.commits+=1;self.done=True
                if db.commits==db.fail_commit:raise OSError('uncertain commit')
            def rollback(self):
                if not self.done:db.rev,db.refresh,db.lock,db.row=self.snapshot
            def close(self):pass
        return Connection()


class Cursor:
    def __init__(self,db):self.db=db;self.result=None
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def fetchone(self):return self.result
    def execute(self,q,p=()):
        d=self.db;self.result=None
        if q.startswith('SET ') or q.startswith('LOCK '):return
        if q.startswith('SELECT current_database'):self.result=('nexus_whatsapp_inbox_teste','nexus_inbox_teste','nexus_inbox_teste')
        elif q.startswith('SELECT EXISTS'):self.result=(d.active,)
        elif q.startswith('SELECT clock_timestamp'):self.result=(d.now,)
        elif q.startswith('SELECT credential_ref'):
            self.result=d.row
            if d.corrupt_readback and d.commits>=2:self.result=None
        elif q.startswith('SELECT revision'):
            payload=d.fields|{'credential_ref':(b'r'*32).hex()}
            self.result=(d.rev,d.now+timedelta(hours=6),True,True,False,d.refresh,False,False,False,False,
                         'key',b'n'*12,json.dumps(payload).encode())
        elif q.startswith('SELECT owner_hash'):self.result=(d.lock,) if d.lock else None
        elif q.startswith('INSERT INTO nexus_v6_google_write_oauth_v1.credential_locks'):
            if d.lock:raise ValueError('already locked')
            d.lock=p[1]
        elif q.startswith('UPDATE nexus_v6_google_write_policy'):
            if p[1]!=d.rev:raise ValueError('CAS')
            d.rev+=1;d.refresh='=TRUE' in q;self.result=(d.rev,)
        elif q.startswith('DELETE FROM nexus_v6_google_write_oauth_v1.credentials'):
            self.result=(d.row[0],);d.row=None
        elif q.startswith('INSERT INTO nexus_v6_google_write_oauth_v1.credentials'):d.row=tuple(p[1:])
        elif q.startswith('DELETE FROM nexus_v6_google_write_oauth_v1.credential_locks'):
            if d.lock==p[1]:d.lock=None;self.result=(p[0],)
        else:raise AssertionError(q)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.db=DB();self.calls=[]
        self.cipher=SimpleNamespace(open=lambda purpose,aad,row:row[2],
            seal=lambda purpose,aad,raw:('key',b'z'*12,raw))
        def decode(fields,row):
            if row is None:raise ValueError()
            data=json.loads(row[4]);return data,row[0],datetime.fromisoformat(data['expires_at'])
        self.vault=SimpleNamespace(_storage=SimpleNamespace(name='v6-isolated-v1',domain=lambda s:'v6:'+s),
            _cipher=self.cipher,_binding_fields=lambda f:b'b'*32,_decode_fields=decode)
    def job(self):
        return V6PrivateWriteRefreshOnce(connect=self.db.connect,vault=self.vault,cipher=self.cipher,
            fields={k:self.db.fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account')},
            policy_fields=self.db.fields,locator=b'l'*32,client_id=self.db.old['oauth_client_id'],client_secret='secret')
    def transport(self,*a):
        self.assertEqual(self.db.commits,1)
        self.assertIsNotNone(self.db.lock)
        self.assertTrue(self.db.refresh)
        self.calls.append(1)
        return dict(access_token='new-access-'+'n'*30,token_type='Bearer',expires_in=3600,scope=' '.join(WRITE_SCOPES))
    def test_success_claim_before_provider_readback_before_unlock_and_no_rerun(self):
        j=self.job()
        self.assertEqual(j.execute(approved=True,transport=self.transport),'V6_REFRESH_STORED_VERIFIED_NO_CREATE')
        self.assertFalse(self.db.refresh);self.assertIsNone(self.db.lock)
        self.assertEqual(self.calls,[1]);self.assertEqual(self.db.commits,3)
        self.assertEqual(j.execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED')
    def test_no_approval_or_active_run_never_calls_provider(self):
        self.assertEqual(self.job().execute(transport=self.transport),'V6_REFRESH_DENIED')
        self.db.active=True
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED_BEFORE_CLAIM')
        self.assertEqual(self.calls,[])
    def test_unknown_claim_commit_does_not_call_provider(self):
        self.db.fail_commit=1
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK')
        self.assertEqual(self.calls,[]);self.assertIsNotNone(self.db.lock)
    def test_unknown_storage_commit_does_not_unlock_or_retry(self):
        self.db.fail_commit=2
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK')
        self.assertEqual(self.calls,[1]);self.assertIsNotNone(self.db.lock)
        self.assertNotEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_STORED_VERIFIED_NO_CREATE')
        self.assertEqual(self.calls,[1])
    def test_provider_timeout_keeps_lock_and_original_credential(self):
        original=self.db.row
        def timeout(*a):self.calls.append(1);raise TimeoutError()
        self.assertEqual(self.job().execute(approved=True,transport=timeout),'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK')
        self.assertEqual(self.db.row,original);self.assertIsNotNone(self.db.lock);self.assertEqual(self.calls,[1])
    def test_existing_lock_and_current_token_deny_without_provider(self):
        self.db.lock=b'other-owner'
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED_BEFORE_CLAIM')
        self.db.lock=None
        old=self.db.old|{'expires_at':(self.db.now+timedelta(minutes=50)).isoformat()}
        self.db.row=(*self.db.row[:4],json.dumps(old).encode())
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED_BEFORE_CLAIM')
        self.assertEqual(self.calls,[])
    def test_scope_expansion_after_provider_keeps_lock_and_old_credential(self):
        original=self.db.row
        def expanded(*a):
            self.calls.append(1)
            return self.transport_response()|{'scope':' '.join(WRITE_SCOPES)+' extra'}
        self.assertEqual(self.job().execute(approved=True,transport=expanded),'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK')
        self.assertEqual(self.db.row,original);self.assertIsNotNone(self.db.lock)
    def test_professional_binding_mismatch_denied(self):
        j=self.job();j.policy_fields=self.db.fields|{'professional_id':'foreign'}
        self.assertEqual(j.execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED_BEFORE_CLAIM')
        self.assertEqual(self.calls,[])
    def test_bad_readback_never_unlocks(self):
        self.db.corrupt_readback=True
        self.assertEqual(self.job().execute(approved=True,transport=self.transport),'V6_REFRESH_UNKNOWN_NO_RETRY_RECONCILE_LOCK')
        self.assertIsNotNone(self.db.lock)
    def test_profile_and_client_mismatch_deny_before_provider(self):
        self.vault._storage.name='legacy-v1'
        with self.assertRaises(ValueError):self.job()
        self.vault._storage.name='v6-isolated-v1'
        j=self.job();j.client_id='foreign.apps.googleusercontent.com'
        self.assertEqual(j.execute(approved=True,transport=self.transport),'V6_REFRESH_DENIED_BEFORE_CLAIM')
        self.assertEqual(self.calls,[])
    def test_payload_preserves_binding_refresh_and_optional_id_token(self):
        response=self.transport_response()
        response.pop('scope');response['id_token']='ignored.identity.assertion'
        new=updated_payload(self.db.old,response,self.db.now)
        for k in self.db.old:
            if k not in ('access_token','expires_at'):self.assertEqual(new[k],self.db.old[k])
    def test_optional_google_refresh_lifetime_is_not_persisted_as_authority(self):
        response=self.transport_response()|{'refresh_token_expires_in':604799}
        new=updated_payload(self.db.old,response,self.db.now)
        self.assertNotIn('refresh_token_expires_in',new)
        for bad in (True,0,-1,'604799'):
            with self.assertRaises(ValueError):updated_payload(self.db.old,response|{'refresh_token_expires_in':bad},self.db.now)
    def transport_response(self):return dict(access_token='a'*32,token_type='Bearer',expires_in=3600,scope=' '.join(WRITE_SCOPES))
    def test_scope_expansion_error_and_invalid_ttl_rejected(self):
        for update in ({'scope':' '.join(WRITE_SCOPES)+' new-scope'},{'expires_in':True},
                       {'expires_in':1},{'token_type':'Other'},{'error':'invalid_grant'}):
            with self.assertRaises(ValueError):updated_payload(self.db.old,self.transport_response()|update,self.db.now)


if __name__=='__main__':unittest.main()
