"""Adversarial synthetic Meta-to-active-poll binding. NO provider network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context
from nexus_adaptacao.meta_offline_active_poll_bridge import OfflineMetaActivePollBridge

NOW=datetime(2026,10,21,20,0,tzinfo=timezone.utc)
META=b'fake-meta-transport-secret-32-bytes-12345'
SIGN=b'fake-poll-token-signing-secret-32bytes123'
INDEX=b'fake-ledger-digest-key-32bytes-fake123'
PHONES={'clinic-a':'12345678901','clinic-b':'12345678902'}
SENDER='5511999999999'
OTHER='5511888888888'
OUT='wamid.fake.outbound.1234'
IN='wamid.fake.inbound.1234'


def menu():
    return plan_interactive_menu("Qual dia?",(
        MenuChoice('day:1','Segunda'),MenuChoice('day:2','Terca')),page=0)


def signed_event(*,sender=SENDER,clinic='clinic-a',outbound=OUT,
                 inbound=IN,choice='day:1',kind='button_reply',
                 instant=NOW+timedelta(seconds=2)):
    msg={'from':sender,'id':inbound,'timestamp':str(int(instant.timestamp())),
         'type':'interactive','context':{'id':outbound},
         'interactive':{'type':kind,kind:{'id':choice,'title':'Segunda'}}}
    data={'object':'whatsapp_business_account','entry':[{
        'changes':[{'field':'messages','value':{
            'messaging_product':'whatsapp',
            'metadata':{'phone_number_id':PHONES[clinic]},
            'messages':[msg]}}]}]}
    return signed_json(data)


def signed_json(data):
    raw=json.dumps(data,separators=(',',':'),ensure_ascii=False).encode()
    return raw,'sha256='+hmac.new(META,raw,hashlib.sha256).hexdigest()


class MetaActivePollBindingTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'menu.sqlite'
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,signing_secret=SIGN,
            clinic_phone_ids=PHONES)
        self.form=menu()
        self.token=self.seal()

    def seal(self,*,clinic='clinic-a',sender=SENDER,
             at=NOW,form=None):
        return seal_menu_context(
            form or self.form,clinic_id=clinic,
            contact_reference=sender,issued_at=at,
            secret=SIGN,lifetime_seconds=180)

    def register(self,*,clinic='clinic-a',sender=SENDER,
                 outbound=OUT,token=None,form=None,at=NOW+timedelta(seconds=1)):
        return self.bridge.register_fictional_outbound(
            clinic_id=clinic,sender_wa_id=sender,outbound_wamid=outbound,
            token=token or self.token,menu=form or self.form,now=at)

    def receive(self,*,token=None,form=None,at=NOW+timedelta(seconds=3),**changes):
        raw,sig=signed_event(**changes)
        return self.bridge.receive_signed_fictional_reply(
            raw,sig,menu=form or self.form,token=token or self.token,now=at)

    def test_01_signed_click_requires_active_context_and_second_click(self):
        self.assertTrue(self.register()['mock_binding_registered'])
        got=self.receive()
        self.assertTrue(got['first_reply_registered'])
        self.assertTrue(got['requires_second_click'])
        self.assertTrue(got['active_poll_and_provider_context_checked_atomically'])
        self.assertEqual(got['appointments_booked'],0)
        self.assertEqual(got['messages_sent'],0)
        self.assertFalse(got['identity_independently_verified'])
        self.assertFalse(got['provider_ack_allowed'])

    def test_02_replay_same_signed_meta_event_is_idempotent(self):
        self.register()
        self.assertTrue(self.receive()['first_reply_registered'])
        again=self.receive()
        self.assertFalse(again['first_reply_registered'])
        self.assertTrue(again['identical_or_repeated_choice'])
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),1)

    def test_03_unregistered_context_is_rejected(self):
        self.register()
        with self.assertRaises(PermissionError):
            self.receive(outbound='wamid.other.outbound.1234')
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_04_sender_must_match_registered_contact(self):
        self.register()
        with self.assertRaises((PermissionError,ValueError)):
            self.receive(sender=OTHER)
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_05_clinic_isolation_even_if_ids_match(self):
        self.register()
        with self.assertRaises((PermissionError,ValueError)):
            self.receive(clinic='clinic-b')
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_06_superseded_context_denied(self):
        self.register()
        newer=self.seal(at=NOW+timedelta(seconds=1))
        self.register(token=newer,outbound='wamid.new.outbound.1234',
                      at=NOW+timedelta(seconds=2))
        with self.assertRaises(PermissionError):
            self.receive(at=NOW+timedelta(seconds=4))
        got=self.receive(token=newer,outbound='wamid.new.outbound.1234',
                         inbound='wamid.new.inbound.1234',
                         instant=NOW+timedelta(seconds=3),
                         at=NOW+timedelta(seconds=4))
        self.assertTrue(got['first_reply_registered'])

    def test_07_duplicate_outbound_cannot_change_owner_or_generation(self):
        self.register()
        self.assertFalse(self.register()['mock_binding_registered'])
        other_token=self.seal(sender=OTHER)
        with self.assertRaises(PermissionError):
            self.register(sender=OTHER,token=other_token)
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_08_unoffered_choice_is_rejected(self):
        self.register()
        with self.assertRaises(ValueError):
            self.receive(choice='day:999')
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_09_bad_signature_does_not_change_ledger(self):
        self.register()
        raw,sig=signed_event()
        with self.assertRaises(PermissionError):
            self.bridge.receive_signed_fictional_reply(
                raw+b' ',sig,token=self.token,menu=self.form,
                now=NOW+timedelta(seconds=3))
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_10_concurrent_identical_clicks_record_only_once(self):
        self.register()
        with ThreadPoolExecutor(max_workers=6) as pool:
            items=list(pool.map(lambda _:self.receive(),range(10)))
        self.assertEqual(sum(x['first_reply_registered'] for x in items),1)
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),1)

    def test_11_same_provider_inbound_id_with_other_choice_fails(self):
        self.register()
        self.receive()
        with self.assertRaises(PermissionError):
            self.receive(choice='day:2')
        with self.assertRaises(PermissionError):
            self.receive(choice='day:2',inbound='wamid.other.inbound.1234')

    def test_12_old_event_timestamp_is_rejected(self):
        self.register()
        with self.assertRaises(PermissionError):
            self.receive(instant=NOW-timedelta(seconds=1))
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_13_future_event_timestamp_is_rejected(self):
        self.register()
        with self.assertRaises(PermissionError):
            self.receive(instant=NOW+timedelta(minutes=2))
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_14_expired_poll_rejected_without_side_effects(self):
        self.register()
        with self.assertRaises(ValueError):
            self.receive(at=NOW+timedelta(minutes=4),
                         instant=NOW+timedelta(minutes=4))
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_15_text_or_wrong_interactive_type_cannot_consume_click(self):
        self.register()
        with self.assertRaises(ValueError):
            self.receive(kind='list_reply')
        text={'from':SENDER,'id':IN,'timestamp':str(int(NOW.timestamp())),
              'type':'text','text':{'body':'Quero esse dia'}}
        doc={'object':'whatsapp_business_account','entry':[{'changes':[{
             'field':'messages','value':{'messaging_product':'whatsapp',
             'metadata':{'phone_number_id':PHONES['clinic-a']},
             'messages':[text]}}]}]}
        raw,sig=signed_json(doc)
        with self.assertRaises(ValueError):
            self.bridge.receive_signed_fictional_reply(
                raw,sig,menu=self.form,token=self.token,now=NOW+timedelta(seconds=3))

    def test_16_restart_keeps_binding_and_first_click(self):
        self.register()
        self.receive()
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,signing_secret=SIGN,
            clinic_phone_ids=PHONES)
        self.assertFalse(self.receive()['first_reply_registered'])
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),1)

    def test_17_no_plaintext_identity_or_token_or_meta_ids(self):
        self.register()
        self.receive()
        stored=self.path.read_bytes()
        for value in (SENDER,OUT,IN,self.token,'day:1'):
            self.assertNotIn(value.encode(),stored)

    def test_18_missing_outbound_binding_even_if_token_active(self):
        self.ledger.activate_demo_menu(
            token=self.token,menu=self.form,clinic_id='clinic-a',
            contact_reference=SENDER,now=NOW+timedelta(seconds=1),
            signing_secret=SIGN)
        with self.assertRaises(PermissionError):
            self.receive()

    def test_19_choice_for_list_navigation_is_not_a_booking(self):
        opts=tuple(MenuChoice(f'pick:{i}',str(i)) for i in range(12))
        form=plan_interactive_menu('Qual horario?',opts,page=0)
        tok=self.seal(form=form)
        self.register(form=form,token=tok)
        nav=form['navigation_ids']['next']
        got=self.receive(form=form,token=tok,kind='list_reply',choice=nav)
        self.assertEqual(got['action'],'refresh_menu')
        self.assertFalse(got['requires_second_click'])
        self.assertEqual(got['appointments_booked'],0)

    def test_20_two_clinics_can_reuse_same_fake_ids(self):
        self.register()
        other=self.seal(clinic='clinic-b')
        self.register(clinic='clinic-b',token=other)
        self.receive()
        res=self.receive(clinic='clinic-b',token=other)
        self.assertTrue(res['first_reply_registered'])
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),1)
        self.assertEqual(self.ledger.count(clinic_id='clinic-b'),1)

    def test_21_no_network_or_live_booking_capability(self):
        self.register()
        self.receive()
        for forbidden in ('send','post','ack_meta','book','confirm_booking'):
            self.assertFalse(hasattr(self.bridge,forbidden))

    def test_22_same_signed_menu_cannot_bind_a_second_outbound_message(self):
        self.register()
        with self.assertRaises(PermissionError):
            self.register(outbound='wamid.other.outbound.1234')
        self.assertTrue(self.receive()['first_reply_registered'])

    def test_23_reused_outbound_id_does_not_replace_original_active_menu(self):
        self.register()
        newer=self.seal(at=NOW+timedelta(seconds=1))
        with self.assertRaises(PermissionError):
            self.register(token=newer,outbound=OUT,
                          at=NOW+timedelta(seconds=2))
        # A rejected mock provider collision must leave the first menu active.
        self.assertTrue(self.receive(at=NOW+timedelta(seconds=3))[
            'first_reply_registered'])

    def test_24_new_generation_can_bind_a_different_provider_message(self):
        self.register()
        newer=self.seal(at=NOW+timedelta(seconds=1))
        self.register(token=newer,outbound='wamid.new.outbound.1234',
                      at=NOW+timedelta(seconds=2))
        self.assertTrue(self.receive(token=newer,
            outbound='wamid.new.outbound.1234',
            inbound='wamid.new.inbound.1234',
            instant=NOW+timedelta(seconds=3),
            at=NOW+timedelta(seconds=4))['first_reply_registered'])
