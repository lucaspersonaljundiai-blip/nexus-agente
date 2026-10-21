"""Synthetic signed Meta webhook ingestion contract; never ACKs or sends."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.meta_cloud_inbound_preview import preview_signed_meta_inbound

SECRET=b'unit-test-secret-do-not-use-in-live-provider-0001'
ROUTES={'fictional-a':'123456789012345','fictional-b':'543210987654321'}
SENDER='5511999999999'
INBOUND='wamid.inbound.created.123'
OUTBOUND='wamid.outbound.5678'


def signed(payload, secret=SECRET):
    body=json.dumps(payload,separators=(',',':')).encode()
    return body,'sha256='+hmac.new(secret,body,hashlib.sha256).hexdigest()


def event(message, phone=ROUTES['fictional-a']):
    return {
        'object':'whatsapp_business_account',
        'entry':[{'id':'fictional-waba','changes':[{
            'field':'messages',
            'value':{'messaging_product':'whatsapp',
                     'metadata':{'phone_number_id':phone},
                     'messages':[message]}}]}],
    }


def text_message():
    return {'from':SENDER,'id':INBOUND,'timestamp':'1792590000',
            'type':'text','text':{'body':'Qual horario esta disponivel?'}}


def button_message(kind='button_reply'):
    return {'from':SENDER,'id':INBOUND,'timestamp':'1792590000',
            'type':'interactive','context':{'id':OUTBOUND},
            'interactive':{'type':kind,
                kind:{'id':'choice.09','title':'09:00'}}}


class MetaInboundPreviewTests(unittest.TestCase):
    def preview(self,data,**overrides):
        raw,sig=signed(data)
        return preview_signed_meta_inbound(raw,sig,app_secret=SECRET,
                                         clinic_phone_ids={**ROUTES,**overrides})

    def test_01_signed_text_is_ephemeral_not_acknowledged(self):
        r=self.preview(event(text_message()))
        self.assertEqual(r.clinic_id,'fictional-a')
        self.assertEqual(r.kind,'text')
        self.assertEqual(r.text_or_choice,'Qual horario esta disponivel?')
        self.assertEqual(r.sender_wa_id,SENDER)
        self.assertTrue(r.verified_signature)
        self.assertFalse(r.may_ack_provider)
        self.assertFalse(r.durable_inbox_written)
        self.assertTrue(r.requires_second_click_for_booking)
        self.assertEqual(r.bookings_confirmed,0)

    def test_02_signed_button_selection_is_not_confirmation(self):
        r=self.preview(event(button_message()))
        self.assertEqual(r.kind,'button_reply')
        self.assertEqual(r.text_or_choice,'choice.09')
        self.assertEqual(r.outbound_context_id,OUTBOUND)
        self.assertFalse(r.may_ack_provider)
        self.assertEqual(r.bookings_confirmed,0)

    def test_03_signed_list_selection_is_not_confirmation(self):
        r=self.preview(event(button_message('list_reply')))
        self.assertEqual(r.kind,'list_reply')
        self.assertEqual(r.text_or_choice,'choice.09')
        self.assertTrue(r.requires_patient_binding)

    def test_04_routing_is_bound_to_verified_phone_id(self):
        r=self.preview(event(text_message(),phone=ROUTES['fictional-b']))
        self.assertEqual(r.clinic_id,'fictional-b')

    def test_05_unknown_phone_is_denied_even_with_valid_hmac(self):
        with self.assertRaises(PermissionError):
            self.preview(event(text_message(),phone='111111111111111'))

    def test_06_cross_clinic_batch_is_never_accepted(self):
        bad=event(text_message())
        bad['entry'][0]['changes'].append(event(
            text_message(),phone=ROUTES['fictional-b'])['entry'][0]['changes'][0])
        with self.assertRaises((PermissionError,ValueError)):
            self.preview(bad)

    def test_07_mixed_message_and_status_payload_is_denied(self):
        bad=event(text_message())
        bad['entry'][0]['changes'][0]['value']['statuses']=[]
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_08_two_messages_in_one_batch_are_denied_for_now(self):
        bad=event(text_message())
        bad['entry'][0]['changes'][0]['value']['messages'].append(text_message())
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_09_missing_context_denies_click(self):
        bad=event(button_message())
        del bad['entry'][0]['changes'][0]['value']['messages'][0]['context']
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_10_bad_choice_id_denied(self):
        bad=event(button_message())
        bad['entry'][0]['changes'][0]['value']['messages'][0]['interactive']['button_reply']['id']='\nnot-safe'
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_11_media_not_silently_accepted(self):
        bad=event(text_message())
        bad['entry'][0]['changes'][0]['value']['messages'][0]['type']='image'
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_12_signature_mismatch_denied_before_parsing(self):
        raw,signature=signed(event(text_message()))
        tampered=raw.replace(b'text',b'fake')
        with self.assertRaises(PermissionError):
            preview_signed_meta_inbound(
                tampered,signature,app_secret=SECRET,clinic_phone_ids=ROUTES)

    def test_13_reject_ambiguous_json_duplicates_even_signed(self):
        raw=(b'{"object":"whatsapp_business_account","object":"whatsapp_business_account",'
             b'"entry":[]}')
        sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            preview_signed_meta_inbound(
                raw,sig,app_secret=SECRET,clinic_phone_ids=ROUTES)

    def test_14_repr_and_safe_summary_cannot_leak_phone_or_message(self):
        r=self.preview(event(text_message()))
        for data in (repr(r),json.dumps(r.safe_summary())):
            self.assertNotIn(SENDER,data)
            self.assertNotIn(INBOUND,data)
            self.assertNotIn('Qual horario',data)
        self.assertFalse(r.safe_summary()['may_ack_provider'])

    def test_15_unknown_message_id_denied(self):
        bad=event(text_message())
        bad['entry'][0]['changes'][0]['value']['messages'][0]['id']='untrusted'
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_16_outbound_context_different_from_wa_id_is_denied(self):
        bad=event(button_message())
        bad['entry'][0]['changes'][0]['value']['messages'][0]['context']['id']='plain'
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_17_status_only_event_cannot_be_processed_as_patient_message(self):
        bad=event(text_message())
        data=bad['entry'][0]['changes'][0]['value']
        del data['messages']
        data['statuses']=[{'id':'wamid.test','status':'delivered'}]
        with self.assertRaises(ValueError):
            self.preview(bad)

    def test_18_bad_sender_rejected(self):
        bad=event(text_message())
        bad['entry'][0]['changes'][0]['value']['messages'][0]['from']='+55119999'
        with self.assertRaises(ValueError):
            self.preview(bad)


    def test_19_base64_meta_ids_are_not_rejected_as_invalid_context(self):
        realistic='wamid.HBgLMTQxMjU1NTA4MjkVAgASGBQzQUNCNjk5RDUwNUZGMUZEM0VBRAA='
        message=button_message()
        message['id']=realistic
        message['context']['id']=realistic
        result=self.preview(event(message))
        self.assertEqual(result.outbound_context_id,realistic)
        self.assertFalse(result.may_ack_provider)
