"""Focal offline DBAPI/HTTP doubles; real stages, projection, rules and candidate.
No PostgreSQL, network, credentials, messages or operational readiness claim.
"""
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_family_cancel_integration_pg as fixture
from nexus_adaptacao import family_cancel_integration_pg as m
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao.family_calendar_provider_pg import _Scope,ApprovedConfiguration
from nexus_adaptacao.family_reschedule_target_pg import choose_target
from nexus_adaptacao.pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,ProjectionV3Rejected
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE
from nexus_adaptacao.rules import ServiceProfile,Practitioner,Slot,Appointment

class Cursor(fixture.Cursor):
    def execute(self,sql,args=()):
        if sql.startswith('SELECT role,consent_confirmed'):
            self.result=self.owner.viewer
        elif sql.startswith('SELECT b.booking,b.starts'):
            assert args==('clinic','professional','calendar','unit')
            b=self.owner.book
            self.rows=[('booking',b['starts'],b['ends'],b['active'],b['pending'],b['revision'],self.owner.role)]
        elif sql.startswith('SELECT recorded_at FROM nexus_family_pilot_events'):
            self.result=(self.owner.selection_time,)
        elif sql.startswith('UPDATE morpheus_changes_v1.bookings SET active='):
            self.calls.append((sql,args));self.owner.sql.append(sql)
            names=[part.split('=')[0] for part in sql.split(' SET ',1)[1].split(' WHERE ',1)[0].split(',')]
            vals=args[:len(names)];raw=args[len(names)+2:]
            assert tuple(raw)==tuple(self.owner.book[k] for k in hook._BOOK_COLUMNS)
            self.owner.book.update(dict(zip(names,vals)));self.result=(1,)
        else:super().execute(sql,args)

class RescheduleTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;f.engine.reschedule_enabled=True;self.blockers=();self.fail_notice=False
        self.active_transactions=0;self.refresh_count=0;self.read_started=f.now;self.refresh_fail=False;self.refresh_old=False
        target_start=f.ref.ends_at+timedelta(hours=2)
        self.config=ApprovedConfiguration('clinic','calendar','buffer-policy','test-config',
            ServiceProfile('service','test',60,buffer_before_minutes=1,buffer_after_minutes=2),
            Practitioner('professional',frozenset(['test'])),'unit',
            (Slot('next','service','professional','unit',target_start,target_start+timedelta(minutes=62)),),120)
        f.scope.clinic='clinic';f.scope.digest=f.contact
        f.scope.owner=NS(check=lambda cur,binding:binding.contact_digest==f.contact)
        f.scope._load=lambda cur,**kw:(self.config,'sha','evidence',self.read_started,NS(blockers=self.blockers),f.now)
        f.scope._template=lambda c,slot,e:_Scope._template(f.scope,c,slot,e)
        self.default_policy=f.engine.factory
        parent=self
        class Factory:
            _can_execute=staticmethod(lambda:True)
            _authority=parent.default_policy._authority
            check_ready=parent.default_policy.check_ready
            def __call__(self,cmd,guard):
                parent.assertEqual(f.op['state'],'claimed');parent.assertGreater(f.commits,1)
                i=cmd.intent
                def body(target=False):
                    return dict(id=i.event_id,etag='"new"' if target else f.etag,status='confirmed',summary='NEXUS - TESTE FICTICIO',
                        start={'dateTime':(i.start if target else f.ref.starts_at).isoformat()},
                        end={'dateTime':(i.end if target else f.ref.ends_at).isoformat()},
                        extendedProperties={'private':dict(nexusOwner=i.owner,**({'nexusIntent':i.fingerprint} if target else {}))})
                def transport(req):
                    f.http.append(req.method)
                    if req.method=='PATCH':
                        parent.assertEqual(req.headers['If-Match'],f.etag)
                        if f.timeout:raise TimeoutError()
                        return HttpResponse(200,body(True))
                    if getattr(parent,'after_get',None):parent.after_get()
                    return HttpResponse(200,body(False))
                grant=TestCalendarGrant('clinic','calendar','professional','unit',f.now+timedelta(hours=1),'x'*30,(WRITE_SCOPE,),True)
                return CalendarWriteCandidate(grant,transport=transport,clock=lambda:f.now,prewrite_check=guard)
        f.engine.factory=Factory()
        f.connect=self.connect
        def refresh(clinic,active):
            self.assertEqual(clinic,'clinic');self.assertTrue(active())
            self.assertEqual(self.active_transactions,0)
            self.refresh_count+=1
            if self.refresh_fail:raise OSError('Synthetic READ uncertainty')
            if not self.refresh_old:
                self.read_started=f.now+timedelta(microseconds=1)
                f.now+=timedelta(microseconds=2)
            return 'evidence'
        f.engine._refresh=refresh
    @contextmanager
    def connect(self):
        f=self.f;before=deepcopy((f.origin,f.book,f.op,f.applied,f.source,f.confirm))
        self.active_transactions+=1
        try:yield NS(cursor=lambda:Cursor(f))
        except Exception:
            f.origin,f.book,f.op,f.applied,f.source,f.confirm=before
            raise
        finally:self.active_transactions-=1
        f.commits+=1
        if f.commits==f.fail_commit:raise OSError('lost commit ACK')
    def confirm(self):
        _,plan,_=self.f.turn('REMARCAR')
        self.assertIn('Remarcar',plan['interactive']['body']['text'])
        self.button=plan['interactive']['action']['buttons'][0]['reply']['id']
        self.f.turn(self.button,'button_reply','c'*64)
        self.f.selection_time=self.f.now
    def holds(self):
        return read_occupancy_v3_in_transaction(Cursor(self.f),clinic_id='clinic',professional_id='professional',enabled=True)
    def test_first_move_commits_new_hold_and_reuses_outbox(self):
        self.confirm();result=self.f.run_cancel()
        self.assertEqual(result,m.CancelProgress('applied',True,True))
        self.assertEqual(self.f.http,['GET','PATCH']);self.assertEqual(self.refresh_count,1)
        self.assertEqual(self.f.book['revision'],1);self.assertTrue(self.f.book['active'])
        self.assertEqual(self.f.origin['occupancy_state'],'superseded')
        self.assertEqual(self.f.book['etag'],'"new"')
        holds=self.holds();self.assertEqual(len(holds),1)
        self.assertEqual(holds[0].occupancy.start,self.config.slots[0].start)
        self.assertIn('Remarcacao',self.f.source[0])
        self.assertEqual(self.f.engine.recover(clinic='clinic',contact=self.f.contact,operation=self.f.confirm[5]),result)
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http,['GET','PATCH'])
        with self.assertRaises((ValueError,PermissionError)):self.f.turn('REMARCAR')  # no cascade rev1->2
    def test_unknown_keeps_source_and_destination_without_retry(self):
        self.confirm();self.f.timeout=True
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http.count('PATCH'),1)
        self.assertEqual({h.lane for h in self.holds()},{'create','change-destination'})
        self.assertEqual(self.f.source,('',None,'none'));self.assertTrue(self.f.book['active'])
    def test_changed_target_or_etag_or_sender_cannot_confirm(self):
        _,plan,_=self.f.turn('REMARCAR');button=plan['interactive']['action']['buttons'][0]['reply']['id']
        self.assertIsNone(self.f.turn(button,'button_reply',contact='f'*64)[0])
        self.assertIsNone(self.f.confirm[3])
        self.f.book['etag']='"changed"'
        with self.assertRaises(ValueError):self.f.turn(button,'button_reply')
        self.f.book['etag']=self.f.etag
        slot=self.config.slots[0]
        self.blockers=(Appointment('busy','other','professional','unit',slot.start,slot.end),)
        with self.assertRaises(PermissionError):self.f.turn(button,'button_reply')
        self.assertEqual(self.f.http,[])
    def test_unavailable_after_claim_blocks_patch_and_retains_both_holds(self):
        self.confirm()
        old=self.f.engine.factory
        class Factory:
            _can_execute=staticmethod(old._can_execute)
            _authority=old._authority
            check_ready=old.check_ready
            def __call__(inner,cmd,guard):
                slot=self.config.slots[0]
                self.blockers=(Appointment('busy','other','professional','unit',slot.start,slot.end),)
                return old(cmd,guard)
        self.f.engine.factory=Factory()
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertNotIn('PATCH',self.f.http)
        self.assertEqual(len(self.holds()),2)
    def test_availability_changes_during_get_are_checked_before_patch(self):
        self.confirm()
        def changed():
            slot=self.config.slots[0]
            self.blockers=(Appointment('busy','other','professional','unit',slot.start,slot.end),)
        self.after_get=changed
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http,['GET'])
        self.assertEqual(len(self.holds()),2)
    def test_atomic_failure_and_lost_ack_never_release_unproven(self):
        self.confirm()
        from nexus_adaptacao.family_cancel_notice_pg import FamilyCancelNoticePG
        original=FamilyCancelNoticePG.__call__
        def fail(adapter,cur,cmd):original(adapter,cur,cmd);raise ValueError('synthetic outbox failure')
        with patch.object(FamilyCancelNoticePG,'__call__',fail):
            self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.origin['occupancy_state'],'held');self.assertEqual(self.f.book['revision'],0)
        self.assertFalse(self.f.applied);self.assertEqual(self.f.source,('',None,'none'))
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http.count('PATCH'),1)
    def test_disabled_and_source_overlap_are_unavailable(self):
        self.f.engine.reschedule_enabled=False
        self.assertIsNone(self.f.turn('REMARCAR')[0]);self.assertIsNone(self.f.confirm)
        self.f.engine.reschedule_enabled=True
        self.config=replace(self.config,slots=(replace(self.config.slots[0],start=self.f.ref.starts_at,end=self.f.ref.ends_at+timedelta(minutes=2)),))
        with self.assertRaises(PermissionError):self.f.turn('REMARCAR')
        self.assertEqual(self.f.http,[])
    def test_lost_final_commit_ack_is_read_recovered_without_patch_retry(self):
        self.confirm();self.f.fail_commit=self.f.commits+5
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.engine.recover(clinic='clinic',contact=self.f.contact,operation=self.f.confirm[5]),
                         m.CancelProgress('applied',True,True))
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http.count('PATCH'),1)

    def test_failed_or_preselection_read_cannot_claim_or_patch(self):
        self.confirm();self.refresh_fail=True
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http,[]);self.assertFalse(self.f.op)
        self.refresh_fail=False;self.refresh_old=True
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.f.http,[]);self.assertFalse(self.f.op)

    def doctor(self):
        self.f.viewer=('MEDICO',True)
        self.f.engine.provider._config=lambda cur,clinic:(self.config,'raw','sha')
        class Authority:
            _binding=()
            def __call__(inner,*args):return True
        self.f.engine.provider._current_read_authority=Authority()
        return self.f.engine.doctor_view(Cursor(self.f),'clinic','doctor')

    def test_doctor_reads_current_time_and_rejects_missing_lineage(self):
        self.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
        text=self.doctor()
        self.assertIn('REMARCADO',text)
        self.assertIn(self.f.book['starts'].isoformat(),text)
        self.assertNotIn(self.f.ref.starts_at.isoformat(),text)
        self.f.applied={}
        with self.assertRaises(ProjectionV3Rejected):self.doctor()

    def test_doctor_unknown_shows_both_holds_without_success(self):
        self.confirm();self.f.timeout=True;self.f.run_cancel()
        text=self.doctor()
        self.assertIn('horario original mantido',text)
        self.assertIn(self.f.ref.starts_at.isoformat(),text)
        self.assertIn('NAO CONFIRMADO',text);self.assertNotIn('REMARCADO',text)
        self.f.engine.provider._current_read_authority=None
        with self.assertRaises(PermissionError):self.f.engine.doctor_view(Cursor(self.f),'clinic','doctor')
        self.f.viewer=('PAI',True)
        with self.assertRaises(PermissionError):self.f.engine.doctor_view(Cursor(self.f),'clinic','doctor')
        self.f.viewer=('MEDICO',False)
        with self.assertRaises(PermissionError):self.f.engine.doctor_view(Cursor(self.f),'clinic','doctor')

    def test_missing_terminal_evidence_does_not_free_source(self):
        self.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
        self.f.applied={}
        with self.assertRaises(ProjectionV3Rejected):self.holds()

class PolicyTests(unittest.TestCase):
    def test_reschedule_requires_own_default_off_policy(self):
        import test_family_operator_write_factory as wf
        f=wf.Tests();f.setUp();self.addCleanup(f.doCleanups)
        with self.assertRaises(PermissionError):f.factory.check_ready(operation='reschedule')
        f.factory._reschedule_enabled=True
        with self.assertRaises(PermissionError):f.factory.check_ready(operation='reschedule')
        f.policy.append(False)
        with self.assertRaises(PermissionError):f.factory.check_ready(operation='reschedule')
        f.policy[-1]=True;f.policy[4]=False
        policy,_=f.factory.check_ready(operation='reschedule')
        self.assertTrue(policy.reschedule_authorized);self.assertFalse(policy.create_authorized)
        self.assertFalse(policy.cancel_authorized)
        f.policy[-1]=False
        with self.assertRaises(PermissionError):f.factory.check_ready(operation='reschedule')

    def test_host_mount_is_explicit_and_uses_existing_consumer(self):
        import test_family_operator_write_factory as wf
        from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
        from nexus_adaptacao.family_supervised_host import create_operator_supervised_host
        f=wf.Tests();f.setUp();self.addCleanup(f.doCleanups);p=f.f
        args=dict(google_runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None),
            provider=p.provider,authority=p.authority,snapshot_reader=p.snapshot,policies=f.policies,
            vault=f.vault,transport_factory=f.factory._transport,clock=lambda:p.f.now,capacity=1,enabled=True)
        host=create_operator_supervised_host(**args);self.addCleanup(host.stop)
        self.assertIsNone(host._worker._composition._cancel)
        changed=create_operator_supervised_host(**args,reschedule_enabled=True);self.addCleanup(changed.stop)
        composition=changed._worker._composition;engine=composition._cancel
        active=lambda:True
        with patch.object(changed._worker,'refresh_before_offer',return_value='proof') as refresh:
            self.assertEqual(engine._refresh('clinic',active),'proof')
            refresh.assert_called_once_with(clinic_id='clinic',still_active=active)
        self.assertTrue(engine.reschedule_enabled);self.assertFalse(engine.cancel_enabled)
        self.assertIs(engine.factory,composition._adapter._candidate)
        self.assertTrue(engine.factory._reschedule_enabled);self.assertFalse(engine.factory._cancel_enabled)
        self.assertIs(composition._adapter._stage_initial_booking,m.stage_initial_booking)

    def test_factory_rechecks_after_custody_reads_immediately_before_patch(self):
        import test_family_operator_write_factory as wf
        f=wf.Tests();f.setUp();self.addCleanup(f.doCleanups)
        factory=f.factory;factory._reschedule_enabled=True;f.policy.append(True)
        intent=replace(f.binding.intent,operation='reschedule',expected_etag='"old"',
            start=f.binding.intent.start+timedelta(days=1),end=f.binding.intent.end+timedelta(days=1))
        binding=replace(f.binding,intent=intent)
        timeline=[];checks=[];deny_second=False
        current=factory._current
        def custody(value):timeline.append('custody');return current(value)
        factory._current=custody
        def guard(value):
            self.assertEqual(value,intent);timeline.append('guard');checks.append(1)
            return not (deny_second and len(checks)==2)
        def transport_factory(grant):
            def transport(req):
                timeline.append(req.method)
                if req.method=='PATCH':
                    self.assertEqual(timeline[-2],'guard')
                    data=dict(req.body);data.update(id=intent.event_id,etag='"new"',status='confirmed',summary='NEXUS - TESTE FICTICIO')
                    return HttpResponse(200,data)
                return HttpResponse(200,dict(id=intent.event_id,etag='"old"',status='confirmed',summary='NEXUS - TESTE FICTICIO',
                    start={'dateTime':f.binding.intent.start.isoformat()},end={'dateTime':f.binding.intent.end.isoformat()},
                    extendedProperties={'private':{'nexusOwner':intent.owner}}))
            return transport
        factory._transport=transport_factory
        result=factory(binding,guard).attempt(intent)
        self.assertEqual(result.state,'applied');self.assertEqual(len(checks),2)
        self.assertEqual(timeline[timeline.index('PATCH')-2:timeline.index('PATCH')],['custody','guard'])
        timeline.clear();checks.clear();deny_second=True
        result=factory(binding,guard).attempt(intent)
        self.assertNotEqual(result.state,'applied');self.assertNotIn('PATCH',timeline)

class DoctorIngestTests(unittest.TestCase):
    def test_calendar_ingest_dispatches_doctor_to_current_view(self):
        import test_family_pilot_calendar_gate as gate
        f=gate.CalendarGateTests();f.setUp();self.addCleanup(f.doCleanups)
        original=f.cur.execute
        def execute(sql,args=()):
            if sql.startswith('SELECT role,consent_confirmed'):
                f.cur.result=[('MEDICO',True)];return
            return original(sql,args)
        f.cur.execute=execute
        engine=object.__new__(m.FamilyCancelIntegrationPG)
        provider=f.provider;engine.provider=provider
        with patch.object(engine,'doctor_view',return_value='AGENDA ATUAL COMPROVADA') as view:
            result=f.ingest(f.raw('AGENDA'),calendar_provider=provider,cancel_adapter=engine)
        self.assertEqual(result['reply'],'AGENDA ATUAL COMPROVADA')
        view.assert_called_once_with(f.cur,f.clinic,f.contact)
