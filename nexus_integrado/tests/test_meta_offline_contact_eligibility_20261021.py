"""Signed Meta inbound windows + separate offline opt-in, never real send."""
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice
from nexus_adaptacao.meta_cloud_interactive_draft import MetaCloudInteractiveBuilder
from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from nexus_adaptacao.meta_offline_contact_eligibility import OfflineMetaContactEligibility
from test_meta_encrypted_preproduction_inbox_20261021 import (
    NOW,SECRET,INDEX,KEYS,PHONES,batch,mock_message,mock_status,signed
)

PHONE='5511999999999'
MENU=(MenuChoice('slot.one','09:00'),MenuChoice('slot.two','10:00'))
PROOF='a'*64


class SignedMetaContactEligibilityTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'preproduction.sqlite'
        self.inbox=WhatsAppEncryptedIngress(
            self.path,app_secret=SECRET,index_key=INDEX,data_keys=KEYS,
            clinic_phone_ids=PHONES)
        self.elig=OfflineMetaContactEligibility(self.inbox)
        self.builder=MetaCloudInteractiveBuilder(clinic_id='clinic-a',
            phone_number_id=PHONES['clinic-a'],api_version='v24.0')

    def optin(self, *,clinic='clinic-a',recipient=PHONE,allowed=True,at=NOW,
              operator=True,proof=PROOF):
        return self.elig.attest_opt_in(
            clinic_id=clinic,recipient=recipient,allowed=allowed,
            evidence_sha256=proof,authorized_local_operator=operator,now=at)

    def inbound(self, *, clinic='clinic-a', sender=PHONE, at=None,
                message_id='wamid.offline.contact.1',kind='text'):
        msg=mock_message(event_id=message_id)
        msg['from']=sender
        msg['timestamp']=str(int((at or NOW-timedelta(minutes=2)).timestamp()))
        msg['type']=kind
        if kind=='interactive':
            msg.pop('text',None)
            msg['context']={'id':'wamid.offline.outbound.1'}
            msg['interactive']={'type':'button_reply','button_reply':{
                'id':'slot.one','title':'09:00'}}
        if kind=='image':
            msg.pop('text',None)
            msg['image']={'id':'media.dummy'}
        raw,sig=signed(batch(phone=PHONES[clinic],messages=[msg]))
        return self.elig.record_signed_inbound(raw,sig,now=NOW)

    def draft(self, *,recipient=PHONE,now=NOW,builder=None):
        return self.elig.prepare_interactive(
            builder=builder or self.builder,
            recipient=recipient,question='Qual horario voce prefere?',
            choices=MENU,now=now)

    def test_01_signed_inbound_alone_does_not_prove_optin(self):
        self.inbound()
        with self.assertRaises(PermissionError):
            self.draft()
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})

    def test_02_attested_optin_without_signed_inbound_is_insufficient(self):
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_03_both_gates_prepare_official_draft_with_no_send(self):
        self.inbound()
        self.optin()
        draft=self.draft()
        self.assertEqual(draft.payload['to'],PHONE)
        self.assertEqual(draft.payload['interactive']['type'],'button')
        self.assertTrue(draft.prepared_only)
        self.assertFalse(draft.ready_for_automatic_send)

    def test_04_signed_inbound_timestamp_derives_window_not_caller(self):
        self.inbound(at=NOW-timedelta(minutes=10))
        self.optin()
        draft=self.draft()
        self.assertIn('2026-10-22',draft.recipient_window_expires_at)

    def test_05_invalid_hmac_cannot_open_reply_window(self):
        raw,sig=signed(batch(messages=[mock_message()]))
        with self.assertRaises(PermissionError):
            self.elig.record_signed_inbound(raw+b' ',sig,now=NOW)
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_06_delivery_status_does_not_open_message_window(self):
        raw,sig=signed(batch(statuses=[mock_status()]))
        with self.assertRaises(ValueError):
            self.elig.record_signed_inbound(raw,sig,now=NOW)
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_07_other_clinic_signed_inbound_cannot_extend_window(self):
        self.inbound(clinic='clinic-b')
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_08_revocation_overrides_both_prerequisites(self):
        self.inbound()
        self.optin()
        self.assertTrue(self.draft().prepared_only)
        self.optin(allowed=False,at=NOW+timedelta(seconds=1))
        with self.assertRaises(PermissionError):
            self.draft(now=NOW+timedelta(seconds=2))

    def test_09_wrong_patient_contact_digest_never_matches(self):
        self.inbound(sender='5511888888888')
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_10_wrong_clinic_phone_builder_is_rejected(self):
        self.inbound()
        self.optin()
        fake=MetaCloudInteractiveBuilder(clinic_id='clinic-a',
            phone_number_id=PHONES['clinic-b'],api_version='v24.0')
        with self.assertRaises(PermissionError):
            self.draft(builder=fake)

    def test_11_customer_service_window_expiry_refuses_draft(self):
        self.inbound(at=NOW-timedelta(hours=23))
        self.optin()
        self.assertTrue(self.draft().prepared_only)
        with self.assertRaises(PermissionError):
            self.draft(now=NOW+timedelta(hours=1))

    def test_12_stale_signed_event_does_not_open_window(self):
        with self.assertRaises(PermissionError):
            self.inbound(at=NOW-timedelta(hours=24))
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_13_future_signed_event_does_not_open_window(self):
        with self.assertRaises(PermissionError):
            self.inbound(at=NOW+timedelta(minutes=2))
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_14_duplicate_callback_cannot_shift_window(self):
        self.inbound(at=NOW-timedelta(minutes=10))
        self.inbound(at=NOW-timedelta(minutes=10))
        self.optin()
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})
        with self.assertRaises(PermissionError):
            self.draft(now=NOW+timedelta(hours=24)-timedelta(minutes=10))

    def test_15_newer_signed_message_moves_window_forward(self):
        self.inbound(at=NOW-timedelta(hours=2))
        self.inbound(at=NOW-timedelta(minutes=1),
                     message_id='wamid.offline.contact.2')
        self.optin()
        self.assertTrue(self.draft(now=NOW+timedelta(hours=23)).prepared_only)

    def test_16_older_valid_message_never_rewinds_window(self):
        self.inbound(at=NOW-timedelta(minutes=1))
        self.inbound(at=NOW-timedelta(hours=3),message_id='wamid.old.event.2')
        self.optin()
        self.assertTrue(self.draft(now=NOW+timedelta(hours=23)).prepared_only)

    def test_17_consent_claim_requires_explicit_local_attestation(self):
        for flag in (False,None,1,'yes'):
            with self.subTest(flag=flag),self.assertRaises(PermissionError):
                self.optin(operator=flag)
        with self.assertRaises(ValueError):
            self.optin(proof='bad-proof')

    def test_18_optout_precedes_stale_optin(self):
        self.optin(allowed=False,at=NOW+timedelta(minutes=1))
        with self.assertRaises(PermissionError):
            self.optin(allowed=True,at=NOW)
        self.inbound()
        with self.assertRaises(PermissionError):
            self.draft(now=NOW+timedelta(minutes=2))

    def test_19_interactive_patient_reply_opens_mock_window(self):
        self.inbound(kind='interactive')
        self.optin()
        self.assertFalse(self.draft().ready_for_automatic_send)

    def test_20_unsupported_media_not_silently_accepted_for_window(self):
        with self.assertRaises(ValueError):
            self.inbound(kind='image')
        self.optin()
        with self.assertRaises(PermissionError):
            self.draft()

    def test_21_database_and_reports_do_not_contain_phone_plaintext(self):
        self.inbound()
        summary=self.optin()
        for token in (PHONE.encode(), b'wamid.offline.contact',b'PAYER'):
            self.assertNotIn(token,self.path.read_bytes())
        self.assertNotIn(PHONE,json.dumps(summary))
        self.assertNotIn(PHONE,json.dumps(self.elig.record_signed_inbound(
            *signed(batch(messages=[{
                **mock_message('wamid.extra.no.phone'),
                'timestamp':str(int(NOW.timestamp()))
            }])),now=NOW)))

    def test_22_restart_keeps_window_and_revocation(self):
        self.inbound()
        self.optin()
        self.elig=OfflineMetaContactEligibility(self.inbox)
        self.assertTrue(self.draft().prepared_only)
        self.optin(allowed=False,at=NOW+timedelta(seconds=1))
        self.elig=OfflineMetaContactEligibility(self.inbox)
        with self.assertRaises(PermissionError):
            self.draft(now=NOW+timedelta(seconds=2))

    def test_23_bad_clinic_or_recipient_rejected(self):
        with self.assertRaises(PermissionError):
            self.optin(clinic='missing-clinic')
        for number in (None,'','+5511999999999','1'*16,123):
            with self.subTest(number=number),self.assertRaises(ValueError):
                self.optin(recipient=number)

    def test_24_fixture_does_not_make_network_calls_or_bookings(self):
        self.inbound()
        self.optin()
        self.draft()
        self.assertFalse(hasattr(self.elig,'send'))
        self.assertFalse(hasattr(self.elig,'confirm_booking'))
        self.assertFalse(hasattr(self.elig,'ack_meta'))
        self.assertFalse(hasattr(self.inbox,'send'))


    def test_25_same_timestamp_revocation_cannot_be_overwritten(self):
        self.inbound()
        self.optin(allowed=False,at=NOW)
        with self.assertRaises(PermissionError):
            self.optin(allowed=True,at=NOW)
        with self.assertRaises(PermissionError):
            self.draft()

    def test_26_identical_consent_evidence_retry_is_idempotent(self):
        original=self.optin(at=NOW)
        retried=self.optin(at=NOW)
        self.assertEqual(original,retried)
        self.inbound()
        self.assertTrue(self.draft().prepared_only)

    def test_27_same_timestamp_different_evidence_fails_closed(self):
        self.optin(at=NOW)
        with self.assertRaises(PermissionError):
            self.optin(at=NOW,proof='b'*64)
        self.inbound()
        self.assertTrue(self.draft().prepared_only)

    def test_28_future_dated_consent_does_not_enable_early_drafts(self):
        self.inbound()
        self.optin(at=NOW+timedelta(minutes=1))
        with self.assertRaises(PermissionError):
            self.draft(now=NOW)
        self.assertTrue(
            self.draft(now=NOW+timedelta(minutes=1)).prepared_only)

    def test_29_consent_tie_after_restart_is_still_blocked(self):
        self.inbound()
        self.optin(allowed=False,at=NOW)
        self.elig=OfflineMetaContactEligibility(self.inbox)
        with self.assertRaises(PermissionError):
            self.optin(allowed=True,at=NOW)
        with self.assertRaises(PermissionError):
            self.draft()


    def test_30_text_without_valid_body_never_opens_window(self):
        self.optin()
        variants=(None,{}, {'body':None}, {'body':''},
                  {'body':'   '},{'body':'x'*4097})
        for i,content in enumerate(variants):
            msg=mock_message(event_id=f'wamid.invalid.text.{i}')
            if content is None:
                msg.pop('text')
            else:
                msg['text']=content
            raw,sig=signed(batch(messages=[msg]))
            with self.subTest(i=i),self.assertRaises(ValueError):
                self.elig.record_signed_inbound(raw,sig,now=NOW)
            with self.assertRaises(PermissionError):
                self.draft()
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':len(variants)})

    def test_31_missing_interactive_context_does_not_open_window(self):
        self.optin()
        msg=mock_message(event_id='wamid.invalid.nocontext')
        msg['type']='interactive'
        msg.pop('text')
        msg['interactive']={'type':'button_reply','button_reply':{'id':'slot.one'}}
        raw,sig=signed(batch(messages=[msg]))
        with self.assertRaises(ValueError):
            self.elig.record_signed_inbound(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.draft()

    def test_32_invalid_interactive_context_is_rejected(self):
        self.optin()
        for i,context in enumerate((
            {'id':'outside'}, {'id':''}, {'id':123}, {'id':'wamid.'}, None
        )):
            msg=mock_message(event_id=f'wamid.invalid.context.{i}')
            msg['type']='interactive'
            msg.pop('text')
            msg['context']=context
            msg['interactive']={'type':'button_reply','button_reply':{'id':'slot.one'}}
            raw,sig=signed(batch(messages=[msg]))
            with self.subTest(i=i),self.assertRaises(ValueError):
                self.elig.record_signed_inbound(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.draft()

    def test_33_unsupported_interactive_type_does_not_open_window(self):
        self.optin()
        for i,kind in enumerate(('button','flow','mock_only',None)):
            msg=mock_message(event_id=f'wamid.invalid.subkind.{i}')
            msg.pop('text')
            msg['type']='interactive'
            msg['context']={'id':'wamid.offline.outbound.1'}
            msg['interactive']={'type':kind, 'button_reply':{'id':'slot.one'}}
            raw,sig=signed(batch(messages=[msg]))
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                self.elig.record_signed_inbound(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.draft()

    def test_34_malformed_choice_id_cannot_open_window(self):
        self.optin()
        for i,ident in enumerate((None,'','bad id',42,'x'*161)):
            msg=mock_message(event_id=f'wamid.invalid.choice.{i}')
            msg.pop('text')
            msg['type']='interactive'
            msg['context']={'id':'wamid.offline.outbound.1'}
            msg['interactive']={'type':'button_reply',
                                'button_reply':{'id':ident}}
            raw,sig=signed(batch(messages=[msg]))
            with self.subTest(i=i),self.assertRaises(ValueError):
                self.elig.record_signed_inbound(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.draft()

    def test_35_mixed_batch_with_invalid_click_is_all_or_nothing(self):
        self.optin()
        valid=mock_message(event_id='wamid.mixed.valid.1')
        malformed=mock_message(event_id='wamid.mixed.invalid.2')
        malformed['type']='interactive'
        malformed.pop('text')
        malformed['interactive']={'type':'button_reply',
                                  'button_reply':{'id':'slot.one'}}
        raw,sig=signed(batch(messages=[valid,malformed]))
        with self.assertRaises(ValueError):
            self.elig.record_signed_inbound(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.draft()
        # Evidence stays encrypted for review; no service window is committed.
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':2})

    def test_36_valid_bound_list_reply_is_eligible_but_never_sends(self):
        msg=mock_message(event_id='wamid.list.reply.1')
        msg.pop('text')
        msg['type']='interactive'
        msg['context']={'id':'wamid.offline.outbound.1'}
        msg['interactive']={'type':'list_reply',
                            'list_reply':{'id':'slot.one','title':'09:00'}}
        raw,sig=signed(batch(messages=[msg]))
        report=self.elig.record_signed_inbound(raw,sig,now=NOW)
        self.optin()
        self.assertEqual(report['signed_inbound_windows_recorded'],1)
        self.assertFalse(report['send_authorized'])
        self.assertFalse(self.draft().ready_for_automatic_send)


    def test_37_realistic_base64_wamid_context_remains_draft_only(self):
        identifier='wamid.HBgLMTQxMjU1NTA4MjkVAgASGBQzQUNCNjk5RDUwNUZGMUZEM0VBRAA='
        msg=mock_message(event_id=identifier)
        msg.pop('text')
        msg['type']='interactive'
        msg['context']={'id':identifier}
        msg['interactive']={'type':'button_reply',
                            'button_reply':{'id':'slot.one','title':'09:00'}}
        raw,sig=signed(batch(messages=[msg]))
        report=self.elig.record_signed_inbound(raw,sig,now=NOW)
        self.optin()
        self.assertEqual(report['signed_inbound_windows_recorded'],1)
        self.assertFalse(report['send_authorized'])
        self.assertFalse(self.draft().ready_for_automatic_send)


if __name__=='__main__':
    unittest.main()
