"""Native integration gates, canonical status and callback routing; no network."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.v8_native_runtime import NativeAuthority, build_native_workflows
from scripts.v8_native_receipts import NativeReceiptRouter
from scripts.v8_session_calendar import SessionCalendarAdapter
from scripts.v8_session_protocol import build_message, inspect_incoming
from scripts.v8_session_wsgi import V8SessionIngress
from tests.test_v8_session_briefing import origin_fixture
from tests.test_v8_session_protocol import booked_snapshot, KEY as PROTOCOL_KEY, RECIPIENT
from tests.test_v8_session_wsgi import BINDING, KEY, SECRET, NOW, FakeStore, packet, sign
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES


class NativeAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.origin = origin_fixture()
        self.now = self.origin.starts_at-timedelta(hours=1)
        o = self.origin
        self.binding = dict(session_id=o.session_id, clinic_id=o.clinic_id,
            calendar_id=o.calendar_id, sender=o.patient_sender, phone_id=o.phone_id)
        self.policy = SimpleNamespace(valid_until=self.now+timedelta(hours=4))
        self.credential = SimpleNamespace(expires_at=self.now+timedelta(hours=2),
            access_token='private-unit-fixture-token-32chars', granted_scopes=WRITE_SCOPES)
        self.provider = SimpleNamespace(binding={name:getattr(o,name) for name in
            ('clinic_id','calendar_id','professional_id','unit_id')},
            _read_access=Mock(return_value=(self.policy,self.credential)))
        self.env = {'NEXUS_V8_NATIVE_SCHEMA_READY':'YES',
            'NEXUS_V8_NATIVE_AUTHORITY_UNTIL':(self.now+timedelta(hours=1)).isoformat()}
        self.flags = NativeAuthority(self.env, binding=self.binding, provider=self.provider,
                                    clock=lambda:self.now, base_authority=lambda:True)
        self.intent = SimpleNamespace(session_id=o.session_id, origin_sha256=o.origin_sha256,
            intent_sha256='b'*64, kind='CANCEL', expires_at=self.now+timedelta(minutes=5))

    def test_read_access_alone_never_becomes_native_write_authority(self):
        self.provider._read_access.assert_not_called()
        self.assertIsNotNone(self.flags.read_access(self.origin))
        self.assertIsNone(self.flags.mutation_access(self.origin,self.intent))
        self.env['NEXUS_V8_BOOKING_CHANGES_ENABLED']='YES'
        self.assertIsNone(self.flags.mutation_access(self.origin,self.intent))
        self.env['NEXUS_V8_NATIVE_CANCEL_APPROVED']='YES'
        self.assertIsNotNone(self.flags.mutation_access(self.origin,self.intent))
        self.assertIsNone(self.flags.mutation_access(self.origin,
            SimpleNamespace(**{**vars(self.intent),'kind':'RESCHEDULE'})))

    def test_scope_credential_and_explicit_flag_revocation_are_rechecked(self):
        self.env.update(NEXUS_V8_BOOKING_CHANGES_ENABLED='YES', NEXUS_V8_NATIVE_CANCEL_APPROVED='YES')
        permit=self.flags.mutation_access(self.origin,self.intent)
        self.assertTrue(permit.current())
        self.env['NEXUS_V8_NATIVE_CANCEL_APPROVED']='NO'
        self.assertFalse(permit.current())
        self.assertTrue(self.flags.readable())
        self.assertIsNone(self.flags.read_access(replace(self.origin,calendar_id='foreign')))
        self.env['NEXUS_V8_NATIVE_CANCEL_APPROVED']='YES'
        self.provider._read_access.return_value=(SimpleNamespace(valid_until=self.policy.valid_until+timedelta(seconds=1)),self.credential)
        self.assertFalse(permit.current())

    def test_deadline_does_not_slide_and_does_not_disable_history_reads(self):
        self.env.update(NEXUS_V8_BOOKING_CHANGES_ENABLED='YES', NEXUS_V8_NATIVE_CANCEL_APPROVED='YES')
        permit=self.flags.mutation_access(self.origin,self.intent)
        self.now+=timedelta(minutes=6)
        self.assertFalse(permit.current())
        self.now+=timedelta(hours=2)
        self.assertFalse(self.flags.changes())
        self.assertTrue(self.flags.readable())

    def test_open_ended_mode_never_expires_but_keeps_every_other_gate(self):
        self.env.update(NEXUS_V8_NATIVE_AUTHORITY_UNTIL='SEM_PRAZO',
            NEXUS_V8_BOOKING_CHANGES_ENABLED='YES', NEXUS_V8_NATIVE_CANCEL_APPROVED='YES')
        self.assertIsNotNone(self.flags.mutation_access(self.origin,self.intent))
        self.now+=timedelta(days=10)
        self.assertTrue(self.flags.changes())
        self.assertIsNone(self.flags.mutation_access(replace(self.origin,calendar_id='foreign'),self.intent))
        self.env['NEXUS_V8_BOOKING_CHANGES_ENABLED']='NO'
        self.assertFalse(self.flags.changes())
        self.env['NEXUS_V8_NATIVE_AUTHORITY_UNTIL']='sem_prazo'
        self.assertIsNone(self.flags.deadline())

    def test_protected_session_cannot_enter_native_scope(self):
        self.env['NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON']='["v8s-solo-20261119-a"]'
        with self.assertRaises(ValueError):
            NativeAuthority(self.env,binding=self.binding,provider=self.provider)

    def test_off_assembly_does_not_construct_any_provider_store_or_worker(self):
        args={name:Mock(side_effect=AssertionError('No I/O')) for name in
            ('store','provider','calendar','image_authority','transport','connect','base_authority')}
        self.assertIsNone(build_native_workflows({},binding=self.binding,
            app_secret=SECRET,digest_key=KEY,**args))
        for item in args.values():item.assert_not_called()


class NativeStatusAndLockTests(unittest.TestCase):
    def notice(self, session):
        slot=session['state']['options'][0]
        return dict(version=1,origin_sha256='a'*64,booking_revision=1,state='CANCELLED',
            starts_at=slot['start'],ends_at=(datetime.fromisoformat(slot['start'])+timedelta(minutes=30)).isoformat(),
            state_sha256='b'*64)

    def test_status_uses_projection_but_original_confirmation_identity_is_preserved(self):
        session=booked_snapshot()
        original=build_message(session,'confirmed',PROTOCOL_KEY,RECIPIENT)
        session['state']['status_event_digest']='c'*64
        session['state']['native_booking_notice']=self.notice(session)
        current=build_message(session,'status',PROTOCOL_KEY,RECIPIENT)
        self.assertIn('Agendamento cancelado',json.dumps(current,ensure_ascii=False))
        self.assertEqual(build_message(session,'confirmed',PROTOCOL_KEY,RECIPIENT),original)
        session['state']['native_booking_notice']['state']='PENDING_CHANGE'
        pending=build_message(session,'status',PROTOCOL_KEY,RECIPIENT)
        self.assertIn('em verificação',json.dumps(pending,ensure_ascii=False))
        self.assertNotEqual(current['message_key'],pending['message_key'])

    def test_unverified_notice_never_falls_back_to_original_confirmed_status(self):
        session=booked_snapshot();notice=self.notice(session)
        for changes in ({'booking_revision':True},{'state':'forged'},{'origin_sha256':'invalid'},
                        {'state':'CANCELLED','booking_revision':0}):
            session['state']['native_booking_notice']={**notice,**changes}
            with self.subTest(changes=changes),self.assertRaises(PermissionError):
                build_message(session,'status',PROTOCOL_KEY,RECIPIENT)

    def test_create_contention_happens_before_any_epoch_claim_or_provider_request(self):
        calls=[]
        @contextmanager
        def lock(binding):
            calls.append(binding);yield False
        provider,store=Mock(),Mock()
        adapter=SessionCalendarAdapter(provider=provider,store=store,session_authority=lambda *_:True,
            resource_lock=lock,enabled=True)
        binding={k:'test-'+k for k in ('clinic_id','calendar_id','professional_id','unit_id')}
        self.assertEqual(adapter.book(binding),{'status':'WAIT_RESOURCE_LOCK'})
        self.assertEqual(calls,[binding]);self.assertEqual(provider.mock_calls,[]);self.assertEqual(store.mock_calls,[])


class ReadConnection:
    def __init__(self,rows):self.rows=iter(rows);self.queries=[];self.rollbacks=0;self.closed=False
    def cursor(self):return self
    def __enter__(self):return self
    def __exit__(self,*_):return False
    def execute(self,query,params=None):self.queries.append((query,params))
    def fetchall(self):return next(self.rows)
    def rollback(self):self.rollbacks+=1
    def close(self):self.closed=True


class NativeReceiptTests(unittest.TestCase):
    def event(self):
        raw=json.dumps(packet(status='delivered')).encode()
        return raw,inspect_incoming(raw,sign(raw),app_secret=SECRET,digest_key=KEY,
            clinic_id=BINDING['clinic_id'],phone_id=BINDING['phone_id'],sender=BINDING['sender'],now=NOW)

    def router(self,conn,enabled=True):
        return NativeReceiptRouter(lambda:conn,binding=BINDING,digest_key=KEY,
            enabled=enabled,authority=lambda:True)

    def test_briefing_digest_matches_store_and_no_new_write_occurs(self):
        from scripts.v8_session_briefing_store import PgSessionBriefingStore
        conn=ReadConnection([[],[(BINDING['session_id'],)]])
        router=self.router(conn);_,event=self.event()
        self.assertEqual(router.receipt_route(event),{'kind':'SESSION','id':BINDING['session_id']})
        store=PgSessionBriefingStore(clinic_id=BINDING['clinic_id'],professional_sender=BINDING['sender'],
            phone_id=BINDING['phone_id'],digest_key=KEY)
        self.assertEqual(conn.queries[-1][1][-1],store._provider_digest(event['provider_event_id']))
        self.assertTrue(all(q.startswith(('SET TRANSACTION','SELECT')) for q,_ in conn.queries))
        self.assertEqual(conn.rollbacks,1);self.assertTrue(conn.closed)

    def test_no_known_receipt_is_not_acknowledged_and_ambiguous_owner_is_denied(self):
        _,event=self.event()
        self.assertIsNone(self.router(ReadConnection([[],[]])).receipt_route(event))
        with self.assertRaises(PermissionError):
            self.router(ReadConnection([[('session-a',)],[('session-a',)]])).receipt_route(event)

    def test_disabled_reader_and_foreign_signed_scope_do_no_db_reads(self):
        conn=ReadConnection([]);_,event=self.event()
        self.assertIsNone(self.router(conn,False).receipt_route(event))
        event['sender_digest']='0'*64
        with self.assertRaises(PermissionError):self.router(conn).receipt_route(event)
        self.assertEqual(conn.queries,[])

    def test_ingress_appends_exact_native_receipt_only_after_single_route(self):
        store=FakeStore([]);raw,event=self.event()
        router=Mock();router.receipt_route.return_value={'kind':'SESSION','id':BINDING['session_id']}
        ingress=V8SessionIngress(store=store,binding=BINDING,app_secret=SECRET,digest_key=KEY,
            clock=lambda:NOW,native_receipts=router)
        self.assertEqual(ingress.receive(raw,sign(raw)),'ENQUEUED')
        self.assertEqual(store.queued[0][1]['raw'],raw)
        router.receipt_route.return_value=None
        self.assertEqual(ingress.receive(raw,sign(raw)),'NOT_COMMITTED')
        self.assertEqual(len(store.queued),1)
        router.reset_mock()
        with self.assertRaises(PermissionError):ingress.receive(raw,'sha256='+'0'*64)
        router.receipt_route.assert_not_called()


if __name__=='__main__':unittest.main()
