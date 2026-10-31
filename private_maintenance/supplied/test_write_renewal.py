import json
import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import patch,Mock
import common as c
import check_write_expiry as e
import renew_write_once as r
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,_digest

class Keys:
    def active(self):return 'fixture',b'c'*32
    def get(self,k):return b'c'*32
class Fake:
    def __init__(self,expired=True,lock=False,failupdate=False,commitfail=0,casfail=False):
        self.casfail=casfail
        self.now=datetime(2026,10,29,14,tzinfo=timezone.utc);self.lock=lock;self.calls=[];self.commits=0;self.rollbacks=0;self.failupdate=failupdate;self.commitfail=commitfail
        self.fields=dict(operator_id=c.fixed.OPERATOR,clinic_id=c.fixed.CLINIC,calendar_id=c.fixed.CALENDAR,google_account='123',professional_id='profissional-piloto',unit_id='unidade-piloto')
        self.deps=SimpleNamespace(index_key=b'i'*32,cipher=EnvelopeCipher(Keys()))
        self.vault=c.PostgresWriteCredentialVault(lambda:None,self.deps.cipher,index_key=self.deps.index_key,clock=lambda:self.now)
        self.locator=self.vault._binding_fields(c.binding_fields(self.fields))
        enrollment=_digest(self.deps.index_key,'write-enrollment-metadata-v1',['fixture-enrollment'])
        reference=_digest(self.deps.index_key,'write-credential-reference-v1',[self.locator.hex(),enrollment.hex()])
        self.old=c.binding_fields(self.fields)
        self.old.update(access_token='a'*40,refresh_token='r'*40,expires_at=(self.now+timedelta(minutes=-3 if expired else 60)).isoformat(),granted_scopes=list(c.WRITE_SCOPES),enrollment_reference='fixture-enrollment',oauth_client_id='fixture')
        self.original=(reference,enrollment,*self.deps.cipher.seal(c._PURPOSE,self.locator+reference,json.dumps(self.old).encode()))
        self.row=self.original;self.owner=None;self.marker=None
        self.policy=SimpleNamespace(valid_until=c.fixed.EXPIRES,write_enrollment_authorized=True,clinic_write_consented=True,refresh_authorized=True,create_authorized=False,paused=False,revoked=False)
    def cursor(self):return self
    def __enter__(self):return self
    def __exit__(self,*a):pass
    def execute(self,sql,args=()):
        self.sql=sql;self.args=args;self.calls.append(sql)
        if sql.startswith('UPDATE'):
            if self.failupdate:raise RuntimeError('SECRET')
            assert tuple(args[4:])==self.original
            self.row=(*self.original[:2],*args[:3])
    def fetchone(self):
        if self.sql.startswith('SELECT clock_timestamp(),'):return (self.now,not self.lock)
        if self.sql=='SELECT clock_timestamp()':return (self.now,)
        if self.sql.startswith('SELECT credential_ref'):return self.row
        if self.sql.startswith('INSERT'):
            if self.lock:return None
            self.owner=self.args[1];return (self.locator,)
        if self.sql.startswith('SELECT owner_hash'):return (self.owner,)
        if self.sql.startswith('UPDATE') and self.casfail:return None
        if self.sql.startswith(('UPDATE','DELETE')):return (self.locator,)
        raise AssertionError(self.sql)
    def commit(self):
        self.commits+=1
        if self.commits==self.commitfail:raise RuntimeError('SECRET')
        if self.commits==1:self.marker=self.owner
        else:self.marker=None
    def rollback(self):self.rollbacks+=1;self.row=self.original

class Tests(unittest.TestCase):
    def invoke(self,f,provider):
        with patch.object(r,'custody',return_value=('metadata',)),patch.object(c,'principal'),patch.object(c,'policy',return_value=f.policy):
            return r.run(f,'owner',f.deps,f.fields,f.vault,None,provider,'fixture')
    def refreshed(self,old):return dict(old,access_token='n'*40,expires_at=datetime(2026,10,29,15,tzinfo=timezone.utc).isoformat())
    def custody_fixture(self,change=None):
        columns={
          'credential_locks': ('binding_hash','owner_hash'),
          'credentials': ('binding_hash','credential_ref','enrollment_hash','key_id','nonce','ciphertext'),
          'policies': ('binding_hash','revision','valid_until','write_enrollment_authorized','clinic_write_consented','create_authorized','refresh_authorized','paused','revoked','key_id','nonce','ciphertext'),
          'principals': ('subject_hash','clinic_hash','active','key_id','nonce','ciphertext')}
        ones=[(True,)*6];alls=[[('credential_locks',1,'acl','acl',True,True,'columns'),('credentials',1,'acl','acl',True,True,'columns')]]
        for table,names in columns.items():
            metadata=[1,'table-acl','schema-acl',True,False,table=='credential_locks',False,False,False,False]
            rows=[[name,'column-acl',True,table!='policies',table=='principals' and name=='key_id',False,False] for name in names]
            if change:change(table,metadata,rows)
            ones.append(tuple(metadata));alls.append([tuple(row) for row in rows])
        cur=Mock();cur.fetchone.side_effect=ones;cur.fetchall.side_effect=alls
        return cur
    def test_custody_accepts_exact_authorized_enrollment_acl(self):
        cur=self.custody_fixture();snapshot=c.custody(cur,'admin')
        self.assertEqual(len(snapshot[1]),4)
        self.assertTrue(all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list))
    def test_custody_rejects_acl_expansion_or_wrong_update_column(self):
        changes=[
          lambda t,m,rs: m.__setitem__(5,True) if t=='credentials' else None,
          lambda t,m,rs: m.__setitem__(4,True) if t=='principals' else None,
          lambda t,m,rs: rs[0].__setitem__(4,True) if t=='credentials' else None,
          lambda t,m,rs: rs[0].__setitem__(3,True) if t=='policies' else None,
          lambda t,m,rs: rs[0].__setitem__(6,True) if t=='principals' else None,
          lambda t,m,rs: (rs[2].__setitem__(4,True),rs[3].__setitem__(4,False)) if t=='principals' else None,
          lambda t,m,rs: rs.append(['extra','acl',True,True,False,False,False]) if t=='credentials' else None]
        for change in changes:
            with self.assertRaises(Exception):c.custody(self.custody_fixture(change),'admin')
    def test_custody_snapshot_includes_column_acl_drift(self):
        original=c.custody(self.custody_fixture(),'admin')
        changed=c.custody(self.custody_fixture(lambda t,m,rs:rs[0].__setitem__(1,'different-acl') if t=='policies' else None),'admin')
        self.assertNotEqual(original,changed)
    def test_policy_exact_encrypted_binding_and_reference(self):
        f=Fake();locator=c._digest(f.deps.index_key,'google-write-policy-binding-v1',[f.fields[k] for k in c.POLICY_KEYS])
        data=dict(f.fields,policy_ref='fixture-policy',consent_ref='fixture-consent',credential_ref=f.original[0].hex())
        envelope=f.deps.cipher.seal('google-write-policy-v1',locator,json.dumps(data).encode())
        cur=Mock();cur.fetchone.return_value=(1,c.fixed.EXPIRES,True,True,False,False,False,False,*envelope)
        actual=c.policy(cur,f.deps,f.fields,f.original[0]);self.assertFalse(actual.refresh_authorized)
        with self.assertRaises(Exception):c.policy(cur,f.deps,f.fields,b'z'*32)
        with self.assertRaises(Exception):c.policy(cur,f.deps,dict(f.fields,unit_id='foreign'),f.original[0])
    def test_deadline_armed_and_restored(self):
        response=SimpleNamespace(code=200,read=lambda n:b'{}',close=Mock())
        with patch.object(r,'build_opener') as opener,patch.object(r.signal,'getitimer',return_value=(0.0,0.0)),patch.object(r.signal,'getsignal',return_value='previous'),patch.object(r.signal,'signal') as handler,patch.object(r.signal,'setitimer') as timer:
            opener.return_value.open.return_value=response
            r.OnceTransport()(r.ENDPOINT,method='POST',body=b'x')
            self.assertEqual([x.args[1] for x in timer.call_args_list],[12,0])
            self.assertEqual(handler.call_args.args[1],'previous')
    def test_checker_boolean_select_only(self):
        for expired in (True,False):
            f=Fake(expired=expired)
            with patch.object(e,'principal'),patch.object(e,'policy',return_value=f.policy):out=e.inspect(f,f.deps,f.vault,None,f.fields)
            self.assertEqual(out['expired'],expired);self.assertTrue(all(type(v) is bool for v in out.values()));self.assertTrue(all(s.startswith('SELECT') for s in f.calls))
    def test_refresh_false_no_exchange_no_marker(self):
        f=Fake();f.policy.refresh_authorized=False;provider=Mock()
        self.assertEqual(self.invoke(f,provider),'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED');provider.assert_not_called();self.assertEqual(f.commits,0)
    def test_other_authority_denials(self):
        for flag,value in [('create_authorized',True),('paused',True),('revoked',True),('clinic_write_consented',False),('write_enrollment_authorized',False),('valid_until',datetime(2026,10,29,13,tzinfo=timezone.utc))]:
            f=Fake();setattr(f.policy,flag,value);provider=Mock()
            self.assertEqual(self.invoke(f,provider),'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED');provider.assert_not_called()
    def test_marker_before_provider_atomic_final(self):
        f=Fake()
        def provider(old):self.assertEqual(f.commits,1);self.assertIsNotNone(f.marker);return self.refreshed(old)
        self.assertEqual(self.invoke(f,provider),'COMMITTED_EXACT_WRITE_RENEWAL');self.assertEqual(f.commits,2);self.assertIsNone(f.marker)
        self.assertEqual(sum(s.startswith('UPDATE') for s in f.calls),1)
        self.assertTrue(any('AND owner_hash=%s' in s for s in f.calls if s.startswith('DELETE')))
    def test_lock_unexpired_and_wrong_client(self):
        cases=[Fake(lock=True),Fake(expired=False)]
        wrong=Fake();wrong.old['oauth_client_id']='wrong';wrong.original=(*wrong.original[:2],*wrong.deps.cipher.seal(c._PURPOSE,wrong.locator+wrong.original[0],json.dumps(wrong.old).encode()));wrong.row=wrong.original;cases.append(wrong)
        for f in cases:
            provider=Mock();self.assertEqual(self.invoke(f,provider),'PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED');provider.assert_not_called()
    def test_provider_and_update_failure_preserve_lock(self):
        for f,provider in [(Fake(),Mock(side_effect=RuntimeError('SECRET'))),(Fake(failupdate=True),self.refreshed),(Fake(casfail=True),self.refreshed)]:
            self.assertEqual(self.invoke(f,provider),'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY');self.assertEqual(f.row,f.original);self.assertIsNotNone(f.marker)
    def test_uncertain_commits(self):
        f=Fake(commitfail=1);provider=Mock();self.assertEqual(self.invoke(f,provider),'MARKER_COMMIT_UNCERTAIN_NO_EXCHANGE_DO_NOT_RETRY');provider.assert_not_called()
        f=Fake(commitfail=2);self.assertEqual(self.invoke(f,self.refreshed),'COMMIT_UNCERTAIN_DO_NOT_RETRY_PRIVATE_RECONCILIATION')
    def test_immutable_scope_enrollment_rejected(self):
        for key,value in [('granted_scopes',['broad']),('enrollment_reference','wrong'),('oauth_client_id','wrong')]:
            f=Fake();self.assertEqual(self.invoke(f,lambda old:dict(self.refreshed(old),**{key:value})),'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY')
    def test_decoder_binding_envelope_integrity(self):
        f=Fake();foreign=dict(f.fields,clinic_id='foreign')
        with self.assertRaises(Exception):f.vault._decode_fields(c.binding_fields(foreign),f.row)
        with self.assertRaises(Exception):f.vault._decode_fields(c.binding_fields(f.fields),(b'z'*32,*f.row[1:]))
    def test_official_sdk_rotation_or_omission(self):
        for rotated in (None,'z'*40):
            response={'access_token':'n'*40,'token_type':'Bearer','expires_in':3600,'scope':' '.join(r.SCOPES)}
            if rotated:response['refresh_token']=rotated
            transport=Mock(return_value=SimpleNamespace(status=200,data=json.dumps(response).encode(),headers={}))
            result=r.exchange(Fake().old,{'NEXUS_GOOGLE_CLIENT_ID':'fixture','NEXUS_GOOGLE_CLIENT_SECRET':'fixture'},transport)
            self.assertEqual(result['refresh_token'],rotated or 'r'*40);self.assertEqual(transport.call_count,1)
    def test_transport_one_post_no_proxy_redirect_retry(self):
        t=r.OnceTransport();response=SimpleNamespace(code=200,read=lambda n:b'{}',close=lambda:None)
        with patch.object(r,'build_opener') as opener:
            opener.return_value.open.return_value=response
            t(r.ENDPOINT,method='POST',body=b'x')
            self.assertEqual(opener.call_args.args[0].proxies,{})
            with self.assertRaises(Exception):t(r.ENDPOINT,method='POST',body=b'x')
            self.assertEqual(opener.return_value.open.call_count,1)
        for code in (302,503):
            response=SimpleNamespace(code=code,read=Mock(side_effect=AssertionError()),close=Mock())
            with patch.object(r,'build_opener') as opener:
                opener.return_value.open.return_value=response
                with self.assertRaises(Exception):r.OnceTransport()(r.ENDPOINT,method='POST',body=b'x')
                response.read.assert_not_called();response.close.assert_called_once()
    def test_strict_transport_json_and_limits(self):
        for raw in (b'{"a":1,"a":2}',b'x'*65537,b'[]'):
            response=SimpleNamespace(code=200,read=lambda n:raw,close=Mock())
            with patch.object(r,'build_opener') as opener:
                opener.return_value.open.return_value=response
                t=r.OnceTransport()
                with self.assertRaises(Exception):t(r.ENDPOINT,method='POST',body=b'x')
                self.assertTrue(t.used)
                with self.assertRaises(Exception):t(r.ENDPOINT,method='POST',body=b'x')
                self.assertEqual(opener.return_value.open.call_count,1)
    def test_scope_expansion_and_bad_expiry_denied(self):
        for change in ({'scope':None},{'refresh_token':None},{'scope':'broad'},{'expires_in':True},{'expires_in':0},{'token_type':'Other'}):
            data=dict(access_token='n'*40,token_type='Bearer',expires_in=3600,scope=' '.join(r.SCOPES));data.update(change)
            transport=Mock(return_value=SimpleNamespace(status=200,data=json.dumps(data).encode(),headers={}))
            with self.assertRaises(Exception):r.exchange(Fake().old,{'NEXUS_GOOGLE_CLIENT_ID':'fixture','NEXUS_GOOGLE_CLIENT_SECRET':'fixture'},transport)
            self.assertEqual(transport.call_count,1)
if __name__=='__main__':unittest.main()
