"""Coordinator integration with real signed envelopes and canonical messages.

The in-memory ports model acknowledged persistence, not provider success.
PostgreSQL/Calendar adapter suites separately verify the actual effect gates.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from types import SimpleNamespace
import unittest

from scripts.v8_session_protocol import build_message, inspect_incoming, sender_digest
from scripts.v8_session_presentation import resolve_presentation
from scripts.v8_session_store import initial_state, _validate_state
from scripts.v8_session_worker import SessionCoordinator, SessionHalted, test_candidates
from tests.test_v8_session_presentation import PRESENTATION


KEY, SECRET = b'k'*32, b's'*32
NOW = datetime(2026, 11, 19, 19, tzinfo=timezone.utc)
BINDING = dict(session_id='v8s-coordinator-test', clinic_id='clinic-test',
               calendar_id='test@group.calendar.google.com', sender='5511995814886', phone_id='1368227223044885')


class Clock:
    def __init__(self): self.now = NOW
    def __call__(self): return self.now
    def advance(self, **kw): self.now += timedelta(**kw)


class Store:
    def __init__(self, clock):
        self.clock, self.messages, self.inputs, self.processed, self.epochs = clock, {}, [], set(), []
        self.claims, self.allow_lock = [], True
        self.view = dict(session_id=BINDING['session_id'], clinic_id=BINDING['clinic_id'],
            calendar_id=BINDING['calendar_id'], phone_id=BINDING['phone_id'],
            patient_sender=BINDING['sender'], professional_sender=BINDING['sender'],
            professional_id='test-professional', unit_id='test-unit',
            sender_digest=sender_digest(digest_key=KEY, clinic_id=BINDING['clinic_id'], sender=BINDING['sender']),
            binding_hash='a'*64, self_review_approved=True, audio_enabled=False,
            answers=dict(motive='avaliacao_ficticia', visit='primeira_consulta', exams='sim', exam_kind='radiografia_ficticia'),
            confirmed_at=(NOW-timedelta(hours=1)).isoformat(), expires_at=(NOW+timedelta(hours=23)).isoformat(),
            phase='NEEDS_OFFER', generation=0, revision=0, state=initial_state())
    def snapshot(self, sid): return deepcopy(self.view)
    @contextmanager
    def leader_lock(self, sid): yield self.allow_lock
    def list_messages(self, sid, *, with_presentation=False):
        messages=deepcopy(list(self.messages.values()))
        if not with_presentation:
            for message in messages:
                message.pop('presentation',None)
                message.pop('presentation_hmac',None)
        return messages
    def list_epochs(self, sid): return deepcopy(self.epochs)
    def pending_inputs(self, sid, limit=50): return deepcopy([i for i in self.inputs if i['event_digest'] not in self.processed][:limit])
    def commit_transition(self, sid, *, expected_revision, phase, generation, state, event_ref,
                          event_kind, inbox_event_digest=None):
        if expected_revision != self.view['revision']: return {'status':'CONFLICT'}
        _validate_state(state, phase)
        if inbox_event_digest: self.processed.add(inbox_event_digest)
        self.view.update(phase=phase, generation=generation, state=deepcopy(state), revision=expected_revision+1)
        return dict(status='COMMITTED', session=self.snapshot(sid))
    def plan_message(self, sid, *, message_key, payload, actions, expected_revision, expires_at,
                     presentation=None, presentation_hmac=None):
        if message_key not in self.messages:
            self.messages[message_key] = dict(message_key=message_key, payload=deepcopy(payload), actions=deepcopy(actions),
                state='PLANNED', expires_at=expires_at, provider_id=None, attempted_at=None)
            if presentation is not None:
                self.messages[message_key].update(presentation=deepcopy(presentation),
                    presentation_hmac=presentation_hmac)
        return dict(status='ALREADY_PLANNED', message=deepcopy(self.messages[message_key]))
    def claim_message(self, sid, key):
        self.claims.append(key)
        assert self.messages[key]['state'] == 'PLANNED'
        self.messages[key].update(state='ATTEMPTED', attempted_at=self.clock().isoformat())
        return dict(status='CLAIMED', message=deepcopy(self.messages[key]))
    def record_send(self, sid, key, *, outcome, provider_id):
        assert self.messages[key]['state'] == 'ATTEMPTED'
        self.messages[key].update(state=outcome, provider_id=provider_id)
        return {'status':'RECORDED'}


class Transport:
    def __init__(self, store): self.store, self.calls, self.outcome = store, [], 'ACCEPTED'
    def send_session_once(self, payload, *, session, kind, digest_key, presentation=None):
        assert any(m['state']=='ATTEMPTED' and m['payload']==payload for m in self.store.messages.values())
        canonical = build_message(session, kind, digest_key, BINDING['sender'], presentation=presentation)
        assert payload == canonical['payload']
        persisted = self.store.messages[canonical['message_key']]
        assert resolve_presentation(persisted, session_id=session['session_id'], digest_key=digest_key) == presentation
        self.calls.append((kind, deepcopy(payload)))
        return SimpleNamespace(state=self.outcome, provider_id='wamid.sent'+str(len(self.calls)) if self.outcome=='ACCEPTED' else None)


class Calendar:
    def __init__(self, store, clock): self.store,self.clock,self.reads,self.books,self.outcome = store,clock,0,[], 'CONFIRMED'
    def availability(self, candidates):
        self.reads += 1
        return dict(status='AVAILABLE', slots=candidates, checked_at=self.clock().isoformat())
    def book(self, view):
        assert view['phase'] == 'APPROVED'
        self.books.append(deepcopy(view))
        if self.outcome == 'CONFIRMED':
            self.store.view['phase']='BOOKED'
            self.store.view['state']['booking'] = dict(status='CONFIRMED', run_id='nia-v6-v7-epoch-test',
                operation_ref='op-test', event_id='test-event', verified_at=self.clock().isoformat())
        return {'status':self.outcome}
    def refresh_if_eligible(self, sid): return {'status':'WAIT_FOR_TOKEN_EXPIRY','not_before':(self.clock()+timedelta(minutes=2)).isoformat()}


class ImageAuthority:
    def __init__(self, descriptor=PRESENTATION, *, unavailable=False):
        self.descriptor, self.unavailable, self.resolves = deepcopy(descriptor), unavailable, 0
    def resolve(self):
        self.resolves += 1
        if self.unavailable: raise AssertionError('Existing message must not resolve fresh media')
        return deepcopy(self.descriptor)


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.clock=Clock(); self.store=Store(self.clock)
        self.transport=Transport(self.store); self.calendar=Calendar(self.store,self.clock)
        self.worker=self.new_worker()
    def new_worker(self, image_authority=None):
        return SessionCoordinator(store=self.store,session_id=BINDING['session_id'],binding=BINDING,
            app_secret=SECRET,digest_key=KEY,transport=self.transport,calendar=self.calendar,clock=self.clock,
            image_authority=image_authority)
    def add(self, *, text=None, action=None, kind=None, duplicate=False, invalid=False):
        self.clock.advance(seconds=2)
        event=dict(id='wamid.input'+str(len(self.store.inputs)), **{'from':BINDING['sender']},
                   timestamp=str(int(self.clock().timestamp())))
        if text is not None: event.update(type='text',text={'body':text})
        else:
            messages=[m for m in self.store.messages.values() if m['message_key'].startswith(kind+':')]
            m=messages[-1]; a=next(a for a in m['actions'] if a['action']==action)
            event.update(type='interactive',context={'id':m['provider_id']},interactive=dict(type='button_reply',button_reply={'id':a['token'],'title':'irrelevant'}))
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
            'messaging_product':'whatsapp','metadata':{'phone_number_id':BINDING['phone_id']},'messages':[event]}}]}]}).encode()
        sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        parsed=inspect_incoming(raw,sig,app_secret=SECRET,digest_key=KEY,clinic_id=BINDING['clinic_id'],
            sender=BINDING['sender'],phone_id=BINDING['phone_id'],now=self.clock())
        row=dict(raw=raw,signature='sha256='+'0'*64 if invalid else sig,event_digest=parsed['event_digest'])
        self.store.inputs.append(row)
        if duplicate: self.store.inputs.append(deepcopy(row))
    def start(self):
        self.add(text='continuar'); self.assertEqual(self.worker.tick(),'OFFERED')
    def pending(self):
        self.start(); self.add(action='SELECT',kind='offer'); self.worker.tick()
        self.add(action='CONFIRM',kind='patient_review'); self.worker.tick()

    def test_fresh_user_message_required_and_restart_does_not_repeat_accepted_messages(self):
        self.assertEqual(self.worker.tick(),'WAIT_USER_MESSAGE'); self.assertEqual(self.transport.calls,[])
        self.start(); self.assertEqual([c[0] for c in self.transport.calls],['resume','offer'])
        self.new_worker().tick(); self.assertEqual(len(self.transport.calls),2)

    def test_calendar_access_recovery_resumes_without_new_input_or_duplicate_send(self):
        self.add(text='continuar')
        answers = deepcopy(self.store.view['answers'])
        available = self.calendar.availability
        self.calendar.availability = lambda _: {'status': 'ACCESS_RENEWAL_REQUIRED', 'slots': []}
        self.assertEqual(self.worker.tick(), 'ACCESS_RENEWAL_REQUIRED')
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume'])
        self.assertTrue(self.store.view['state']['calendar_recovery_pending'])
        # A previous version may have recorded only the access status.
        self.store.view['state'].pop('calendar_recovery_pending')
        self.calendar.availability = lambda _: {'status': 'AVAILABLE', 'slots': []}
        self.clock.advance(minutes=2)
        self.assertEqual(self.new_worker().tick(), 'NO_FREE_TEST_SLOTS')
        self.assertEqual(len(self.transport.calls), 1)

        self.calendar.availability = available
        self.clock.advance(minutes=2)
        self.assertEqual(self.new_worker().tick(), 'OFFERED')
        kind, payload = self.transport.calls[-1]
        self.assertEqual(kind, 'offer')
        self.assertIn('Consegui consultar a agenda novamente', payload['interactive']['body']['text'])
        self.assertEqual(self.store.view['answers'], answers)
        self.assertEqual(self.calendar.books, [])
        self.assertNotIn('calendar_recovery_pending', self.store.view['state'])
        self.new_worker().tick()
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume', 'offer'])

        self.clock.advance(minutes=6)
        self.worker.tick()
        self.add(action='RENEW', kind='renew')
        self.worker.tick()
        self.assertNotIn('Desculpe pela interrupção', self.transport.calls[-1][1]['interactive']['body']['text'])

    def test_calendar_recovery_after_170_minutes_and_restarts(self):
        self.add(text='continuar')
        answers = deepcopy(self.store.view['answers'])
        available = self.calendar.availability
        self.calendar.availability = lambda _: {'status': 'ACCESS_RENEWAL_REQUIRED', 'slots': []}
        self.assertEqual(self.worker.tick(), 'ACCESS_RENEWAL_REQUIRED')
        # Reproduce the observed pilot interruption, including worker restarts.
        for _ in range(170):
            self.clock.advance(minutes=1)
            self.assertEqual(self.new_worker().tick(), 'ACCESS_RENEWAL_REQUIRED')
            self.assertEqual(self.store.view['answers'], answers)
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume'])
        self.assertEqual(self.calendar.books, [])
        self.calendar.availability = available
        self.clock.advance(minutes=1)
        self.assertEqual(self.new_worker().tick(), 'OFFERED')
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume', 'offer'])
        self.assertIn('Consegui consultar a agenda novamente',
                      self.transport.calls[-1][1]['interactive']['body']['text'])
        self.assertEqual(self.store.view['answers'], answers)
        self.assertEqual(self.calendar.books, [])
        self.new_worker().tick()
        self.assertEqual(len(self.transport.calls), 2)

    def test_expired_session_does_not_send_recovery_offer(self):
        self.add(text='continuar')
        available = self.calendar.availability
        self.calendar.availability = lambda _: {'status': 'ACCESS_RENEWAL_REQUIRED', 'slots': []}
        self.assertEqual(self.worker.tick(), 'ACCESS_RENEWAL_REQUIRED')
        self.calendar.availability = available
        self.clock.advance(hours=24)
        self.assertEqual(self.new_worker().tick(), 'EXPIRED')
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume'])
        self.assertEqual(self.calendar.reads, 0)

    def test_voice_session_recovery_offer_keeps_approved_narration_without_notice(self):
        # C9: in voice mode the apology is not folded into the offer; the
        # approved narration path stays byte-identical to a normal offer.
        class ReadyMedia:
            def session_blocked(self, snapshot): return None
            def before_session(self, snapshot, kind): return 'READY'
        self.store.view.update(audio_enabled=True, audio_protocol_version=2)
        voice_worker = lambda: SessionCoordinator(store=self.store, session_id=BINDING['session_id'],
            binding=BINDING, app_secret=SECRET, digest_key=KEY, transport=self.transport,
            calendar=self.calendar, clock=self.clock, media=ReadyMedia())
        self.add(text='continuar')
        available = self.calendar.availability
        self.calendar.availability = lambda _: {'status': 'ACCESS_RENEWAL_REQUIRED', 'slots': []}
        self.assertEqual(voice_worker().tick(), 'ACCESS_RENEWAL_REQUIRED')
        self.assertTrue(self.store.view['state']['calendar_recovery_pending'])
        self.calendar.availability = available
        self.clock.advance(minutes=2)
        self.assertEqual(voice_worker().tick(), 'OFFERED')
        kind, payload = self.transport.calls[-1]
        self.assertEqual(kind, 'offer')
        self.assertNotIn('Desculpe pela interrupção', payload['interactive']['body']['text'])
        self.assertNotIn('offer_after_calendar_recovery', self.store.view['state'])
        self.assertNotIn('calendar_recovery_pending', self.store.view['state'])
        self.assertEqual(self.calendar.books, [])

    def test_unknown_recovery_send_holds_without_replay(self):
        self.add(text='continuar')
        available = self.calendar.availability
        self.calendar.availability = lambda _: {'status': 'ACCESS_RENEWAL_REQUIRED', 'slots': []}
        self.assertEqual(self.worker.tick(), 'ACCESS_RENEWAL_REQUIRED')
        self.calendar.availability = available
        self.transport.outcome = 'UNKNOWN'
        self.clock.advance(minutes=2)
        with self.assertRaises(SessionHalted):
            self.worker.tick()
        self.assertEqual(self.new_worker().tick(), 'HOLD')
        self.assertEqual([kind for kind, _ in self.transport.calls], ['resume', 'offer'])
        self.assertEqual(self.calendar.books, [])

    def test_full_three_event_flow_only_books_after_explicit_professional_approval(self):
        self.pending(); self.assertEqual(self.store.view['phase'],'AWAITING_PROFESSIONAL')
        self.assertEqual(self.calendar.books,[])
        self.add(text='sim'); self.worker.tick(); self.assertEqual(self.calendar.books,[])
        self.clock.advance(minutes=8)
        self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'BOOKED'); self.assertEqual(len(self.calendar.books),1)
        self.assertEqual(self.transport.calls[-1][0],'confirmed')
        self.new_worker().tick(); self.assertEqual(len(self.calendar.books),1)
        self.assertEqual(sum(k=='confirmed' for k,_ in self.transport.calls),1)

    def test_professional_change_requires_new_generation_and_new_patient_choice(self):
        self.pending(); old=self.store.view['expires_at']
        self.add(action='CHANGE',kind='professional_review'); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'OFFERED'); self.assertEqual(self.store.view['generation'],2)
        self.assertIsNone(self.store.view['state']['confirmation_event_digest'])
        self.assertIsNone(self.store.view['state']['professional_event_digest'])
        self.assertEqual(self.store.view['expires_at'],old); self.assertEqual(self.calendar.books,[])

    def test_expired_offer_renews_without_repeating_intake(self):
        self.start(); answers=deepcopy(self.store.view['answers'])
        self.clock.advance(minutes=6); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'NEEDS_REOFFER')
        self.add(action='RENEW',kind='renew'); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'OFFERED'); self.assertEqual(self.store.view['answers'],answers)
        self.assertEqual(sum(k=='resume' for k,_ in self.transport.calls),1)

    def test_unknown_send_is_never_retried_after_restart(self):
        self.transport.outcome='UNKNOWN'; self.add(text='continuar')
        with self.assertRaises(SessionHalted): self.worker.tick()
        self.assertEqual(self.new_worker().tick(),'HOLD'); self.assertEqual(len(self.transport.calls),1)
        self.assertEqual(self.calendar.reads,0)

    def test_uncertain_calendar_epoch_is_never_replayed(self):
        self.pending(); self.store.epochs=[{'phase':'EXECUTE_ATTEMPTED'}]
        self.assertEqual(self.new_worker().tick(),'HOLD'); self.assertEqual(self.calendar.books,[])

    def test_conflict_requires_new_confirmation_before_any_booking(self):
        self.pending(); self.calendar.outcome='CONFLICT'
        self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'NEEDS_REOFFER')
        self.assertEqual(self.store.view['state']['reason_message_version'],1)
        self.assertIn('O horário escolhido não está mais disponível',
                      self.transport.calls[-1][1]['interactive']['body']['text'])
        self.assertNotIn('confirmed',[k for k,_ in self.transport.calls])

    def test_bad_signature_is_durably_ignored_without_sending(self):
        self.add(text='continuar',invalid=True)
        self.assertEqual(self.worker.tick(),'WAIT_USER_MESSAGE')
        self.assertEqual(len(self.store.processed),1); self.assertEqual(self.transport.calls,[])

    def test_other_worker_lock_prevents_effects(self):
        self.store.allow_lock=False; self.add(text='continuar')
        self.assertEqual(self.worker.tick(),'OTHER_WORKER_ACTIVE'); self.assertEqual(self.transport.calls,[])

    def test_status_request_is_answered_during_calendar_wait_only_once(self):
        self.pending(); self.calendar.outcome='TOKEN_UNAVAILABLE'
        self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        count=len(self.transport.calls)
        self.add(text='continuar'); self.worker.tick()
        self.assertEqual(len(self.transport.calls),count+1)
        self.assertEqual(self.transport.calls[-1][0],'status')
        self.worker.tick(); self.assertEqual(len(self.transport.calls),count+1)

    def test_initial_query_and_duplicate_do_not_start_work_in_current_or_later_ticks(self):
        original=deepcopy(self.store.view)
        self.add(text='status',duplicate=True)
        self.assertEqual(self.worker.tick(),'WAIT_USER_CONTINUATION')
        self.assertEqual([kind for kind,_ in self.transport.calls],['status'])
        self.assertIn('Envie continuar',self.transport.calls[-1][1]['text']['body'])
        self.assertTrue(self.store.view['state']['initial_query_only'])
        self.assertIsNotNone(self.store.view['state']['last_user_at'])
        self.assertEqual(self.store.view['phase'],'NEEDS_OFFER')
        self.assertEqual(self.store.view['generation'],0)
        self.assertEqual(self.store.view['expires_at'],original['expires_at'])
        self.assertEqual(self.store.view['answers'],original['answers'])
        for worker in (self.worker,self.new_worker()):
            self.assertEqual(worker.tick(),'WAIT_USER_CONTINUATION')
        self.assertEqual(len(self.transport.calls),1)
        self.assertEqual(self.calendar.reads,0); self.assertEqual(self.calendar.books,[])
        self.add(text='situação'); self.worker.tick()
        self.assertEqual(len(self.transport.calls),2)
        self.assertEqual(self.calendar.reads,0)
        self.add(text='continuar')
        self.assertEqual(self.worker.tick(),'OFFERED')
        self.assertNotIn('initial_query_only',self.store.view['state'])
        self.assertEqual(self.calendar.reads,1)
        self.assertEqual([kind for kind,_ in self.transport.calls[-2:]],['resume','offer'])

    def test_initial_query_commit_survives_restart_without_starting_calendar(self):
        self.add(text='status')
        self.worker._input(self.store.inputs[-1])
        self.assertEqual(self.transport.calls,[])
        self.assertTrue(self.store.view['state']['initial_query_only'])
        restarted=self.new_worker()
        self.assertEqual(restarted.tick(),'WAIT_USER_CONTINUATION')
        self.assertEqual([kind for kind,_ in self.transport.calls],['status'])
        self.assertEqual(restarted.tick(),'WAIT_USER_CONTINUATION')
        self.assertEqual(len(self.transport.calls),1)
        self.assertEqual(self.calendar.reads,0); self.assertEqual(self.calendar.books,[])

    def test_query_does_not_discard_real_continuation_in_either_batch_order(self):
        for texts in (('status','continuar'),('continuar','status')):
            with self.subTest(order=texts):
                self.setUp()
                for text in texts: self.add(text=text)
                self.assertEqual(self.worker.tick(),'OFFERED')
                self.assertNotIn('initial_query_only',self.store.view['state'])
                self.assertEqual(self.calendar.reads,1)
                self.assertEqual(self.calendar.books,[])
                self.assertIsNone(self.store.view['state']['confirmation_event_digest'])
                self.assertIsNone(self.store.view['state']['professional_event_digest'])

    def test_query_preserves_current_phase_and_never_selects_confirms_or_renews(self):
        for phase in ('OFFERED','SELECTED','AWAITING_PROFESSIONAL','NEEDS_REOFFER','HOLD','EXPIRED'):
            with self.subTest(phase=phase):
                self.setUp()
                if phase in ('AWAITING_PROFESSIONAL','HOLD'):
                    self.pending()
                    if phase=='HOLD': self.store.view['phase']='HOLD'
                else:
                    self.start()
                    if phase=='SELECTED':
                        self.add(action='SELECT',kind='offer'); self.worker.tick()
                    elif phase=='NEEDS_REOFFER':
                        self.clock.advance(minutes=6); self.worker.tick()
                    elif phase=='EXPIRED':
                        self.clock.advance(hours=24); self.worker.tick()
                original=deepcopy(self.store.view)
                reads,calls=self.calendar.reads,len(self.transport.calls)
                self.add(text='meu horário'); self.worker.tick()
                self.assertEqual(self.store.view['phase'],phase)
                self.assertEqual(self.store.view['generation'],original['generation'])
                self.assertEqual(self.store.view['expires_at'],original['expires_at'])
                for key in ('options','offer_expires_at','selected_slot','selection_event_digest',
                        'confirmation_event_digest','professional_event_digest',
                        'professional_expires_at','booking'):
                    self.assertEqual(self.store.view['state'][key],original['state'][key])
                self.assertEqual(self.calendar.reads,reads)
                self.assertEqual(self.calendar.books,[])
                self.assertEqual(len(self.transport.calls),calls+1)
                self.assertEqual(self.transport.calls[-1][0],'status')
                self.assertEqual(list(self.store.messages.values())[-1]['actions'],[])

    def test_query_after_booking_repeats_receipt_without_touching_claim_or_final(self):
        self.pending(); self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        original=deepcopy(self.store.view)
        final_key=next(key for key in self.store.messages if key.startswith('confirmed:'))
        final=deepcopy(self.store.messages[final_key])
        reads,calls=self.calendar.reads,len(self.transport.calls)
        self.add(text='meu horario',duplicate=True)
        self.assertEqual(self.worker.tick(),'BOOKED')
        self.assertEqual(self.store.view['state']['booking'],original['state']['booking'])
        self.assertEqual(self.store.view['state']['professional_event_digest'],
                         original['state']['professional_event_digest'])
        self.assertEqual(self.store.messages[final_key],final)
        self.assertEqual(self.store.view['generation'],original['generation'])
        self.assertEqual(self.store.view['expires_at'],original['expires_at'])
        self.assertEqual(self.calendar.reads,reads); self.assertEqual(len(self.calendar.books),1)
        self.assertEqual(len(self.transport.calls),calls+1)
        self.assertEqual(self.transport.calls[-1][0],'status')
        self.assertEqual(self.transport.calls[-1][1],final['payload'])
        self.new_worker().tick()
        self.assertEqual(len(self.transport.calls),calls+1)
        self.assertEqual(self.store.messages[final_key],final)

    def test_query_after_the_appointment_time_says_it_already_happened_and_freezes_it(self):
        self.pending(); self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        self.add(text='oi'); self.assertEqual(self.worker.tick(),'BOOKED')
        self.assertIn('Agendamento confirmado para',self.transport.calls[-1][1]['text']['body'])
        self.assertNotIn('booking_past_notice',self.store.view['state'])
        start=datetime.fromisoformat(next(r for r in self.store.view['state']['options']
            if r['slot_id']==self.store.view['state']['selected_slot'])['start'])
        self.clock.now=start+timedelta(minutes=31)
        calls=len(self.transport.calls)
        self.add(text='oi'); self.assertEqual(self.worker.tick(),'BOOKED')
        self.assertEqual(len(self.transport.calls),calls+1)
        self.assertIn('já foi realizada',self.transport.calls[-1][1]['text']['body'])
        self.assertIn('booking_past_notice',self.store.view['state'])
        self.worker.tick(); self.assertEqual(len(self.transport.calls),calls+1)

    def test_query_preserves_prior_approval_for_next_authorized_cycle(self):
        self.pending(); self.add(action='APPROVE',kind='professional_review')
        self.worker._input(self.store.inputs[-1])
        original=deepcopy(self.store.view)
        self.assertEqual(original['phase'],'APPROVED')
        self.add(text='situação')
        self.assertEqual(self.worker.tick(),'APPROVED')
        self.assertEqual(self.calendar.books,[])
        self.assertEqual(self.transport.calls[-1][0],'status')
        for key in ('selected_slot','selection_event_digest','confirmation_event_digest',
                    'professional_event_digest','professional_expires_at','booking'):
            self.assertEqual(self.store.view['state'][key],original['state'][key])
        self.assertNotIn('initial_query_only',self.store.view['state'])
        self.assertEqual(self.worker.tick(),'BOOKED')
        self.assertEqual(len(self.calendar.books),1)
        self.assertEqual(self.store.view['state']['professional_event_digest'],
                         original['state']['professional_event_digest'])

    def test_meta_delivery_status_never_opens_user_window_or_requests_a_reply(self):
        event=dict(id='wamid.notice',recipient_id=BINDING['sender'],status='delivered',
                   timestamp=str(int(self.clock().timestamp())))
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{
            'field':'messages','value':{'messaging_product':'whatsapp',
                'metadata':{'phone_number_id':BINDING['phone_id']},'statuses':[event]}}]}]}).encode()
        signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        parsed=inspect_incoming(raw,signature,app_secret=SECRET,digest_key=KEY,
            clinic_id=BINDING['clinic_id'],phone_id=BINDING['phone_id'],
            sender=BINDING['sender'],now=self.clock())
        self.assertEqual(parsed['kind'],'STATUS')
        self.store.inputs.append(dict(raw=raw,signature=signature,event_digest=parsed['event_digest']))
        self.assertEqual(self.worker.tick(),'WAIT_USER_MESSAGE')
        self.assertIsNone(self.store.view['state']['last_user_at'])
        self.assertNotIn('status_event_digest',self.store.view['state'])
        self.assertNotIn('initial_query_only',self.store.view['state'])
        self.assertEqual(self.transport.calls,[])
        self.assertEqual(self.calendar.reads,0); self.assertEqual(self.calendar.books,[])

    def test_needs_offer_access_wait_answers_each_explicit_request_once(self):
        self.store.view['state'].update(access_status='ACCESS_RENEWAL_REQUIRED',
            next_calendar_check_at=(self.clock()+timedelta(minutes=10)).isoformat())
        self.add(text='continuar'); self.worker.tick()
        self.assertEqual([kind for kind,_ in self.transport.calls], ['resume','status'])
        self.assertIn('acesso à agenda precisa ser restabelecido',
                      self.transport.calls[-1][1]['text']['body'])
        count=len(self.transport.calls)
        self.worker.tick(); self.assertEqual(len(self.transport.calls),count)
        self.add(text='continuar'); self.worker.tick()
        self.assertEqual(len(self.transport.calls),count+1)
        self.assertEqual(self.transport.calls[-1][0],'status')
        self.assertNotIn('status_event_digest',self.store.view['state'])
        self.assertEqual(self.calendar.reads,0)
        self.assertEqual(self.calendar.books,[])

    def test_accepted_status_cleanup_precedes_new_input_or_deadline_after_crash(self):
        for following in ('selection','deadline'):
            with self.subTest(following=following):
                self.setUp()
                self.start(); self.add(text='continuar')
                original=self.worker._commit
                def interrupted_cleanup(*args,**kwargs):
                    if kwargs.get('event_kind')=='STATUS_ANSWERED':
                        raise SessionHalted('TEST_CRASH_AFTER_ACCEPTED_STATUS')
                    return original(*args,**kwargs)
                self.worker._commit=interrupted_cleanup
                with self.assertRaises(SessionHalted): self.worker.tick()
                requested=self.store.view['state']['status_event_digest']
                self.assertEqual(sum(kind=='status' for kind,_ in self.transport.calls),1)
                if following=='selection':
                    self.add(action='SELECT',kind='offer')
                    expected='SELECTED'
                else:
                    self.clock.advance(minutes=6)
                    expected='NEEDS_REOFFER'
                restarted=self.new_worker()
                self.assertEqual(restarted.tick(),expected)
                self.assertEqual(sum(kind=='status' for kind,_ in self.transport.calls),1)
                self.assertNotIn('status_event_digest',self.store.view['state'])
                self.assertIsNone(self.store.view['state']['confirmation_event_digest'])
                self.assertIsNone(self.store.view['state']['professional_event_digest'])
                self.assertEqual(self.calendar.books,[])
                self.assertIn(requested,self.store.processed)
                count=len(self.transport.calls)
                restarted.tick(); self.assertEqual(len(self.transport.calls),count)

    def test_old_accepted_status_cannot_clear_a_different_pending_query(self):
        self.start(); self.add(text='continuar'); self.worker.tick()
        self.assertEqual(sum(kind=='status' for kind,_ in self.transport.calls),1)
        self.add(text='continuar')
        # Simulate a restart after the new signed query was committed, before
        # its own reply. An unrelated prior receipt must not clear this query.
        self.worker._input(self.store.inputs[-1])
        pending=self.store.view['state']['status_event_digest']
        self.assertEqual(self.new_worker().tick(),'OFFERED')
        self.assertEqual(sum(kind=='status' for kind,_ in self.transport.calls),2)
        self.assertIn(pending,self.store.processed)
        self.assertNotIn('status_event_digest',self.store.view['state'])
        self.assertIsNone(self.store.view['state']['selection_event_digest'])
        self.assertIsNone(self.store.view['state']['confirmation_event_digest'])
        self.assertIsNone(self.store.view['state']['professional_event_digest'])
        self.assertEqual(self.calendar.books,[])

    def test_expired_intake_answers_new_query_with_status_and_no_actions(self):
        self.start()
        answers=deepcopy(self.store.view['answers'])
        deadline=self.store.view['expires_at']
        reads=self.calendar.reads
        self.clock.advance(hours=24)
        self.add(text='continuar')
        self.assertEqual(self.worker.tick(),'EXPIRED')
        self.assertEqual(self.transport.calls[-1][0],'status')
        message=list(self.store.messages.values())[-1]
        self.assertEqual(message['actions'],[])
        self.assertIsNone(message['expires_at'])
        self.assertEqual(message['payload']['type'],'text')
        self.assertEqual(self.store.view['expires_at'],deadline)
        self.assertEqual(self.store.view['answers'],answers)
        self.assertEqual(self.calendar.reads,reads)
        self.assertEqual(self.calendar.books,[])
        count=len(self.transport.calls)
        self.new_worker().tick(); self.assertEqual(len(self.transport.calls),count)

    def test_uncertain_epoch_still_answers_new_status_without_replaying_booking(self):
        self.pending(); self.store.epochs=[{'phase':'EXECUTE_ATTEMPTED'}]
        self.add(text='continuar'); self.worker.tick()
        self.assertEqual(self.transport.calls[-1][0],'status')
        self.assertEqual(self.calendar.books,[])
        self.assertEqual(self.store.view['phase'],'HOLD')

    def test_no_send_if_claim_finishes_after_action_deadline(self):
        self.start(); self.add(action='SELECT',kind='offer')
        original=self.store.claim_message
        def delayed_claim(sid,key):
            result=original(sid,key)
            self.clock.advance(minutes=6)
            return result
        self.store.claim_message=delayed_claim
        count=len(self.transport.calls)
        with self.assertRaises(SessionHalted): self.worker.tick()
        self.assertEqual(len(self.transport.calls),count)
        self.assertEqual(self.new_worker().tick(),'HOLD')

    def test_slots_are_only_future_half_hour_test_intervals(self):
        candidates=test_candidates(NOW.replace(minute=17,second=40))
        self.assertEqual(candidates[0]['start'],'2026-11-19T20:30:00+00:00')
        self.assertTrue(all(x['slot_id'].startswith('v8test-') for x in candidates))

    def test_image_flow_accepts_all_three_signed_actions_and_restart_never_resends_final(self):
        authority=ImageAuthority(); self.worker=self.new_worker(authority)
        self.pending(); self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        self.assertEqual(self.store.view['phase'],'BOOKED')
        self.assertEqual(len(self.calendar.books),1)
        self.assertEqual(authority.resolves,6)
        self.assertEqual(len(self.transport.calls),6)
        self.assertTrue(all('presentation' in m for m in self.store.messages.values()))
        original=deepcopy(self.store.messages)
        unavailable=ImageAuthority(unavailable=True)
        self.assertEqual(self.new_worker(unavailable).tick(),'BOOKED')
        self.assertEqual(unavailable.resolves,0)
        self.assertEqual(self.store.messages,original)
        self.assertEqual(len(self.transport.calls),6)

    def test_enabling_image_after_seven_accepted_legacy_messages_never_resends_history(self):
        self.pending(); self.add(action='APPROVE',kind='professional_review'); self.worker.tick()
        self.add(text='status'); self.worker.tick()
        self.assertEqual(len(self.transport.calls),7)
        original=deepcopy(self.store.messages)
        unavailable=ImageAuthority(unavailable=True)
        self.assertEqual(self.new_worker(unavailable).tick(),'BOOKED')
        self.assertEqual(self.store.messages,original)
        self.assertEqual(unavailable.resolves,0)
        authority=ImageAuthority(); self.worker=self.new_worker(authority)
        self.add(text='situação'); self.worker.tick()
        self.assertEqual(authority.resolves,1)
        self.assertEqual(len(self.transport.calls),8)
        self.assertEqual(self.transport.calls[-1][0],'status')
        self.assertEqual(self.transport.calls[-1][1]['type'],'image')
        self.assertTrue(all(self.store.messages[k]==v for k,v in original.items()))
        self.assertEqual(len(self.calendar.books),1)

    def test_existing_legacy_planned_message_stays_legacy_after_enabling_image(self):
        self.add(text='continuar'); self.worker._input(self.store.inputs[-1])
        current=self.store.snapshot(BINDING['session_id'])
        plan=build_message(current,'resume',KEY,BINDING['sender'])
        self.store.plan_message(BINDING['session_id'],**plan,expected_revision=current['revision'])
        unavailable=ImageAuthority(unavailable=True)
        self.assertEqual(self.new_worker(unavailable)._send(current,'resume'),'SENT')
        receipt=self.store.messages[plan['message_key']]
        self.assertEqual(receipt['payload'],plan['payload'])
        self.assertNotIn('presentation',receipt)
        self.assertEqual(unavailable.resolves,0)
        self.assertEqual(len(self.transport.calls),1)

    def test_existing_image_planned_message_uses_persisted_descriptor_after_restart(self):
        self.add(text='continuar'); self.worker._input(self.store.inputs[-1])
        current=self.store.snapshot(BINDING['session_id'])
        plan=build_message(current,'resume',KEY,BINDING['sender'],presentation=PRESENTATION)
        self.store.plan_message(BINDING['session_id'],**plan,expected_revision=current['revision'])
        unavailable=ImageAuthority(unavailable=True)
        worker=self.new_worker(unavailable)
        self.assertEqual(worker._send(current,'resume'),'SENT')
        self.assertEqual(unavailable.resolves,0)
        self.assertEqual(self.transport.calls[-1][1],plan['payload'])
        self.assertEqual(worker._send(current,'resume'),'ALREADY_SENT')
        self.assertEqual(len(self.transport.calls),1)

    def test_tampered_image_intent_never_claims_or_posts(self):
        for change in ('seal','payload','missing'):
            with self.subTest(change=change):
                self.setUp(); self.add(text='continuar'); self.worker._input(self.store.inputs[-1])
                current=self.store.snapshot(BINDING['session_id'])
                plan=build_message(current,'resume',KEY,BINDING['sender'],presentation=PRESENTATION)
                self.store.plan_message(BINDING['session_id'],**plan,expected_revision=current['revision'])
                receipt=self.store.messages[plan['message_key']]
                if change=='seal': receipt['presentation_hmac']='0'*64
                elif change=='payload': receipt['payload']['image']['caption']+=' altered'
                else: receipt.pop('presentation'); receipt.pop('presentation_hmac')
                with self.assertRaises((PermissionError,SessionHalted)):
                    self.new_worker(ImageAuthority(unavailable=True))._send(current,'resume')
                self.assertEqual(self.store.claims,[])
                self.assertEqual(self.transport.calls,[])

    def test_image_status_accepted_before_crash_is_cleared_without_lookup_or_repeat(self):
        self.start(); self.add(text='status'); self.worker._input(self.store.inputs[-1])
        current=self.store.snapshot(BINDING['session_id'])
        authority=ImageAuthority(); image_worker=self.new_worker(authority)
        self.assertEqual(image_worker._send(current,'status'),'SENT')
        self.assertIn('status_event_digest',self.store.view['state'])
        count=len(self.transport.calls)
        unavailable=ImageAuthority(unavailable=True)
        self.assertEqual(self.new_worker(unavailable).tick(),'OFFERED')
        self.assertNotIn('status_event_digest',self.store.view['state'])
        self.assertEqual(len(self.transport.calls),count)
        self.assertEqual(unavailable.resolves,0)


if __name__=='__main__': unittest.main()
