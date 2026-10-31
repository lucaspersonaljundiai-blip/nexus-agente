"""Concrete callback routing/approval SQL doubles, not production custody proof."""
from datetime import timedelta
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import common
import provision_read_policy as spec
import test_adapters as fixture
import test_write_renewal as write_fixture
from concrete_wiring import PrivateRuntimeWiring,implementation_digest
from policy_adapter import PIN

class Cursor:
    def __init__(self,connection):self.conn=connection;self.result=None
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def execute(self,sql,args=()):
        self.conn.calls.append(sql)
        if sql.startswith('SELECT current_user='):self.result=(True,True)
        elif 'pg_catalog.pg_class' in sql:self.result=self.conn.custody
        elif sql.startswith('SELECT reference,'):self.result=self.conn.row
        elif sql=='SELECT clock_timestamp()':self.result=(self.conn.now,)
        else:raise AssertionError(sql)
    def fetchone(self):return self.result
class Connection:
    autocommit=False
    closed=False
    def __init__(self,now):self.now=now;self.calls=[];self.row=None;self.custody=(True,False,False);self.info=SimpleNamespace(transaction_status=fixture.TransactionStatus.IDLE);self.rollbacks=0
    def cursor(self):return Cursor(self)
    def rollback(self):self.rollbacks+=1
    def close(self):self.closed=True

class WiringTests(unittest.TestCase):
    def setUp(self):
        f=write_fixture.Fake();self.conn=Connection(f.now)
        self.args=dict(connect=lambda:self.conn,deps=f.deps,store=SimpleNamespace(),vault=f.vault,
            payload=dict(f.fields,calendar_timezone=spec.FIXED['calendar_timezone']),user='private',client_id='fixture',
            env={'NEXUS_GOOGLE_CLIENT_ID':'fixture'},run_id='fixture-run',custodian_nonce='c'*64,
            approved_by='approved-owner',code_hash=implementation_digest(),deployment_ref='review-artifact-fixture',enabled=True)
        self.w=PrivateRuntimeWiring(**self.args)
        self.conn.row=('approval',self.w.policy_hash,self.w.read_hash,self.w.write_hash,
            f.now,f.now+timedelta(hours=2),f.now,f.now+timedelta(hours=2),True,True,False,
            *PIN,'approved-owner',self.w.code_hash,'review-artifact-fixture',2,1,'policy-original','consent-original',f.now+timedelta(hours=2,seconds=90))
        s=fixture.fixture();self.snapshot=replace(s,policy=replace(s.policy,binding_hash=self.w.policy_hash,valid_until=spec.EXPIRES),
            scope_row=(1,),read=replace(s.read,expires_at=f.now+timedelta(hours=1)),write=replace(s.write,expires_at=f.now+timedelta(hours=1)))
        # Credential decoder/custody SQL is the unmodified actual package helper;
        # this instance stub isolates wiring and exact DB approval validation.
        self.w.reader._capture_cursor=Mock(return_value=self.snapshot)
    def test_default_off_and_source_hash_required_before_connection(self):
        for changes in ({'enabled':False},{'code_hash':'0'*64}):
            with self.assertRaises(PermissionError):PrivateRuntimeWiring(**(self.args|changes))
        self.assertEqual([],self.conn.calls)
    def test_approval_factory_reads_actual_row_and_requires_live_snapshot(self):
        a=self.w.approval_factory('a'*64)
        self.assertEqual(a.group_id,self.w.read_hash);self.assertEqual(a.owner_nonce,'a'*64)
        self.w.reader._capture_cursor.assert_called_once();self.assertTrue(self.conn.closed)
        self.assertTrue(all(sql.startswith('SELECT ') for sql in self.conn.calls))
    def test_revoked_foreign_pin_code_or_expiry_never_accepted(self):
        original=self.conn.row
        for index,value in ((10,True),(12,PIN[1]+1),(15,'0'*64),(16,'other-deploy'),(2,b'x'*32),(8,False)):
            self.w.rows.clear();self.conn.closed=False;row=list(original);row[index]=value;self.conn.row=tuple(row)
            with self.assertRaises(PermissionError):self.w.approval_factory('a'*64)
        self.conn.row=original;self.w.rows.clear();self.conn.closed=False
        self.conn.now=spec.EXPIRES+timedelta(days=1)
        with self.assertRaises(Exception):self.w.approval_factory('a'*64)
    def test_gate_verifier_uses_supplied_cursor_no_new_connection(self):
        cur=self.conn.cursor();a=self.w._approval(cur,'a'*64)
        self.w.connect=Mock(side_effect=AssertionError('no nested gate transaction'))
        self.w.live_check.inspect_journals=Mock()
        self.assertTrue(self.w.verify_current(cur,a));self.w.connect.assert_not_called()
        self.w.live_check.inspect_journals.assert_called_once_with(cur)
        with self.assertRaises(PermissionError):self.w.reader.cas(None,None,None,enable=True)
    def test_observation_chooses_nonlocking_helper_and_not_fake_unlocked(self):
        cur=self.conn.cursor();a=self.w._approval(cur,'a'*64)
        self.w.reader._capture_cursor.reset_mock();self.conn.calls.clear()
        self.w._observe_binding(cur,a)
        self.assertTrue(self.w.reader._capture_cursor.call_args.kwargs['maintenance_observe'])
        self.assertFalse(any('FOR SHARE' in sql or 'FOR UPDATE' in sql for sql in self.conn.calls))
    def test_full_run_policy_margin_and_scope_revision_enforced(self):
        cur=self.conn.cursor();a=self.w._approval(cur,'a'*64)
        for s in (replace(self.snapshot,policy=replace(self.snapshot.policy,valid_until=a.run_closes_at+timedelta(seconds=60))),
                  replace(self.snapshot,scope_row=(2,))):
            self.w.reader._capture_cursor.return_value=s
            with self.assertRaises(PermissionError):self.w.verify_current(cur,a)

class ApprovedProfileTests(WiringTests):
    def test_explicit_new_profile_today_is_parsed_not_implicit_historical_bypass(self):
        from datetime import datetime,timezone
        now=datetime(2026,10,31,21,tzinfo=timezone.utc)
        self.conn.now=now
        row=list(self.conn.row);row[4]=row[6]=now;row[5]=row[7]=now+timedelta(hours=2)
        row[11:14]=['new-approved-source',2,'d'*64];row[21]=row[7]+timedelta(seconds=90)
        self.conn.row=tuple(row)
        with self.assertRaises(Exception):self.w._approval(self.conn.cursor(),'a'*64)
        w=PrivateRuntimeWiring(**(self.args|{'allow_approved_profile':True}))
        a=w._approval(self.conn.cursor(),'a'*64)
        profile=w.profiles[a.reference]
        self.assertEqual(row[21],profile.authority_until);self.assertEqual('new-approved-source',profile.source_ref)
        self.assertIs(profile,w.readers[a.reference].profile)
        self.assertEqual(spec.EXPIRES,common.fixed.EXPIRES) # historical globals unchanged
    def test_new_profile_rejects_wrong_authority_margin(self):
        from policy_profile import PrivatePolicyProfile
        a=self.w._approval(self.conn.cursor(),'a'*64)
        for seconds in (60,121):
            profile=PrivatePolicyProfile(a.reference,self.w.code_hash,a.valid_from,a.until,a.until+timedelta(seconds=seconds),'source',1,'d'*64)
            with self.assertRaises(PermissionError):profile.validate()
    def test_scope_pin_changes_only_with_explicit_profile(self):
        from policy_profile import PrivatePolicyProfile
        from policy_adapter import validate_scope_payload
        now=self.conn.now;profile=PrivatePolicyProfile('a',self.w.code_hash,now,now+timedelta(hours=2),now+timedelta(hours=2,seconds=90),'new-source',2,'d'*64)
        fields=self.w.reader.fields
        data=dict(fields,source_ref='new-source',config_revision=2,config_digest='d'*64,max_age_seconds=60)
        with self.assertRaises(Exception):validate_scope_payload(data,fields)
        self.assertEqual(data,validate_scope_payload(data,fields,profile=profile))
    def test_actual_read_authorize_requires_exact_new_expiry_and_stops_at_runclose(self):
        import json
        import renew_read_once as read
        from policy_profile import PrivatePolicyProfile
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        from datetime import datetime,timezone
        now=datetime(2026,10,31,21,tzinfo=timezone.utc);payload=self.w.kwargs['payload'];deps=self.w.kwargs['deps']
        profile=PrivatePolicyProfile('a',self.w.code_hash,now,now+timedelta(hours=2),now+timedelta(hours=2,seconds=90),'new-source',2,'d'*64)
        locator=_digest(deps.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')])
        envelope=deps.cipher.seal('calendar-read-policy',locator,json.dumps(payload).encode())
        store=SimpleNamespace(_index=lambda purpose,values:b'i'*32,_open=lambda *args:dict(issuer='https://accounts.google.com',subject=payload['google_account'],operator_id=payload['operator_id'],clinic_id=payload['clinic_id'],calendar_id=payload['calendar_id'],google_link_authorized=True))
        class ReadCursor:
            def __init__(self):self.until=profile.authority_until;self.now=now;self.calls=[]
            def execute(self,sql,args=()):self.sql=sql;self.calls.append(sql)
            def fetchone(self):
                if self.sql.startswith('SELECT clinic_hash'):return (b'i'*32,True,'k',b'n',b'cipher')
                return (self.until,True,True,False,False,*envelope,self.now)
        cur=ReadCursor()
        with self.assertRaises(Exception):read.authorize(cur,deps,payload,store)
        self.assertEqual(now,read.authorize(cur,deps,payload,store,profile=profile,locking=False))
        self.assertFalse(any('FOR SHARE' in sql for sql in cur.calls[-2:]))
        cur.until+=timedelta(seconds=1)
        with self.assertRaises(Exception):read.authorize(cur,deps,payload,store,profile=profile)
        cur.until=profile.authority_until;cur.now=profile.execution_until
        with self.assertRaises(Exception):read.authorize(cur,deps,payload,store,profile=profile)

class CursorLockContractTests(WiringTests):
    def test_actual_capture_helper_observation_emits_no_row_locks(self):
        from unittest.mock import patch
        from contextlib import ExitStack
        import policy_adapter as adapter_module
        import renew_read_once as read_module
        fields=self.w.reader.fields;now=self.conn.now
        scope_fields=dict(fields,service_id=adapter_module.SERVICE)
        scope_payload=dict(scope_fields,source_ref=PIN[0],config_revision=PIN[1],config_digest=PIN[2],max_age_seconds=60)
        store=SimpleNamespace(_index=lambda *args:b'h'*32,_open=lambda *args:scope_payload)
        self.w.reader.store=store;self.w.reader._scope_custody=Mock(return_value='exact-private-custody')
        secret=dict(oauth_client_id='fixture',granted_scopes=list(common.WRITE_SCOPES),enrollment_reference='fixture')
        approved=SimpleNamespace(source_ref=PIN[0],approver_subject=fields['google_account'],approver_ref=fields['operator_id'])
        read_data={k:fields[k] for k in ('clinic_id','calendar_id','google_account')};read_data['granted_scopes']=['openid','readonly-fixture']
        class SourceCursor:
            def __init__(self):self.calls=[]
            def execute(self,sql,args=()):self.sql=sql;self.calls.append(sql)
            def fetchone(inner):
                sql=inner.sql
                if sql.startswith('SHOW'):return ('read committed',)
                if sql=='SELECT clock_timestamp()':return (now,)
                if 'nexus_google_write_oauth_v1.credentials' in sql:return (b'r'*32,b'e'*32,'k',b'n'*12,b'cipher')
                if 'nexus_google_write_policy_v1.policies' in sql:return self.snapshot.policy.values()
                if 'nexus_operator_pilot_scope_v1.scopes' in sql:return (1,spec.EXPIRES,True,False,'k',b'n'*12,b'cipher')
                if 'nexus_approved_service_config_v1.heads' in sql:return (PIN[0],None,None,PIN[1],PIN[2],now-timedelta(hours=1),spec.EXPIRES,now,None,'k',b'n'*12,b'cipher')
                if 'nexus_oauth_v1.tokens' in sql:return ('k',b'n'*12,b'cipher')
                raise AssertionError(sql)
        cur=SourceCursor()
        with ExitStack() as stack:
            principal=stack.enter_context(patch.object(common,'principal'))
            policy=stack.enter_context(patch.object(common,'policy',return_value=self.snapshot.decoded_policy))
            authorize=stack.enter_context(patch.object(read_module,'authorize',return_value=now))
            for module,name in ((common,'custody'),(read_module,'custody'),(spec,'custody')):
                stack.enter_context(patch.object(module,name,return_value='fixture-custody'))
            stack.enter_context(patch.object(self.w.reader.vault,'_decode_fields',return_value=(secret,b'r'*32,now+timedelta(hours=1))))
            stack.enter_context(patch.object(adapter_module,'_decode_approved_row',return_value=approved))
            stack.enter_context(patch.object(adapter_module,'decode',return_value=(read_data,now+timedelta(hours=1))))
            with self.w.scope.hold(cur) as token:
                snapshot=adapter_module.PolicyAdapter._capture_cursor(self.w.reader,cur,token,maintenance_observe=True)
            self.assertFalse(snapshot.read.lock_absent);self.assertFalse(snapshot.write.lock_absent)
            self.assertFalse(any('FOR SHARE' in sql or 'FOR UPDATE' in sql for sql in cur.calls))
            self.assertFalse(principal.call_args.args[-1]);self.assertFalse(policy.call_args.args[-1]);self.assertFalse(authorize.call_args.kwargs['locking'])
            cur.calls.clear()
            with self.w.scope.hold(cur) as token:
                snapshot=adapter_module.PolicyAdapter._capture_cursor(self.w.reader,cur,token)
            self.assertTrue(snapshot.read.lock_absent);self.assertTrue(snapshot.write.lock_absent)
            self.assertTrue(any('FOR SHARE OF c' in sql for sql in cur.calls));self.assertTrue(any('FOR SHARE OF t' in sql for sql in cur.calls))
    def test_run_composes_only_concrete_bound_callbacks_and_private_gate(self):
        from unittest.mock import patch
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        with self.assertRaises(PermissionError):self.w.run()
        with patch.object(self.w,'_claim_execution',return_value='a'*64) as claim, patch('fenced_maintenance.run_finite',return_value={'status':'fixture-composition-only'}) as runner:
            result=self.w.run(enabled=True)
        self.assertEqual('fixture-composition-only',result['status']);claim.assert_called_once_with()
        args=runner.call_args.kwargs
        self.assertIs(type(args['gate']),PostgresPilotRefreshFence)
        self.assertEqual('maintenance',args['gate']._mode)
        for name in ('approval_factory','inspect_credentials','verify_current','ports_factory'):
            self.assertIs(args[name].__self__,self.w)
        self.assertIs(args['live_check'],self.w.live_check)

    def test_authorization_helper_source_drift_rejected_before_sql(self):
        from pathlib import Path
        from unittest.mock import patch
        original=Path.read_bytes
        def changed(path):
            data=original(path)
            return data+b'\n# changed critical authorization helper\n' if path.name=='transaction_guard.py' else data
        self.conn.calls.clear()
        with patch.object(Path,'read_bytes',changed):
            with self.assertRaises(PermissionError):self.w._custody(self.conn.cursor())
        self.assertEqual([],self.conn.calls)
    def test_actual_write_authority_policy_aead_current_profile_exact_expiry(self):
        import json
        from datetime import datetime,timezone
        from policy_profile import PrivatePolicyProfile
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        f=write_fixture.Fake();now=datetime(2026,11,1,12,tzinfo=timezone.utc)
        profile=PrivatePolicyProfile('new-independent-approval',implementation_digest(),now,now+timedelta(hours=2),now+timedelta(hours=2,seconds=90),'new-source',2,'d'*64)
        store=PostgresOperatorLoginStore(lambda:None,f.deps.cipher,index_key=f.deps.index_key)
        fields=f.fields
        subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
        principal=dict(issuer='https://accounts.google.com',subject=fields['google_account'],operator_id=fields['operator_id'],clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],google_link_authorized=True)
        principal_row=(store._index('clinic',[fields['clinic_id']]),True,*store._seal('operator-principal',subject,principal))
        locator=_digest(f.deps.index_key,'google-write-policy-binding-v1',[fields[k] for k in common.POLICY_KEYS])
        payload=dict(fields,policy_ref='new-policy',consent_ref='new-explicit-consent',credential_ref=f.original[0].hex())
        envelope=f.deps.cipher.seal('google-write-policy-v1',locator,json.dumps(payload).encode())
        class PolicyCursor:
            def __init__(self):self.now=now;self.until=profile.authority_until;self.refresh=True;self.envelope=envelope;self.calls=[]
            def execute(self,sql,args=()):self.sql=sql;self.calls.append(sql)
            def fetchone(self):
                if self.sql.startswith('SELECT clinic_hash'):return principal_row
                if self.sql=='SELECT clock_timestamp()':return (self.now,)
                return (2,self.until,True,True,False,False,False,self.refresh,*self.envelope)
        cur=PolicyCursor()
        with self.assertRaises(Exception):common.authority(cur,f.deps,store,fields,f.original[0])
        self.assertEqual(now,common.authority(cur,f.deps,store,fields,f.original[0],profile=profile))
        decoded=common.policy(cur,f.deps,fields,f.original[0]);self.assertEqual('new-explicit-consent',decoded.consent_ref)
        cur.until+=timedelta(seconds=1)
        with self.assertRaises(Exception):common.authority(cur,f.deps,store,fields,f.original[0],profile=profile)
        cur.until=profile.authority_until;cur.refresh=False
        with self.assertRaises(Exception):common.authority(cur,f.deps,store,fields,f.original[0],profile=profile)
        cur.refresh=True;cur.now=profile.execution_until
        with self.assertRaises(Exception):common.authority(cur,f.deps,store,fields,f.original[0],profile=profile)
        cur.now=now
        with self.assertRaises(Exception):common.policy(cur,f.deps,fields,b'x'*32)
        cur.envelope=(*envelope[:2],bytes([envelope[2][0]^1])+envelope[2][1:])
        with self.assertRaises(Exception):common.authority(cur,f.deps,store,fields,f.original[0],profile=profile)
