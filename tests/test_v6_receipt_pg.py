"""Real PG18 fixture ONLY on explicit localhost disposable CI database."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import unittest
from datetime import datetime, timedelta, timezone

try:
    import psycopg
except ImportError:
    psycopg = None

from scripts import v6_private_schema_installer as installer
from scripts.v6_pg_offer_store import V6PgOfferStore
from scripts.v6_pg_meta_outbox import V6PgMetaOutbox
from scripts.v6_private_meta_menu_sender import V6PrivateMenuSender
from scripts.v6_meta_test_transport import V6MetaTestTransport


@unittest.skipUnless(psycopg and os.getenv('V6_RECEIPT_DISPOSABLE') == 'YES',
                     'Disposable local PostgreSQL required')
class ReceiptPostgresTests(unittest.TestCase):
    def setUp(self):
        params = psycopg.conninfo.conninfo_to_dict(
            os.environ['V6_RECEIPT_TEST_DSN'])
        if any(params.get(k) != v for k,v in {
            'host':'localhost','port':'5432',
            'dbname':'nexus_whatsapp_inbox_teste',
            'user':'nexus_inbox_teste'}.items()):
            self.fail('Only disposable localhost fixture is permitted')
        self.connect = lambda: psycopg.connect(
            **params, autocommit=False, connect_timeout=5)
        self.runtime_params = {**params, 'user':'nexus_v6_runtime',
                               'password':'synthetic-receipt-ci-only'}
        self.runtime = lambda: psycopg.connect(
            **self.runtime_params, autocommit=False, connect_timeout=5)
        with self.connect() as c:
            c.execute('DROP SCHEMA IF EXISTS nexus_v6_test CASCADE')
            c.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles "
                "WHERE rolname='nexus_v6_runtime') THEN CREATE ROLE "
                "nexus_v6_runtime LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD "
                "'synthetic-receipt-ci-only'; END IF; END $$")
        schema, grants = installer.reviewed_sql_files()
        installer.install_atomically(self.connect,
            expected_database='nexus_whatsapp_inbox_teste',
            expected_owner='nexus_inbox_teste',
            schema=schema.decode(),grants=grants.decode())
        root=Path(__file__).resolve().parents[1]
        self.upgrade_sql=installer._transaction_body(
            (root/'migrations/v6_booking_receipt_phase.sql').read_text())
        self.run='nia-v6-receipt-pg'; self.clinic='receipt-ci'
        self.key=b'synthetic-receipt-digest-key-' + b'x'*32
        self.recipient='5511999999999'
        self.sender=hmac.new(self.key,('sender\0'+self.clinic+'\0'+
                            self.recipient).encode(),hashlib.sha256).hexdigest()

    def upgrade(self):
        with self.connect() as c:
            c.execute(self.upgrade_sql)

    def seed(self, *, booking=True):
        now=datetime.now(timezone.utc)
        start=(now+timedelta(hours=2)).replace(microsecond=0)
        with self.connect() as c:
            c.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,
                 authority_until,fence_state,relay_enabled,
                 consent_current,calendar_exclusive)
                VALUES (%s,%s,'receipt-ci@example.com',%s,%s,%s,
                        'RUNNING',TRUE,TRUE,TRUE)""",
                (self.run,self.clinic,now-timedelta(minutes=5),
                 now+timedelta(minutes=15),now+timedelta(minutes=30)))
            # The two clicks happened while valid. Google/readback finished
            # after offer expiry; that cannot erase the notification right.
            c.execute("""INSERT INTO nexus_v6_test.offers
                (run_id,clinic_id,sender_digest,offer_ref,expires_at,
                 options_json,state,selected_slot,selection_event_digest,
                 confirmation_event_digest)
                VALUES (%s,%s,%s,'offer-1',%s,%s::jsonb,'CONFIRMED',
                        'slot-1',%s,%s)""",
                (self.run,self.clinic,self.sender,now-timedelta(seconds=1),
                 json.dumps([['slot-1',start.isoformat()]]),'b'*64,'c'*64))
            identity='\0'.join((self.run,self.clinic,self.sender,'offer-1','slot-1'))
            operation='v6-'+hashlib.sha256(identity.encode()).hexdigest()
            if booking:
                c.execute("""INSERT INTO nexus_v6_test.bookings
                    (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id)
                    VALUES (%s,%s,'receipt-ci@example.com',%s,'slot-1',
                            'CONFIRMED','synthetic-confirmed-event')""",
                    (self.run,self.clinic,operation))

    def test_upgrade_atomic_and_replay_denied(self):
        self.upgrade()
        with self.assertRaises(psycopg.Error):
            self.upgrade()
        with self.connect() as c:
            definition=c.execute("SELECT pg_get_constraintdef(oid) FROM "
                "pg_constraint WHERE conrelid="
                "'nexus_v6_test.outbound_attempts'::regclass AND "
                "conname='outbound_attempts_menu_kind_check'").fetchone()[0]
            self.assertIn('RECEIPT',definition)
            self.assertEqual(c.execute("SELECT count(*) FROM pg_tables WHERE "
                "schemaname='nexus_v6_test'").fetchone(),(5,))

    def test_active_run_blocks_upgrade_without_changing_constraint(self):
        self.seed()
        with self.assertRaises(psycopg.Error):
            self.upgrade()
        with self.connect() as c:
            definition=c.execute("SELECT pg_get_constraintdef(oid) FROM "
                "pg_constraint WHERE conrelid="
                "'nexus_v6_test.outbound_attempts'::regclass AND "
                "conname='outbound_attempts_menu_kind_check'").fetchone()[0]
            self.assertNotIn('RECEIPT',definition)

    def make_sender(self, posts):
        offers=V6PgOfferStore(self.runtime,run_id=self.run,
            clinic_id=self.clinic,sender_digest=self.sender)
        outbox=V6PgMetaOutbox(self.runtime,run_id=self.run,
            clinic_id=self.clinic,sender_digest=self.sender,digest_key=self.key,
            private_send_authority=lambda *_:True,enabled=True)
        class Response:
            status=200
            def __enter__(self): return self
            def __exit__(self,*_): return False
            def read(self,_): return b'{"messages":[{"id":"wamid.CI.receipt"}]}'
        def send(request,**kwargs):
            posts.append(json.loads(request.data));return Response()
        meta=V6MetaTestTransport(access_token='synthetic-token-'+ 'x'*50,
            graph_version='v22.0',test_phone_number_id='123456789012345',
            allowed_recipient=self.recipient,opener=send,enabled=True)
        return V6PrivateMenuSender(offers=offers,outbox=outbox,meta=meta,
            digest_key=self.key,allowed_recipient=self.recipient,
            clock=lambda:datetime.now(timezone.utc),
            operator_authority=lambda *_:True,enabled=True), offers

    def test_expired_offer_can_notify_once_after_confirmed_receipt(self):
        self.upgrade();self.seed();posts=[]
        sender, offers=self.make_sender(posts)
        self.assertIsNone(offers.current('offer-1'))
        self.assertIsNotNone(offers.confirmed_for_receipt('offer-1'))
        self.assertEqual(sender.send_booking_receipt_once('offer-1'),'ACCEPTED_BY_META')
        self.assertEqual(sender.send_booking_receipt_once('offer-1'),'ALREADY_ATTEMPTED')
        self.assertEqual(len(posts),1)
        self.assertEqual(posts[0]['type'],'text')
        with self.runtime() as c:
            self.assertEqual(c.execute("SELECT menu_kind,state FROM "
                "nexus_v6_test.outbound_attempts").fetchone(),('RECEIPT','ACCEPTED'))

    def test_no_confirmed_booking_never_posts(self):
        self.upgrade();self.seed(booking=False);posts=[]
        sender,_=self.make_sender(posts)
        self.assertEqual(sender.send_booking_receipt_once('offer-1'),'DENIED')
        self.assertEqual(posts,[])


if __name__=='__main__':unittest.main()
