"""Focal DBAPI/HTTP doubles, no real database, network or send permission."""
import json,unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch,Mock
import test_family_reschedule_integration_v3 as change
from nexus_adaptacao import family_briefing_pg as m
from nexus_adaptacao.briefing_contract import professional_briefing_text
from nexus_adaptacao.family_pilot_buttons import build_prepared_reply_payload

class Cursor(change.Cursor):
    def __init__(self,owner,test):super().__init__(owner);self.test=test
    def execute(self,sql,args=()):
        t=self.test;f=self.owner
        if sql.startswith('SELECT b.booking,b.revision'):
            assert args==('clinic','professional','calendar','unit',t.opens,t.closes)
            assert 'e.sender_digest=f.contact_digest' in sql and 'e.event_digest=f.confirmation_event_digest' in sql
            b=f.book
            self.rows=[] if not t.opens<=t.created<t.closes else [('booking',b['revision'],b['starts'],b['ends'],b['active'],b['pending'],
                'avaliacao_ficticia','primeira_consulta','nao',None,t.patient_consent,'PAI')]
            if getattr(t,'after_booking_lock',None):t.after_booking_lock()
        elif sql.startswith("UPDATE nexus_family_pilot_events SET reply_text=''" ):
            clinic,kind,*rest=args;assert clinic=='clinic' and kind==m.KIND
            for identity,row in t.queue.items():
                match=(row['payload']['booking']==rest[0] if 'booking' in sql else identity not in rest[-1])
                if match and row['state']=='queued':row.update(text='',state='none')
            if t.fail_invalidation:raise RuntimeError('Synthetic storage failure')
        elif sql.startswith('INSERT INTO nexus_family_pilot_events'):
            clinic,identity,doctor,text,payload=args
            assert clinic=='clinic' and doctor=='d'*64
            self.rowcount=int(identity not in t.queue)
            if self.rowcount:t.queue[identity]=dict(text=text,payload=json.loads(payload),state='queued')
            if getattr(t,'after_insert',None):t.after_insert()
        elif sql.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id'):
            self.result=(t.opens,t.closes,7200,t.run)
        elif sql.startswith('SELECT opens_at,closes_at,duration_seconds FROM'):
            self.result=(t.opens,t.closes,7200)
        else:super().execute(sql,args)

class Tests(unittest.TestCase):
    def setUp(self):
        self.r=change.RescheduleTests();self.r.setUp();self.addCleanup(self.r.doCleanups)
        self.f=self.r.f;self.queue={};self.patient_consent=True;self.fail_invalidation=False;self.running=True
        self.opens=self.f.now-timedelta(minutes=10);self.closes=self.opens+timedelta(hours=2)
        self.created=self.f.now;self.run='fixture-run'
        slot=self.r.config.slots[0];start=self.f.ref.ends_at+timedelta(minutes=5)
        self.r.config=replace(self.r.config,slots=(replace(slot,start=start,end=start+timedelta(minutes=62)),))
        self.f.viewer=('MEDICO',True)
        self.f.engine.provider._config=lambda cur,clinic:(self.r.config,'raw','sha')
        class Authority:
            _binding=()
            def __call__(inner,*args):return True
        self.f.engine.provider._current_read_authority=Authority()
        self.f.connect=self.connect
        self.adapter=m.FamilyBriefingPG(provider=self.f.engine.provider,clinic='clinic',doctor_digest='d'*64,
            still_active=lambda:self.running,enabled=True,run_id=self.run)
        self.f.engine._briefing_invalidate=m.invalidate_in_transaction
    @contextmanager
    def connect(self):
        before=deepcopy(self.queue)
        try:
            with self.r.connect():yield NS(cursor=lambda:Cursor(self.f,self))
        except Exception:self.queue=before;raise
    def test_due_window_once_only_three_fields_and_default_off(self):
        self.f.now=self.f.ref.starts_at-timedelta(minutes=10,microseconds=1)
        self.assertEqual(self.adapter.tick(),0)
        self.adapter.enabled=False;self.f.now+=timedelta(microseconds=1)
        self.assertEqual(self.adapter.tick(),0)
        self.adapter.enabled=True
        self.assertEqual(self.adapter.tick(),1);self.assertEqual(self.adapter.tick(),0)
        row=next(iter(self.queue.values()))
        self.assertEqual(row['text'],'Motivo: avaliacao_ficticia\nConsulta: Primeira consulta\nExames: Não')
        self.assertEqual(row['payload']['revision'],0)
        for interactive in (False,True):
            with self.assertRaises(PermissionError):build_prepared_reply_payload('5511999999999',row['text'],row['payload'],interactive=interactive)
        self.f.now=self.f.ref.starts_at
        self.assertEqual(self.adapter.tick(),0);self.assertEqual(row['state'],'none');self.assertEqual(row['text'],'')
    def test_move_invalidates_old_in_claim_and_prepares_only_new_due_time(self):
        self.adapter.tick();old=next(iter(self.queue))
        self.r.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
        self.assertEqual(self.queue[old]['state'],'none');self.assertEqual(self.queue[old]['text'],'')
        self.assertEqual(self.adapter.tick(),0)
        self.f.now=self.f.book['starts']-timedelta(minutes=10)
        self.assertEqual(self.adapter.tick(),1)
        ready=[r for r in self.queue.values() if r['state']=='queued']
        self.assertEqual(len(ready),1);self.assertEqual(ready[0]['payload']['revision'],1)
        self.assertEqual(ready[0]['payload']['starts'],self.f.book['starts'].isoformat())
    def test_unknown_retains_holds_but_never_prepares_briefing(self):
        self.adapter.tick();self.r.confirm();self.f.timeout=True
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.adapter.tick(),0)
        self.assertTrue(all(x['state']=='none' and x['text']=='' for x in self.queue.values()))
        self.assertEqual(len(self.r.holds()),2)
    def test_invalidation_failure_rolls_back_claim_and_never_calls_google(self):
        self.adapter.tick();before=deepcopy(self.queue);self.r.confirm();self.fail_invalidation=True
        self.assertEqual(self.f.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.queue,before);self.assertFalse(self.f.op);self.assertIsNone(self.f.book['pending'])
        self.assertEqual(self.f.http,[])
    def test_consent_role_authority_and_pause_fail_closed(self):
        self.adapter.tick();self.f.viewer=('MEDICO',False)
        self.adapter.tick();self.assertTrue(all(x['state']=='none' for x in self.queue.values()))
        self.queue.clear();self.f.viewer=('PAI',True);self.assertEqual(self.adapter.tick(),0)
        self.f.viewer=('MEDICO',True);self.patient_consent=False;self.assertEqual(self.adapter.tick(),0)
        self.f.engine.provider._current_read_authority=None
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.running=False;self.assertEqual(self.adapter.tick(),0)
    def test_attempted_unknown_and_tombstone_never_reopened(self):
        self.adapter.tick();row=next(iter(self.queue.values()))
        for state in ('attempted','unknown','none'):
            row['state']=state
            self.assertEqual(self.adapter.tick(),0);self.assertEqual(row['state'],state)
    def test_cancelled_lineage_never_prepares(self):
        # Real cancellation stages/projection; only HTTP factory is the prior double.
        self.adapter.tick();self.f.engine.cancel_enabled=True
        self.f.engine.factory=self.r.default_policy
        plan=self.f.turn('CANCELAR')[1]
        button=plan['interactive']['action']['buttons'][0]['reply']['id']
        self.f.turn(button,'button_reply','c'*64)
        self.assertEqual(self.f.run_cancel().state,'applied')
        self.assertEqual(self.adapter.tick(),0)
        self.assertFalse(self.f.book['active']);self.assertTrue(all(x['state']=='none' for x in self.queue.values()))

    def test_run_closed_replaced_and_old_confirmation_never_prepare(self):
        original=self.run
        self.run='foreign-run'
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.run=original;self.f.now=self.closes
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.f.now=self.created;self.created=self.opens-timedelta(seconds=1)
        self.assertEqual(self.adapter.tick(),0);self.assertFalse(self.queue)
    def test_run_closes_after_insert_rolls_back_preparation(self):
        original=self.adapter._window;count=[]
        def check(cur):
            count.append(1)
            if len(count)==2:self.f.now=self.closes
            return original(cur)
        with patch.object(self.adapter,'_window',side_effect=check):
            with self.assertRaises(PermissionError):self.adapter.tick()
        self.assertFalse(self.queue)
    def test_current_read_or_configuration_revocation_no_prepared_text(self):
        self.f.engine.provider._config=Mock(side_effect=PermissionError('fixture revoked'))
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.assertFalse(self.queue);self.assertFalse(self.f.http)
    def test_wait_on_booking_lock_crossing_start_never_prepares(self):
        self.after_booking_lock=lambda:setattr(self.f,'now',self.f.book['starts'])
        self.assertEqual(self.adapter.tick(),0);self.assertFalse(self.queue)
    def test_wait_after_insert_crossing_start_rolls_back(self):
        self.after_insert=lambda:setattr(self.f,'now',self.f.book['starts'])
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.assertFalse(self.queue)
    def test_postwrite_config_and_read_revocation_roll_back(self):
        provider=self.f.engine.provider;original=provider._config
        calls=[]
        def drift(cur,clinic):
            calls.append(1)
            return (self.r.config,'changed','sha') if len(calls)==3 else original(cur,clinic)
        provider._config=drift
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.assertFalse(self.queue)
        provider._config=original;calls.clear()
        class Read:
            _binding=()
            def __call__(inner,*args):
                calls.append(1);return len(calls)!=3
        provider._current_read_authority=Read()
        with self.assertRaises(PermissionError):self.adapter.tick()
        self.assertFalse(self.queue)
    def test_cancel_after_reschedule_invalidates_revision1_without_reopening_unknown(self):
        import test_cancel_after_reschedule_v3 as after
        self.adapter.tick();self.r.confirm();self.assertEqual(self.f.run_cancel().state,'applied')
        f=self.f
        f.first_op=deepcopy(f.op);f.first_event=dict(f.applied,operation_id=f.op['operation_id'])
        f.first_confirm=deepcopy(f.confirm);f.confirmations={0:f.confirm};f.first_source=deepcopy(f.source)
        original_origin=deepcopy(f.origin)
        f.op={};f.applied={};f.source=('',None,'none');f.confirm=None;f.etag='"new"';f.fail_event=False
        f.engine.factory=self.r.default_policy;f.http=[]
        class CurrentCursor(after.Cursor,Cursor):pass
        @contextmanager
        def connect():
            before=deepcopy((f.origin,f.book,f.op,f.applied,f.source,f.confirm,f.confirmations,self.queue))
            try:yield NS(cursor=lambda:CurrentCursor(f,self))
            except Exception:
                f.origin,f.book,f.op,f.applied,f.source,f.confirm,f.confirmations,self.queue=before;raise
            f.commits+=1
        f.connect=connect
        f.now=f.book['starts']-timedelta(minutes=10)
        f.policy.valid_until=f.now+timedelta(hours=1)
        f.engine.factory._authority._context.expires_at=f.now+timedelta(hours=1)
        self.assertEqual(self.adapter.tick(),1)
        prepared=[r for r in self.queue.values() if r['state']=='queued']
        self.assertEqual(len(prepared),1);self.assertEqual(prepared[0]['payload']['revision'],1)
        _,plan,_=f.turn('CANCELAR',event='d'*64)
        f.turn(plan['interactive']['action']['buttons'][0]['reply']['id'],'button_reply','f'*64)
        self.assertEqual(f.run_cancel().state,'applied');self.assertEqual(f.book['revision'],2)
        self.assertEqual(self.adapter.tick(),0);self.assertEqual(f.origin,original_origin)
        self.assertTrue(all(r['state']=='none' and r['text']=='' for r in self.queue.values()))
        self.assertEqual(f.http,['GET','DELETE'])  # only fake Calendar change, zero delivery

class WiringTests(unittest.TestCase):
    def test_host_optin_reuses_existing_consumer_and_throttles(self):
        import test_family_operator_write_factory as wf
        from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
        from nexus_adaptacao.family_supervised_host import create_operator_supervised_host
        f=wf.Tests();f.setUp();self.addCleanup(f.doCleanups);p=f.f
        args=dict(google_runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None),provider=p.provider,
            authority=p.authority,snapshot_reader=p.snapshot,policies=f.policies,vault=f.vault,
            transport_factory=f.factory._transport,clock=lambda:p.f.now,capacity=1,enabled=True)
        host=create_operator_supervised_host(**args);self.addCleanup(host.stop)
        self.assertIsNone(host._briefing);self.assertFalse(hasattr(host,'_briefing_delivery'))
        from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
        gate=PostgresPilotRefreshFence(connect=lambda:None,group_id=b'g'*32,clinic_id='clinic',
            run_id='fixture-run',principal='nexus_pilot_runtime_v1',enabled=True)
        from contextlib import nullcontext
        gate.operation=Mock(side_effect=lambda **kw:nullcontext())
        host=create_operator_supervised_host(**args,briefing_enabled=True,briefing_doctor_digest='d'*64,
            admission=gate,run_window_required=True);self.addCleanup(host.stop)
        self.assertIs(host._worker._composition._cancel._briefing_invalidate,m.invalidate_in_transaction)
        self.assertFalse(host._worker._composition._cancel.cancel_enabled)
        self.assertFalse(host._worker._composition._cancel.reschedule_enabled)
        with patch.object(host._briefing,'tick',return_value=1) as tick:
            host._prepare_briefings();tick.assert_not_called()
            host._active.set();host._ready.set()
            host._prepare_briefings();host._prepare_briefings();tick.assert_called_once()
            gate.operation.assert_called_once_with(kind='worker')
            host._active.clear();host._prepare_briefings();tick.assert_called_once()
        host._active.set();host._next_briefing=0
        gate.operation.side_effect=PermissionError('fenced')
        with patch.object(host._briefing,'tick') as tick:
            with self.assertLogs('nexus.meta.family',level='WARNING'):host._prepare_briefings()
            tick.assert_not_called()
        gate.operation.side_effect=lambda **kw:nullcontext()
        host._next_briefing=0
        with patch.object(host._briefing,'tick',side_effect=ValueError('PRIVATE ANSWER')):
            with self.assertLogs('nexus.meta.family',level='WARNING') as captured:host._prepare_briefings()
        self.assertNotIn('PRIVATE ANSWER',' '.join(captured.output))
        self.assertIn('NEXUS_BRIEFING result=unavailable',' '.join(captured.output))
    def test_formatter_whitelist_and_newlines(self):
        text=professional_briefing_text(dict(motivo_consulta='Teste\n somente',tipo_consulta='retorno',
            possui_exames=True,quais_exames=['Exame\r\n fictício'],private_notes='SECRET'))
        self.assertEqual(len(text.splitlines()),3);self.assertNotIn('SECRET',text)
        self.assertIn('Exame fictício',text)
        with self.assertRaises(ValueError):professional_briefing_text(dict(motivo_consulta='x',tipo_consulta='nao_informado',possui_exames=False,quais_exames=[]))
