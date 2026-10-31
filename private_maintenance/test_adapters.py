"""Offline private-adapter contracts: synthetic SQL/AEAD, never live custody."""
import json,unittest
from enum import IntEnum
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import Mock,patch
from maintenance import Policy,Credential
from policy_adapter import PolicyAdapter,Snapshot,DrainGuard,CommitUncertain,validate_scope_payload,PIN
from read_decoder import decode,READ
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,_digest
from nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy


class Keys:
    def active(self):return 'fixture',b'c'*32
    def get(self,k):return b'c'*32

class Guard(DrainGuard):
    def assert_current(self,fence):
        if fence!='synthetic-only':raise PermissionError('not drained')


class Cursor:
    def __init__(self,connection):self.conn=connection;self.rows=[]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def execute(self,sql,args=()):
        self.conn.calls.append((sql,args))
        if sql=='SELECT clock_timestamp()':self.rows=[(self.conn.now,)];return
        if not sql.startswith('UPDATE nexus_google_write_policy_v1.policies SET create_authorized=%s WHERE'):
            raise AssertionError('unexpected mutation')
        self.rows=[] if self.conn.conflict else [replace(self.conn.before.policy,
            revision=self.conn.before.policy.revision+1,create_authorized=args[0]).values()]
    def fetchone(self):return self.rows.pop(0) if self.rows else None

class Connection:
    def __init__(self,before):
        self.autocommit=False;self.closed=False
        self.info=SimpleNamespace(transaction_status=TransactionStatus.IDLE)
        self.before=before;self.now=datetime(2026,10,29,18,tzinfo=timezone.utc)
        self.calls=[];self.commits=0;self.rollbacks=0;self.conflict=False;self.uncertain=False
    def cursor(self):return Cursor(self)
    def commit(self):
        self.commits+=1
        if self.uncertain:raise RuntimeError('sensitive details')
    def rollback(self):self.rollbacks+=1


class TransactionStatus(IntEnum):
    IDLE=0
    INTRANS=2


def fixture(create=True):
    now=datetime(2026,10,29,18,tzinfo=timezone.utc)
    p=Policy(b'b'*32,2,now+timedelta(hours=2),True,True,create,False,False,True,'k',b'n'*12,b'cipher')
    semantic=CurrentWritePolicy('operator','clinic','calendar','subject','prof','unit',
        'policy-original','consent-original','ref-original',2,p.valid_until,True,True,create,False,False,True)
    cred=Credential(('fixed','identity'),now+timedelta(hours=1),True)
    return Snapshot(p,semantic,('scope-revision',),('config-revision',),('exact-acls',),cred,cred,'envelope-old')


class Tests(unittest.TestCase):
    def setUp(self):
        self.socket=patch('socket.socket',side_effect=AssertionError('network forbidden'))
        self.socket.start();self.addCleanup(self.socket.stop)
    def adapter(self,before,after):
        a=PolicyAdapter.__new__(PolicyAdapter);a.guard=Guard()
        a._capture=Mock(side_effect=[before,after]);return a
    def after(self,s,enable):
        return replace(s,policy=replace(s.policy,create_authorized=enable,revision=3),
            decoded_policy=replace(s.decoded_policy,create_authorized=enable,revision=3))
    def test_cas_preserves_original_consent_and_scope(self):
        before=fixture();after=self.after(before,False);conn=Connection(before)
        out=self.adapter(before,after).cas(conn,'synthetic-only',before,enable=False)
        self.assertEqual(out.decoded_policy.consent_ref,'consent-original')
        self.assertEqual(out.scope_row,before.scope_row);self.assertEqual(conn.commits,1)
        sql,args=conn.calls[0]
        self.assertNotIn('SET key_id',sql);self.assertNotIn('SET revision',sql)
        self.assertEqual(args[2:],before.policy.values())
    def test_scope_config_acl_consent_drift_prevents_update(self):
        before=fixture()
        variants=[replace(before,scope_row=('changed',)),replace(before,config_row=('changed',)),
            replace(before,custody=('changed',)),replace(before,decoded_policy=replace(before.decoded_policy,consent_ref='new'))]
        for current in variants:
            conn=Connection(before)
            with self.assertRaises(PermissionError):self.adapter(current,current).cas(conn,'synthetic-only',before,enable=False)
            self.assertEqual(conn.calls,[]);self.assertEqual(conn.commits,0)
    def test_bool_is_not_drain_evidence(self):
        before=fixture();a=self.adapter(before,self.after(before,False))
        a.guard.assert_current=Mock(return_value=True)
        with self.assertRaises(PermissionError):a.cas(Connection(before),'synthetic-only',before,enable=False)
    def test_cas_conflict_rolls_back_without_commit(self):
        before=fixture();conn=Connection(before);conn.conflict=True
        with self.assertRaises(PermissionError):self.adapter(before,before).cas(conn,'synthetic-only',before,enable=False)
        self.assertEqual((conn.commits,conn.rollbacks),(0,1))
    def test_uncertain_commit_never_claims_rollback(self):
        before=fixture();conn=Connection(before);conn.uncertain=True
        with self.assertRaises(CommitUncertain):self.adapter(before,self.after(before,False)).cas(conn,'synthetic-only',before,enable=False)
        self.assertEqual((conn.commits,conn.rollbacks),(1,0))
    def test_restore_accepts_new_read_envelope_not_new_identity(self):
        before=fixture(False);current=replace(before,read_envelope_ref='envelope-new')
        conn=Connection(before);out=self.adapter(current,self.after(current,True)).cas(conn,'synthetic-only',before,enable=True)
        self.assertEqual(out.read_envelope_ref,'envelope-new');self.assertEqual(conn.commits,1)
        bad=replace(current,read=replace(current.read,identity=('foreign',)))
        with self.assertRaises(PermissionError):self.adapter(bad,bad).cas(Connection(before),'synthetic-only',before,enable=True)
    def test_restore_rejects_expired_profile(self):
        before=fixture(False);current=replace(before,read=replace(before.read,expires_at=datetime(2026,10,29,18,tzinfo=timezone.utc)))
        conn=Connection(before)
        with self.assertRaises(PermissionError):self.adapter(current,current).cas(conn,'synthetic-only',before,enable=True)
        self.assertEqual(conn.commits,0);self.assertTrue(all(not sql.startswith('UPDATE') for sql,_ in conn.calls))
    def test_scope_requires_exact_persisted_pin_and_types(self):
        fields=dict(operator_id='op',clinic_id='clinic',calendar_id='cal',google_account='123',
            service_id='consulta-piloto',professional_id='profissional-piloto',unit_id='unidade-piloto')
        valid=dict(fields,source_ref=PIN[0],config_revision=PIN[1],config_digest=PIN[2],max_age_seconds=60)
        self.assertEqual(validate_scope_payload(valid,fields),valid)
        for key,value in [('config_revision',True),('source_ref','other'),('config_digest','0'*64),
                          ('service_id','other'),('max_age_seconds',61),('google_account','999')]:
            with self.subTest(key=key),self.assertRaises(PermissionError):validate_scope_payload(dict(valid,**{key:value}),fields)
    def test_actual_envelope_changes_while_read_binding_is_preserved(self):
        cipher=EnvelopeCipher(Keys());locator=b'l'*32
        data=dict(clinic_id='clinic',calendar_id='calendar',google_account='123',access_token='a'*40,
            refresh_token='r'*40,expires_at='2026-10-29T19:00:00+00:00',granted_scopes=[READ,'openid'])
        old=cipher.seal('tokens',locator,json.dumps(data).encode())
        new=cipher.seal('tokens',locator,json.dumps(dict(data,access_token='n'*40)).encode())
        def ref(row):return _digest(b'i'*32,'calendar-read-envelope-reference-v1',
            [locator.hex(),row[0],bytes(row[1]).hex(),bytes(row[2]).hex()]).hex()
        self.assertNotEqual(ref(old),ref(new))
        decoded,_=decode(cipher,locator,new,data)
        self.assertEqual(decoded['google_account'],data['google_account'])
        for changed in (dict(data,google_account='999'),dict(data,granted_scopes=['broad'])):
            row=cipher.seal('tokens',locator,json.dumps(changed).encode())
            with self.assertRaises(PermissionError):decode(cipher,locator,row,data)
    def test_real_current_read_authority_accepts_rotated_envelope(self):
        import test_family_current_read_authority_pg as f
        x=f.Tests('runTest');x.setUp();self.addCleanup(x.doCleanups)
        self.assertTrue(x.check());locator=x.expected[1]
        data=json.loads(x.cipher.open('tokens',locator,x.row[20:23]))
        old=x.row[20:23];data['access_token']='n'*40
        x.row[20:23]=x.cipher.seal('tokens',locator,json.dumps(data).encode())
        self.assertNotEqual(old,x.row[20:23]);self.assertTrue(x.check())
    def test_existing_create_pipeline_with_rotated_read_envelope_uses_fresh_evidence(self):
        import test_family_operator_write_factory as f
        x=f.Tests('runTest');x.skip_stage=True;x.setUp();self.addCleanup(x.doCleanups)
        authority=x.f.a;locator=authority.expected[1]
        data=json.loads(authority.cipher.open('tokens',locator,authority.row[20:23]))
        data['access_token']='n'*40
        authority.row[20:23]=authority.cipher.seal('tokens',locator,json.dumps(data).encode())
        x.f.f.now+=timedelta(seconds=1)
        x.f.renew();binding=x.f.stage()
        result=x.f.worker.run_once(clinic_id='clinic',operation_id=binding.intent.operation_id)
        self.assertEqual(result.state,'applied');self.assertEqual(x.f.calls.count('POST'),1)
        # POST above is the fixture's in-memory transport; socket is forbidden.


if __name__=='__main__':unittest.main()
