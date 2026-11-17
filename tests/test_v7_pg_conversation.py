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

from scripts.v7_pg_conversation import V7PgConversation
from scripts.v7_questionnaire_wsgi import V7QuestionnaireIngress, V7QuestionnaireApplication

DSN = os.environ.get('NEXUS_V7_DISPOSABLE_TEST_DSN')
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
            conn.execute('GRANT USAGE ON SCHEMA nexus_v6_test TO nexus_v6_runtime')
            conn.execute('GRANT EXECUTE ON FUNCTION nexus_v6_test.locked_run_state(TEXT) TO nexus_v6_runtime')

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
        conn = self.psycopg.connect(DSN, autocommit=False,
                                  options='-c statement_timeout=5000 -c lock_timeout=2000')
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

    def reply(self, choice='1', *, event_id='wamid.reply1', prompt_id=None):
        state = self.store.snapshot()
        prompt_id = prompt_id or 'wamid.prompt'+str(state.prompt_revision)
        raw = json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
            {'field':'messages','value':{'messaging_product':'whatsapp',
             'metadata':{'phone_number_id':'123456'},'messages':[
                {'id':event_id,'from':SENDER,'type':'text','timestamp':str(int(time.time())),
                 'context':{'id':prompt_id},'text':{'body':choice}}]}}]}]}).encode()
        signature = 'sha256='+hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        return raw, signature

    def receive(self, packet):
        return self.store.receive(*packet, app_secret=SECRET, phone_id='123456', sender=SENDER)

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


if __name__ == '__main__':
    unittest.main()
