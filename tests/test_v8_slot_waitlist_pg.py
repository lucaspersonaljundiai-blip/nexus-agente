"""Signed multi-patient waitlist integration on real disposable PostgreSQL.

The remote Calendar and Meta APIs are simulated, not called.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
import time
from scripts.v6_independent_booking import Request
from scripts.v6_pg_ledger import V6PgStore
from scripts.v8_native_calendar_transport import NativeCalendarLock
from scripts.v8_slot_waitlist import SlotWaitlist
from scripts.v8_session_flow import offer_transition,instant
from tests import test_v8_multi_e2e_pg as base

A,B,C=base.A,base.B,'5511911110003'
SCOPE=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,professional_id='prof-1',unit_id='unit-1')


class SlotWaitlistPgTests(base.MultiPatientEndToEnd):
    @classmethod
    def setUpClass(cls):
        import psycopg
        with psycopg.connect(base.DSN,autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            conn.execute((Path(__file__).resolve().parents[1]/'migrations/v8_booking_changes.sql').read_text())

    def setUp(self):
        import psycopg
        with psycopg.connect(base.DSN,autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            conn.execute('TRUNCATE nexus_v6_test.runs CASCADE')
        super().setUp()

    def sid(self,who):
        return self.sess.latest_for_sender(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,
            sender_digest=base.sender_digest(digest_key=base.KEY,clinic_id=base.CLINIC,sender=who))

    def wait(self,who):
        self.say(who,'agendar');self.run_ticks()
        for choice in ('1','CONFIRM','1','CONFIRM','1','CONFIRM','1','CONFIRM','CONFIRM'):
            self.tap(who,choice=choice);self.run_ticks()
        self.assertEqual(self.phase(who),'NEEDS_OFFER')
        self.assertEqual(self.sess.snapshot(self.sid(who))['state']['access_status'],'NO_FREE_TEST_SLOTS')

    def new_consumer(self):
        lock=NativeCalendarLock(self.conn,enabled=True,authority=lambda:True)
        return SlotWaitlist(store=self.sess,calendar=self.calendar,binding=SCOPE,phone_id=base.PHONE,
            professional_sender=base.PRO,resource_lock=lock,clock=base.now,authority=lambda:True)

    def setup_cancelled(self):
        self.book_one(A)
        sid=self.sid(A)
        load=lambda session:base.load_booking_origin(self.sess,session,app_secret=base.SECRET,
            digest_key=base.KEY,now=base.now(),enabled=True)
        origin=load(sid)
        self.assertIsNotNone(origin)
        self.origin=origin
        self.slot=dict(slot_id=origin.slot_id,start=origin.starts_at.isoformat(),end=origin.ends_at.isoformat())
        at=base.now()
        with self.conn() as conn:
            conn.execute("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,"
                "fence_state,relay_enabled,consent_current,calendar_exclusive) VALUES(%s,%s,%s,%s,%s,%s,'CLOSED',false,true,true)",
                (origin.run_id,origin.clinic_id,origin.calendar_id,at-timedelta(minutes=5),at-timedelta(minutes=1),at))
            conn.execute("INSERT INTO nexus_v6_test.bookings(run_id,clinic_id,calendar_id,operation_ref,slot_id,state,event_id) "
                         "VALUES(%s,%s,%s,%s,%s,'CONFIRMED',%s)",
                (origin.run_id,origin.clinic_id,origin.calendar_id,origin.operation_ref,origin.slot_id,origin.event_id))
            conn.execute("INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,"
                "fence_state,relay_enabled,consent_current,calendar_exclusive) VALUES(%s,%s,%s,%s,%s,%s,'RUNNING',true,true,true)",
                ('nia-v6-audit-waitlist-other',origin.clinic_id,origin.calendar_id,at-timedelta(seconds=30),
                 at+timedelta(minutes=20),at+timedelta(minutes=21)))
        # Both other patients have independently completed their signed intake.
        with patch.object(self.calendar,'availability',side_effect=lambda candidates:dict(status='AVAILABLE',slots=[],checked_at=base.now().isoformat())):
            self.wait(B);self.wait(C)
        class Cal:
            def read_current(c,origin,current):
                w=base.WriteIntent(origin.clinic_id,origin.calendar_id,origin.professional_id,origin.unit_id,
                    origin.booking_id,origin.operation_ref,'create',origin.starts_at,origin.ends_at)
                return base.CalendarObservation(origin.origin_sha256,origin.calendar_id,origin.event_id,
                    current.etag if current else '"v1"',current.starts_at if current else origin.starts_at,
                    current.ends_at if current else origin.ends_at,base.now(),True,
                    current.provider_intent_sha256 if current else w.fingerprint)
            def availability(c,origin,current): return []
            def execute_change(c,origin,intent,*,admission):
                assert admission(intent)
                return base.ChangeOutcome('APPLIED',intent.event_id,operation_sha256=intent.intent_sha256,observed_at=base.now())
            def reconcile_change(c,origin,intent): raise AssertionError
        changes=base.PgBookingChangeStore(self.conn,current_authority=lambda:True,enabled=True,
            app_secret=base.SECRET,digest_key=base.KEY)
        coord=base.ChangeCoordinator(store=changes,origin_loader=load,
            policy=base.ChangePolicy(frozenset(),True,any_session=True),calendar=Cal(),
            app_secret=base.SECRET,digest_key=base.KEY,current_authority=lambda:True,enabled=True,clock=base.now)
        def packet(**kwargs):
            self.n+=1
            raw,sig=base.envelope(A,'wamid.waitlist.cancel%d'%self.n,**kwargs)
            event=base.change_inspect(raw,sig,app_secret=base.SECRET,digest_key=base.KEY,
                clinic_id=origin.clinic_id,phone_id=base.PHONE,sender=A,now=base.now())
            self.assertEqual(self.sess.enqueue_raw(sid,raw=raw,signature=sig,event_digest=event['event_digest'])['status'],'ENQUEUED')
            return raw,sig
        time.sleep(max(0,(origin.verified_at.replace(microsecond=0)+timedelta(seconds=1)-base.now()).total_seconds())+.03)
        op=coord.receive(sid,*packet(text='cancelar'),change_id='chg-waitlist')
        self.assertEqual(op['status'],'OPENED',op)
        plan=base.build_message(op['operation'],'cancel_review',base.KEY,A,presentation=base.fresh.presentation(base.now()))
        self.assertEqual(changes.plan_once(plan)['status'],'PLANNED')
        self.assertEqual(changes.claim_message(plan)['status'],'CLAIMED')
        self.assertEqual(changes.finish_message(plan,'ACCEPTED','wamid.waitlist.cancelprompt')['status'],'ACCEPTED')
        tok=next(a['token'] for a in plan.actions if a['action']=='CONFIRM')
        self.assertEqual(coord.receive(sid,*packet(token=tok,context='wamid.waitlist.cancelprompt'))['status'],'TRANSITIONED')
        self.assertEqual(coord.execute_ready('chg-waitlist'),{'status':'APPLIED'})
        self.calendar.taken.discard(origin.slot_id)

    def test_freed_slot_fifo_exclusive_offer_and_restart_never_double_notifies(self):
        self.setup_cancelled()
        gate=Barrier(2,timeout=15)
        def compete(_):
            consumer=self.new_consumer()
            gate.wait()
            return consumer.tick()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(compete,range(2))),[0,1])
        consumer=self.new_consumer()
        first=self.sess.snapshot(self.sid(B))
        self.assertEqual(first['phase'],'OFFERED')
        self.assertEqual(first['state']['waitlist_change_id'],'chg-waitlist')
        self.assertEqual(first['state']['options'],[self.slot])
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        self.assertTrue(consumer.permits(self.slot,session=first))
        self.assertFalse(consumer.permits(self.slot,session=self.sess.snapshot(self.sid(C))))
        self.assertFalse(consumer.permits(self.slot))  # native reschedule/general offers
        ledger=V6PgStore(self.conn,run_id='nia-v6-audit-waitlist-other',
                         clinic_id=base.CLINIC,calendar_id=base.CALENDAR)
        self.assertEqual(ledger.claim_once(Request('nia-v6-audit-waitlist-other',base.CLINIC,
            'waitlist-foreign-claim',self.origin.slot_id)),'CONFLICT')
        self.assertEqual(consumer.tick(),0)
        # Existing session coordinator plans and sends the ordinary two-click
        # offer; repeating the tick after a restart is deduplicated by outbox.
        before=self.transport.sent.count((B,'offer'))
        for _ in range(2):
            self.mw.factory(dict(kind='SESSION',id=self.sid(B))).tick()
        self.assertEqual(self.transport.sent.count((B,'offer')),before+1)
        self.assertNotIn((C,'offer'),self.transport.sent)
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers").fetchone(),(1,))
            conn.execute('SET ROLE nexus_v6_runtime')
            with self.assertRaises(Exception):
                conn.execute('SELECT * FROM nexus_v7_test.v8_slot_waitlist_offers')
            conn.rollback()
        print('V8_WAITLIST dispatchers=2 eligible=2 offers=1 sends=1 foreign_claim=blocked restart_replay=0')

    def test_expired_waitlist_hold_releases_but_never_reuses_notification_event(self):
        self.setup_cancelled()
        def short_offer(*args,**kwargs):
            transition=offer_transition(*args,**kwargs)
            transition['state']['offer_expires_at']=(base.now()+timedelta(seconds=3)).isoformat()
            return transition
        with patch('scripts.v8_slot_waitlist.offer_transition',side_effect=short_offer):
            self.assertEqual(self.new_consumer().tick(),1)
        deadline=instant(self.sess.snapshot(self.sid(B))['state']['offer_expires_at'])
        time.sleep(max(0,(deadline-base.now()).total_seconds())+.15)
        consumer=self.new_consumer()
        self.assertTrue(consumer.permits(self.slot))
        self.assertFalse(consumer.permits(self.slot,session=self.sess.snapshot(self.sid(B))))
        self.assertEqual(consumer.tick(),0)
        ledger=V6PgStore(self.conn,run_id='nia-v6-audit-waitlist-other',clinic_id=base.CLINIC,calendar_id=base.CALENDAR)
        self.assertEqual(ledger.claim_once(Request('nia-v6-audit-waitlist-other',base.CLINIC,
            'waitlist-expired-claim',self.origin.slot_id)),'CLAIMED')
        print('V8_WAITLIST expiry=released event_reuse=0')

    def test_clinician_priority_precedes_fifo_and_rejects_unverified_decisions(self):
        self.setup_cancelled()
        consumer=self.new_consumer()
        sb,sc=self.sid(B),self.sid(C)
        self.assertEqual(consumer._eligible('chg-waitlist'),[sb,sc])
        deadline=base.now()+timedelta(minutes=20)
        def rank(sid,level,ref,auth=lambda:True):
            return consumer.record_priority(sid,urgency_level=level,decision_ref=ref,
                expires_at=deadline,operator_authority=auth)
        with self.assertRaises(PermissionError):
            rank(sc,3,'a'*64,auth=lambda:False)
        with self.assertRaises(PermissionError):
            rank(sc,4,'a'*64)
        self.assertEqual(rank(sc,3,'a'*64),'RECORDED')
        self.assertEqual(rank(sc,3,'a'*64),'ALREADY_RECORDED')
        self.assertEqual(rank(sc,2,'a'*64),'CONFLICT')
        self.assertEqual(consumer._eligible('chg-waitlist'),[sc,sb])
        self.assertEqual(rank(sb,3,'b'*64),'RECORDED')
        self.assertEqual(consumer._eligible('chg-waitlist'),[sb,sc])
        self.assertEqual(rank(sb,1,'c'*64),'RECORDED')
        self.assertEqual(consumer._eligible('chg-waitlist'),[sc,sb])
        self.assertEqual(consumer.tick(),1)
        self.assertEqual(self.phase(C),'OFFERED')
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        with self.conn() as conn:
            conn.execute('SET ROLE nexus_v6_runtime')
            with self.assertRaises(Exception):
                conn.execute('SELECT * FROM nexus_v7_test.v8_waitlist_priority')
            conn.rollback()
        print('V8_WAITLIST_PRIORITY clinician=verified priority_before_fifo=1 equal_fifo=1 unauthorized=blocked')


    def test_signed_professional_command_prioritizes_only_target_and_is_idempotent(self):
        from scripts.v8_priority_command import apply_priority
        from scripts.v8_multi_unrouted import UnroutedDrain
        from scripts.v8_multi_ingress import V8MultiIngress
        from scripts.v8_session_store import V8SessionStore
        from scripts.v8_intake_store import V8IntakeStore
        self.setup_cancelled()
        with self.conn() as conn:
            self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            conn.execute('TRUNCATE nexus_v7_test.v8_multi_unrouted_inbox CASCADE')
        def restricted():
            conn=self.conn()
            conn.execute('SET ROLE nexus_v6_runtime')
            conn.commit()
            return conn
        receiver=V8MultiIngress(store=V8SessionStore(restricted,current_authority=lambda:True,enabled=True),
            intake_store=V8IntakeStore(restricted,current_authority=lambda:True,enabled=True),
            base_binding=dict(self.ing.base),app_secret=base.SECRET,digest_key=base.KEY)
        consumer=self.new_consumer()
        handle=lambda raw,sig:apply_priority(consumer,raw,sig,app_secret=base.SECRET,digest_key=base.KEY,
                                              clock=base.now,authority=lambda:True)
        drain=UnroutedDrain(store=self.sess,ingress=self.ing,clinic_id=base.CLINIC,phone_id=base.PHONE,
            app_secret=base.SECRET,digest_key=base.KEY,clock=base.now,priority_handler=handle)
        command='NEXUS PRIORIDADE '+self.sid(C)+' 3'
        forged=base.envelope(B,'wamid.priority.foreign',text=command)
        self.assertEqual(receiver.receive(*forged),'DENIED')
        self.assertEqual(handle(*forged),'DENIED')
        raw,sig=base.envelope(base.PRO,'wamid.priority.authorized',text=command)
        with self.assertRaises(PermissionError):
            receiver.receive(raw,'sha256='+'0'*64)
        self.assertEqual(receiver.receive(raw,sig),'ENQUEUED')
        self.assertEqual(receiver.receive(raw,sig),'ALREADY_ENQUEUED')
        self.assertEqual(drain.drain(),1)
        self.assertEqual(drain.drain(),0)
        self.assertEqual(handle(raw,sig),'ALREADY_RECORDED')
        self.assertEqual(consumer._eligible('chg-waitlist'),[self.sid(C),self.sid(B)])
        with self.conn() as conn:
            self.assertEqual(conn.execute('SELECT session_id,urgency_level FROM nexus_v7_test.v8_waitlist_priority').fetchall(),[(self.sid(C),3)])
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done WHERE outcome='ROUTED'").fetchone(),(1,))
        self.assertEqual(consumer.tick(),1)
        self.assertEqual(self.phase(C),'OFFERED')
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        print('V8_PRIORITY_COMMAND signed_professional=accepted foreign=denied replay=0 target_only=1')


    def test_waitlist_retries_calendar_read_failure_without_holding_cohort(self):
        from scripts.v8_message_review import MessageReview

        self.setup_cancelled()
        scope = dict(clinic_id=base.CLINIC, calendar_id=base.CALENDAR, phone_id=base.PHONE)
        consumer = self.new_consumer()
        consumer.review = MessageReview(self.sess, scope)
        with patch.object(self.calendar, 'availability', return_value={'status': 'UNAVAILABLE', 'slots': []}):
            self.assertEqual(consumer.tick(), 0)

        restarted = self.new_consumer()
        restarted.review = MessageReview(self.sess, scope)
        restarted.review.recover_orphans()
        self.assertFalse(restarted.review.blocked(dict(kind='SESSION', id=self.sid(B))))
        self.assertEqual(self.phase(B), 'NEEDS_OFFER')
        self.assertEqual(restarted.tick(), 1)
        self.assertEqual(restarted.tick(), 0)
        self.assertEqual(self.phase(B), 'OFFERED')
        self.assertEqual(self.phase(C), 'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute(
                "SELECT session_id FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'"
            ).fetchall(), [(self.sid(B),)])

    def test_waitlist_uncertain_commit_holds_patient_and_does_not_reoffer(self):
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        consumer=self.new_consumer()
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        consumer.review=MessageReview(self.sess,scope)
        sid=self.sid(B)
        original=self.sess.commit_transition
        def lost_ack(*args,**kwargs):
            outcome=original(*args,**kwargs)
            self.assertEqual(outcome['status'],'COMMITTED')
            return {'status':'COMMIT_UNKNOWN_NO_RETRY'}
        with patch.object(self.sess,'commit_transition',side_effect=lost_ack):
            self.assertEqual(consumer.tick(),0)
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s",(sid,)).fetchone(),(1,))
        restarted=self.new_consumer()
        restarted.review=MessageReview(self.sess,scope)
        restarted.review.recover_orphans()
        self.assertTrue(restarted.review.blocked(dict(kind='SESSION',id=sid)))
        self.assertEqual(restarted.tick(),0)
        self.assertEqual(self.phase(B),'OFFERED')
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone(),(1,))
            conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",(sid,))
        print('V8_WAITLIST_UNKNOWN committed_offer=1 replay=0 private_hold=1')


    def test_waitlist_uncertain_priority_freezes_ranked_cohort(self):
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        consumer=self.new_consumer()
        consumer.review=MessageReview(self.sess,scope)
        sb,sc=self.sid(B),self.sid(C)
        self.assertEqual(consumer._eligible('chg-waitlist'),[sb,sc])
        item=dict(kind='SESSION',id=sc)
        # An interrupted priority update for C may have promoted it to urgent.
        # No dispatch may assume the currently visible ranking is definitive.
        with consumer.review.serialized(item) as acquired:
            self.assertTrue(acquired)
            self.assertIsNotNone(consumer.review.begin(item))
        try:
            self.assertEqual(consumer.tick(),0)
            restarted=self.new_consumer()
            restarted.review=MessageReview(self.sess,scope)
            restarted.review.recover_orphans()
            self.assertTrue(restarted.review.blocked(item))
            self.assertEqual(restarted._eligible('chg-waitlist'),[sb,sc])
            self.assertEqual(restarted.tick(),0)
            self.assertEqual(self.phase(B),'NEEDS_OFFER')
            self.assertEqual(self.phase(C),'NEEDS_OFFER')
            with self.conn() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone(),(0,))
        finally:
            # Test-only resolution in the disposable database.
            with self.conn() as conn:
                conn.execute("DELETE FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s",(sc,))
                conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",(sc,))
        self.assertEqual(restarted.tick(),1)
        self.assertEqual(self.phase(B),'OFFERED')
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        print('V8_WAITLIST_UNCERTAIN_RANK no_bypass=1 restart_hold=1 resolved_fifo=1')


    def test_waitlist_reviewed_urgent_head_is_not_bypassed(self):
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        consumer=self.new_consumer()
        consumer.review=MessageReview(self.sess,scope)
        sb,sc=self.sid(B),self.sid(C)
        self.assertEqual(consumer.record_priority(sc,urgency_level=3,decision_ref='a'*64,
            expires_at=base.now()+timedelta(minutes=20),operator_authority=lambda:True),'RECORDED')
        self.assertEqual(consumer._eligible('chg-waitlist'),[sc,sb])
        item=dict(kind='SESSION',id=sc)
        with consumer.review.serialized(item) as acquired:
            self.assertTrue(acquired)
            self.assertIsNotNone(consumer.review.begin(item))
        try:
            consumer.review.recover_orphans()
            self.assertEqual(consumer.tick(),0)
            self.assertEqual(self.phase(B),'NEEDS_OFFER')
            self.assertEqual(self.phase(C),'NEEDS_OFFER')
            with self.conn() as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone(),(0,))
        finally:
            with self.conn() as conn:
                conn.execute("DELETE FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s",(sc,))
                conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",(sc,))
        self.assertEqual(consumer.tick(),1)
        self.assertEqual(self.phase(C),'OFFERED')
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        print('V8_WAITLIST_URGENT_REVIEW no_bypass=1 resolved_priority=1')

    def test_waitlist_pending_input_cannot_hide_uncertain_priority(self):
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        consumer=self.new_consumer()
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        consumer.review=MessageReview(self.sess,scope)
        sb,sc=self.sid(B),self.sid(C)
        self.assertEqual(consumer._eligible('chg-waitlist'),[sb,sc])
        self.say(C,'preciso de ajuda')
        self.assertEqual(consumer._eligible('chg-waitlist'),[sb])
        self.assertEqual(consumer._eligible('chg-waitlist',include_pending=True),[sb,sc])
        item=dict(kind='SESSION',id=sc)
        with consumer.review.serialized(item) as acquired:
            self.assertTrue(acquired)
            self.assertIsNotNone(consumer.review.begin(item))
        restarted=self.new_consumer()
        restarted.review=MessageReview(self.sess,scope)
        restarted.review.recover_orphans()
        self.assertTrue(restarted.review.blocked(item))
        before=list(self.transport.sent)
        self.assertEqual(restarted.tick(),0)
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        self.assertEqual(self.transport.sent,before)
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone(),(0,))
        print('V8_WAITLIST_COHORT unread=1 uncertain_priority=1 offers=0')


    def test_waitlist_uncertain_priority_beyond_original_twenty_limit(self):
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        extra=['551191112%04d' % index for index in range(1,20)]
        # Every candidate uses the actual signed intake path. Restrict only
        # the test worker's scheduler to the new attendance to avoid ticking
        # all previously completed patients on every intake step.
        original_lister=self.mw.lister
        with patch.object(self.calendar,'availability',side_effect=lambda candidates:
                dict(status='AVAILABLE',slots=[],checked_at=base.now().isoformat())):
            for who in extra:
                digest=base.sender_digest(digest_key=base.KEY,clinic_id=base.CLINIC,sender=who)
                def current_items():
                    ids={self.sid(who),self.intake.latest_for_sender(
                        clinic_id=base.CLINIC,calendar_id=base.CALENDAR,sender_digest=digest)}
                    return [item for item in original_lister() if item['id'] in ids]
                with patch.object(self.mw,'lister',side_effect=current_items):
                    self.wait(who)
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        consumer=self.new_consumer()
        consumer.review=MessageReview(self.sess,scope)
        cohort=consumer._eligible('chg-waitlist')
        self.assertEqual(len(cohort),21)
        self.assertEqual(cohort[0],self.sid(B))
        last=self.sid(extra[-1])
        self.assertEqual(cohort[20],last)
        item=dict(kind='SESSION',id=last)
        with consumer.review.serialized(item) as acquired:
            self.assertTrue(acquired)
            self.assertIsNotNone(consumer.review.begin(item))
        restarted=self.new_consumer()
        restarted.review=MessageReview(self.sess,scope)
        restarted.review.recover_orphans()
        self.assertTrue(restarted.review.blocked(item))
        before=list(self.transport.sent)
        self.assertEqual(restarted.tick(),0)
        self.assertEqual(self.transport.sent,before)
        for who in [B,C,*extra]:
            self.assertEqual(self.phase(who),'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone(),(0,))
            # Resolution is deliberately confined to this disposable fixture.
            conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",(last,))
        self.assertEqual(restarted.tick(),1)
        self.assertEqual(self.phase(B),'OFFERED')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT session_id FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchall(),[(self.sid(B),)])
        print('V8_WAITLIST_COHORT_21 last_review_blocks=1 offers_after_resolution=1')

    def test_waitlist_dispatch_priority_contention_real_locks(self):
        from threading import Event
        from scripts.v8_message_review import MessageReview
        self.setup_cancelled()
        scope=dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        ranker,dispatcher=self.new_consumer(),self.new_consumer()
        ranker.review=MessageReview(self.sess,scope)
        dispatcher.review=MessageReview(self.sess,scope)
        sb,sc=self.sid(B),self.sid(C)
        entered,release=Event(),Event()
        original=ranker.review.begin

        def pause_at_begin(item):
            # This point holds the real review, session, calendar and session-row locks.
            entered.set()
            if not release.wait(15):
                raise AssertionError('priority transaction did not resume')
            return original(item)

        def rank():
            return ranker.record_priority(sc,urgency_level=3,decision_ref='d'*64,
                expires_at=base.now()+timedelta(minutes=20),operator_authority=lambda:True)

        with patch.object(ranker.review,'begin',side_effect=pause_at_begin):
            with ThreadPoolExecutor(max_workers=2) as pool:
                pending=pool.submit(rank)
                try:
                    self.assertTrue(entered.wait(10))
                    competing=pool.submit(dispatcher.tick)
                    self.assertEqual(competing.result(timeout=5),0)
                    self.assertEqual(self.phase(B),'NEEDS_OFFER')
                    self.assertEqual(self.phase(C),'NEEDS_OFFER')
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=15),'RECORDED')

        self.assertEqual(dispatcher._eligible('chg-waitlist'),[sc,sb])
        self.assertEqual(dispatcher.tick(),1)
        self.assertEqual(self.phase(C),'OFFERED')
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT session_id FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchall(),[(sc,)])
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id IN (%s,%s)",(sb,sc)).fetchone(),(0,))
        print('V8_WAITLIST_LOCK_CONTENTION priority=recorded dispatch=nonblocking offers=1')


    def test_waitlist_real_sql_deadlock_holds_cohort_until_resolution(self):
        """Force a real lock cycle in the offer transaction with a disposable rival.

        The rival's inverse acquisition order is a fault fixture, not a claim
        that a second production path has been observed using that order.
        """
        from contextlib import closing
        import psycopg
        from scripts.v8_message_review import MessageReview
        from scripts.v8_session_store import V8SessionStore

        self.setup_cancelled()
        sb, sc = self.sid(B), self.sid(C)
        scope = dict(clinic_id=base.CLINIC,calendar_id=base.CALENDAR,phone_id=base.PHONE)
        store = V8SessionStore(lambda: psycopg.connect(base.DSN,
            application_name='v8-waitlist-deadlock-victim',
            options='-c deadlock_timeout=100ms -c lock_timeout=10s -c statement_timeout=15s'),
            current_authority=lambda:True, enabled=True)
        consumer = self.new_consumer()
        consumer.store = store
        consumer.review = MessageReview(store,scope)
        results = []
        original = store.commit_transition

        def observe(*args,**kwargs):
            outcome = original(*args,**kwargs)
            results.append(outcome)
            return outcome

        before = list(self.transport.sent)
        with closing(psycopg.connect(base.DSN,
                options='-c deadlock_timeout=5s -c lock_timeout=12s -c statement_timeout=15s')) as rival:
            self.assertEqual(rival.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            self.assertIsNotNone(rival.execute(
                "SELECT run_id FROM nexus_v6_test.bookings WHERE clinic_id=%s AND calendar_id=%s "
                "AND slot_id=%s AND released_at IS NOT NULL ORDER BY released_at DESC,run_id DESC LIMIT 1 FOR UPDATE",
                (base.CLINIC,base.CALENDAR,self.origin.slot_id)).fetchone())
            pid = rival.info.backend_pid
            with patch.object(store,'commit_transition',side_effect=observe):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(consumer.tick)
                    try:
                        with closing(psycopg.connect(base.DSN,autocommit=True)) as monitor:
                            deadline = time.monotonic()+8
                            while time.monotonic()<deadline:
                                if future.done():
                                    self.fail('offer ended before lock-cycle barrier')
                                waiting = monitor.execute(
                                    "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                                    "WHERE application_name='v8-waitlist-deadlock-victim' "
                                    "AND %s=ANY(pg_blocking_pids(pid)))",(pid,)).fetchone()
                                if waiting==(True,):
                                    break
                                time.sleep(.02)
                            else:
                                self.fail('offer did not wait for released booking row')
                        # Offer owns the session row and waits for rival's booking row.
                        # Rival requests that session row, so PostgreSQL detects 40P01.
                        self.assertEqual(rival.execute(
                            "SELECT session_id FROM nexus_v7_test.v8_session_sessions "
                            "WHERE session_id=%s FOR UPDATE",(sb,)).fetchone(),(sb,))
                    finally:
                        rival.rollback()
                    self.assertEqual(future.result(timeout=15),0)
        self.assertEqual(len(results),1)
        self.assertEqual(results[0],dict(status='NOT_COMMITTED',cause='DeadlockDetected_40P01'))
        self.assertEqual(self.transport.sent,before)
        restarted = self.new_consumer()
        restarted.review = MessageReview(self.sess,scope)
        self.assertTrue(restarted.review.blocked(dict(kind='SESSION',id=sb)))
        self.assertEqual(restarted.tick(),0)
        restarted.review.recover_orphans()
        self.assertEqual(restarted.tick(),0)
        self.assertEqual(self.phase(B),'NEEDS_OFFER')
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers "
                "WHERE change_id='chg-waitlist'").fetchone(),(0,))
            self.assertEqual(conn.execute("SELECT failure_code FROM nexus_v7_test.v8_attendance_review "
                "WHERE attendance_id=%s",(sb,)).fetchall(),[('INTERRUPTED_ATTEMPT',)])
            # Explicit resolution solely in the disposable test fixture.
            conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",(sb,))
        self.assertEqual(restarted.tick(),1)
        self.assertEqual(restarted.tick(),0)
        self.assertEqual(self.phase(B),'OFFERED')
        self.assertEqual(self.phase(C),'NEEDS_OFFER')
        with self.conn() as conn:
            self.assertEqual(conn.execute("SELECT session_id FROM nexus_v7_test.v8_slot_waitlist_offers "
                "WHERE change_id='chg-waitlist'").fetchall(),[(sb,)])
        print('V8_WAITLIST_REAL_40P01 victim_rollback=1 premature_offers=0 resolved_offers=1')
