"""Native hooks through the real legacy worker, using local signed packets.

Stores/provider results are explicit memory ports. The BookOrigin value used
by the injected historical loader is a component fixture, never an operational
proof or a fabricated V7 conversation. No PostgreSQL or provider I/O occurs.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.v8_booking_changes import CurrentBooking
from scripts.v8_native_runtime import build_native_workflows, NativeSupervisor
from scripts.v8_native_workflows import NativeWorkflows
from scripts.v8_native_receipts import NativeReceiptRouter
from scripts.v8_session_calendar import SessionCalendarAdapter
from scripts.v8_session_protocol import inspect_incoming
from scripts.v8_session_store import _NEXT
from scripts.v8_session_worker import SessionHalted
from scripts.v8_session_wsgi import V8SessionIngress
from tests import test_v8_session_worker as legacy
from tests import test_v8_native_workflows as native_ports
from tests.test_v8_native_runtime import ReadConnection
from tests.test_v8_session_briefing import origin_fixture


class NativeWorkerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.case = legacy.WorkerTest(methodName='runTest')
        self.case.setUp()
        self.case.worker = self.case.new_worker(legacy.ImageAuthority())
        commit = self.case.store.commit_transition
        def checked_commit(session_id, *, phase, **kwargs):
            old = self.case.store.view['phase']
            if phase != old and phase not in _NEXT[old]:
                return {'status':'CONFLICT'}
            return commit(session_id,phase=phase,**kwargs)
        self.case.store.commit_transition = checked_commit
        self.changes = native_ports.Store()
        self.change_coordinator = native_ports.Coordinator()
        self.briefing = native_ports.BriefingStore()
        self.writes, self.reads, self.original_committed = True, True, True
        self.changes.has_original_input = self.original_input
        self.native = None

    def original_input(self, session_id, *, raw, signature, event_digest):
        return self.original_committed and session_id == legacy.BINDING['session_id'] and any(
            row == dict(raw=raw,signature=signature,event_digest=event_digest) for row in self.case.store.inputs)

    def attach(self):
        view = self.case.store.view
        start = (datetime.fromisoformat(view['state']['options'][0]['start'])
                 if view['state']['options'] else self.case.clock()+timedelta(hours=1))
        template = origin_fixture()
        self.origin = replace(template, session_id=view['session_id'], clinic_id=view['clinic_id'],
            calendar_id=view['calendar_id'], professional_id=view['professional_id'], unit_id=view['unit_id'],
            patient_sender=view['patient_sender'], professional_sender=view['professional_sender'],
            phone_id=view['phone_id'], sender_digest=view['sender_digest'], binding_hash=view['binding_hash'],
            starts_at=start, ends_at=start+timedelta(minutes=30))
        self.native = NativeWorkflows(origin_loader=lambda sid:self.origin if sid == self.origin.session_id else None,
            change_coordinator=self.change_coordinator, change_store=self.changes, briefing_store=self.briefing,
            auth=lambda:self.writes, read_auth=lambda:self.reads, app_secret=legacy.SECRET,
            digest_key=legacy.KEY, clock=self.case.clock, enabled=True)
        self.case.worker.native = self.native
        return self.native

    def book(self):
        self.case.pending()
        self.case.add(action='APPROVE',kind='professional_review')
        self.assertEqual(self.case.worker.tick(),'BOOKED')
        self.attach()

    def input(self, *, text=None, token=None, status=None, provider='wamid.native.integration'):
        self.case.clock.advance(seconds=2)
        stamp = str(int(self.case.clock().timestamp()))
        value = dict(messaging_product='whatsapp', metadata=dict(phone_number_id=legacy.BINDING['phone_id']))
        if status:
            value['statuses'] = [dict(id=provider,recipient_id=legacy.BINDING['sender'],status=status,timestamp=stamp)]
        else:
            event = dict(id='wamid.native.input.'+str(len(self.case.store.inputs)),
                timestamp=stamp, **{'from':legacy.BINDING['sender']})
            if token is not None:
                event.update(type='interactive',context={'id':'wamid.new.change.prompt'},
                    interactive=dict(type='button_reply',button_reply=dict(id=token,title='Synthetic native action')))
            else:
                event.update(type='text',text={'body':text})
            value['messages'] = [event]
        raw = json.dumps(dict(object='whatsapp_business_account',entry=[dict(changes=[
            dict(field='messages',value=value)])])).encode()
        signature = 'sha256='+hmac.new(legacy.SECRET,raw,hashlib.sha256).hexdigest()
        event = inspect_incoming(raw,signature,app_secret=legacy.SECRET,digest_key=legacy.KEY,
            clinic_id=legacy.BINDING['clinic_id'],phone_id=legacy.BINDING['phone_id'],
            sender=legacy.BINDING['sender'],now=self.case.clock())
        row = dict(raw=raw,signature=signature,event_digest=event['event_digest'])
        self.case.store.inputs.append(row)
        return row

    def projection(self, *, active=True, pending=False, revision=1, shift=0):
        o = self.origin
        self.changes.position = CurrentBooking(o.origin_sha256,o.session_id,o.booking_id,revision,
            o.calendar_id,o.event_id,'"v2"',o.starts_at+timedelta(minutes=shift),
            o.ends_at+timedelta(minutes=shift),active,pending,'a'*64,
            'native-change-result' if revision else None,'b'*64)

    def final_receipt(self):
        key = next(key for key in self.case.store.messages if key.startswith('confirmed:'))
        return key,deepcopy(self.case.store.messages[key])

    def test_native_request_and_token_are_consumed_once_without_legacy_action_or_create(self):
        self.book()
        original = deepcopy(self.case.store.view)
        key,receipt = self.final_receipt()
        calls = len(self.case.transport.calls)
        for args in (dict(text='cancelar'),dict(token='NXS8C.'+'a'*64)):
            row = self.input(**args)
            with patch.object(self.case.worker,'_current_action',side_effect=AssertionError('No CREATE token replay')):
                self.assertEqual(self.case.worker.tick(),'BOOKED')
                self.assertEqual(self.case.worker.tick(),'BOOKED')
            self.assertIn(row['event_digest'],self.case.store.processed)
        self.assertEqual(len(self.change_coordinator.inputs),2)
        self.assertEqual(len(self.case.calendar.books),1)
        self.assertEqual(len(self.case.transport.calls),calls)
        self.assertEqual(self.case.store.messages[key],receipt)
        for field in ('booking','selection_event_digest','confirmation_event_digest','professional_event_digest'):
            self.assertEqual(self.case.store.view['state'][field],original['state'][field])

    def test_failed_original_raw_check_never_advances_legacy_state_or_acknowledges_input(self):
        self.book()
        row = self.input(token='NXS8C.'+'b'*64)
        before = deepcopy(self.case.store.view)
        processed = set(self.case.store.processed)
        self.original_committed = False
        try:
            self.case.worker._input(row)
        except SessionHalted:
            pass
        self.assertEqual(self.case.store.view,before)
        self.assertEqual(self.case.store.processed,processed)
        self.assertEqual(self.change_coordinator.inputs,[])

    def test_native_token_on_approved_session_cannot_trigger_original_create_in_same_tick(self):
        self.case.pending()
        self.case.add(action='APPROVE',kind='professional_review')
        self.case.worker._input(self.case.store.inputs[-1])
        self.assertEqual(self.case.store.view['phase'],'APPROVED')
        self.attach()
        self.change_coordinator.receive = Mock(return_value={'status':'ORIGIN_OR_POLICY_DENIED'})
        approved = deepcopy(self.case.store.view)
        self.input(token='NXS8C.'+'c'*64)
        self.case.worker.tick()
        self.assertEqual(self.case.calendar.books,[])
        self.assertEqual(self.case.store.view['phase'],'APPROVED')
        self.assertEqual(self.case.store.view['state']['professional_event_digest'],
                         approved['state']['professional_event_digest'])

    def test_withdrawal_before_first_offer_uses_store_legal_transition_without_calendar_work(self):
        self.attach()
        self.input(text='cancelar')
        self.assertEqual(self.case.worker.tick(),'NEEDS_REOFFER')
        self.assertEqual(self.case.worker.tick(),'NEEDS_REOFFER')
        self.assertEqual(self.case.calendar.reads,0)
        self.assertEqual(self.case.calendar.books,[])
        self.assertEqual(self.case.store.view['state']['reason'],'PATIENT_CANCELLED_REQUEST')
        self.assertIn('interrompida',self.case.transport.calls[-1][1]['interactive']['body']['text'])

    def test_withdrawal_of_approved_request_survives_restart_and_requires_all_new_choices(self):
        for text,reason in (('cancelar','PATIENT_CANCELLED_REQUEST'),('remarcar','PATIENT_CHANGED_REQUEST')):
            with self.subTest(request=text):
                self.setUp()
                self.case.pending()
                old_prompt = next(m for k,m in self.case.store.messages.items() if k.startswith('professional_review:'))
                old_token = next(a['token'] for a in old_prompt['actions'] if a['action']=='APPROVE')
                self.case.add(action='APPROVE',kind='professional_review')
                self.case.worker._input(self.case.store.inputs[-1])
                self.attach()
                original = deepcopy(self.case.store.view)
                self.input(text=text)
                self.assertEqual(self.case.worker.tick(),'NEEDS_REOFFER')
                restarted = self.case.new_worker(legacy.ImageAuthority())
                restarted.native = self.native
                self.case.worker = restarted
                self.assertEqual(restarted.tick(),'NEEDS_REOFFER')
                self.assertEqual(self.case.calendar.books,[])
                self.assertEqual(self.case.store.view['state']['reason'],reason)
                self.assertEqual(self.case.store.view['answers'],original['answers'])
                self.assertEqual(self.case.store.view['expires_at'],original['expires_at'])
                prompt = self.case.transport.calls[-1][1]
                self.assertIn('interrompida',prompt['interactive']['body']['text'])
                self.assertNotIn('prazo',prompt['interactive']['body']['text'])
                self.case.add(text='continuar')
                self.assertEqual(restarted.tick(),'OFFERED')
                self.assertEqual(self.case.store.view['generation'],original['generation']+1)
                for field in ('selection_event_digest','confirmation_event_digest','professional_event_digest'):
                    self.assertIsNone(self.case.store.view['state'][field])
                self.input(token=old_token)
                self.assertEqual(restarted.tick(),'OFFERED')
                self.assertEqual(self.case.calendar.books,[])
                self.case.add(action='SELECT',kind='offer');restarted.tick()
                self.case.add(action='CONFIRM',kind='patient_review');restarted.tick()
                newest = [m for k,m in self.case.store.messages.items() if k.startswith('professional_review:')][-1]
                self.assertNotEqual(old_token,next(a['token'] for a in newest['actions'] if a['action']=='APPROVE'))
                self.assertEqual(self.case.calendar.books,[])
                self.case.add(action='APPROVE',kind='professional_review')
                self.assertEqual(restarted.tick(),'BOOKED')
                self.assertEqual(len(self.case.calendar.books),1)

    def test_cancellation_status_remains_current_with_new_changes_off_and_nia_image(self):
        self.book()
        key,receipt = self.final_receipt()
        self.projection(active=False)
        self.writes = False
        calls = len(self.case.transport.calls)
        self.input(text='status')
        self.assertEqual(self.case.worker.tick(),'BOOKED')
        self.assertEqual(len(self.case.transport.calls),calls+1)
        kind,payload = self.case.transport.calls[-1]
        self.assertEqual((kind,payload['type']),('status','image'))
        self.assertEqual(payload['image']['caption'],'Agendamento cancelado.')
        self.assertEqual(self.case.store.messages[key],receipt)
        self.assertEqual(self.change_coordinator.inputs,[])
        self.assertEqual(self.change_coordinator.ticks,[])
        self.assertNotIn('status_event_digest',self.case.store.view['state'])
        self.assertEqual(self.case.worker.tick(),'BOOKED')
        self.assertEqual(len(self.case.transport.calls),calls+1)

    def test_rescheduled_status_uses_current_interval_without_rewriting_original_confirmation(self):
        self.book()
        key,receipt = self.final_receipt()
        self.projection(shift=60)
        self.writes = False
        self.input(text='meu horário')
        self.case.worker.tick()
        payload = self.case.transport.calls[-1][1]
        self.assertEqual(payload['type'],'image')
        self.assertIn('19/11/2026 às 18:00',payload['image']['caption'])
        self.assertNotIn('19/11/2026 às 17:00',payload['image']['caption'])
        self.assertEqual(self.case.store.messages[key],receipt)
        self.assertEqual(len(self.case.calendar.books),1)

    def test_pending_change_status_does_not_present_old_booking_as_final(self):
        self.book()
        self.projection(pending=True,revision=0)
        self.input(text='status')
        self.case.worker.tick()
        caption = self.case.transport.calls[-1][1]['image']['caption']
        self.assertIn('em verificação',caption)
        self.assertNotIn('Agendamento confirmado',caption)
        self.assertEqual(self.case.store.view['state']['native_booking_notice']['state'],'PENDING_CHANGE')

    def test_missing_projection_proof_holds_status_without_sending_old_confirmation(self):
        self.book()
        self.changes.operations = [dict(phase='APPLIED',intent={'change_id':'applied'})]
        self.changes.position = None
        calls = len(self.case.transport.calls)
        self.input(text='status')
        with self.assertRaises(SessionHalted):
            self.case.worker.tick()
        self.assertEqual(len(self.case.transport.calls),calls)
        self.assertIn('status_event_digest',self.case.store.view['state'])

    def test_authenticated_native_receipt_with_writes_off_never_extends_patient_window(self):
        self.book()
        self.writes = False
        self.briefing.route = self.origin.session_id
        previous = self.case.store.view['state']['last_user_at']
        calls = len(self.case.transport.calls)
        row = self.input(status='delivered')
        self.case.worker.tick()
        self.assertIn(row['event_digest'],self.case.store.processed)
        self.assertEqual(self.case.store.view['state']['last_user_at'],previous)
        self.assertEqual(len(self.briefing.deliveries),1)
        self.assertEqual(self.briefing.deliveries[0][1].event_digest,row['event_digest'])
        self.assertEqual(len(self.case.transport.calls),calls)
        self.assertEqual(self.change_coordinator.inputs,[])

    def test_schema_off_keeps_legacy_worker_and_invokes_no_native_dependency(self):
        ports = {name:Mock(side_effect=AssertionError('Native OFF must not touch port')) for name in
                 ('store','provider','calendar','image_authority','transport','connect','base_authority')}
        self.case.worker.native = build_native_workflows({},binding=legacy.BINDING,
            app_secret=legacy.SECRET,digest_key=legacy.KEY,**ports)
        self.assertIsNone(self.case.worker.native)
        self.case.add(text='status')
        self.assertEqual(self.case.worker.tick(),'WAIT_USER_CONTINUATION')
        self.assertEqual(self.case.calendar.books,[])
        for port in ports.values():
            port.assert_not_called()

    def test_ingress_routes_delayed_receipt_to_older_booked_inbox_after_active_route_moves(self):
        self.book()
        row = self.input(status='read')
        old = self.origin.session_id
        active = {**legacy.BINDING,'session_id':'v8s-new-active-intake'}
        conn = ReadConnection([[],[(old,)]])
        router = NativeReceiptRouter(lambda:conn,binding=active,digest_key=legacy.KEY,
            enabled=True,authority=lambda:True)
        snapshots = {old:deepcopy(self.case.store.view)}
        queued = []
        def enqueue(session_id, **args):
            queued.append((session_id,args))
            return {'status':'ENQUEUED'}
        store = SimpleNamespace(snapshot=lambda sid:snapshots.get(sid),enqueue_raw=enqueue)
        ingress = V8SessionIngress(store=store,binding=active,app_secret=legacy.SECRET,
            digest_key=legacy.KEY,clock=self.case.clock,native_receipts=router)
        self.assertEqual(ingress.receive(row['raw'],row['signature']),'ENQUEUED')
        self.assertEqual(queued,[(old,row)])
        self.assertEqual(conn.rollbacks,1)
        self.assertTrue(conn.closed)

    def test_resource_lock_remains_held_through_original_create_adapter(self):
        held, trace = [], []
        @contextmanager
        def lock(binding):
            trace.append(('lock',binding));held.append(True)
            try:
                yield True
            finally:
                held.pop();trace.append(('unlock',binding))
        adapter = SessionCalendarAdapter(provider=Mock(),store=Mock(),session_authority=lambda *_:True,
            resource_lock=lock,enabled=True)
        binding = {name:'test-'+name for name in ('clinic_id','calendar_id','professional_id','unit_id')}
        def attempt(snapshot):
            self.assertEqual(held,[True]);trace.append(('create',snapshot));return {'status':'CONFIRMED'}
        with patch.object(adapter,'_book_locked',side_effect=attempt):
            self.assertEqual(adapter.book(binding),{'status':'CONFIRMED'})
        self.assertEqual([event[0] for event in trace],['lock','create','unlock'])
        self.assertEqual(held,[])

    def test_supervisor_with_new_send_flag_off_keeps_native_dispatch_quiet(self):
        native = SimpleNamespace(flags=SimpleNamespace(briefings=lambda:False,readable=lambda:False),
            briefing_store=Mock(),briefing=Mock())
        worker = SimpleNamespace(tick=Mock(return_value='BOOKED'))
        self.assertEqual(NativeSupervisor(worker,native).tick(),'BOOKED')
        worker.tick.assert_called_once_with()
        self.assertEqual(native.briefing_store.mock_calls,[])
        self.assertEqual(native.briefing.mock_calls,[])

    def test_supervisor_drains_old_booked_receipts_with_effect_flags_off_and_read_on(self):
        self.book()
        old = self.origin.session_id
        active = 'v8s-new-active-intake'
        protected = 'v8s-solo-20261119-a'
        self.writes = False
        self.briefing.route = old
        row = self.input(status='read')
        request = self.input(text='cancelar')
        original = deepcopy(self.case.store.view)
        sends, books = len(self.case.transport.calls),len(self.case.calendar.books)
        store, visits, acknowledgements = self.case.store,[],[]
        new_view = {**deepcopy(original),'session_id':active,'phase':'NEEDS_OFFER'}
        @contextmanager
        def leader_lock(session_id):
            self.assertNotEqual(session_id,protected);visits.append(session_id);yield True
        def snapshot(session_id):
            return store.snapshot(session_id) if session_id == old else deepcopy(new_view)
        def pending(session_id, **kwargs):
            self.assertEqual(session_id,old)
            return store.pending_inputs(session_id,**kwargs)
        def acknowledge(session_id, **kwargs):
            self.assertEqual(session_id,old)
            self.assertEqual(kwargs['state'],original['state'])
            acknowledgements.append(kwargs['event_kind'])
            return store.commit_transition(session_id,**kwargs)
        self.native.session_store = SimpleNamespace(leader_lock=leader_lock,snapshot=snapshot,
            pending_inputs=pending,commit_transition=acknowledge)
        self.native.flags = SimpleNamespace(readable=lambda:True,briefings=lambda:False,
                                           sessions=frozenset((old,active,protected)))
        self.native.briefing = Mock(side_effect=AssertionError('No new briefing SEND'))
        worker = SimpleNamespace(tick=Mock(return_value='WAIT_USER_MESSAGE'))
        supervisor = NativeSupervisor(worker,self.native)
        self.assertEqual(supervisor.tick(),'WAIT_USER_MESSAGE')
        self.assertEqual(supervisor.tick(),'WAIT_USER_MESSAGE')
        self.assertIn(old,visits);self.assertIn(active,visits);self.assertNotIn(protected,visits)
        self.assertEqual(acknowledgements,['NATIVE_RECEIPT'])
        self.assertIn(row['event_digest'],store.processed)
        self.assertNotIn(request['event_digest'],store.processed)
        self.assertEqual(len(self.briefing.deliveries),1)
        self.assertEqual(self.briefing.deliveries[0][0],old)
        self.assertEqual(store.view['state'],original['state'])
        self.assertEqual((len(self.case.transport.calls),len(self.case.calendar.books)),(sends,books))
        self.assertEqual(self.change_coordinator.inputs,[])
        self.assertEqual(self.native.briefing.mock_calls,[])


if __name__ == '__main__':
    unittest.main()
