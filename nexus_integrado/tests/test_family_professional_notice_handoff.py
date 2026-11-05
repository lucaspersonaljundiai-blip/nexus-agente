"""Actual handoff/worker/journal/patient and professional sender, simulated I/O.

SQLite translates the repositories; Google/Meta and authority records remain
fixtures. This is not real PostgreSQL, OAuth, provider delivery or E2E approval.
"""
import hashlib
import importlib
import json
import sqlite3
import unittest
from unittest.mock import patch

import test_family_ephemeral_recipient as handoff_fixture
from nexus_adaptacao import operator_whatsapp_send as operator
from nexus_adaptacao import family_pilot_send_once as patient


class HandoffNoticeTests(unittest.TestCase):
    def setUp(self):
        self.f=handoff_fixture.Tests('runTest')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        # Import-safety regressions can reload this module after unittest has
        # discovered us. Patch the current module used by the actual handoff.
        self.patient_module=importlib.import_module('nexus_adaptacao.family_pilot_send_once')
        # The older handoff fixture implements fetchone only; both durable
        # receipt ledgers use the standard DB-API fetchall method as well.
        fetchall=patch.object(handoff_fixture.renewal.Cursor,'fetchall',
                             lambda cur:cur.cur.fetchall(),create=True)
        fetchall.start();self.addCleanup(fetchall.stop)
        self.env=self.f.send_env
        self.env.update({
            'NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED':'1',
            'NEXUS_OPERATOR_WHATSAPP_ENABLED':'1',
            'NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO':'5511900000009',
            'NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256':hashlib.sha256(b'fixture-operator').hexdigest(),
            'NEXUS_META_TEST_CLINIC_ID':'nexus-piloto',
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':operator.TEST_PHONE_ID}),
        })
        with sqlite3.connect(self.f.f.f.path) as db:
            for statement in operator._SCHEMA:db.execute(statement)
        self.operator_connect=patch.object(operator,'_connect',lambda config:self.f.f.connect())
        self.operator_connect.start();self.addCleanup(self.operator_connect.stop)

    def dispatch(self):
        one,two,three=self.f.fake_send()
        with one,two,three:
            return self.f.dispatch()

    def test_same_applied_operation_patient_then_professional_and_receipt(self):
        self.f.capture()
        observed=[]
        def professional(config,document):
            with sqlite3.connect(self.f.f.f.path) as db:
                journal=db.execute('SELECT state FROM nexus_family_calendar_writes').fetchone()
                delivery=db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()
            self.assertEqual(journal,('applied',))
            self.assertEqual(delivery,('accepted',))
            self.assertEqual(document['to'],self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO'])
            self.assertNotEqual(document['to'],handoff_fixture.PATIENT)
            observed.append(document['request_id'])
            return 'accepted','wamid.professional-fixture',None
        with patch.object(operator,'_post_once',side_effect=professional) as post:
            result=self.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertTrue(result['professional_notice']['provider_accepted'])
        self.assertFalse(result['professional_notice']['delivery_confirmed'])
        self.assertEqual(post.call_count,1)
        self.assertEqual(self.f.f.calls.count('POST'),1)
        with self.assertRaises(PermissionError):self.f.dispatch()
        raw=json.dumps({'entry':[{'changes':[{'value':{
            'metadata':{'phone_number_id':operator.TEST_PHONE_ID},
            'statuses':[{'id':'wamid.professional-fixture',
                         'recipient_id':self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO'],
                         'status':'delivered'}]}}]}]}).encode()
        self.assertTrue(operator.record_verified_statuses(raw,'nexus-piloto',self.env))
        self.assertTrue(operator.status(operator._config(self.env),observed[0])['delivery_confirmed'])

    def test_unknown_google_never_calls_either_sender(self):
        self.f.capture();self.f.f.timeout=True
        with patch.object(operator,'_post_once') as professional, \
                patch.object(self.patient_module,'send_prepared_reply_once') as patient_send:
            with self.assertRaises(PermissionError):self.f.dispatch()
        professional.assert_not_called();patient_send.assert_not_called()

    def test_patient_uncertain_or_unlinked_blocks_professional_without_replay(self):
        self.f.capture()
        patient_result={'meta_accepted':False,'receipt_link_persisted':False}
        with patch.object(self.patient_module,'send_prepared_reply_once',return_value=patient_result), \
                patch.object(operator,'_post_once') as post:
            result=self.f.dispatch()
            with self.assertRaises(PermissionError):self.f.dispatch()
        self.assertFalse(result['meta_accepted'])
        self.assertFalse(result['receipt_link_persisted'])
        self.assertEqual(result['professional_notice']['state'],'reconciliation_required')
        self.assertFalse(result['professional_notice']['retry_allowed'])
        post.assert_not_called()

    def test_patient_accepted_without_durable_receipt_blocks_professional(self):
        self.f.capture()
        with patch.object(self.patient_module,'send_prepared_reply_once',return_value={
                'meta_accepted':True,'receipt_link_persisted':False}), \
                patch.object(operator,'_post_once') as post:
            result=self.f.dispatch()
            with self.assertRaises(PermissionError):self.f.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertFalse(result['receipt_link_persisted'])
        self.assertEqual(result['professional_notice']['state'],'reconciliation_required')
        post.assert_not_called()

    def test_actual_patient_timeout_blocks_professional_and_stays_unknown(self):
        self.f.capture()
        with patch.object(handoff_fixture.Response,'read',side_effect=TimeoutError), \
                patch.object(operator,'_post_once') as post:
            result=self.dispatch()
            with self.assertRaises(PermissionError):self.f.dispatch()
        self.assertFalse(result['meta_accepted'])
        self.assertFalse(result['receipt_link_persisted'])
        self.assertEqual(result['professional_notice']['external_attempts_this_call'],0)
        with sqlite3.connect(self.f.f.f.path) as db:
            self.assertEqual(db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(),('unknown',))
            self.assertEqual(db.execute('SELECT count(*) FROM nexus_operator_whatsapp_attempts').fetchone(),(0,))
        post.assert_not_called()

    def test_actual_patient_receipt_write_failure_blocks_professional(self):
        self.f.capture()
        with patch('nexus_adaptacao.family_pilot_receipts.bind_accepted_reply',side_effect=RuntimeError), \
                patch.object(operator,'_post_once') as post:
            result=self.dispatch()
            with self.assertRaises(PermissionError):self.f.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertFalse(result['receipt_link_persisted'])
        self.assertEqual(result['professional_notice']['state'],'reconciliation_required')
        self.assertFalse(result['professional_notice']['retry_allowed'])
        post.assert_not_called()

    def test_default_off_preserves_patient_result(self):
        self.env.pop('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED')
        self.f.capture()
        with patch.object(operator,'_post_once') as post:
            result=self.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertNotIn('professional_notice',result)
        post.assert_not_called()

    def test_professional_unknown_does_not_replay_or_erase_patient_result(self):
        self.f.capture()
        with patch.object(operator,'_post_once',return_value=('unknown',None,None)) as post:
            result=self.dispatch()
            with self.assertRaises(PermissionError):self.f.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertEqual(result['professional_notice']['state'],'unknown')
        self.assertFalse(result['professional_notice']['retry_allowed'])
        self.assertEqual(post.call_count,1)

    def test_authority_revoked_after_patient_prevents_professional_send(self):
        self.f.capture()
        real_send=self.patient_module.send_prepared_reply_once
        def revoke(*args,**kwargs):
            result=real_send(*args,**kwargs)
            self.f.f.a.row[2]=True
            return result
        with patch.object(self.patient_module,'send_prepared_reply_once',side_effect=revoke), \
                patch.object(operator,'_post_once') as post:
            result=self.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertEqual(result['professional_notice']['state'],'reconciliation_required')
        post.assert_not_called()


if __name__=='__main__':unittest.main()
