"""Canonical NXS8C messages and authenticated new-action scope."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import unittest

from scripts.v8_booking_change_protocol import (action_token,build_message,validate_change_message,verify_reply)
from scripts.v8_booking_changes import iso
from tests.test_v8_booking_changes import fixture,signed,inspect,presentation,NOW,KEY,SECRET,MemoryStore


class BookingChangeProtocolTests(unittest.TestCase):
    def test_plain_request_and_foreign_token_never_become_confirmation(self):
        origin,operation,*_=fixture()
        for word,kind in (('cancelar','REQUEST_CANCEL'),('remarcar','REQUEST_RESCHEDULE'),('sim','IGNORED'),('confirmar','IGNORED')):
            self.assertEqual(inspect(origin,*signed(origin,text=word))['kind'],kind)
        for token in ('NXS8S.'+'a'*64,'NXS8I.'+'a'*64,'garbage'):
            self.assertEqual(inspect(origin,*signed(origin,token=token,context='wamid.p'))['kind'],'IGNORED')

    def test_free_text_is_understood_but_only_opens_a_review(self):
        from scripts.v8_booking_change_protocol import classify_text
        cases={'Quero cancelar uma consulta':'REQUEST_CANCEL','quero desmarcar':'REQUEST_CANCEL',
            'Não vou poder ir':'REQUEST_CANCEL','ok, pode cancelar, obrigada!':'REQUEST_CANCEL',
            'quero remarcar para outro dia':'REQUEST_RESCHEDULE','preciso trocar o horário':'REQUEST_RESCHEDULE',
            'outro horário':'REQUEST_RESCHEDULE','qual o status?':'QUERY'}
        for text,kind in cases.items():
            self.assertEqual(classify_text(text),kind,text)
        for text in ('Não quero cancelar','não posso cancelar','cancelar ou remarcar','sim','confirmar',
                'oi','Teste','',' ','x'*400,None,123):
            self.assertIsNone(classify_text(text),text)
        origin,*_=fixture()
        self.assertEqual(inspect(origin,*signed(origin,text='Quero cancelar uma consulta'))['kind'],'REQUEST_CANCEL')

    def test_actions_bind_every_booking_revision_recipient_target_and_prompt_field(self):
        origin,operation,*_=fixture('RESCHEDULE')
        message=build_message(operation,'offer',KEY,origin.patient_sender,presentation=presentation())
        action=message.actions[0]
        changes={'change_id':'different','session_id':'foreign','clinic_id':'another','origin_sha256':'0'*64,
            'booking_id':'foreign:booking','booking_revision':4,'event_id':'another','expected_etag':'"v8"',
            'request_sha256':'b'*64,'target_sha256':'c'*64,'message_key':'changed','phase':'PATIENT_REVIEW',
            'recipient_digest':'d'*64,'choice':'another','expires_at':iso(NOW+timedelta(minutes=4))}
        for key,value in changes.items():
            with self.subTest(field=key):self.assertNotEqual(action['token'],action_token({**action,key:value},digest_key=KEY))
        self.assertTrue(action['token'].startswith('NXS8C.'))
        with self.assertRaises(ValueError):action_token({**action,'role':'PATIENT','action':'APPROVE'},digest_key=KEY)
        with self.assertRaises(ValueError):action_token({**action,'booking_revision':True},digest_key=KEY)

    def test_options_are_complete_dates_and_every_message_has_exact_approved_image(self):
        origin,operation,*_=fixture('RESCHEDULE')
        message=build_message(operation,'offer',KEY,origin.patient_sender,presentation=presentation())
        self.assertEqual(len(message.actions),3)
        self.assertIn('20/11/2026 às',message.payload['interactive']['body']['text'])
        self.assertEqual(message.payload['interactive']['header'],{'type':'image','image':{'id':presentation()['media_id']}})
        with self.assertRaises(PermissionError):build_message(operation,'offer',KEY,origin.patient_sender,presentation=None)
        with self.assertRaises(PermissionError):build_message(operation,'offer',KEY,origin.patient_sender,presentation={**presentation(),'asset_sha256':'0'*64})

    def test_transport_validator_reconstructs_payload_and_catches_mutation(self):
        origin,operation,*_=fixture()
        message=build_message(operation,'cancel_review',KEY,origin.patient_sender,presentation=presentation())
        self.assertEqual(validate_change_message(message,recipient=origin.patient_sender,phone_id=origin.phone_id,digest_key=KEY),message.payload)
        for mutation in ('body','recipient','token','image'):
            changed=deepcopy(message)
            if mutation=='body':changed.payload['interactive']['body']['text']='Different intent'
            elif mutation=='recipient':changed.payload['to']='5511000000000'
            elif mutation=='token':changed.payload['interactive']['action']['buttons'][0]['reply']['id']='NXS8S.'+'a'*64
            else:changed.presentation['media_id']='99999999999'
            with self.subTest(mutation=mutation),self.assertRaises(PermissionError):
                validate_change_message(changed,recipient=origin.patient_sender,phone_id=origin.phone_id,digest_key=KEY)

    def test_reply_requires_accepted_current_prompt_correct_context_and_nonexpired_episode(self):
        origin,op,raw,sig,*_=fixture();store=MemoryStore(op,raw,sig)
        message=build_message(op,'cancel_review',KEY,origin.patient_sender,presentation=presentation())
        row=dict(message.as_dict(),phase=op['phase'],state='ACCEPTED',provider_id='wamid.prompt',attempted_at=NOW,
            operation_revision=op['revision'])
        raw,sig=signed(origin,token=message.actions[0]['token'],context='wamid.prompt',when=NOW+timedelta(seconds=3))
        self.assertEqual(verify_reply(op,[row],raw,sig,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=3))['action'],'CONFIRM')
        for changed in ({**row,'state':'ATTEMPTED'},{**row,'provider_id':'wamid.other'},
                {**row,'attempted_at':NOW+timedelta(seconds=30)}):
            with self.assertRaises(PermissionError):verify_reply(op,[changed],raw,sig,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=3))
        with self.assertRaises(PermissionError):verify_reply(op,[row],raw,sig,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(minutes=6))


if __name__=='__main__':unittest.main()
