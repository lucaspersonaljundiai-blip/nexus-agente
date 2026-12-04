"""Multi-patient receiver against a real local Postgres with the V8 schema.

Needs NEXUS_TEST_PG_DSN (a disposable database with migrations applied); skipped otherwise.
Fictitious numbers only. Nothing is sent to any provider.
"""
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timezone

from scripts.v8_intake_store import CALENDAR, CLINIC, V8IntakeStore
from scripts.v8_multi_ingress import V8MultiIngress
from scripts.v8_session_protocol import sender_digest
from scripts.v8_session_store import V8SessionStore

DSN = os.environ.get('NEXUS_TEST_PG_DSN')
SECRET, KEY, PHONE = b'a' * 32, b'd' * 32, '1368227223044885'
PRO = '5511900000099'


def envelope(sender, wamid, text='quero marcar uma consulta', now=None):
    now = now or datetime.now(timezone.utc)
    raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'metadata': {'phone_number_id': PHONE},
        'messages': [{'id': wamid, 'from': sender, 'type': 'text', 'timestamp': str(int(now.timestamp())),
                      'text': {'body': text}}]}}]}]}).encode()
    return raw, 'sha256=' + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


@unittest.skipUnless(DSN, 'NEXUS_TEST_PG_DSN required')
class MultiIngressPg(unittest.TestCase):
    def setUp(self):
        os.environ['NEXUS_V8_MULTI_PATIENT'] = 'YES'
        import psycopg
        self.conn = lambda: psycopg.connect(DSN)
        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute("SET session_replication_role = replica")
            for t in ('v8_intake_inbox', 'v8_intake_events', 'v8_intake_outbox', 'v8_intake_states'):
                try:
                    c.execute('TRUNCATE nexus_v7_test.%s CASCADE' % t)
                except Exception:
                    pass
        auth = lambda: True
        self.sess = V8SessionStore(self.conn, current_authority=auth, enabled=True)
        self.intake = V8IntakeStore(self.conn, current_authority=auth, enabled=True)
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_id='prof-1', unit_id='unit-1',
                    professional_sender=PRO, phone_id=PHONE)
        self.ing = V8MultiIngress(store=self.sess, intake_store=self.intake, base_binding=base,
                                  app_secret=SECRET, digest_key=KEY, open_new=True)

    def tearDown(self):
        os.environ.pop('NEXUS_V8_MULTI_PATIENT', None)

    def d(self, n):
        return sender_digest(digest_key=KEY, clinic_id=CLINIC, sender=n)

    def test_public_receiver_without_google_enrollment_reads_ids_from_pilot_session(self):
        # The public receiver has no Google enrollment: professional/unit come from the clinic's pilot session.
        base = dict(clinic_id=CLINIC, calendar_id=CALENDAR, professional_sender=PRO, phone_id=PHONE)
        class Store(V8SessionStore):
            def pilot_identifiers(self, **kw):
                return ('profissional-piloto', 'unidade-piloto')
        ing = V8MultiIngress(store=Store(self.conn, current_authority=lambda: True, enabled=True),
            intake_store=self.intake, base_binding=base, app_secret=SECRET, digest_key=KEY, open_new=True)
        a = '5511933330001'
        raw, sig = envelope(a, 'wamid.noenroll1')
        self.assertEqual(ing.receive(raw, sig), 'ENQUEUED')
        snap = self.intake.snapshot(self.intake.latest_for_sender(clinic_id=CLINIC, calendar_id=CALENDAR,
            sender_digest=self.d(a)))
        self.assertEqual((snap['professional_id'], snap['unit_id']), ('profissional-piloto', 'unidade-piloto'))

    def test_two_new_senders_get_their_own_intake(self):
        a, b = '5511911110001', '5511911110002'
        self.assertEqual(self.ing.receive(*envelope(a, 'wamid.A1')), 'ENQUEUED')
        self.assertEqual(self.ing.receive(*envelope(b, 'wamid.B1')), 'ENQUEUED')
        ia = self.intake.latest_for_sender(clinic_id=CLINIC, sender_digest=self.d(a), calendar_id=CALENDAR)
        ib = self.intake.latest_for_sender(clinic_id=CLINIC, sender_digest=self.d(b), calendar_id=CALENDAR)
        self.assertTrue(ia and ib and ia != ib)
        self.assertEqual(self.intake.snapshot(ia)['binding']['patient_sender'], a)
        self.assertEqual(self.intake.snapshot(ib)['binding']['patient_sender'], b)

    def test_same_sender_reuses_open_attendance_and_redelivery_is_idempotent(self):
        a = '5511911110003'
        self.assertEqual(self.ing.receive(*envelope(a, 'wamid.A1')), 'ENQUEUED')
        i1 = self.intake.latest_for_sender(clinic_id=CLINIC, sender_digest=self.d(a), calendar_id=CALENDAR)
        self.assertEqual(self.ing.receive(*envelope(a, 'wamid.A2')), 'ENQUEUED')
        self.assertEqual(self.ing.receive(*envelope(a, 'wamid.A2')), 'ALREADY_ENQUEUED')
        i2 = self.intake.latest_for_sender(clinic_id=CLINIC, sender_digest=self.d(a), calendar_id=CALENDAR)
        self.assertEqual(i1, i2)

    def test_bad_signature_denied_before_any_state(self):
        raw, sig = envelope('5511911110004', 'wamid.X1')
        with self.assertRaises(PermissionError):
            self.ing.receive(raw, 'sha256=' + '0' * 64)
        self.assertIsNone(self.intake.latest_for_sender(clinic_id=CLINIC,
            sender_digest=self.d('5511911110004'), calendar_id=CALENDAR))

class ReceiverEnvWithoutGoogleKeys(unittest.TestCase):
    def test_receiver_builds_without_any_google_enrollment_or_keys(self):
        import base64
        from scripts.v8_session_wsgi import build_multi_ingress
        env = {'NEXUS_V8_MULTI_PATIENT': 'YES', 'NEXUS_V6_INGRESS_DIGEST_KEY_B64': base64.b64encode(b'd' * 32).decode(),
               'NEXUS_V6_META_APP_SECRET': 'a' * 32, 'NEXUS_V8_PROFESSIONAL_SENDER': '5511900000099',
               'NEXUS_V8_PHONE_ID': '1368227223044885', 'NEXUS_V8_SESSION_INGRESS_ENABLED': 'YES',
               'NEXUS_V8_SESSION_BINDING_JSON': json.dumps(dict(session_id='v8s-solo-20261119-a', clinic_id='clinic-x',
                   calendar_id='cal-x@group.calendar.google.com', sender='5511995814886', phone_id='1368227223044885')),
               'NEXUS_V6_INGRESS_DATABASE_URL': 'postgresql://u:p@localhost/db'}
        ing = build_multi_ingress(env)
        self.assertIsInstance(ing, V8MultiIngress)


if __name__ == '__main__':
    unittest.main()
