"""Real existing attempt/result transactions; Meta and authority are mocked."""
import json
import sqlite3
import unittest
from unittest.mock import Mock,patch

from nexus_adaptacao import operator_home_menu as menu
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as operator
import test_operator_whatsapp_send as operator_fixture


class OwnerMenuTests(unittest.TestCase):
    def setUp(self):
        self.fixture=operator_fixture.OperatorSenderTests();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.env=dict(self.fixture.env)
        self.env[menu.FLAG]='1'
        self.env['NEXUS_META_ALLOWED_TEST_SENDER']=self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO']
        self.request_id='owner-home-test-20261114-v1'
    def send(self,**kwargs):
        return menu.send_home_menu_once(self.env,request_id=self.request_id,
            current_authority=kwargs.pop('current_authority',lambda:True),**kwargs)

    def test_claim_is_committed_before_one_native_list_and_accepted_is_not_delivery(self):
        def transmit(suffix,data,content_type,upload):
            with sqlite3.connect(self.fixture.path) as con:
                self.assertEqual(con.execute('SELECT state FROM nexus_operator_whatsapp_attempts').fetchone(),('attempted',))
            payload=json.loads(data)
            self.assertEqual(payload['to'],self.env['NEXUS_META_ALLOWED_TEST_SENDER'])
            self.assertEqual(payload['interactive']['type'],'list')
            self.assertEqual(len(payload['interactive']['action']['sections'][0]['rows']),4)
            self.assertEqual((suffix,content_type,upload),('messages','application/json',False))
            return audio.GraphResult('accepted','wamid.owner-menu-fixture')
        with patch.object(audio.MetaAudioTransport,'_post',side_effect=transmit) as wire:
            first=self.send();second=self.send()
        self.assertTrue(first['provider_accepted']);self.assertFalse(first['delivery_confirmed'])
        self.assertEqual(second['external_attempts_this_call'],0);self.assertEqual(wire.call_count,1)

    def test_disabled_menu_and_other_recipient_or_phone_fail_before_http(self):
        for key,value in ((menu.FLAG,'0'),('NEXUS_META_ALLOWED_TEST_SENDER','5511900000002'),('NEXUS_META_TEST_PHONE_NUMBER_ID','12345678')):
            original=self.env[key];self.env[key]=value
            with patch.object(audio.MetaAudioTransport,'_post') as wire:
                with self.assertRaises((audio.AudioRejected,operator.SendError)):self.send()
                wire.assert_not_called()
            self.env[key]=original

    def test_no_current_authority_creates_no_attempt(self):
        with patch.object(audio.MetaAudioTransport,'_post') as wire:
            with self.assertRaises(audio.AudioRejected):self.send(current_authority=lambda:False)
            wire.assert_not_called()
        with sqlite3.connect(self.fixture.path) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_operator_whatsapp_attempts').fetchone(),(0,))

    def test_authority_lost_after_claim_keeps_it_consumed_without_http(self):
        with patch.object(audio.MetaAudioTransport,'_post') as wire:
            first=self.send(current_authority=Mock(side_effect=[True,False]));second=self.send()
            wire.assert_not_called()
        self.assertEqual(first['state'],'authority_lost');self.assertFalse(first['retry_allowed'])
        self.assertEqual(second['external_attempts_this_call'],0)

    def test_unknown_provider_result_never_retries(self):
        with patch.object(audio.MetaAudioTransport,'_post',return_value=audio.GraphResult('unknown')) as wire:
            first=self.send();second=self.send()
        self.assertFalse(first['provider_accepted']);self.assertEqual(first['state'],'unknown')
        self.assertEqual(wire.call_count,1);self.assertEqual(second['external_attempts_this_call'],0)

    def test_private_receipt_failure_preserves_acceptance_uncertainty_no_replay(self):
        with patch.object(audio.MetaAudioTransport,'_post',return_value=audio.GraphResult('accepted','wamid.owner-menu-fixture')) as wire:
            result=self.send(private_receipt_sink=Mock(side_effect=RuntimeError('PRIVATE')))
            self.send()
        self.assertTrue(result['provider_accepted']);self.assertFalse(result['result_persisted'])
        self.assertFalse(result['retry_allowed']);self.assertNotIn('PRIVATE',str(result))
        self.assertEqual(wire.call_count,1)

    def test_public_operator_endpoint_remains_text_only(self):
        document=dict(self.fixture.doc,interactive={'type':'list'})
        status,result=self.fixture.request(document)
        self.assertEqual(status,'400 Bad Request')

    def test_provider_rejection_is_retained_and_not_retried(self):
        with patch.object(audio.MetaAudioTransport,'_post',return_value=audio.GraphResult('rejected',error_code=190)) as wire:
            first=self.send();second=self.send()
        self.assertEqual(first['provider_error_code'],190);self.assertEqual(wire.call_count,1)
        self.assertEqual(second['external_attempts_this_call'],0)


if __name__=='__main__':unittest.main()
