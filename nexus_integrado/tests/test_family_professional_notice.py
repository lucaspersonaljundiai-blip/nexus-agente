"""SQLite transactions and mocked provider: no real message or Calendar call."""
import sqlite3
import unittest
from unittest.mock import patch

import test_operator_whatsapp_send as sender_fixture
from nexus_adaptacao import family_professional_notice as notice
from nexus_adaptacao import operator_whatsapp_send as sender


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.f = sender_fixture.OperatorSenderTests('runTest')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.env = dict(self.f.env, NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED='1')
        self.args = dict(clinic_id=self.f.config['clinic'], operation_id='create-001',
                         source_event_digest='a'*64, contact_digest='b'*64,
                         current_authority=lambda: True)
        with sqlite3.connect(self.f.path) as db:
            db.executescript('''
                CREATE TABLE nexus_family_calendar_writes
                  (clinic_id TEXT,operation_id TEXT,state TEXT,event_id TEXT,etag TEXT,
                   source_event_digest TEXT,contact_digest TEXT,slot_id TEXT,booking_id TEXT);
                CREATE TABLE nexus_family_pilot_bookings
                  (clinic_id TEXT,slot_id TEXT,contact_digest TEXT,confirmation_event_digest TEXT);
                CREATE TABLE nexus_family_pilot_events
                  (clinic_id TEXT,event_digest TEXT,sender_digest TEXT);
            ''')
            db.execute('INSERT INTO nexus_family_calendar_writes VALUES(?,?,?,?,?,?,?,?,?)',
                       (self.args['clinic_id'],'create-001','applied','google-fixture','etag-fixture',
                        'a'*64,'b'*64,'slot','same-booking'))
            db.execute('INSERT INTO nexus_family_pilot_bookings VALUES(?,?,?,?)',
                       (self.args['clinic_id'],'slot','b'*64,'a'*64))
            db.execute('INSERT INTO nexus_family_pilot_events VALUES(?,?,?)',
                       (self.args['clinic_id'],'a'*64,'b'*64))

    def call(self, **overrides):
        return notice.notify_applied_booking(self.env, **(self.args | overrides))

    def test_default_off_and_separate_channel_disabled_no_io(self):
        for flag in ('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED','NEXUS_OPERATOR_WHATSAPP_ENABLED'):
            env=dict(self.env);env.pop(flag)
            with patch.object(sender,'_connect') as connect, patch.object(sender,'_post_once') as post:
                if flag=='NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED':
                    self.assertEqual(notice.notify_applied_booking(env,**self.args)['state'],'disabled')
                else:
                    with self.assertRaises(sender.SendError):notice.notify_applied_booking(env,**self.args)
                connect.assert_not_called();post.assert_not_called()

    def test_applied_same_operation_replay_one_send_and_correlated_receipt(self):
        with patch.object(sender,'_post_once',return_value=('accepted','wamid.fake001',None)) as post:
            first=self.call();second=self.call()
        self.assertEqual(post.call_count,1)
        self.assertEqual(first['request_id'],second['request_id'])
        self.assertEqual(second['external_attempts_this_call'],0)
        self.assertFalse(first['delivery_confirmed'])
        self.assertTrue(sender.record_verified_statuses(self.f.receipt(),self.args['clinic_id'],self.env))
        self.assertTrue(sender.status(self.f.config,first['request_id'])['delivery_confirmed'])
        self.assertEqual(post.call_args.args[1]['text'],notice.NOTICE_TEXT)
        self.assertNotIn('b'*64,post.call_args.args[1]['text'])

    def test_staged_unknown_rejected_and_missing_event_never_send(self):
        for state,event,etag in [('staged','event','etag'),('unknown','event','etag'),
                                  ('rejected','event','etag'),('applied',None,'etag'),
                                  ('applied','event',None)]:
            with sqlite3.connect(self.f.path) as db:
                db.execute('UPDATE nexus_family_calendar_writes SET state=?,event_id=?,etag=?',(state,event,etag))
            with patch.object(sender,'_post_once') as post:
                with self.assertRaises(sender.SendError):self.call()
                post.assert_not_called()

    def test_foreign_clinic_contact_source_and_operation_never_send(self):
        for overrides in ({'clinic_id':'other'}, {'contact_digest':'c'*64},
                          {'source_event_digest':'d'*64}, {'operation_id':'other-operation'}):
            with patch.object(sender,'_post_once') as post:
                with self.assertRaises(sender.SendError):self.call(**overrides)
                post.assert_not_called()

    def test_professional_destination_cannot_be_the_patient(self):
        import hmac,hashlib
        contact=hmac.new(self.f.config['key'],'\0'.join([
            'family_contact',self.args['clinic_id'],self.f.config['recipient']]).encode(),
            hashlib.sha256).hexdigest()
        with patch.object(sender,'_connect') as connect, patch.object(sender,'_post_once') as post:
            with self.assertRaises(sender.SendError) as error:self.call(contact_digest=contact)
            self.assertEqual(error.exception.code,'professional_must_differ_from_patient')
            connect.assert_not_called();post.assert_not_called()

    def test_uncommitted_or_missing_booking_link_blocks(self):
        with sqlite3.connect(self.f.path) as db:
            db.execute('DELETE FROM nexus_family_pilot_bookings')
        with patch.object(sender,'_post_once') as post:
            with self.assertRaises(sender.SendError):self.call()
            post.assert_not_called()

    def test_revocation_after_claim_blocks_without_resend(self):
        calls=[]
        def authority():
            calls.append(1)
            return len(calls)<3
        with patch.object(sender,'_post_once') as post:
            with self.assertRaises(sender.SendError):self.call(current_authority=authority)
            result=self.call()
            post.assert_not_called()
        self.assertEqual(result['state'],'attempted')
        self.assertEqual(result['external_attempts_this_call'],0)

    def test_unknown_provider_is_not_retried(self):
        with patch.object(sender,'_post_once',return_value=('unknown',None,None)) as post:
            first=self.call();again=self.call()
        self.assertEqual(post.call_count,1)
        self.assertEqual(first['state'],'unknown')
        self.assertEqual(again['external_attempts_this_call'],0)

    def test_two_operations_same_booking_get_distinct_claims(self):
        with patch.object(sender,'_post_once',return_value=('accepted','wamid.fake001',None)):
            first=self.call()
        with sqlite3.connect(self.f.path) as db:
            db.execute('UPDATE nexus_family_calendar_writes SET operation_id=?',('create-002',))
        with patch.object(sender,'_post_once',return_value=('accepted','wamid.fake002',None)) as post:
            second=self.call(operation_id='create-002')
        self.assertEqual(post.call_count,1)
        self.assertNotEqual(first['request_id'],second['request_id'])

    def test_changed_destination_conflicts_instead_of_sending(self):
        with patch.object(sender,'_post_once',return_value=('accepted','wamid.fake001',None)):
            self.call()
        self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO']='5511900000002'
        with patch.object(sender,'_post_once') as post:
            with self.assertRaises(sender.SendError) as error:self.call()
            self.assertEqual(error.exception.code,'request_id_conflict')
            post.assert_not_called()

    def test_concurrent_same_operation_one_attempt(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        gate=Barrier(2)
        def run():
            gate.wait()
            return self.call()
        with patch.object(sender,'_post_once',return_value=('accepted','wamid.fake001',None)) as post:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda _:run(),range(2)))
        self.assertEqual(post.call_count,1)
        self.assertEqual(sum(r['external_attempts_this_call'] for r in results),1)


if __name__=='__main__':unittest.main()
