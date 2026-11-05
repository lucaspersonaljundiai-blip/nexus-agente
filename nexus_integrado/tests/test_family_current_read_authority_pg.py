"""Same-cursor contract tests: actual AEAD and synthetic rows, no PostgreSQL."""
from dataclasses import asdict,replace
from datetime import timedelta
from types import MethodType
from unittest.mock import patch
import json,unittest
import test_family_calendar_provider_pg as fixture
from nexus_adaptacao.family_current_read_authority_pg import CurrentOperatorReadAuthority,_SQL
from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader,build_current_family_provider
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_oauth_backend_http import OperatorContext,VerifiedAccountBinding
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,PostgresOAuthStorage,_digest,_binding
from nexus_adaptacao.google_operator_calendar_reader import GoogleOperatorCalendarReader
from nexus_adaptacao.google_operator_login import session_digest
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore

READ='https://www.googleapis.com/auth/calendar.events.readonly'
class Keys:
    def active(self):return 'fixture',b'e'*32
    def get(self,key):
        if key!='fixture':raise ValueError()
        return b'e'*32
class Cursor:
    def __init__(self,row,expected):self.row=row;self.expected=expected;self.calls=[];self.iso='read committed'
    def execute(self,sql,params=None):
        self.calls.append((sql,params))
        if "current_user='nexus_pilot_runtime_v1'" in sql and 'has_column_privilege' in sql:return
        if sql=='SHOW transaction_isolation':return
        if sql!=_SQL or params!=self.expected:raise AssertionError('Unexpected SQL or binding')
    def fetchone(self):
        if 'has_column_privilege' in self.calls[-1][0]:return (True,)  # synthetic PG catalog only
        return (self.iso,) if len(self.calls)==1 else self.row
    def close(self):pass

class Connection:
    def __init__(self,owner):self.owner=owner
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def cursor(self):return Cursor(self.owner.row,self.owner.expected)

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ProviderTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.now=lambda:self.f.now;self.key=b'i'*32;self.cipher=EnvelopeCipher(Keys())
        self.connect=lambda:Connection(self);self.store=PostgresOperatorLoginStore(self.connect,self.cipher,index_key=self.key)
        self.context=OperatorContext('i'*48,'operator','nexus-piloto',self.f.config.calendar_id,'subject','c'*48,self.f.now+timedelta(hours=1))
        self.record=AuthenticatedOperatorSession(self.context,self.f.now-timedelta(minutes=1),False,True)
        token='s'*43;self.sd=session_digest(token)
        self.store.load_session_by_digest=MethodType(lambda store,d:self.record if d==self.sd else None,self.store)
        self.resolver=GoogleOAuthOperatorSessionResolver(origin='https://fixture.invalid',load_session_by_digest=self.store.load_session_by_digest,clock=self.now)
        self.policy=PostgresCalendarReadPolicyRepository(self.connect,self.cipher,index_key=self.key,clock=self.now)
        self.vault=PostgresOAuthStorage(self.connect,self.cipher,index_key=self.key,clock=self.now,identity_profile_enabled=True)
        self.reader=GoogleOperatorCalendarReader(resolve_operator=self.resolver,load_read_policy=self.policy.load_read_policy,
            load_credential=self.vault.load_read_credential,page_loader=lambda *_:self.fail('provider I/O'),clock=self.now,enabled=True)
        self.env={'wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid','HTTP_COOKIE':'__Host-nexus_operator_session='+token}
        self.binding=('operator','nexus-piloto',self.context.calendar_id,'subject','professional','unit')
        self.authority=CurrentOperatorReadAuthority(reader=self.reader,environ=self.env,binding=self.binding,
            connect=self.connect,cipher=self.cipher,index_key=self.key,clock=self.now,enabled=True)
        subject_hash=self.store._index('subject',['https://accounts.google.com','subject'])
        clinic_hash=self.store._index('clinic',['nexus-piloto'])
        ph=_digest(self.key,'calendar-read-policy-binding',list(self.binding[:4]))
        vh=_binding(VerifiedAccountBinding('nexus-piloto',self.context.calendar_id,'subject'),self.key)
        principal={'issuer':'https://accounts.google.com','subject':'subject','operator_id':'operator',
                   'clinic_id':'nexus-piloto','calendar_id':self.context.calendar_id,'google_link_authorized':True}
        policy={'operator_id':'operator','clinic_id':'nexus-piloto','calendar_id':self.context.calendar_id,
                'google_account':'subject','professional_id':'professional','unit_id':'unit','calendar_timezone':'UTC'}
        tokens={'clinic_id':'nexus-piloto','calendar_id':self.context.calendar_id,'google_account':'subject',
                'access_token':'a'*40,'refresh_token':'r'*40,'expires_at':(self.f.now+timedelta(hours=1)).isoformat(),
                'granted_scopes':[READ,'openid']}
        seal=lambda purpose,locator,data:self.cipher.seal(purpose,locator,json.dumps(data,sort_keys=True,separators=(',',':')).encode())
        self.row=[subject_hash,self.context.expires_at,False,*self.store._seal('operator-session',self.sd,asdict(self.record)),
            clinic_hash,True,*self.store._seal('operator-principal',subject_hash,principal),
            1,self.f.now+timedelta(hours=1),True,True,False,False,
            *seal('calendar-read-policy',ph,policy),*seal('tokens',vh,tokens),self.f.now]
        self.expected=(ph,vh,self.sd)
    def check(self,row=None,binding=None,config=None):
        cur=Cursor(self.row if row is None else row,self.expected)
        with patch('socket.socket',side_effect=AssertionError('Network forbidden')):
            result=self.authority(cur,config or self.f.config,binding or self.binding)
        self.assertLessEqual(len(cur.calls),2)
        return result
    def test_valid_one_statement_snapshot_and_no_mutations(self):
        cur=Cursor(self.row,self.expected)
        self.assertTrue(self.authority(cur,self.f.config,self.binding))
        self.assertEqual(len(cur.calls),2);self.assertTrue(cur.calls[1][0].startswith('SELECT '))
        self.assertNotIn('FOR UPDATE',cur.calls[1][0])
    def test_foreign_every_binding_and_config_rejected(self):
        for i in range(6):
            b=list(self.binding);b[i]='foreign'
            with self.subTest(i=i):self.assertFalse(self.check(binding=tuple(b)))
        self.assertFalse(self.check(config=replace(self.f.config,calendar_id='foreign')))
    def test_absent_policy_token_or_lock_rejected(self):
        cur=Cursor(None,self.expected);self.assertFalse(self.authority(cur,self.f.config,self.binding))
        self.assertIn('NOT EXISTS',_SQL)
    def test_flags_and_expiration_fail_closed(self):
        for i,bad in ((2,True),(7,False),(12,self.f.now),(13,False),(14,False),(15,True),(16,True),
                      (1,self.f.now),(11,0)):
            row=self.row[:];row[i]=bad
            with self.subTest(i=i):self.assertFalse(self.check(row=row))
        self.f.now+=timedelta(hours=1);self.assertFalse(self.check())
    def test_ciphertext_tampering_and_isolation_rejected(self):
        for i in (5,10,19,22):
            row=self.row[:];raw=bytes(row[i]);row[i]=bytes([raw[0]^1])+raw[1:]
            with self.subTest(i=i):self.assertFalse(self.check(row=row))
        cur=Cursor(self.row,self.expected);cur.iso='repeatable read'
        self.assertFalse(self.authority(cur,self.f.config,self.binding));self.assertEqual(len(cur.calls),1)
    def test_authentic_but_foreign_policy_or_token_is_rejected(self):
        ph,vh,_=self.expected
        for purpose,locator,positions,fields in (
            ('calendar-read-policy',ph,(17,20),('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')),
            ('tokens',vh,(20,23),('clinic_id','calendar_id','google_account'))):
            start,end=positions
            original=json.loads(self.cipher.open(purpose,locator,self.row[start:end]))
            for field in fields:
                with self.subTest(purpose=purpose,field=field):
                    data=original|{field:'foreign'}
                    row=self.row[:];row[start:end]=self.cipher.seal(purpose,locator,json.dumps(data).encode())
                    self.assertFalse(self.check(row=row))
        original=json.loads(self.cipher.open('tokens',vh,self.row[20:23]))
        original['expires_at']=(self.f.now+timedelta(minutes=2)).isoformat()
        row=self.row[:];row[20:23]=self.cipher.seal('tokens',vh,json.dumps(original).encode())
        self.assertFalse(self.check(row=row))
    def test_change_after_snapshot_only_blocks_subsequent_check(self):
        self.assertTrue(self.check())
        # Snapshot has no lock/lease; a later revocation is visible only at next invocation.
        self.row[16]=True
        self.assertFalse(self.check())
    def test_concrete_provider_wiring_requires_exact_reader_session_and_connection(self):
        snap=OperatorSnapshotReader(reader=self.reader,environ=self.env,binding=self.binding,enabled=True)
        args=dict(connect=self.connect,load_configuration=lambda cur,c:self.f.config,
             authenticate_configuration=lambda cur,c:True,current_read_authority=self.authority,
             occupancy_authority=self.f.authority,snapshot_reader=snap,binding=self.binding,enabled=True)
        p=build_current_family_provider(**args);self.assertIsNotNone(p)
        with self.assertRaises(ValueError):build_current_family_provider(**(args|{'connect':lambda:None}))
        with self.assertRaises(ValueError):build_current_family_provider(**(args|{'enabled':False}))

    def test_supervised_worker_refuses_revoked_or_expired_session_before_journal(self):
        from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
        from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
        from nexus_adaptacao.family_supervised_calendar_worker import SupervisedCalendarWorker
        snap=OperatorSnapshotReader(reader=self.reader,environ=self.env,binding=self.binding,enabled=True)
        provider=build_current_family_provider(connect=self.connect,load_configuration=lambda cur,c:self.f.config,
            authenticate_configuration=lambda cur,c:True,current_read_authority=self.authority,
            occupancy_authority=self.f.authority,snapshot_reader=snap,binding=self.binding,enabled=True)
        adapter=FamilyCalendarWritePG(self.connect,provider.write_authority,lambda *_:None,enabled=True)
        composition=FamilyCalendarPilotComposition(calendar_provider=provider,calendar_adapter=adapter,enabled=True)
        with self.assertRaises(ValueError):SupervisedCalendarWorker(composition=composition,authority=self.authority)
        worker=SupervisedCalendarWorker(composition=composition,authority=self.authority,enabled=True)
        with patch.object(FamilyCalendarPilotComposition,'process_staged',return_value='fixture') as process:
            self.assertEqual(worker.run_once(clinic_id='nexus-piloto',operation_id='op'),'fixture')
            process.assert_called_once_with(clinic_id='nexus-piloto',operation_id='op')
            self.row[16]=True
            with self.assertRaises(PermissionError):worker.run_once(clinic_id='nexus-piloto',operation_id='op')
            self.row[16]=False;self.f.now+=timedelta(hours=1)
            with self.assertRaises(PermissionError):worker.run_once(clinic_id='nexus-piloto',operation_id='op')
            with self.assertRaises(PermissionError):worker.run_once(clinic_id='foreign',operation_id='op')
            self.assertEqual(process.call_count,1)

if __name__=='__main__':unittest.main()
