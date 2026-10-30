"""Offline signed-webhook diagnostics; persistence/provider access forbidden."""
import hashlib
import hmac
import io
import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from nexus_adaptacao import family_contacts_pg as contacts
from nexus_adaptacao import meta_webhook_application as webhook


class Tests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('socket.socket',side_effect=AssertionError('offline only')))
        self.persist=self.stack.enter_context(patch.object(contacts,'persist_owner_command',
            side_effect=AssertionError('no persistence expected')))
        self.stack.enter_context(patch.object(webhook._operator_whatsapp,'record_verified_statuses',return_value=False))
        self.env={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':'secret-marker-'+'s'*40,
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'fixture':'1368227223044885'}),
            'NEXUS_META_FAMILY_CONTACTS_ENABLED':'1','NEXUS_META_EVENT_DIGEST_KEY':'key-marker-'+'k'*40,
            'NEXUS_META_TEST_PHONE_NUMBER_ID':'1368227223044885',
            'NEXUS_META_ALLOWED_TEST_SENDER':'5511999999999','NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
        self.stack.enter_context(patch.dict(os.environ,self.env,clear=True))

    def raw(self,text='NEXUS CADASTRAR INVALID 5511888888888',sender='5511999999999',event_id='fixture-private-id'):
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{
            'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':'1368227223044885'},
            'messages':[{'type':'text','from':sender,'id':event_id,'text':{'body':text}}]}}]}]}).encode()

    def call(self,raw,signature=None):
        signature=signature or 'sha256='+hmac.new(self.env['NEXUS_META_APP_SECRET'].encode(),raw,hashlib.sha256).hexdigest()
        env={'PATH_INFO':webhook.PATH,'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json',
            'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':signature}
        response=[]
        body=b''.join(webhook.application(env,lambda status,headers:response.append((status,headers))))
        return response[0][0],body

    def assert_private(self,logs):
        for forbidden in ('5511999999999','5511888888888','fixture-private-id','secret-marker',
                          'key-marker','NEXUS CADASTRAR','postgresql://','Traceback'):
            self.assertNotIn(forbidden,logs)

    def test_bad_command_and_bad_configuration_are_distinct_same_http(self):
        with self.assertLogs('nexus.meta.family',level='WARNING') as captured:
            self.assertEqual(self.call(self.raw()),('400 Bad Request',b'invalid_request'))
        self.assertIn('reason=command_syntax',captured.output[0]);self.assert_private(str(captured.output))
        for key,value,reason in [('NEXUS_META_EVENT_DIGEST_KEY','short','config_digest_key_or_clinic'),
                                 ('NEXUS_META_ALLOWED_TEST_SENDER','bad','config_owner')]:
            with self.subTest(key=key),patch.dict(os.environ,{key:value}),self.assertLogs('nexus.meta.family',level='WARNING') as captured:
                self.assertEqual(self.call(self.raw()),('400 Bad Request',b'invalid_request'))
            self.assertIn('reason='+reason,captured.output[0]);self.assert_private(str(captured.output))
        self.persist.assert_not_called()

    def test_database_configuration_is_classified_without_connecting(self):
        self.persist.side_effect=None;self.persist.wraps=None
        # Use the real preconnection DSN validator, not a fabricated exception.
        self.persist.side_effect=self.original_persist
        with patch.dict(os.environ,{'NEXUS_META_POSTGRES_DSN':''}),self.assertLogs('nexus.meta.family',level='WARNING') as captured:
            self.assertEqual(self.call(self.raw('NEXUS CADASTRAR PAI 5511888888888')),('400 Bad Request',b'invalid_request'))
        self.assertIn('reason=config_database',captured.output[0]);self.assert_private(str(captured.output))

    def test_denials_keep_403_and_do_not_persist(self):
        for env,raw,reason in [({'NEXUS_META_TEST_PHONE_NUMBER_ID':'wrong'},self.raw(),'config_test_phone'),
                              ({},self.raw(sender='5511888888888'),'request_sender')]:
            with patch.dict(os.environ,env),self.assertLogs('nexus.meta.family',level='WARNING') as captured:
                self.assertEqual(self.call(raw),('403 Forbidden',b'forbidden'))
            self.assertIn('result=unauthorized reason='+reason,captured.output[0]);self.assert_private(str(captured.output))
        self.persist.assert_not_called()

    def test_bad_signature_never_reaches_registration_diagnostics(self):
        with patch.object(contacts,'ingest_owner_command') as ingest,self.assertLogs('nexus.meta.lab',level='WARNING'):
            self.assertEqual(self.call(self.raw(),signature='sha256'+'='+'0'*64),('403 Forbidden',b'forbidden'))
            ingest.assert_not_called()

    def test_unclassified_exception_never_logs_its_text_or_traceback(self):
        for exc in (ValueError('secret-marker 5511888888888 fixture-private-id'),
                    TypeError('key-marker payload'),KeyError('5511999999999')):
            with patch.object(contacts,'ingest_owner_command',side_effect=exc),self.assertLogs('nexus.meta.family',level='WARNING') as captured:
                self.assertEqual(self.call(self.raw()),('400 Bad Request',b'invalid_request'))
            self.assertIn('reason=unclassified_validation',captured.output[0]);self.assert_private(str(captured.output))

    def test_participant_consent_is_not_an_admin_command(self):
        with self.assertRaises(contacts.NotFamilyCommand):contacts.parse_owner_command(self.raw('ACEITO'),
            owner=self.env['NEXUS_META_ALLOWED_TEST_SENDER'],phone_id=self.env['NEXUS_META_TEST_PHONE_NUMBER_ID'],
            digest_key=self.env['NEXUS_META_EVENT_DIGEST_KEY'].encode(),clinic_id='fixture')
        self.persist.assert_not_called()

    def test_valid_registration_intent_unchanged(self):
        raw=self.raw('NEXUS CADASTRAR PAI 5511888888888')
        intent=contacts.parse_owner_command(raw,owner=self.env['NEXUS_META_ALLOWED_TEST_SENDER'],
            phone_id=self.env['NEXUS_META_TEST_PHONE_NUMBER_ID'],digest_key=self.env['NEXUS_META_EVENT_DIGEST_KEY'].encode(),clinic_id='fixture')
        self.assertEqual(intent['action'],'register');self.assertEqual(intent['role'],'PAI')
        self.assertNotIn('consent_confirmed',intent)
        self.assertNotIn('5511888888888',str(intent));self.persist.assert_not_called()


Tests.original_persist=staticmethod(contacts.persist_owner_command)
if __name__=='__main__':unittest.main()
