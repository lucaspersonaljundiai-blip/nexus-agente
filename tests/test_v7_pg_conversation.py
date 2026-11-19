"""Real PostgreSQL tests. Only a disposable database with this exact name."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import threading
import time
import unittest
import io
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_questionnaire_wsgi import V7QuestionnaireIngress, V7QuestionnaireApplication
from scripts.v7_question_payload import VOICE_FALLBACK, VOICE_FALLBACK_REVISION, question_payload
from scripts.v7_conversation import Conversation, Message, MODE_PROMPT, pending, to_dict
from scripts.v7_private_flow import V7PrivateFlow, briefing
from scripts.v6_pg_offer_store import V6PgOfferStore
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from scripts.v6_signed_ingress import V6SignedIngress
from scripts.v6_whatsapp_confirmation import confirmation_choice_id

DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
RUNTIME_DSN = os.environ.get('NEXUS_V7_DISPOSABLE_RUNTIME_DSN') or DSN
ROOT = Path(__file__).resolve().parents[1]
KEY = b'd' * 32
SECRET = b'a' * 32
SENDER = '5511999999999'
CLINIC = 'v7-disposable'
RUN = 'nia-v6-v7-disposable'
DIGEST = hmac.new(KEY, ('sender\0'+CLINIC+'\0'+SENDER).encode(), hashlib.sha256).hexdigest()


@unittest.skipUnless(DSN, 'Disposable PostgreSQL DSN not configured')
class PgConversationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with psycopg.connect(DSN, autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
                conn.execute('CREATE ROLE nexus_v6_runtime NOLOGIN')
            conn.execute((ROOT/'migrations/v6_independent_test_schema.sql').read_text())
            conn.execute((ROOT/'migrations/v7_conversation.sql').read_text())
            conn.execute((ROOT/'migrations/v8_solo_audio_delivery.sql').read_text())
            conn.execute((ROOT/'migrations/v8_solo_slot_reviews.sql').read_text())
            conn.execute('GRANT USAGE ON SCHEMA nexus_v6_test TO nexus_v6_runtime')
            conn.execute('GRANT EXECUTE ON FUNCTION nexus_v6_test.locked_run_state(TEXT) TO nexus_v6_runtime')
            conn.execute('GRANT SELECT, INSERT, UPDATE ON nexus_v6_test.offers TO nexus_v6_runtime')

    def sql(self, statement, args=()):
        with self.psycopg.connect(DSN, autocommit=True) as conn:
            cur = conn.execute(statement, args)
            return cur.fetchall() if cur.description else []

    def setUp(self):
        self.sql('TRUNCATE nexus_v6_test.runs CASCADE')
        self.sql('INSERT INTO nexus_v6_test.runs '
                 '(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                 'fence_state,relay_enabled,consent_current,calendar_exclusive) '
                 "VALUES (%s,%s,'v7-test-calendar',clock_timestamp()-interval '1 minute',"
                 "clock_timestamp()+interval '19 minutes',clock_timestamp()+interval '20 minutes',"
                 "'RUNNING',TRUE,TRUE,TRUE)", (RUN, CLINIC))
        self.allowed = True
        self.calls = []
        self.store = self.make_store()
        self.assertEqual(self.store.provision_once(), 'PROVISIONED')

    def connect(self):
        conn = self.psycopg.connect(RUNTIME_DSN, autocommit=False,
                                  options='-c statement_timeout=5000 -c lock_timeout=2000')
        if conn.execute('SELECT current_database()').fetchone() != ('v7_disposable',):
            conn.close()
            raise RuntimeError('Refusing non-disposable runtime database')
        conn.execute('SET ROLE nexus_v6_runtime')
        conn.commit()
        return conn

    def make_store(self):
        return V7PgConversation(self.connect, run_id=RUN, clinic_id=CLINIC,
            sender_digest=DIGEST, digest_key=KEY, current_authority=lambda:self.allowed, enabled=True)

    def wire(self, message):
        # Fake provider only. Real PostgreSQL, no real WhatsApp/Calendar effects.
        self.calls.append((message.stage, message.kind))
        return 'accepted', 'wamid.prompt'+str(message.revision)

    def send(self, **kwargs):
        return self.store.send_next(send=kwargs.get('send', self.wire),
                                   media_permitted=kwargs.get('media', lambda message:True))

    def first_question(self):
        for _ in range(4):
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual((self.store.snapshot().stage, self.store.snapshot().phase), ('motive', 'audio'))

    def reply(self, choice='1', *, event_id='wamid.reply1', prompt_id=None, button=False):
        state = self.store.snapshot()
        prompt_id = prompt_id or 'wamid.prompt'+str(state.prompt_revision)
        event = {'id':event_id,'from':SENDER,'type':'text','timestamp':str(int(time.time())),
                 'context':{'id':prompt_id},'text':{'body':choice}}
        if button:
            message = pending(Conversation(stage=state.stage, phase='text',
                                           revision=state.prompt_revision,
                                           deferred_choice=state.deferred_choice))
            payload = question_payload(message, recipient=SENDER,clinic_id=CLINIC,
                                       conversation_ref=self.store.binding[0],digest_key=KEY)
            token = payload['interactive']['action']['buttons'][int(choice)-1]['reply']['id']
            event.pop('context');event.pop('text');event['type']='interactive'
            event['interactive']={'type':'button_reply','button_reply':{'id':token}}
        raw = json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':{'messaging_product':'whatsapp',
             'metadata':{'phone_number_id':'123456'},'messages':[event]}}]}]}).encode()
        signature = 'sha256='+hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        return raw, signature

    def receive(self, packet):
        return self.store.receive(*packet, app_secret=SECRET, phone_id='123456', sender=SENDER)

    def test_bound_delivery_status_ack_never_transitions_or_sends(self):
        before=self.store.snapshot()
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{
            'id':'3490306064464716','changes':[{'field':'messages','value':{
                'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},
                'statuses':[{'id':'wamid.delivery1','status':'delivered',
                    'timestamp':str(int(time.time())),'recipient_id':SENDER}]}}]}]}).encode()
        ingress=V7QuestionnaireIngress(store=self.store,app_secret=SECRET,phone_id='123456',sender=SENDER)
        signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        self.assertEqual(ingress.receive(raw,signature),'STATUS_IGNORED_NO_OPERATION')
        self.assertEqual(ingress.receive(raw,'sha256='+'0'*64),'DENIED')
        self.assertEqual(self.store.snapshot(),before)
        self.assertEqual(self.calls,[])

    def start_v8(self, *, skip_opening_audio=False):
        run = 'nia-v6-v7-v8-disposable'
        self.sql('INSERT INTO nexus_v6_test.runs (run_id,clinic_id,calendar_id,opens_at,closes_at,'
                 'authority_until,fence_state,relay_enabled,consent_current,calendar_exclusive) '
                 "SELECT %s,clinic_id,'v8-test-calendar',opens_at,closes_at,authority_until,fence_state,"
                 'relay_enabled,consent_current,calendar_exclusive FROM nexus_v6_test.runs WHERE run_id=%s',
                 (run, RUN))
        self.store = V7PgConversation(self.connect, run_id=run, clinic_id=CLINIC,
            sender_digest=DIGEST, digest_key=KEY, current_authority=lambda:True, enabled=True,
            skip_opening_audio=skip_opening_audio)
        self.assertEqual(self.store.provision_once(), 'PROVISIONED')
        return run

    def test_v8_waits_for_greeting_and_delivery_of_its_own_audio(self):
        self.open_mode_question()
        ingress = V7QuestionnaireIngress(store=self.store, app_secret=SECRET, phone_id='123456', sender=SENDER)

        def status(message_id):
            item = {'id':message_id, 'status':'delivered', 'timestamp':str(int(time.time())),
                    'recipient_id':SENDER, 'unrelated_provider_metadata':{'flag':True}}
            value = {'messaging_product':'whatsapp', 'metadata':{'phone_number_id':'123456'},
                     'statuses':[item]}
            entry = {'id':'3490306064464716', 'changes':[{'field':'messages', 'value':value}]}
            raw = json.dumps({'object':'whatsapp_business_account', 'entry':[entry]}).encode()
            return ingress.receive(raw, 'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest())

        self.assertEqual(self.receive(self.reply('1', button=True)), 'ANSWER_COMMITTED')
        self.assertTrue(self.store.snapshot().audio_enabled)

        def send_pair(stage):
            revision = self.store.snapshot().revision
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
            self.assertEqual(status('wamid.prompt1'), 'STATUS_COMMITTED')  # the welcome
            self.assertEqual(self.send(), 'WAITING_AUDIO_DELIVERY')
            self.assertEqual(status(f'wamid.prompt{revision}'), 'STATUS_COMMITTED')
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
            self.assertEqual(self.calls[-2:], [(stage,'audio'),(stage,'text')])

        send_pair('motive')
        first = self.reply('2', event_id='wamid.first-answer')
        self.assertEqual(self.receive(first), 'ANSWER_COMMITTED')
        send_pair('review_motive')
        self.assertEqual(self.store.snapshot().answers, ())
        self.assertEqual(self.receive(self.reply('2',event_id='wamid.correct-answer')), 'ANSWER_COMMITTED')
        self.assertEqual(self.receive(first), 'ANSWER_REPLAY')
        send_pair('motive')
        self.assertEqual(self.receive(self.reply('3',event_id='wamid.new-answer')), 'ANSWER_COMMITTED')
        send_pair('review_motive')
        self.assertEqual(self.receive(self.reply('1',event_id='wamid.confirm-answer')), 'ANSWER_COMMITTED')
        self.assertEqual(self.store.snapshot().answers, (('motive','revisao_ficticia'),))
        self.assertEqual(self.store.snapshot().stage, 'visit')

    def send_opening_audio(self):
        self.start_v8()
        self.assertEqual(self.send(), 'WAITING_OR_HELD')
        greeting = self.reply('Oi', event_id='wamid.greeting')
        self.assertEqual(self.receive(greeting), 'GREETING_COMMITTED')
        self.assertEqual(self.receive(greeting), 'GREETING_REPLAY')
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.send(), 'WAITING_AUDIO_DELIVERY')
        self.assertEqual(self.calls, [('welcome','audio')])

    def open_mode_question(self):
        self.send_opening_audio()
        self.assertEqual(self.store.record_audio_delivery((('wamid.prompt1','DELIVERED'),)),
                         'STATUS_COMMITTED')
        for _ in range(2):
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.calls, [('welcome','audio'), ('welcome','image'), ('mode','text')])
        state = self.store.snapshot()
        payload = question_payload(Message('mode','text',state.prompt_revision,MODE_PROMPT),
            recipient=SENDER,clinic_id=CLINIC,conversation_ref=self.store.binding[0],digest_key=KEY)
        self.assertEqual([button['reply']['title'] for button in
            payload['interactive']['action']['buttons']], ['Por voz','Por texto'])
        self.assertEqual(self.send(), 'WAITING_OR_HELD')
        self.assertEqual(self.receive(self.reply('Ok', event_id='wamid.unspecified')), 'NOT_COMMITTED')
        self.assertEqual(self.store.snapshot(), state)

    def test_v8_quoted_voice_can_choose_mode_before_image_and_buttons(self):
        self.send_opening_audio()
        event = {'id':'wamid.mode-by-voice','from':SENDER,'type':'audio',
                 'timestamp':str(int(time.time())), 'context':{'id':'wamid.prompt1'},
                 'audio':{'id':'123456','sha256':'a'*43+'=','mime_type':'audio/ogg'}}
        value = {'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},
                 'messages':[event]}
        raw = json.dumps({'object':'whatsapp_business_account','entry':[
            {'changes':[{'field':'messages','value':value}]}]}).encode()
        signature = 'sha256='+hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        self.assertEqual(self.receive((raw, signature)), 'VOICE_QUEUED')
        for _ in range(2):
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        state = self.store.snapshot()
        self.assertEqual(self.store.resolve_voice(state.voice_reply,stage='mode',choice='1'),
                         'VOICE_ANSWER_COMMITTED')
        self.assertEqual((self.store.snapshot().stage,self.store.snapshot().phase), ('motive','audio'))

    def test_v8_initial_audio_failure_holds_image_and_buttons(self):
        self.send_opening_audio()
        self.assertEqual(self.store.record_audio_delivery((('wamid.prompt1','FAILED'),)),
                         'STATUS_COMMITTED')
        self.assertEqual(self.send(), 'V8_OPENING_AUDIO_HELD')
        self.assertEqual(self.calls, [('welcome','audio')])

    def test_v8_can_skip_only_the_opening_audio_for_one_run(self):
        run = self.start_v8(skip_opening_audio=True)
        self.assertEqual(self.send(), 'WAITING_OR_HELD')
        # The receiver reads the selected behavior from the persisted conversation.
        receiver = V7PgConversation(self.connect, run_id=run, clinic_id=CLINIC,
            sender_digest=DIGEST, digest_key=KEY, current_authority=lambda:True, enabled=True)
        self.assertEqual(receiver.receive(*self.reply('Oi'), app_secret=SECRET,
            phone_id='123456', sender=SENDER), 'GREETING_COMMITTED')

        for _ in range(2):
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.calls, [('welcome','image'), ('mode','text')])
        self.assertEqual(self.receive(self.reply('1', event_id='wamid.mode', button=True)),
                         'ANSWER_COMMITTED')
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.calls[-1], ('motive','audio'))

    def test_v8_text_preference_has_text_questions_and_reviews(self):
        self.open_mode_question()
        mode = self.reply('2', button=True)
        self.assertEqual(self.receive(mode), 'ANSWER_COMMITTED')
        self.assertFalse(self.store.snapshot().audio_enabled)
        for stage, choice in (('motive','2'), ('visit','2'), ('exams','2')):
            self.assertEqual(self.receive(mode), 'ANSWER_REPLAY')
            for question, answer in ((stage,choice), ('review_'+stage,'1')):
                self.assertEqual(self.send(), 'ACCEPTED_BY_META')
                self.assertEqual(self.calls[-1], (question,'text'))
                reply = self.reply(answer, event_id=f'wamid.{question}', button=True)
                self.assertEqual(self.receive(reply), 'ANSWER_COMMITTED')
        self.assertTrue(self.store.snapshot().ready)
        self.assertNotIn(('motive','audio'),self.calls)

    def test_v8_voice_reply_quoted_to_audio_releases_its_text_and_waits_for_confirmation(self):
        self.open_mode_question()
        self.assertEqual(self.receive(self.reply('1', button=True)), 'ANSWER_COMMITTED')
        audio_revision = self.store.snapshot().revision
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.send(), 'WAITING_AUDIO_DELIVERY')
        event = {'id':'wamid.asked-by-voice','from':SENDER,'type':'audio',
                 'timestamp':str(int(time.time())), 'context':{'id':f'wamid.prompt{audio_revision}'},
                 'audio':{'id':'123456','sha256':'a'*43+'=','mime_type':'audio/ogg; codecs=opus'}}
        value = {'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},'messages':[event]}
        raw = json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':value}]}]}).encode()
        packet = raw, 'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        self.assertEqual(self.receive(packet), 'VOICE_QUEUED')
        self.assertEqual(self.receive(packet), 'VOICE_REPLAY')
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        state = self.store.snapshot()
        self.assertEqual(self.store.resolve_voice(state.voice_reply,stage='motive',choice='2'),
                         'VOICE_ANSWER_COMMITTED')
        state = self.store.snapshot()
        self.assertEqual((state.stage,state.answers,state.deferred_choice),
                         ('review_motive',(),'2'))
        self.assertIsNone(state.voice_reply)
        self.assertEqual(self.receive(packet), 'VOICE_REPLAY')

    def test_v8_missing_receipt_offers_text_and_resumes_same_question(self):
        self.open_mode_question()
        run = self.store.binding[0]
        self.assertEqual(self.receive(self.reply('1',button=True)), 'ANSWER_COMMITTED')
        revision = self.store.snapshot().revision
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.sql("UPDATE nexus_v7_test.outbox SET completed_at=clock_timestamp()-interval '61 seconds'"
                 " WHERE run_id=%s AND revision=%s", (run,revision))
        self.assertEqual(self.send(), 'AUDIO_DELIVERY_UNCONFIRMED')
        flow = V7PrivateFlow(runtime=SimpleNamespace(config=SimpleNamespace(run_id=run),
            binding={'clinic_id':CLINIC},sender_digest=DIGEST,
            pilot=SimpleNamespace(_menu_sender=SimpleNamespace(bind_confirmation_context=lambda _:None))),
            conversation=self.store,wire=SimpleNamespace(send=self.wire,media_permitted=lambda _:True))
        self.assertEqual(flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(flow.tick_once(), 'V8_WAITING_TEXT_FALLBACK')
        self.assertEqual(self.calls[-1], ('voice_fallback','text'))
        payload = question_payload(Message('voice_fallback','text',VOICE_FALLBACK_REVISION,VOICE_FALLBACK),
            recipient=SENDER,clinic_id=CLINIC,conversation_ref=run,digest_key=KEY)
        token = payload['interactive']['action']['buttons'][0]['reply']['id']
        event = {'id':'wamid.switch','from':SENDER,'type':'interactive','timestamp':str(int(time.time())),
                 'interactive':{'type':'button_reply','button_reply':{'id':token}}}
        value = {'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},'messages':[event]}
        raw = json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':value}]}]}).encode()
        packet = raw, 'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        self.assertEqual(self.receive(packet), 'VOICE_FALLBACK_COMMITTED')
        self.assertEqual(self.receive(packet), 'VOICE_FALLBACK_REPLAY')
        self.assertEqual(flow.tick_once(), 'ACCEPTED_BY_META')
        self.assertEqual(self.calls[-1], ('motive','text'))
        self.assertFalse(self.store.snapshot().audio_enabled)

    def test_v8_reselected_slot_has_its_own_audio_and_confirmation(self):
        run = self.start_v8()
        state = Conversation(stage='ready', answers=(('motive','limpeza_ficticia'),('visit','retorno'),('exams','nao')))
        self.sql('UPDATE nexus_v7_test.conversations SET state_json=%s::jsonb WHERE run_id=%s',
                 (json.dumps(to_dict(state)),run))
        now = datetime.now(timezone.utc).replace(second=0,microsecond=0)
        first = now+timedelta(hours=2)
        second = first+timedelta(days=1)
        offer = V6Offer(run,CLINIC,DIGEST,'offer-v8',now+timedelta(minutes=5),
                        (('slot-today',first.isoformat()),('slot-next',second.isoformat())))
        offers = V6PgOfferStore(self.connect, run_id=run, clinic_id=CLINIC, sender_digest=DIGEST)
        self.assertEqual(offers.issue_once(offer,digest_key=KEY,fresh_availability_approval=lambda _:True),'ISSUED')
        self.assertEqual(offers.current(offer.offer_ref).offer,offer)
        ingress = V6SignedIngress(offers=offers, app_secret=SECRET, clinic_phone_ids={CLINIC:'123456'},
            test_phone_number_id='123456',allowed_sender=SENDER,digest_key=KEY,enabled=True)

        def click(token, event, kind):
            message = {'id':event,'from':SENDER,'type':'interactive',
                       'interactive':{'type':kind,kind:{'id':token}}}
            value = {'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},'messages':[message]}
            raw = json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
                {'field':'messages','value':value}]}]}).encode()
            return ingress.receive(raw,'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest(),
                                   offer_ref=offer.offer_ref,now=now)

        choices = build_v6_slot_menu(offer,digest_key=KEY)['choice_ids']
        self.assertEqual(click(choices[0],'wamid.old-slot','list_reply'),'SELECTED')
        original = offers.current(offer.offer_ref)
        old_token = confirmation_choice_id(offer,original.selected_slot,original.selection_event_digest,digest_key=KEY,now=now)
        self.assertEqual(click(old_token,'wamid.early-confirm','button_reply'),'DENIED')
        seen = []

        def wire(message):
            seen.append(message)
            return self.wire(message)

        runtime = SimpleNamespace(config=SimpleNamespace(run_id=run,offer_ref=offer.offer_ref),
            binding={'clinic_id':CLINIC},sender_digest=DIGEST,offers=offers,digest_key=KEY,clock=lambda:now,
            pilot=SimpleNamespace(_menu_sender=SimpleNamespace(bind_confirmation_context=lambda _:None)))
        flow = V7PrivateFlow(runtime=runtime,conversation=self.store,
            wire=SimpleNamespace(send=wire,media_permitted=lambda _:True))
        self.assertEqual(flow._send_slot_review(state,original),'ACCEPTED_BY_META')
        self.assertEqual(flow._send_slot_review(state,original),'WAITING_AUDIO_DELIVERY')
        self.assertEqual(self.store.record_audio_delivery(((f'wamid.prompt{original.review_audio_revision}','DELIVERED'),)),
                         'STATUS_COMMITTED')
        self.assertEqual(flow._send_slot_review(state,original),'ACCEPTED_BY_META')
        self.assertEqual(click(choices[1],'wamid.new-slot','list_reply'),'SELECTED')
        replacement = offers.current(offer.offer_ref)
        self.assertEqual(click(choices[0],'wamid.old-slot','list_reply'),'SELECTION_REPLAY')
        self.assertEqual(click(old_token,'wamid.old-confirm','button_reply'),'DENIED')
        self.assertEqual(offers.current(offer.offer_ref),replacement)
        self.assertEqual(flow._send_slot_review(state,replacement),'ACCEPTED_BY_META')
        self.assertNotEqual(seen[-1].text,seen[0].text)
        self.assertIn('não vai apresentar exames',seen[-1].text)
        self.assertEqual(flow._send_slot_review(state,replacement),'WAITING_AUDIO_DELIVERY')
        self.assertEqual(self.store.record_audio_delivery(((f'wamid.prompt{replacement.review_audio_revision}','DELIVERED'),)),
                         'STATUS_COMMITTED')
        self.assertEqual(flow._send_slot_review(state,replacement),'ACCEPTED_BY_META')
        self.assertEqual(click(seen[-1].choice_id,'wamid.new-confirm','button_reply'),'CONFIRMED_CLICK')
        self.assertEqual(offers.current(offer.offer_ref).selected_slot,'slot-next')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v6_test.bookings'),[(0,)])

    def test_rapid_answer_persists_then_audio_precedes_next_question(self):
        self.first_question()
        packet = self.reply()
        self.assertEqual(self.receive(packet), 'ANSWER_COMMITTED')
        self.assertEqual(self.receive(packet), 'ANSWER_REPLAY')
        self.store = self.make_store()  # process restart reads deferred answer
        self.assertEqual(self.store.snapshot().deferred_choice, '1')
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.store.snapshot().stage, 'visit')
        self.assertEqual(self.calls[-1], ('motive', 'audio'))
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        self.assertEqual(self.calls[-1], ('visit', 'text'))
        self.assertEqual(self.receive(packet), 'ANSWER_REPLAY')

    def test_full_path_persisted_without_any_booking(self):
        self.first_question()
        for index, choice in enumerate(('1','2','1','3')):
            self.assertEqual(self.send(), 'ACCEPTED_BY_META')  # question audio
            self.assertEqual(self.receive(self.reply(choice, event_id='wamid.reply'+str(index))), 'ANSWER_COMMITTED')
            if index < 3:
                self.assertEqual(self.send(), 'ACCEPTED_BY_META')  # next text
        self.assertTrue(self.store.snapshot().ready)
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.inbox'), [(4,)])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v6_test.bookings'), [(0,)])
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v6_test.offers'), [(0,)])

    def test_question_buttons_persist_the_same_sequence(self):
        self.first_question()
        packet = self.reply('2',button=True)
        self.assertEqual(self.receive(packet), 'ANSWER_COMMITTED')
        self.assertEqual(self.receive(packet), 'ANSWER_REPLAY')
        self.send()
        self.assertEqual(self.store.snapshot().answers, (('motive','limpeza_ficticia'),))

    def test_unknown_callback_is_not_retried_after_restart(self):
        def crashed(message):
            self.calls.append((message.stage, message.kind))
            raise TimeoutError()
        self.assertEqual(self.send(send=crashed), 'UNKNOWN_NO_RETRY')
        self.store = self.make_store()
        self.assertEqual(self.send(), 'ALREADY_ATTEMPTED_OR_DENIED')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.sql('SELECT state FROM nexus_v7_test.outbox'), [('ATTEMPTED',)])

    def test_unreviewed_media_never_claimed_or_sent(self):
        self.assertEqual(self.send(media=lambda message:False), 'MEDIA_NOT_VERIFIED')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sql('SELECT state FROM nexus_v7_test.outbox'), [('PREPARED',)])

    def test_concurrent_workers_only_one_calls_provider(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(message):
            entered.set()
            if not release.wait(2): raise RuntimeError()
            return self.wire(message)
        results = []
        worker = threading.Thread(target=lambda:results.append(self.send(send=blocked)))
        worker.start()
        self.assertTrue(entered.wait(2))
        second = threading.Thread(target=lambda:results.append(self.make_store().send_next(
            send=self.wire, media_permitted=lambda message:True)))
        second.start()
        release.set()
        worker.join(3)
        second.join(3)
        # Second worker may send the NEXT committed phase, but never same one.
        self.assertEqual(len(self.calls), len(set(self.calls)))
        self.assertEqual(self.calls.count(('welcome','image')), 1)

    def test_stop_and_revocation_prevent_further_effects(self):
        self.assertEqual(self.store.stop_once(), 'STOPPED')
        self.assertEqual(self.send(), 'WAITING_OR_HELD')
        self.assertEqual(self.calls, [])
        self.sql("UPDATE nexus_v6_test.runs SET consent_current=FALSE")
        self.assertEqual(self.send(), 'NOT_COMMITTED_OR_UNKNOWN')

    def test_failed_next_outbox_insert_rolls_back_inbox_and_answer(self):
        self.first_question()
        self.assertEqual(self.send(), 'ACCEPTED_BY_META')
        packet = self.reply()
        self.sql("CREATE OR REPLACE FUNCTION nexus_v7_test.reject_visit() RETURNS trigger "
                 "LANGUAGE plpgsql AS $$ BEGIN IF NEW.stage='visit' THEN "
                 "RAISE EXCEPTION 'injected rollback'; END IF; RETURN NEW; END $$")
        self.sql('CREATE TRIGGER reject_visit BEFORE INSERT ON nexus_v7_test.outbox '
                 'FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.reject_visit()')
        try:
            self.assertEqual(self.receive(packet), 'NOT_COMMITTED')
            self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.inbox'), [(0,)])
            self.assertEqual(self.store.snapshot().stage, 'motive')
        finally:
            self.sql('DROP TRIGGER reject_visit ON nexus_v7_test.outbox')
        self.assertEqual(self.receive(packet), 'ANSWER_COMMITTED')

    def test_old_prompt_cannot_answer_new_question(self):
        self.first_question()
        old_prompt = 'wamid.prompt'+str(self.store.snapshot().prompt_revision)
        self.send()
        self.assertEqual(self.receive(self.reply()), 'ANSWER_COMMITTED')
        self.send()
        self.assertEqual(self.receive(self.reply(event_id='wamid.stale', prompt_id=old_prompt)), 'NOT_COMMITTED')
        self.assertEqual(self.store.snapshot().stage, 'visit')

    def test_wsgi_ack_is_after_commit_and_replay_is_idempotent(self):
        self.first_question()
        raw, signature = self.reply()
        ingress = V7QuestionnaireIngress(store=self.store, app_secret=SECRET,
                                         phone_id='123456', sender=SENDER)
        app = V7QuestionnaireApplication(ingress_factory=lambda:ingress,
                                         host='v7.example.test', enabled=True)
        def invoke(signature_value=signature):
            statuses = []
            env = {'PATH_INFO':'/webhooks/whatsapp/v7','HTTP_HOST':'v7.example.test',
                   'wsgi.url_scheme':'https','REQUEST_METHOD':'POST',
                   'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
                   'HTTP_X_HUB_SIGNATURE_256':signature_value,'wsgi.input':io.BytesIO(raw)}
            body = app(env, lambda status, headers:statuses.append(status))
            return statuses[0], b''.join(body)
        self.assertEqual(invoke(), ('200 OK', b'EVENT_COMMITTED'))
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.inbox'), [(1,)])
        self.assertEqual(invoke(), ('200 OK', b'EVENT_COMMITTED'))
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.inbox'), [(1,)])
        self.assertNotEqual(invoke('sha256='+'0'*64)[0], '200 OK')

    def test_wsgi_disabled_never_constructs_ingress(self):
        constructed = []
        app = V7QuestionnaireApplication(ingress_factory=lambda:constructed.append(True),
                                         host='v7.example.test')
        statuses = []
        app({'PATH_INFO':'/webhooks/whatsapp/v7'}, lambda status, headers:statuses.append(status))
        self.assertEqual(statuses, ['503 Service Unavailable'])
        self.assertEqual(constructed, [])

    def test_v7_flow_only_issues_offer_after_complete_persisted_briefing(self):
        calls = []
        current = [None]
        callbacks = []
        def issue():
            self.assertTrue(self.store.snapshot().ready)
            calls.append('offer')
            current[0] = SimpleNamespace(state='OFFERED')
            return 'ISSUED'
        runtime = SimpleNamespace(config=SimpleNamespace(run_id=RUN,offer_ref='offer-v7'),
            binding={'clinic_id':CLINIC},sender_digest=DIGEST,
            pilot=SimpleNamespace(_menu_sender=SimpleNamespace(bind_confirmation_context=callbacks.append)),
            offers=SimpleNamespace(current=lambda ref:current[0],confirmed_for_receipt=lambda ref:None),
            issue_offer_once=issue,tick_once=lambda:calls.append('booking_tick') or 'BOOKING_TICK')
        wire = SimpleNamespace(send=self.wire,media_permitted=lambda message:True)
        flow = V7PrivateFlow(runtime=runtime,conversation=self.store,wire=wire)
        flow._menu_state = lambda kind:None
        for _ in range(5):
            self.assertEqual(flow.tick_once(),'ACCEPTED_BY_META')
        self.assertEqual(calls,[])
        for index, choice in enumerate(('1','1','2')):
            self.assertEqual(self.receive(self.reply(choice,event_id='wamid.flow'+str(index),button=True)),
                             'ANSWER_COMMITTED')
            if index<2:
                flow.tick_once();flow.tick_once()
        self.assertEqual(flow.tick_once(),'ACCEPTED_BY_META')  # lookup text
        self.assertEqual(flow.tick_once(),'ACCEPTED_BY_META')  # lookup audio
        self.assertEqual(calls,[])
        self.assertEqual(flow.tick_once(),'BOOKING_TICK')
        self.assertEqual(calls,['offer','booking_tick'])
        self.assertIn('Motivo: Avaliação',briefing(self.store.snapshot()))
        self.assertNotIn(('visit','audio'),self.calls[:5])
        current[0] = SimpleNamespace(state='CONFIRMED')
        before = list(calls)
        self.assertEqual(flow.tick_once(),'V7_SLOT_TEXT_MISSING_HOLD')
        self.assertEqual(calls,before)
        flow._menu_state = lambda kind:'ACCEPTED' if kind=='SLOT' else None
        self.assertEqual(flow.tick_once(),'ACCEPTED_BY_META')  # paired slot audio
        self.assertEqual(flow.tick_once(),'V7_SUMMARY_TEXT_MISSING_HOLD')
        self.assertEqual(calls,before)

    def test_auxiliary_audio_cannot_precede_paired_text_or_repeat_unknown(self):
        self.first_question()
        self.send()
        for index,choice in enumerate(('1','1','2')):
            self.receive(self.reply(choice,event_id='wamid.aux'+str(index),button=True))
            if index<2:
                self.send();self.send()
        self.assertTrue(self.store.snapshot().ready)
        before = len(self.calls)
        self.assertEqual(self.store.send_auxiliary('confirmed_audio',send=self.wire,
            media_permitted=lambda message:True,current_phase_authority=lambda:False),'DENIED')
        self.assertEqual(len(self.calls),before)
        def crashed(message):
            self.calls.append((message.stage,message.kind))
            raise TimeoutError()
        result = self.store.send_auxiliary('lookup_text',send=crashed,
            media_permitted=lambda message:True,current_phase_authority=lambda:True)
        self.assertEqual(result,'UNKNOWN_NO_RETRY')
        self.assertEqual(self.store.send_auxiliary('lookup_text',send=self.wire,
            media_permitted=lambda message:True,current_phase_authority=lambda:True),
            'ALREADY_ATTEMPTED_OR_DENIED')
        self.assertEqual(len(self.calls),before+1)

    def test_verification_get_does_not_construct_ingress(self):
        calls = []
        app = V7QuestionnaireApplication(ingress_factory=lambda:calls.append(True),
            host='v7.example.test',enabled=True,verify_token='v'*32)
        statuses = []
        body = app({'PATH_INFO':'/webhooks/whatsapp/v7','REQUEST_METHOD':'GET',
            'HTTP_HOST':'v7.example.test','wsgi.url_scheme':'https',
            'QUERY_STRING':'hub.mode=subscribe&hub.verify_token='+'v'*32+'&hub.challenge=challenge-text'},
            lambda status,headers:statuses.append(status))
        self.assertEqual((statuses,b''.join(body)),(['200 OK'],b'challenge-text'))
        self.assertEqual(calls,[])


if __name__ == '__main__':
    unittest.main()
