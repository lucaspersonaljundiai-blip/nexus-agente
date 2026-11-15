"""Pure config gate only; no upload, send, consent or execution is granted."""
import unittest
from unittest.mock import patch
from test_solo_test_recipient_policy import SoloRecipient
from nexus_adaptacao.current_test_supervisor_wsgi import prepared_environment
from nexus_adaptacao.family_recorded_audio import _config,FLAG,send_after_text_once
from nexus_adaptacao.nia_audio import AudioRejected

class Tests(unittest.TestCase):
    def setUp(self):
        fixture=SoloRecipient('runTest');fixture.setUp()
        self.env=prepared_environment(fixture.env)|{FLAG:'1','NEXUS_META_EVENT_DIGEST_KEY':'k'*40,'NEXUS_META_ACCESS_TOKEN':'t'*40,'NEXUS_META_GRAPH_VERSION':'v23.0'}
        self.phone='5511999999999'
    def test_exact_existing_solo_exception_is_shared_with_audio(self):
        config,roles=_config(self.env,'nexus-piloto',self.phone)
        self.assertEqual(config['recipient'],self.phone);self.assertTrue(config['audio_enabled']);self.assertEqual(roles,('PAI',))
    def test_legacy_and_foreign_solo_bindings_still_refuse_owner(self):
        for change in ({'NEXUS_CURRENT_TEST_SOLO_OWNER_PATIENT_ENABLED':'0'},
            {'NEXUS_SOLO_TEST_RECIPIENT':'5511888888888'},{'RENDER_SERVICE_ID':'foreign'},
            {'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'MEDICO'}):
            with self.subTest(change=change),self.assertRaises(AudioRejected):_config(self.env|change,'nexus-piloto',self.phone)
    def test_flag_off_never_connects_or_sends(self):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service') as db,patch('http.client.HTTPSConnection') as wire:
            self.assertEqual(send_after_text_once(self.env|{FLAG:'0'},clinic_id='nexus-piloto',sender=self.phone,event_digest='a'*64)['state'],'disabled')
            db.assert_not_called();wire.assert_not_called()
    def test_config_does_not_replace_fresh_consent_and_reply_proof(self):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=PermissionError('synthetic no claim')) as db,patch('http.client.HTTPSConnection') as wire:
            result=send_after_text_once(self.env,clinic_id='nexus-piloto',sender=self.phone,event_digest='a'*64)
            self.assertEqual(result['state'],'audio_unconfirmed_text_preserved');db.assert_called_once();wire.assert_not_called()
