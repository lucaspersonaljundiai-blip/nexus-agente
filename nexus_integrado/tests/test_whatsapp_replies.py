"""Security and concurrency tests for signed WhatsApp button reply fixtures."""
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.whatsapp_replies import WhatsAppReplySandbox
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox
from test_cascade import NOW, original

KEY=b'only-demo-very-long-whatsapp-fixture-key-123'
PHONE='11223344556677'
SENDER='mock.sender.fixture-01'
INBOUND='mock.inbound.'+'a'*32


def receive_in_process(path, raw, sig):
    adapter=WhatsAppReplySandbox(path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
    return adapter.receive_button_fixture(raw,sig,now=NOW)['status']


class WhatsAppRepliesTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'agenda.sqlite'
        engine=CascadeEngine(DurableAgenda.create(self.path,'clinic-a',original()),
                             refresh=lambda _:None,hold_uncertain_delivery=True)
        engine.cancel('ba',now=NOW)
        self.lease=engine.claim_outbox(now=NOW)[0]
        self.bridge=WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        self.outbound=self.bridge.mock_handoff(offer_id=self.lease.offer_id,
                claim_token=self.lease.claim_token,now=NOW)['mock_message_id']
        self.adapter=WhatsAppReplySandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        self.adapter.bind_sender(self.lease.offer_id,SENDER,now=NOW)
        self.slot=self.lease.option_ids[0]

    def signed(self, inbound=INBOUND,slot=None,sender=SENDER, at=NOW):
        return self.adapter.signed_button_fixture(offer_id=self.lease.offer_id,
                slot_id=slot or self.slot,sender=sender,inbound_id=inbound,
                timestamp=int(at.timestamp()))

    def receive(self, raw=None, sig=None, **kwargs):
        if raw is None:
            raw,sig=self.signed(**kwargs)
        return self.adapter.receive_button_fixture(raw,sig,now=NOW)

    def sign(self,doc):
        raw=json.dumps(doc,separators=(',',':'),sort_keys=True).encode()
        sig='sha256='+hmac.new(KEY,raw,hashlib.sha256).hexdigest()
        return raw,sig

    def tamper(self,fn,raw=None,sig=None):
        if raw is None:
            raw,sig=self.signed()
        document=json.loads(raw)
        fn(document)
        return self.sign(document)

    def db_count(self):
        with sqlite3.connect(self.path) as con:
            return con.execute('SELECT count(*) FROM whatsapp_mock_selections').fetchone()[0]

    def test_valid_click_only_stages_selection_not_appointment(self):
        before=DurableAgenda.open(self.path,'clinic-a').bookings['bb']
        result=self.receive()
        self.assertEqual(result['status'],'awaiting_explicit_confirmation')
        self.assertEqual(result['selected_slot_id'],self.slot)
        self.assertTrue(result['needs_revalidation'])
        self.assertEqual((result['bookings_confirmed'],result['messages_sent']),(0,0))
        self.assertEqual(DurableAgenda.open(self.path,'clinic-a').bookings['bb'],before)
        self.assertEqual(self.db_count(),1)

    def test_receipt_is_idempotent_across_restart(self):
        raw,sig=self.signed()
        self.receive(raw,sig)
        reopened=WhatsAppReplySandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        second=reopened.receive_button_fixture(raw,sig,now=NOW)
        self.assertEqual(second['status'],'recorded_previously')
        self.assertEqual(self.db_count(),1)

    def test_signature_missing_and_altered(self):
        raw,sig=self.signed()
        for invalid in ('',sig.replace('sha256=','sha1='),sig[:-1]+('0' if sig[-1]!='0' else '1')):
            with self.subTest(invalid=invalid),self.assertRaises(PermissionError):
                self.receive(raw,invalid)
        with self.assertRaises(PermissionError):
            self.receive(raw+b' ',sig)
        self.assertEqual(self.db_count(),0)

    def test_validly_signed_duplicate_reply_fields_cannot_select(self):
        raw,_=self.signed()
        candidates=[
            (b'"type":"interactive"',b'"type":"text","type":"interactive"'),
            (b'"phone_number_id":"'+PHONE.encode()+b'"',
             b'"phone_number_id":"999999999999","phone_number_id":"'+PHONE.encode()+b'"'),
            (b'"id":"'+INBOUND.encode()+b'"',
             b'"id":"mock.inbound.'+b'0'*32+b'","id":"'+INBOUND.encode()+b'"'),
        ]
        for before,after in candidates:
            with self.subTest(field=before):
                self.assertIn(before,raw)
                changed=raw.replace(before,after,1)
                sig='sha256='+hmac.new(KEY,changed,hashlib.sha256).hexdigest()
                with self.assertRaises(ValueError):
                    self.receive(changed,sig)
                self.assertEqual(self.db_count(),0)

    def test_nested_duplicate_interactive_reply_key_is_rejected(self):
        raw,_=self.signed()
        before=b'"button_reply":{'
        self.assertIn(before,raw)
        changed=raw.replace(before,b'"button_reply":{},"button_reply":{',1)
        sig='sha256='+hmac.new(KEY,changed,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.receive(changed,sig)
        self.assertEqual(self.db_count(),0)

    def test_wrong_sender_rejected_without_data_change(self):
        raw,sig=self.signed(sender='mock.sender.attacker')
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_raw_phone_numbers_not_accepted_even_signed(self):
        raw,sig=self.signed()
        raw,sig=self.tamper(lambda x:x['entry'][0]['changes'][0]['value']['messages'][0].update({'from':'5511999990000'}),raw,sig)
        with self.assertRaises(ValueError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_second_click_same_offer_rejected_without_overwrite(self):
        self.receive()
        raw,sig=self.signed(inbound='mock.inbound.'+'b'*32)
        with self.assertRaises(ValueError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),1)

    def test_inbound_id_collision_detected(self):
        self.receive()
        raw,sig=self.signed(sender='mock.sender.other')
        with self.assertRaises(ValueError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),1)

    def test_option_different_from_signed_outbound_rejected(self):
        raw,sig=self.tamper(lambda x:x['entry'][0]['changes'][0]['value']['messages'][0]
             ['interactive']['button_reply'].update({'id':'mock.option.'+'1'*32}))
        with self.assertRaises(ValueError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_wrong_context_rejected(self):
        raw,sig=self.tamper(lambda x:x['entry'][0]['changes'][0]['value']['messages'][0]
             ['context'].update({'id':'mock.wamid.'+'f'*32}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_wrong_channel_rejected(self):
        raw,sig=self.tamper(lambda x:x['entry'][0]['changes'][0]['value']
             ['metadata'].update({'phone_number_id':'9988776655'}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_status_callbacks_and_free_text_not_accepted_here(self):
        raw,sig=self.signed()
        for updater in (
           lambda x:x['entry'][0]['changes'][0]['value'].update({'statuses':[]}),
           lambda x:x['entry'][0]['changes'][0]['value']['messages'][0].update({'type':'text'}),
           lambda x:x['entry'][0]['changes'][0]['value'].update({'messages':[]}),
           lambda x:x['entry'][0]['changes'][0]['value'].update({'contacts':[{'id':'fake'}]}),
        ):
            with self.subTest(updater=str(updater)),self.assertRaises(ValueError):
                self.receive(*self.tamper(updater,raw,sig))
        self.assertEqual(self.db_count(),0)

    def test_expired_offer_not_accepted(self):
        raw,sig=self.signed()
        with self.assertRaises(ValueError):
            self.adapter.receive_button_fixture(raw,sig,now=NOW+timedelta(minutes=21))
        self.assertEqual(self.db_count(),0)

    def test_revoked_consent_rejected(self):
        agenda=DurableAgenda.open(self.path,'clinic-a')
        with agenda.lock:
            patient=agenda.patients[self.lease.patient_token]
            agenda.patients[self.lease.patient_token]=replace(patient,contact_authorized=False)
        with self.assertRaises(ValueError):
            self.receive()
        self.assertEqual(self.db_count(),0)

    def test_pause_is_respected(self):
        OperationalSafety(self.path,'clinic-a').pause(reason='manual_pause',now=NOW)
        with self.assertRaises(OperationsPaused):
            self.receive()
        self.assertEqual(self.db_count(),0)

    def test_changed_booking_invalidates_old_menu(self):
        agenda=DurableAgenda.open(self.path,'clinic-a')
        with agenda.lock:
            agenda.bookings['bb']=replace(agenda.bookings['bb'],slot_id='d4')
        self.assertEqual(self.receive()['status'],'stale')
        self.assertEqual(DurableAgenda.open(self.path,'clinic-a').offers[self.lease.offer_id].status,'stale')
        self.assertEqual(self.db_count(),0)

    def test_option_changed_invalidates_old_menu(self):
        agenda=DurableAgenda.open(self.path,'clinic-a')
        with agenda.lock:
            s=agenda.slots[self.slot]
            agenda.slots[self.slot]=replace(s,unit_id='different')
        self.assertEqual(self.receive()['status'],'stale')
        self.assertEqual(self.db_count(),0)

    def test_external_calendar_blocker_invalidates_button(self):
        agenda=DurableAgenda.open(self.path,'clinic-a')
        with agenda.lock:
            slot=agenda.slots[self.slot]
            service=agenda.services[slot.service_id]
            from nexus_adaptacao.rules import Appointment
            agenda.external_blockers['fake-external']=Appointment(
                'fake-external','fake-person',slot.professional_id,slot.unit_id,
                slot.start,slot.start+timedelta(minutes=service.duration_minutes))
        self.assertEqual(self.receive()['status'],'stale')
        self.assertEqual(self.db_count(),0)

    def test_two_distinct_clicks_race_first_wins(self):
        one=self.signed(inbound='mock.inbound.'+'1'*32)
        two=self.signed(inbound='mock.inbound.'+'2'*32)
        def attempt(raw,sig):
            try:
                return self.receive(raw,sig)['status']
            except ValueError:
                return 'rejected'
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(attempt,*x) for x in (one,two)]
            self.assertCountEqual([f.result(timeout=15) for f in futures],
                                  ['awaiting_explicit_confirmation','rejected'])
        self.assertEqual(self.db_count(),1)

    def test_old_timestamp_fails_before_write(self):
        raw,sig=self.signed(at=NOW-timedelta(days=5))
        with self.assertRaises(ValueError):
            self.receive(raw,sig)
        self.assertEqual(self.db_count(),0)

    def test_double_binding_different_sender_refused(self):
        self.assertTrue(self.adapter.bind_sender(self.lease.offer_id,SENDER,now=NOW)['already_bound'])
        with self.assertRaises(PermissionError):
            self.adapter.bind_sender(self.lease.offer_id,'mock.sender.someone-else',now=NOW)

    def test_recipient_binding_requires_sent_fixture(self):
        other=WhatsAppReplySandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        with self.assertRaises(ValueError):
            other.bind_sender('nonexistent','mock.sender.any',now=NOW)

    def test_multi_clinic_even_same_fake_offer_and_sender_isolated(self):
        DurableAgenda.create(self.path,'clinic-b',original())
        other=WhatsAppReplySandbox(self.path,'clinic-b',phone_number_id='998877665544',app_secret=KEY)
        # Note: adapter creation requires a provisioned clinic; check using a fresh instance.
        with self.assertRaises((PermissionError,ValueError,LookupError)):
            other.receive_button_fixture(*self.signed(),now=NOW)

    def test_two_threads_same_click_single_record(self):
        raw,sig=self.signed()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.receive,raw,sig) for _ in range(2)]
            states=[x.result(timeout=15)['status'] for x in futures]
        self.assertCountEqual(states,['awaiting_explicit_confirmation','recorded_previously'])
        self.assertEqual(self.db_count(),1)

    def test_two_processes_single_click(self):
        raw,sig=self.signed()
        with ProcessPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(receive_in_process,str(self.path),raw,sig) for _ in range(2)]
            states=[x.result(timeout=15) for x in futures]
        self.assertCountEqual(states,['awaiting_explicit_confirmation','recorded_previously'])
        self.assertEqual(self.db_count(),1)

    def test_replay_collision_on_same_id_different_sender_does_not_rebind(self):
        raw,sig=self.signed()
        self.receive(raw,sig)
        raw2,sig2=self.signed(sender='mock.sender.fixture-02')
        with self.assertRaises(ValueError):
            self.receive(raw2,sig2)
        self.assertEqual(self.db_count(),1)

    def test_sandbox_not_consumed_by_status_adapter(self):
        raw,sig=self.signed()
        with self.assertRaises(ValueError):
            self.bridge.receive_status_fixture(raw,sig,now=NOW)
        self.assertEqual(self.db_count(),0)


if __name__=='__main__':
    unittest.main()
