"""Offline contract tests for Meta's real interactive WhatsApp message shapes.

No Meta token, HTTP requests, patient data or paid API calls.
"""
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
import json
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice
from nexus_adaptacao.meta_cloud_interactive_draft import (
    MetaCloudInteractiveBuilder, inspect_meta_acceptance,
)

NOW=datetime(2026,10,21,15,0,tzinfo=timezone.utc)
RECIPIENT='5511999999999'
PHONE='123456789012345'
VERSION='v24.0'


class MetaCloudInteractiveDraftTests(unittest.TestCase):
    def setUp(self):
        self.builder=MetaCloudInteractiveBuilder(
            clinic_id='fictional-clinic',phone_number_id=PHONE,api_version=VERSION)
        self.kwargs=dict(
            recipient=RECIPIENT,question='Qual horario voce prefere?',
            choices=(MenuChoice('slot.1','09:00'),MenuChoice('slot.2','10:00')),
            last_verified_inbound_at=NOW-timedelta(minutes=3),
            now=NOW,contact_authorized=True,
        )

    def make(self,**changes):
        return self.builder.prepare(**{**self.kwargs,**changes})

    def test_01_two_buttons_match_official_meta_shape(self):
        d=self.make()
        p=d.payload
        self.assertEqual(d.action,'POST')
        self.assertEqual(d.url,
            'https://graph.facebook.com/v24.0/'+PHONE+'/messages')
        self.assertEqual(p,{
            'messaging_product':'whatsapp',
            'recipient_type':'individual',
            'to':RECIPIENT,
            'type':'interactive',
            'interactive':{
                'type':'button',
                'body':{'text':'Qual horario voce prefere?'},
                'action':{'buttons':[
                    {'type':'reply','reply':{'id':'slot.1','title':'09:00'}},
                    {'type':'reply','reply':{'id':'slot.2','title':'10:00'}}
                ]}
            }
        })
        self.assertTrue(d.prepared_only)
        self.assertFalse(d.ready_for_automatic_send)

    def test_02_single_button_works_for_second_explicit_click(self):
        d=self.make(choices=(MenuChoice('confirm.yes','Confirmar'),),
                    question='Confirma que deseja este horario?')
        self.assertEqual(d.payload['interactive']['type'],'button')
        self.assertEqual(len(d.payload['interactive']['action']['buttons']),1)

    def test_03_three_buttons_are_at_provider_limit(self):
        x=tuple(MenuChoice('slot.'+str(i),str(i)) for i in range(3))
        d=self.make(choices=x)
        self.assertEqual(len(d.payload['interactive']['action']['buttons']),3)

    def test_04_four_choices_use_list_not_buttons(self):
        x=tuple(MenuChoice('slot.'+str(i),str(i)) for i in range(4))
        d=self.make(choices=x)
        self.assertEqual(d.payload['interactive']['type'],'list')
        self.assertEqual(d.payload['interactive']['action']['button'],'Ver opções')
        self.assertEqual(len(d.payload['interactive']['action']['sections'][0]['rows']),4)

    def test_05_list_next_page_contains_navigation_but_no_booking(self):
        x=tuple(MenuChoice('slot.'+str(i),str(i)) for i in range(13))
        first=self.make(choices=x,page=0)
        rows=first.payload['interactive']['action']['sections'][0]['rows']
        self.assertEqual(len(rows),9)
        self.assertEqual(rows[-1]['id'],'nexus.nav.next.0')
        second=self.make(choices=x,page=1)
        srows=second.payload['interactive']['action']['sections'][0]['rows']
        self.assertEqual(len(srows),6)
        self.assertEqual(srows[-1]['id'],'nexus.nav.back.1')

    def test_06_long_single_choice_falls_back_to_list(self):
        d=self.make(choices=(MenuChoice('choice.1','Agenda especial amanha'),))
        self.assertEqual(d.payload['interactive']['type'],'list')

    def test_07_utf8_body_is_encoded_without_ascii_escaping(self):
        d=self.make(question='Qual horário você prefere?')
        body=d.json_body()
        self.assertIn('horário'.encode(),body)
        self.assertEqual(json.loads(body),d.payload)

    def test_08_exact_24h_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.make(last_verified_inbound_at=NOW-timedelta(hours=24))

    def test_09_just_within_window_is_accepted(self):
        d=self.make(last_verified_inbound_at=NOW-timedelta(hours=24,seconds=-1))
        self.assertTrue(d.recipient_window_expires_at.endswith('+00:00'))

    def test_10_future_webhook_timestamp_beyond_skew_is_denied(self):
        with self.assertRaises(PermissionError):
            self.make(last_verified_inbound_at=NOW+timedelta(minutes=1))

    def test_11_revoked_or_untrusted_consent_is_denied(self):
        for consent in (False,None,0,1,'yes',[]):
            with self.subTest(consent=consent),self.assertRaises(PermissionError):
                self.make(contact_authorized=consent)

    def test_12_naive_clock_cannot_authorize_outbound(self):
        for field in ('now','last_verified_inbound_at'):
            bad=dict(self.kwargs)
            bad[field]=NOW.replace(tzinfo=None)
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.builder.prepare(**bad)

    def test_13_recipient_input_is_strict(self):
        for target in ('+5511999999999','1199999999 ', '123','1'*16,
                       'user@domain','',None,123456,True):
            with self.subTest(to=target),self.assertRaises(ValueError):
                self.make(recipient=target)

    def test_14_phone_id_cannot_be_url_or_primary_alias(self):
        for phone in ('primary','123/../123','https://evil.test','', '1'*41):
            with self.subTest(phone=phone),self.assertRaises(ValueError):
                MetaCloudInteractiveBuilder(
                    clinic_id='fake',phone_number_id=phone,api_version=VERSION)

    def test_15_graph_version_cannot_inject_url(self):
        for version in ('v24.0/../evil','https://example.com','v24.0?x=1',
                        '', '24.0','v999.0',None):
            with self.subTest(version=version),self.assertRaises(ValueError):
                MetaCloudInteractiveBuilder(
                    clinic_id='fake',phone_number_id=PHONE,api_version=version)

    def test_16_malformed_choice_menu_rejected_without_network(self):
        with self.assertRaises(ValueError):
            self.make(choices=(MenuChoice('slot.x','A'),
                               MenuChoice('slot.x','B')))
        with self.assertRaises(ValueError):
            self.make(choices=())
        with self.assertRaises(ValueError):
            self.make(page=-1)

    def test_17_repr_redacts_phone_and_destination_and_message(self):
        d=self.make()
        rendered=repr(d)
        self.assertNotIn(RECIPIENT,rendered)
        self.assertNotIn(PHONE,rendered)
        self.assertNotIn('Qual horario',rendered)
        self.assertIn('prepared_only=True',rendered)

    def test_18_draft_is_frozen(self):
        d=self.make()
        with self.assertRaises(FrozenInstanceError):
            d.recipient='other'

    def test_19_receipt_only_means_provider_accepted(self):
        raw=json.dumps({
            'messaging_product':'whatsapp',
            'contacts':[{'input':RECIPIENT,'wa_id':RECIPIENT}],
            'messages':[{'id':'wamid.HBgLNTUxMTk5OTk5OTk5ORUCABIYFjN'}]
        }).encode()
        result=inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)
        self.assertTrue(result['provider_acceptance_recorded'])
        self.assertFalse(result['delivered'])
        self.assertFalse(result['read'])
        self.assertTrue(result['provider_status_webhook_required'])
        self.assertEqual(result['messages_sent_by_this_function'],0)

    def test_20_receipt_of_other_recipient_rejected(self):
        raw=json.dumps({
            'messaging_product':'whatsapp',
            'contacts':[{'wa_id':'5511888888888'}],
            'messages':[{'id':'wamid.valid.example'}]
        }).encode()
        with self.assertRaises(ValueError):
            inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)

    def test_21_duplicate_response_fields_are_rejected(self):
        raw=('{"messaging_product":"whatsapp","messages":[{"id":"wamid.test"}],'
             '"messages":[{"id":"wamid.test"}],"contacts":[{"wa_id":"'+RECIPIENT+'"}]}').encode()
        with self.assertRaises(ValueError):
            inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)

    def test_22_missing_or_malformed_receipts_rejected(self):
        cases=(b'',b'[]',b'{}',b'{"ok":true}',b'not-json',b'null',
               b'{"messaging_product":"whatsapp","contacts":[],"messages":[]}',
               b'{"messaging_product":"whatsapp","contacts":[{"wa_id":"5511999999999"}],'
               b'"messages":[{"id":"not-a-wamid"}]}')
        for raw in cases:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)

    def test_23_infinite_json_and_wrong_recipient_type_are_rejected(self):
        raw=(b'{"messaging_product":"whatsapp","contacts":NaN,'
             b'"messages":[{"id":"wamid.test"}]}')
        with self.assertRaises(ValueError):
            inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)
        with self.assertRaises(ValueError):
            inspect_meta_acceptance(b'{}',expected_recipient='recipient-id')

    def test_24_no_dynamic_transport_method_on_draft(self):
        d=self.make()
        self.assertFalse(hasattr(d,'send'))
        self.assertFalse(hasattr(self.builder,'send'))
        self.assertFalse(hasattr(self.builder,'post'))


    def test_25_accept_base64_meta_provider_receipt_without_marking_delivered(self):
        realistic='wamid.HBgLMTQxMjU1NTA4MjkVAgASGBQzQUNCNjk5RDUwNUZGMUZEM0VBRAA='
        raw=json.dumps({
            'messaging_product':'whatsapp',
            'contacts':[{'wa_id':RECIPIENT}],
            'messages':[{'id':realistic}]
        }).encode()
        report=inspect_meta_acceptance(raw,expected_recipient=RECIPIENT)
        self.assertEqual(report['provider_message_id'],realistic)
        self.assertFalse(report['delivered'])
        self.assertFalse(report['read'])
