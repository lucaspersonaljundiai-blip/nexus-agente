import unittest
from unittest.mock import patch
from nexus_adaptacao.current_test_supervisor_wsgi import REQUIRED,SERVICE,HOST
from nexus_adaptacao.solo_test_recipient_policy import permits_owner_patient
from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once


class SoloRecipient(unittest.TestCase):
    def setUp(self):
        self.env=dict(REQUIRED,RENDER_SERVICE_ID=SERVICE,NEXUS_GOOGLE_ENROLLMENT_HOST=HOST,
            NEXUS_GOOGLE_ENROLLMENT_PASSWORD='p'*43,NEXUS_SOLO_TEST_RECIPIENT='5511999999999',
            NEXUS_META_ALLOWED_TEST_SENDER='5511999999999',NEXUS_OPERATOR_PILOT_RUN_ID='fixture-run',
            NEXUS_META_TEST_PHONE_NUMBER_ID='1368227223044885',NEXUS_CURRENT_TEST_SOLO_OWNER_PATIENT_ENABLED='1')
    def permits(self,env=None,**kw):return permits_owner_patient(self.env if env is None else env,clinic_id=kw.get('clinic_id','nexus-piloto'),sender=kw.get('sender','5511999999999'))
    def test_only_exact_explicit_current_test_binding(self):self.assertTrue(self.permits())
    def test_default_and_foreign_targets_refused(self):
        for change in ({'NEXUS_CURRENT_TEST_SOLO_OWNER_PATIENT_ENABLED':'0'},
            {'RENDER_SERVICE_ID':'foreign'},{'NEXUS_META_TEST_PHONE_NUMBER_ID':'other'},
            {'NEXUS_SOLO_TEST_RECIPIENT':'5511888888888'},
            {'NEXUS_META_ALLOWED_TEST_SENDER':'5511888888888'},
            {'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'MEDICO'},
            {'NEXUS_GOOGLE_ORIGIN':'https://other.example'},
            {'NEXUS_GOOGLE_ENROLLMENT_HOST':'external'},
            {'PILOT_DATABASE_ADMIN_DSN':'forbidden'},
            {'NEXUS_OPERATOR_RUN_PROFILE':'two-hour-v1'}):
            with self.subTest(change=change):self.assertFalse(self.permits(self.env|change))
        self.assertFalse(self.permits(clinic_id='other'))
        self.assertFalse(self.permits(sender='5511888888888'))
    def test_all_existing_current_profile_gates_remain_required(self):
        for key in REQUIRED:
            with self.subTest(key=key):self.assertFalse(self.permits(self.env|{key:'0'}))
    def test_exception_does_not_skip_existing_durable_consent_claim(self):
        from nexus_adaptacao.current_test_supervisor_wsgi import prepared_environment
        env=prepared_environment(self.env)|dict(NEXUS_META_EVENT_DIGEST_KEY='k'*40,NEXUS_META_ACCESS_TOKEN='t'*40,
            NEXUS_META_GRAPH_VERSION='v23.0')
        # Reaching the unchanged DB boundary is mandatory; no transport occurs
        # when a fresh consenting reply cannot be established there.
        with (patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=PermissionError('fixture no claim')) as connect,
             patch('urllib.request.build_opener') as transport):
            with self.assertRaises(PermissionError):send_prepared_reply_once(env,clinic_id='nexus-piloto',sender='5511999999999',event_digest='a'*64)
            self.assertEqual(connect.call_count,1);transport.assert_not_called()
    def test_legacy_owner_refused_before_database(self):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service') as connect:
            with self.assertRaisesRegex(PermissionError,'Owner is not a pilot recipient'):
                send_prepared_reply_once(self.env|{'NEXUS_CURRENT_TEST_SOLO_OWNER_PATIENT_ENABLED':'0'},clinic_id='nexus-piloto',sender='5511999999999',event_digest='a'*64)
            connect.assert_not_called()


if __name__=='__main__':unittest.main()
