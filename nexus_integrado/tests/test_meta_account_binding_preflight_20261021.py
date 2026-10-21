"""Configuration-only Meta app/WABA/phone routing tests. No live Meta calls."""
from dataclasses import FrozenInstanceError
import unittest

from nexus_adaptacao.meta_account_binding_preflight import (
    MetaPhoneBinding,prepare_clinic_bindings,
)

CALLBACK='https://nexus-demo-sandbox.onrender.com/integrations/meta/webhook'


class MetaAccountBindingPreflightTests(unittest.TestCase):
    def binding(self,**fields):
        base={
            'clinic_id':'clinic-a',
            'app_id':'12345678901',
            'waba_id':'23456789012',
            'phone_number_id':'34567890123',
            'graph_version':'v24.0',
            'https_callback_url':CALLBACK,
        }
        return MetaPhoneBinding(**{**base,**fields})

    def test_01_valid_existing_meta_account_can_be_described(self):
        b=self.binding()
        self.assertEqual(b.clinic_id,'clinic-a')
        self.assertEqual(prepare_clinic_bindings((b,))['clinics_configured_structurally'],1)

    def test_02_endpoints_match_meta_cloud_shapes_without_calling(self):
        p=self.binding().endpoints()
        self.assertEqual(p['list_waba_phones'],
            'GET https://graph.facebook.com/v24.0/23456789012/phone_numbers')
        self.assertEqual(p['subscribe_waba'],
            'POST https://graph.facebook.com/v24.0/23456789012/subscribed_apps')
        self.assertEqual(p['send_message'],
            'POST https://graph.facebook.com/v24.0/34567890123/messages')
        self.assertEqual(p['callback_path'],'/integrations/meta/webhook')
        self.assertFalse(p['call_performed'])
        self.assertFalse(p['automatic_send_allowed'])

    def test_03_two_clinics_may_share_app_and_waba_with_distinct_phones(self):
        a=self.binding()
        b=self.binding(clinic_id='clinic-b',phone_number_id='45678901234')
        p=prepare_clinic_bindings((a,b))
        self.assertEqual(p['meta_apps'],1)
        self.assertEqual(p['clinics_configured_structurally'],2)
        self.assertTrue(p['provider_phone_ids_unique'])
        self.assertFalse(p['live_whatsapp_connected'])

    def test_04_phone_id_cannot_route_to_multiple_clinics(self):
        a=self.binding()
        b=self.binding(clinic_id='clinic-b')
        with self.assertRaises(ValueError):
            prepare_clinic_bindings((a,b))

    def test_05_same_clinic_cannot_silently_bind_multiple_phones(self):
        a=self.binding()
        b=self.binding(phone_number_id='45678901234')
        with self.assertRaises(ValueError):
            prepare_clinic_bindings((a,b))

    def test_06_one_app_cannot_have_conflicting_webhook_urls(self):
        a=self.binding()
        b=self.binding(clinic_id='clinic-b',phone_number_id='45678901234',
                       https_callback_url='https://nexus.company.com/integrations/meta/webhook')
        with self.assertRaises(ValueError):
            prepare_clinic_bindings((a,b))

    def test_07_different_meta_apps_may_have_distinct_callbacks(self):
        a=self.binding()
        b=self.binding(clinic_id='clinic-b',phone_number_id='45678901234',
                       app_id='56789012345',
                       https_callback_url='https://nexus.company.com/integrations/meta/webhook')
        self.assertEqual(prepare_clinic_bindings((a,b))['meta_apps'],2)

    def test_08_missing_or_non_numeric_meta_ids_rejected(self):
        for field in ('app_id','waba_id','phone_number_id'):
            for v in ('','1234','not-id','12345/other','12345?token=secret',
                      '1'*41,None,345678,True):
                with self.subTest(field=field,value=v),self.assertRaises(ValueError):
                    self.binding(**{field:v})

    def test_09_callback_must_use_https_and_exact_route(self):
        for u in ('http://nexus.company.com/integrations/meta/webhook',
                  'https://nexus.company.com/',
                  'https://nexus.company.com/integrations/meta/webhook/',
                  'https://nexus.company.com/integrations/meta/webhook?token=x',
                  'https://nexus.company.com:8443/integrations/meta/webhook',
                  'https://localhost/integrations/meta/webhook',
                  'https://127.0.0.1/integrations/meta/webhook',
                  'https://[::1]/integrations/meta/webhook',
                  'https://nexus.internal/integrations/meta/webhook',
                  'https://nexus.company.com@evil.com:8443/integrations/meta/webhook',
                  'https://evil.com@trusted.com/integrations/meta/webhook',
                  'https://nexus.company.com/integrations/meta/%77ebhook',
                  'https://user:pass@nexus.company.com/integrations/meta/webhook'):
            with self.subTest(url=u),self.assertRaises(ValueError):
                self.binding(https_callback_url=u)

    def test_10_callbacks_are_structurally_checked_not_tls_verified(self):
        status=prepare_clinic_bindings((self.binding(),))
        self.assertTrue(status['all_callbacks_structurally_https'])
        self.assertFalse(status['webhook_delivery_verified'])
        self.assertFalse(status['ids_owned_or_authenticated_with_meta'])
        self.assertFalse(status['app_subscription_verified'])
        self.assertFalse(status['send_permissions_verified'])

    def test_11_graph_versions_reject_injection(self):
        for v in ('',None,'24.0','v24.0/../x','v24.0?x=1','https://evil',
                  'v999.0','v1.1',123):
            with self.subTest(version=v),self.assertRaises(ValueError):
                self.binding(graph_version=v)

    def test_12_reject_invalid_clinic_identifiers(self):
        for v in ('',None,'Clinic A','other/path',True,'a','a'*65):
            with self.subTest(clinic=v),self.assertRaises(ValueError):
                self.binding(clinic_id=v)

    def test_13_reject_empty_non_tuple_and_untrusted_items(self):
        for bs in ([],(),[self.binding()],('not-a-binding',),None):
            with self.subTest(bindings=bs),self.assertRaises((ValueError,TypeError)):
                prepare_clinic_bindings(bs)

    def test_14_callback_does_not_appear_in_object_repr(self):
        b=self.binding()
        self.assertNotIn('nexus-demo-sandbox.onrender.com',repr(b))

    def test_15_binding_is_immutable_and_cannot_claim_connected(self):
        b=self.binding()
        with self.assertRaises(FrozenInstanceError):
            b.waba_id='99999'
        p=prepare_clinic_bindings((b,))
        self.assertEqual(p['network_calls'],0)
        self.assertEqual(p['messages_sent'],0)
        self.assertFalse(p['live_whatsapp_connected'])
        self.assertTrue(p['preproduction_only'])


if __name__=='__main__':
    unittest.main()
