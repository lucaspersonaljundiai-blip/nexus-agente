"""Protected scope and approved config decoder, synthetic AEAD/DB cursor only."""
import hashlib,json,unittest
from datetime import timedelta
from dataclasses import replace
import test_family_current_read_authority_pg as fixture
from nexus_adaptacao.operator_pilot_scope_pg import OperatorPilotScopeRepository,OperatorApprovedConfigurationRepository,PilotScopeUnavailable,_PURPOSE,_FIELDS
from nexus_adaptacao.google_approved_service_config_pg import ServiceConfigContent,_content_data,_canonical
from nexus_adaptacao.google_approved_scheduling_content import ApprovedSchedulingContent,ApprovedCandidateContent
from nexus_adaptacao.google_oauth_pg_storage import _digest
from nexus_adaptacao.family_current_read_authority_pg import _SQL

class Cursor:
    def __init__(self,t):self.t=t;self.result=None;self.calls=[];self.scope_reads=0
    def execute(self,sql,args=()):
        self.calls.append(sql)
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif sql=='SELECT CLOCK_TIMESTAMP()':self.result=(self.t.a.f.now,)
        elif 'FROM nexus_operator_pilot_scope_v1.scopes' in sql:
            assert args==(self.t.sh,);self.scope_reads+=1
            row=getattr(self.t,'scope_after',self.t.scope) if self.scope_reads>1 else self.t.scope
            self.result=tuple(row) if row else None
        elif 'FROM nexus_approved_service_config_v1.heads' in sql:
            assert args==(self.t.ch,);self.result=tuple(self.t.approved) if self.t.approved else None
        elif 'FROM nexus_google_write_policy_v1.policies' in sql:
            assert args==(self.t.wh,);self.result=tuple(self.t.write) if self.t.write else None
        elif sql==_SQL:
            assert args==self.t.a.expected;row=self.t.a.row[:];row[23]=self.t.a.f.now;self.result=tuple(row)
        else:raise AssertionError(sql)
    def fetchone(self):return self.result

class Tests(unittest.TestCase):
    def setUp(self):
        self.a=fixture.Tests('runTest');self.a.setUp();self.addCleanup(self.a.doCleanups)
        a=self.a;now=a.f.now;store=a.store;cipher=a.cipher
        self.fields=dict(operator_id='operator',clinic_id='clinic',calendar_id=a.context.calendar_id,
                         google_account='subject',service_id='service',professional_id='professional',unit_id='unit')
        self.sh=store._index(_PURPOSE,[self.fields[k] for k in _FIELDS])
        bind={k:self.fields[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')}
        self.ch=store._index('approved-service-config-v1',list(bind.values()))
        slot=ApprovedCandidateContent('slot',a.f.start,a.f.start+timedelta(minutes=35),frozenset(),'available')
        scheduling=ApprovedSchedulingContent('test',frozenset(),0,True,False,frozenset({'test'}),frozenset({'service'}),True,
            a.f.start-timedelta(days=1),a.f.start+timedelta(days=1),(slot,))
        c=ServiceConfigContent('service','professional','unit',30,300,300,'UTC',now-timedelta(hours=1),now+timedelta(hours=1),scheduling)
        data=dict(schema_version=2,source_ref='approved-source',revision=1,**bind,content=_content_data(c),
            approval_event_ref='approval',approver_ref='approver',approver_subject='approved-subject',
            administrative_grant_ref='grant',administrative_grant_revision=1,
            approved_at=(now-timedelta(minutes=2)).isoformat(timespec='microseconds'),supersedes_revision=None)
        digest=hashlib.sha256(_canonical(data).encode()).hexdigest()
        self.approved=['approved-source',None,None,1,bytes.fromhex(digest),c.effective_from,c.valid_until,
            now-timedelta(minutes=2),None,*cipher.seal('approved-service-config-v1',self.ch,_canonical(data).encode())]
        scope=self.fields|dict(source_ref='approved-source',config_revision=1,config_digest=digest,max_age_seconds=120)
        seal=lambda purpose,key,data:cipher.seal(purpose,key,json.dumps(data,sort_keys=True,separators=(',',':')).encode())
        self.scope=[1,now+timedelta(minutes=30),True,False,*seal(_PURPOSE,self.sh,scope)]
        wf={k:self.fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')}
        self.wh=_digest(a.key,'google-write-policy-binding-v1',list(wf.values()))
        self.write=[1,now+timedelta(minutes=30),True,True,True,False,False,False,
            *seal('google-write-policy-v1',self.wh,wf|dict(policy_ref='policy',consent_ref='consent',credential_ref='a'*64))]
        self.scopes=OperatorPilotScopeRepository(authority=a.authority,service_id='service',clock=lambda:a.f.now,enabled=True)
        self.configs=OperatorApprovedConfigurationRepository(scope_repository=self.scopes,enabled=True)
    def load(self):
        cur=Cursor(self);config=self.configs.load_configuration(cur,'clinic')
        self.assertFalse(any(x.lstrip().upper().startswith(('INSERT','UPDATE','DELETE','CREATE')) for x in cur.calls))
        return config
    def test_exact_approved_scope_and_current_read_write_policy(self):
        c=self.load();self.assertEqual((c.clinic_id,c.service.service_id,c.unit_id,c.revision),('clinic','service','unit','1'))
        self.assertTrue(self.configs.authenticate_configuration(Cursor(self),c))
    def test_missing_revoked_expired_and_tampered_scope(self):
        for index,bad in ((2,False),(3,True),(1,self.a.f.now),(0,0),(6,b'tampered')):
            old=self.scope[index];self.scope[index]=bad
            with self.subTest(index=index),self.assertRaises(PilotScopeUnavailable):self.load()
            self.scope[index]=old
        old=self.scope;self.scope=None
        with self.assertRaises(PilotScopeUnavailable):self.load()
        self.scope=old
    def test_changed_config_and_write_policy_fail_closed(self):
        for seq,index,bad in ((self.approved,3,2),(self.approved,1,self.a.f.now),(self.approved,11,b'tampered'),
                              (self.write,3,False),(self.write,4,False),(self.write,5,True),(self.write,6,True),
                              (self.write,1,self.a.f.now),(self.a.row,2,True)):
            old=seq[index];seq[index]=bad
            with self.subTest(index=index),self.assertRaises(PilotScopeUnavailable):self.load()
            seq[index]=old
    def test_wrong_clinic_and_disabled_construction_fail(self):
        with self.assertRaises(PilotScopeUnavailable):self.configs.load_configuration(Cursor(self),'foreign')
        with self.assertRaises(ValueError):OperatorPilotScopeRepository(authority=self.a.authority,service_id='service',clock=lambda:self.a.f.now)
    def test_scope_change_during_lookup_is_rejected(self):
        self.scope_after=self.scope[:];self.scope_after[0]=2
        with self.assertRaises(PilotScopeUnavailable):self.load()

    def test_scoped_provider_wires_concrete_repositories_and_fails_closed(self):
        from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader
        from nexus_adaptacao.operator_pilot_scope_pg import build_scoped_current_family_provider
        a=self.a
        snap=OperatorSnapshotReader(reader=a.reader,environ=a.env,binding=a.binding,enabled=True)
        args=dict(scope_repository=self.scopes,snapshot_reader=snap,occupancy_authority=a.f.authority)
        with self.assertRaises(ValueError):build_scoped_current_family_provider(**args)
        provider=build_scoped_current_family_provider(**args,enabled=True)
        config,_,_=provider._config(Cursor(self),'clinic')
        self.assertEqual(config.service.service_id,'service')
        self.scope[3]=True
        with self.assertRaises(PilotScopeUnavailable):provider._config(Cursor(self),'clinic')

    def test_default_provider_builds_common_owner_without_grant_or_io(self):
        from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader
        from nexus_adaptacao.pilot_shared_create_authority_pg import PilotSharedCreateAuthorityPG
        from nexus_adaptacao.operator_pilot_scope_pg import build_scoped_current_family_provider
        a=self.a
        snap=OperatorSnapshotReader(reader=a.reader,environ=a.env,binding=a.binding,enabled=True)
        provider=build_scoped_current_family_provider(scope_repository=self.scopes,
            snapshot_reader=snap,enabled=True)
        self.assertIs(type(provider.authority),PilotSharedCreateAuthorityPG)
        self.assertIs(provider.authority._configs._scope,self.scopes)
        self.assertEqual(provider._config(Cursor(self),'clinic')[0].service.service_id,'service')
        with provider('clinic','a'*64) as scope:
            self.assertIs(scope.owner.host,provider.authority)
            self.assertTrue(all(callable(getattr(scope,name,None)) for name in
                ('begin','prepare','claim','finalize','check','reconcile')))
        self.scope[3]=True
        with self.assertRaises(PilotScopeUnavailable):provider._config(Cursor(self),'clinic')

    def test_control_builder_attaches_scope_to_concrete_host(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from nexus_adaptacao.operator_pilot_scope_pg import ScopedOperatorHostBuilder
        from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
        from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
        from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        a=self.a;clock=lambda:a.f.now
        policies=PostgresWritePolicyRepository(a.connect,a.cipher,index_key=a.key,clock=clock)
        vault=PostgresWriteCredentialVault(a.connect,a.cipher,index_key=a.key,clock=clock)
        args=dict(runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None),reader=a.reader,
            connect=a.connect,cipher=a.cipher,index_key=a.key,clock=clock,service_id='service',
            occupancy_authority=a.f.authority,policies=policies,vault=vault,
            transport_factory=lambda _:None,capacity=1)
        with self.assertRaises(ValueError):ScopedOperatorHostBuilder(**args)
        builder=ScopedOperatorHostBuilder(**args,enabled=True)
        policy=SimpleNamespace(scope=SimpleNamespace(professional_id='professional',unit_id='unit'))
        with patch.object(a.reader,'check_read_authorization',return_value=policy):
            host=builder(a.env,a.context)
        provider=host._worker._provider
        self.assertIsNone(host._worker._composition._cancel)
        self.assertIsNone(host._worker._composition._doctor_menu)
        self.assertIsNone(host._worker._composition._history_reports)
        self.assertFalse(host._worker._composition._preference_enabled)
        self.assertIsNone(host._briefing)
        self.assertEqual(provider._config(Cursor(self),'clinic')[0].service.service_id,'service')
        self.scope[3]=True
        with self.assertRaises(PilotScopeUnavailable):provider._config(Cursor(self),'clinic')
        self.assertIsNone(host._thread)
        host.stop()
        from nexus_adaptacao.operator_pilot_scope_pg import ProtectedPostPilotConfig
        from nexus_adaptacao.family_doctor_menu_pg import DoctorMenuBinding
        from dataclasses import replace
        self.scope[3]=False
        config=ProtectedPostPilotConfig('clinic','professional',cancel_enabled=True,
            reschedule_enabled=True,preference_enabled=True,doctor_menu_enabled=True,
            history_enabled=True,history_report_enabled=True,briefing_enabled=True,
            briefing_delivery_enabled=True,briefing_doctor_digest='d'*64,
            doctor_menu_binding=DoctorMenuBinding('clinic','professional','d'*64),
            briefing_recipient_resolver=lambda *a:None,briefing_transport=lambda *a:None,
            briefing_digest_key=b'x'*32)
        with patch.object(a.reader,'check_read_authorization',return_value=policy):
            configured=ScopedOperatorHostBuilder(**args,enabled=True,postpilot=config)(a.env,a.context)
            self.addCleanup(configured.stop)
            composition=configured._worker._composition
            self.assertTrue(composition._preference_enabled)
            self.assertTrue(composition._cancel.cancel_enabled)
            self.assertTrue(composition._cancel.reschedule_enabled)
            self.assertIsNotNone(composition._doctor_menu._history)
            self.assertIsNotNone(composition._history_reports)
            self.assertIsNotNone(configured._briefing_delivery)
            self.assertIsNone(configured._thread)
            for wrong in (replace(config,clinic='foreign'),replace(config,professional='foreign')):
                # Keep dependent binding consistent so rejection is specifically
                # against the authenticated READ scope at call time.
                wrong=replace(wrong,doctor_menu_binding=DoctorMenuBinding(wrong.clinic,wrong.professional,'d'*64))
                builder=ScopedOperatorHostBuilder(**args,enabled=True,postpilot=wrong)
                with self.assertRaises(ValueError):builder(a.env,a.context)
        for invalid in (True,{},replace(config,cancel_enabled=1),
                        replace(config,briefing_recipient_resolver=None),
                        replace(config,doctor_menu_binding=None),replace(config,history_enabled=False)):
            with self.assertRaises(ValueError):ScopedOperatorHostBuilder(**args,enabled=True,postpilot=invalid)

    def test_postpilot_gates_are_independent_and_not_request_configuration(self):
        from dataclasses import replace
        from nexus_adaptacao.operator_pilot_scope_pg import ProtectedPostPilotConfig
        config=ProtectedPostPilotConfig('clinic','professional')
        self.assertFalse(any(v for k,v in config.host_options('clinic','professional').items() if k.endswith('_enabled')))
        for gate in ('cancel_enabled','reschedule_enabled','preference_enabled'):
            options=replace(config,**{gate:True}).host_options('clinic','professional')
            self.assertEqual([k for k,v in options.items() if k.endswith('_enabled') and v],[gate])
        for change in ({'history_enabled':True},{'history_report_enabled':True},
                       {'briefing_delivery_enabled':True},{'briefing_enabled':True},
                       {'doctor_menu_enabled':True},{'briefing_digest_key':b'x'*32}):
            with self.assertRaises(ValueError):replace(config,**change).host_options('clinic','professional')
        self.assertNotIn('clinic',repr(config))

if __name__=='__main__':unittest.main()
