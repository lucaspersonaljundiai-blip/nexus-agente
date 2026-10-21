"""Two signed mock clicks, one protected mock booking, never real dispatch."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
from datetime import timedelta
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.booking_bridge import BookingBridge, BridgeInterruption, BridgeRejected
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.whatsapp_confirmation import WhatsAppConfirmationSandbox
from nexus_adaptacao.whatsapp_replies import WhatsAppReplySandbox
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox
from test_booking_bridge import fixture, NOW

KEY=b'only-demo-confirm-key-used-for-local-tests-0123456789'
PHONE='11223344556677'
SENDER='mock.sender.confirm-fixture'
SELECT_ID='mock.inbound.'+'a'*32
CONFIRM_ID='mock.inbound.'+'b'*32


class ConfirmSandboxTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.path=root/'agenda.sqlite'
        self.saga_path=root/'saga.sqlite'
        self.provider_path=root/'mock.sqlite'
        self.agenda=DurableAgenda.create(self.path,'clinic-a',fixture())
        self.engine=CascadeEngine(self.agenda,refresh=lambda now:None,
                                  hold_uncertain_delivery=True)
        with self.agenda.lock:
            self.engine._enqueue('slot10','test:vacancy',now=NOW,depth=0)
        result=self.engine.tick(now=NOW)
        self.assertEqual(len(result.newly_prepared),1)
        self.lease=self.engine.claim_outbox(now=NOW)[0]
        self.offer_id=self.lease.offer_id
        self.slot=self.lease.option_ids[0]
        self.whatsapp=WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,
                                      app_secret=KEY)
        self.whatsapp.mock_handoff(offer_id=self.offer_id,claim_token=self.lease.claim_token,
                                   now=NOW)
        self.reply=WhatsAppReplySandbox(self.path,'clinic-a',phone_number_id=PHONE,
                                        app_secret=KEY)
        self.reply.bind_sender(self.offer_id,SENDER,now=NOW)
        self.provider=SQLiteMockCalendar(self.provider_path)
        self.bridge=BookingBridge(self.path,'clinic-a',CalendarSaga(self.saga_path,self.provider))
        self.confirm=WhatsAppConfirmationSandbox(self.path,'clinic-a',phone_number_id=PHONE,
                                                 app_secret=KEY,bridge=self.bridge)

    def select(self):
        raw,sig=self.reply.signed_button_fixture(offer_id=self.offer_id,slot_id=self.slot,
                    sender=SENDER,inbound_id=SELECT_ID,timestamp=int(NOW.timestamp()))
        return self.reply.receive_button_fixture(raw,sig,now=NOW)

    def prepare(self):
        self.select()
        return self.confirm.prepare_prompt(self.offer_id,now=NOW)

    def signed(self, *, sender=SENDER, inbound=CONFIRM_ID, at=NOW):
        return self.confirm.signed_confirmation_fixture(offer_id=self.offer_id,sender=sender,
                   inbound_id=inbound,timestamp=int(at.timestamp()))

    def receive(self, *signed, now=NOW, interrupt_at=None):
        if not signed:
            signed=self.signed()
        return self.confirm.receive_confirmation_fixture(*signed,now=now,interrupt_at=interrupt_at)

    def corrupt_signed(self, updater, *, sender=SENDER, inbound=CONFIRM_ID):
        raw,_=self.signed(sender=sender,inbound=inbound)
        doc=json.loads(raw)
        updater(doc['entry'][0]['changes'][0]['value']['messages'][0],doc)
        raw=json.dumps(doc,separators=(',',':'),sort_keys=True).encode()
        return raw,'sha256='+hmac.new(KEY,raw,hashlib.sha256).hexdigest()

    def intent_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute('SELECT count(*) FROM whatsapp_mock_confirmation_intents').fetchone()[0]

    def test_selection_alone_creates_no_booking(self):
        self.select()
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.bridge.summary(),{})
        self.assertEqual(self.bridge.summary(),{})

    def test_prompt_is_local_only_and_needs_selection(self):
        with self.assertRaises(ValueError):
            self.confirm.prepare_prompt(self.offer_id,now=NOW)
        self.assertEqual(self.prepare()['messages_sent'],0)
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.confirm.prepare_prompt(self.offer_id,now=NOW)['status'],
                         'mock_confirmation_prompt_prepared')

    def test_second_click_triggers_protected_booking_once(self):
        self.prepare()
        result=self.receive()
        self.assertEqual(result['status'],'confirmed')
        self.assertTrue(result['confirmed_in_mock'])
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(self.agenda.active_count(),1)
        self.assertEqual(self.bridge.summary(),{'confirmed':1})
        self.assertEqual(self.intent_count(),1)
        replay=self.receive()
        self.assertEqual(result,replay)
        self.assertEqual(self.agenda.active_count(),1)

    def test_second_click_without_prompt_is_invalid(self):
        self.select()
        with self.assertRaises(LookupError):
            self.signed()
        self.assertEqual(self.agenda.active_count(),0)

    def test_signed_duplicate_confirmation_fields_fail_before_booking(self):
        self.prepare()
        raw,_=self.signed()
        edits=[
            (b'"type":"interactive"',b'"type":"text","type":"interactive"'),
            (b'"phone_number_id":"'+PHONE.encode()+b'"',
             b'"phone_number_id":"000000000000","phone_number_id":"'+PHONE.encode()+b'"'),
            (b'"id":"'+CONFIRM_ID.encode()+b'"',
             b'"id":"mock.inbound.'+b'0'*32+b'","id":"'+CONFIRM_ID.encode()+b'"'),
        ]
        for before,after in edits:
            with self.subTest(field=before):
                self.assertIn(before,raw)
                forged=raw.replace(before,after,1)
                signed='sha256='+hmac.new(KEY,forged,hashlib.sha256).hexdigest()
                with self.assertRaises(ValueError):
                    self.receive(forged,signed)
                self.assertEqual(self.intent_count(),0)
                self.assertEqual(self.agenda.active_count(),0)
                self.assertEqual(self.bridge.summary(),{})

    def test_signed_duplicate_confirmation_offer_intent_never_replays(self):
        self.prepare()
        raw,_=self.signed()
        before=b'"button_reply":{'
        self.assertIn(before,raw)
        duplicated=raw.replace(before,b'"button_reply":{},"button_reply":{',1)
        sig='sha256='+hmac.new(KEY,duplicated,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.receive(duplicated,sig)
        self.assertEqual(self.intent_count(),0)
        self.assertEqual(self.agenda.active_count(),0)

    def test_invalid_signature_rejected_before_intent(self):
        self.prepare()
        raw,sig=self.signed()
        with self.assertRaises(PermissionError):
            self.receive(raw+b' ',sig)
        with self.assertRaises(PermissionError):
            self.receive(raw,'sha256='+'0'*64)
        self.assertEqual(self.intent_count(),0)

    def test_unbound_sender_rejected(self):
        self.prepare()
        with self.assertRaises(PermissionError):
            self.receive(*self.signed(sender='mock.sender.attacker'))
        self.assertEqual(self.intent_count(),0)

    def test_wrong_channel_signed_rejected(self):
        self.prepare()
        raw,sig=self.corrupt_signed(lambda msg,doc:doc['entry'][0]['changes'][0]
                ['value']['metadata'].update({'phone_number_id':'999999999'}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.intent_count(),0)

    def test_changed_button_rejected(self):
        self.prepare()
        raw,sig=self.corrupt_signed(lambda msg,doc:msg['interactive']
                         ['button_reply'].update({'id':'mock.confirm.'+'f'*32}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.intent_count(),0)

    def test_wrong_context_rejected(self):
        self.prepare()
        raw,sig=self.corrupt_signed(lambda msg,doc:msg['context'].update(
                      {'id':'mock.wamid.'+'a'*32}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)
        self.assertEqual(self.intent_count(),0)

    def test_missing_selection_invalid_even_with_prompt(self):
        self.prepare()
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM whatsapp_mock_selections')
        with self.assertRaises(BridgeRejected):
            self.receive()
        self.assertEqual(self.intent_count(),0)

    def test_revoked_consent_invalid(self):
        self.prepare()
        with self.agenda.lock:
            p=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(p,contact_authorized=False)
        with self.assertRaises(BridgeRejected):
            self.receive()
        self.assertEqual(self.agenda.active_count(),0)

    def test_confirmation_expired(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.receive(*self.signed(at=NOW+timedelta(minutes=11)),now=NOW+timedelta(minutes=11))
        self.assertEqual(self.intent_count(),0)

    def test_older_timestamp_rejected(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.receive(*self.signed(at=NOW-timedelta(days=6)))
        self.assertEqual(self.intent_count(),0)

    def test_pause_blocks_confirmation(self):
        self.prepare()
        OperationalSafety(self.path,'clinic-a').pause(reason='manual_pause',now=NOW)
        with self.assertRaises(OperationsPaused):
            self.receive()
        self.assertEqual(self.intent_count(),0)

    def test_prevent_confirm_during_changed_calendar_slot(self):
        self.prepare()
        with self.agenda.lock:
            s=self.agenda.slots[self.slot]
            self.agenda.slots[self.slot]=replace(s,unit_id='unidade-outro')
        with self.assertRaises(BridgeRejected):
            self.receive()
        self.assertEqual(self.agenda.active_count(),0)

    def test_concurrent_same_signed_intent_idempotent(self):
        self.prepare()
        raw,sig=self.signed()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.receive,raw,sig) for _ in range(2)]
            results=[f.result(timeout=30) for f in futures]
        self.assertTrue(all(x['status']=='confirmed' for x in results))
        self.assertEqual(self.agenda.active_count(),1)
        self.assertEqual(self.intent_count(),1)

    def test_second_confirmation_different_id_refused(self):
        self.prepare()
        self.receive()
        with self.assertRaises(ValueError):
            self.receive(*self.signed(inbound='mock.inbound.'+'c'*32))
        self.assertEqual(self.agenda.active_count(),1)

    def test_ambiguous_external_interruption_resumes_with_same_id(self):
        self.prepare()
        signed=self.signed()
        with self.assertRaises(BridgeInterruption):
            self.receive(*signed,interrupt_at='after_saga')
        self.assertEqual(self.bridge.summary(),{'pending_external':1})
        self.assertEqual(self.agenda.active_count(),0)
        again=WhatsAppConfirmationSandbox(self.path,'clinic-a',phone_number_id=PHONE,
            app_secret=KEY,bridge=BookingBridge(self.path,'clinic-a',
                CalendarSaga(self.saga_path,SQLiteMockCalendar(self.provider_path))))
        result=again.receive_confirmation_fixture(*signed,now=NOW)
        self.assertTrue(result['confirmed_in_mock'])
        self.assertEqual(self.agenda.active_count(),1)
        self.assertEqual(self.bridge.summary(),{'confirmed':1})

    def test_external_calendar_revision_change_requires_review(self):
        self.prepare()
        signed=self.signed()
        with self.assertRaises(SimulatedInterruption):
            self.receive(*signed,interrupt_at='before_external')
        req=self.confirm._request_id(self.offer_id)
        with self.agenda.lock:
            command_json=self.agenda.lock.db.execute(
                "SELECT command_json FROM booking_bridge WHERE clinic_id=? AND request_id=?",
                ('clinic-a',req)).fetchone()[0]
        command=self.bridge.saga._deserialize(command_json)
        self.provider.change(operation='create',calendar_id=command.calendar_id,
            event_id='other-unlinked',professional_id=command.professional_id,
            unit_id=command.unit_id,start=command.start,end=command.end,
            idempotency_key='other-provider-event',expected_revision=0)
        progress=self.receive(*signed)
        self.assertEqual(progress['status'],'review_required')
        self.assertFalse(progress['confirmed_in_mock'])
        self.assertTrue(progress['review_required'])
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.bridge.summary(),{'review_required':1})

    def test_other_clinic_adapter_cannot_consume(self):
        DurableAgenda.create(self.path,'clinic-b',fixture())
        foreign=BookingBridge(self.path,'clinic-b',CalendarSaga(
            Path(self.path.parent)/'other-saga.sqlite',
            SQLiteMockCalendar(Path(self.path.parent)/'other-provider.sqlite')))
        foreign_adapter=WhatsAppConfirmationSandbox(self.path,'clinic-b',
             phone_number_id='9988776655',app_secret=KEY,bridge=foreign)
        self.prepare()
        with self.assertRaises((PermissionError,ValueError)):
            foreign_adapter.receive_confirmation_fixture(*self.signed(),now=NOW)
        self.assertEqual(self.agenda.active_count(),0)

    def test_advance_offer_not_pretended_to_be_new_booking(self):
        self.select()
        with self.agenda.lock:
            self.agenda.offers[self.offer_id].original_booking_id='fictional-old'
        with self.assertRaises(ValueError):
            self.confirm.prepare_prompt(self.offer_id,now=NOW)

    def test_text_message_rejected(self):
        self.prepare()
        raw,sig=self.corrupt_signed(lambda msg,doc:msg.update({'type':'text'}))
        with self.assertRaises(ValueError):
            self.receive(raw,sig)

    def test_altered_offer_intent_collision(self):
        self.prepare()
        self.receive()
        raw,sig=self.corrupt_signed(lambda msg,doc:msg.update({'from':'mock.sender.alternate'}))
        with self.assertRaises(PermissionError):
            self.receive(raw,sig)


    def test_second_click_before_prompt_issuance_is_rejected(self):
        self.prepare()
        stale = self.signed(at=NOW-timedelta(seconds=60))
        with self.assertRaisesRegex(ValueError, 'outside prompt lifetime'):
            self.receive(*stale)
        self.assertEqual(self.intent_count(), 0)
        self.assertEqual(self.bridge.summary(), {})
        self.assertEqual(self.agenda.active_count(), 0)

    def test_second_click_at_issuance_second_is_accepted(self):
        self.prepare()
        result = self.receive(*self.signed(at=NOW))
        self.assertTrue(result['confirmed_in_mock'])
        self.assertEqual(self.intent_count(), 1)

    def test_second_click_after_issuance_within_window_is_accepted(self):
        self.prepare()
        later = NOW + timedelta(seconds=30)
        result = self.receive(*self.signed(at=later), now=later)
        self.assertTrue(result['confirmed_in_mock'])
        self.assertEqual(self.agenda.active_count(), 1)

    def test_future_dated_click_after_prompt_expiry_denied_before_expiry(self):
        self.prepare()
        # Simulated provider clock skew within the allowed five minutes is NOT
        # a license to accept a click dated after the prompt expired.
        future_event = NOW + timedelta(minutes=10)
        current_time = NOW + timedelta(minutes=9)
        with self.assertRaisesRegex(ValueError, 'outside prompt lifetime'):
            self.receive(*self.signed(at=future_event), now=current_time)
        self.assertEqual(self.intent_count(), 0)
        self.assertEqual(self.bridge.summary(), {})

    def test_missing_issuance_timestamp_is_not_backfilled_or_authorized(self):
        self.prepare()
        # Rebuild the exact pre-migration six-column schema with an old row,
        # rather than setting NULL in a modern NOT NULL column.
        with sqlite3.connect(self.path) as db:
            db.execute('''ALTER TABLE whatsapp_mock_confirmation_prompts
                          RENAME TO legacy_confirmation_prompts''')
            db.execute('''CREATE TABLE whatsapp_mock_confirmation_prompts (
                clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL,
                confirmation_context TEXT NOT NULL, selected_slot_id TEXT NOT NULL,
                sender_digest TEXT NOT NULL, expires_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,offer_id),
                UNIQUE(clinic_id,confirmation_context))''')
            db.execute('''INSERT INTO whatsapp_mock_confirmation_prompts
                SELECT clinic_id,offer_id,confirmation_context,selected_slot_id,
                       sender_digest,expires_at FROM legacy_confirmation_prompts''')
            db.execute('DROP TABLE legacy_confirmation_prompts')
        with self.assertRaises(PermissionError):
            self.receive()
        self.assertEqual(self.intent_count(), 0)
        with self.assertRaises(PermissionError):
            self.confirm.prepare_prompt(self.offer_id, now=NOW)

    def test_repeat_prompt_does_not_restart_click_lifetime(self):
        self.prepare()
        with sqlite3.connect(self.path) as db:
            first=db.execute('SELECT issued_at,expires_at FROM '
                'whatsapp_mock_confirmation_prompts').fetchone()
        result=self.confirm.prepare_prompt(self.offer_id, now=NOW+timedelta(seconds=30))
        self.assertEqual(result['status'], 'mock_confirmation_prompt_prepared')
        with sqlite3.connect(self.path) as db:
            second=db.execute('SELECT issued_at,expires_at FROM '
                'whatsapp_mock_confirmation_prompts').fetchone()
        self.assertEqual(first,second)

    def test_same_confirmed_callback_can_be_reconciled_after_prompt_expiry(self):
        self.prepare()
        signed=self.signed()
        original=self.receive(*signed)
        later=self.receive(*signed,now=NOW+timedelta(minutes=12))
        self.assertEqual(original,later)
        self.assertEqual(self.intent_count(),1)
        self.assertEqual(self.agenda.active_count(),1)

    def test_unauthorized_older_click_remains_rejected_after_reopen(self):
        self.prepare()
        forged=self.signed(at=NOW-timedelta(minutes=5))
        other=WhatsAppConfirmationSandbox(self.path,'clinic-a',
            phone_number_id=PHONE, app_secret=KEY,
            bridge=BookingBridge(self.path,'clinic-a',
                CalendarSaga(self.saga_path,SQLiteMockCalendar(self.provider_path))))
        with self.assertRaisesRegex(ValueError,'outside prompt lifetime'):
            other.receive_confirmation_fixture(*forged,now=NOW)
        self.assertEqual(self.intent_count(),0)
        self.assertEqual(self.agenda.active_count(),0)

if __name__=='__main__':
    unittest.main()
