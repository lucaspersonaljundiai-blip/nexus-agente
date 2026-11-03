import json,sqlite3,time
from contextlib import closing
from test_receipt_continuity import Tests as ReceiptFixture,fixture

class Tests(ReceiptFixture):
    def setUp(self):
        self.pause_after_create=self._testMethodName=='test_withdrawal_after_create_blocks_meta_but_does_not_cancel'
        self.pause_before_authority=not self.pause_after_create
        super().setUp()
    def message(self,body='PARAR',identity='wamid.withdraw.synthetic',kind='text'):
        data=json.loads(self.f.raw);m=data['entry'][0]['changes'][0]['value']['messages'][0]
        m.pop('interactive',None);m['id']=identity;m['type']=kind
        if kind=='text':m['text']={'body':body}
        elif kind=='interactive':m['interactive']={'type':'button_reply','button_reply':{'id':body}}
        return json.dumps(data,separators=(',',':')).encode()
    def consent(self):
        with closing(sqlite3.connect(self.f.f.f.path)) as db:return db.execute('SELECT consent_confirmed FROM nexus_family_pilot_contacts').fetchone()[0]
    def finish_without_send(self):
        self.release.set();until=time.monotonic()+2
        while time.monotonic()<until:
            with self.f.host._queue._lock:running=bool(self.f.host._queue._running)
            if not running:break
            time.sleep(.001)
        self.assertFalse(running);self.assertEqual(self.f.send_count,[])
        self.assertTrue(self.f.host._active.is_set());self.assertTrue(self.f.host.stop(timeout=2))
    def test_withdrawal_before_create_applies_and_blocks_google_and_meta(self):
        self.assertTrue(self.consent());self.assertEqual(self.receive(self.message())[0],'200 OK');self.assertFalse(self.consent())
        self.finish_without_send();self.assertEqual(self.f.f.calls.count('POST'),0)
    def test_withdrawal_replay_deduplicates_without_reply(self):
        raw=self.message();self.assertEqual(self.receive(raw)[0],'200 OK');self.assertEqual(self.receive(raw)[0],'200 OK')
        with closing(sqlite3.connect(self.f.f.f.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_pilot_audit WHERE outcome='opted_out'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_pilot_events WHERE reply_text<>''").fetchone()[0],0)
        self.finish_without_send();self.assertFalse(self.consent());self.assertEqual(self.f.f.calls.count('POST'),0)
    def test_withdrawal_after_create_blocks_meta_but_does_not_cancel(self):
        self.assertEqual(self.f.f.calls.count('POST'),1)
        self.assertEqual(self.receive(self.message())[0],'200 OK');self.assertFalse(self.consent())
        self.finish_without_send();self.assertEqual(self.f.f.calls.count('POST'),1)
        self.assertNotIn('DELETE',self.f.f.calls);self.assertNotIn('PATCH',self.f.f.calls)
    def test_reconsent_and_booking_commands_stay_queued(self):
        for body in ('ACEITO','AGENDA','RELATORIO','START'):
            self.assertEqual(self.receive(self.message(body,identity='wamid.other.'+body))[0],'503 Service Unavailable')
        self.assertTrue(self.consent())
    def test_bad_signature_and_mixed_withdrawal_do_not_revoke(self):
        self.assertEqual(self.receive(self.message(),valid=False)[0],'403 Forbidden')
        mixed=json.loads(self.message());mixed['entry'][0]['changes'][0]['value']['statuses']=[{'id':'wamid.mixed','recipient_id':fixture.PATIENT,'status':'read'}]
        self.assertNotEqual(self.receive(json.dumps(mixed).encode())[0],'200 OK');self.assertTrue(self.consent())
    def test_explicit_stop_button_uses_existing_normalization(self):
        self.assertEqual(self.receive(self.message('STOP',kind='interactive'))[0],'200 OK');self.assertFalse(self.consent())
        self.finish_without_send();self.assertEqual(self.f.f.calls.count('POST'),0)
