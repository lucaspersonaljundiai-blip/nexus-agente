"""Exact deployed WSGI boundary plus actual PostgreSQL, synthetic events only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
from io import BytesIO
import json
import os
import subprocess
import unittest
from unittest.mock import patch

import psycopg
from nexus_adaptacao import meta_webhook_wsgi as app
from nexus_adaptacao.meta_test_pg_inbox import _SCHEMA
from nexus_adaptacao.family_pilot_pg_smoke import run_postgres_family_smoke
from nexus_adaptacao.family_pilot_signed_pg_smoke import run_signed_family_pilot_smoke

SECRET = "synthetic-meta-secret-" + "x" * 40
PHONE = "1368227223044885"
SENDER = "5511000000001"
CLINIC = "ci-webhook-synthetic"


def event(message_id="wamid.CI00001", sender=SENDER, timestamp="1792750000"):
    return {"id":message_id,"from":sender,"timestamp":timestamp,
            "type":"text","text":{"body":"NEXUS TESTE"}}


def payload(messages=None, phone=PHONE):
    return json.dumps({"object":"whatsapp_business_account","entry":[{"changes":[
        {"field":"messages","value":{"messaging_product":"whatsapp",
         "metadata":{"phone_number_id":phone},"messages":messages or [event()]}}
    ]}]},separators=(",",":")).encode()


def build_suite(dsn, denied_dsn, ctl, root):
    class WebhookPostgresTests(unittest.TestCase):
        def setUp(self):
            env = {"NEXUS_META_PROBE_ENABLED":"1", "NEXUS_META_SANDBOX_ACK":"1",
                   "NEXUS_META_APP_SECRET":SECRET, "NEXUS_META_EVENT_DIGEST_KEY":"synthetic-digest-key-"+"y"*32,
                   "NEXUS_META_CLINIC_PHONE_IDS_JSON":json.dumps({CLINIC:PHONE}),
                   "NEXUS_META_TEST_PHONE_NUMBER_ID":PHONE,"NEXUS_META_ALLOWED_TEST_SENDER":SENDER,
                   "NEXUS_META_POSTGRES_DSN":dsn}
            self.env = patch.dict(os.environ, env, clear=True)
            self.env.start()
            self.addCleanup(self.env.stop)
            self.network = patch("urllib.request.urlopen",side_effect=AssertionError("External provider forbidden"))
            self.network.start()
            self.addCleanup(self.network.stop)
            with psycopg.connect(dsn) as db:
                db.execute(_SCHEMA)
                db.execute("DELETE FROM nexus_meta_sandbox_events")

        def count(self):
            with psycopg.connect(dsn) as db:
                return db.execute("SELECT count(*) FROM nexus_meta_sandbox_events").fetchone()[0]

        def request(self, raw=None, signature=None, inspect_ack=False):
            raw = raw or payload()
            if signature is None:
                signature = "sha256="+hmac.new(SECRET.encode(),raw,hashlib.sha256).hexdigest()
            response = {}
            def start(status,headers):
                response.update(status=int(status.split()[0]),headers=dict(headers))
                if inspect_ack and status.startswith("200"):
                    response["rows_at_ack"] = self.count()
            body=b"".join(app.application({"PATH_INFO":"/webhooks/whatsapp","REQUEST_METHOD":"POST",
                "QUERY_STRING":"","CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(raw)),
                "HTTP_X_HUB_SIGNATURE_256":signature,"wsgi.input":BytesIO(raw)}, start))
            response["body"] = body
            return response

        def test_ack_only_after_committed_row_is_visible(self):
            r=self.request(inspect_ack=True)
            self.assertEqual((r["status"],r["body"],r["rows_at_ack"]),(200,b"ok",1))

        def test_duplicate_signed_event_does_not_insert_twice(self):
            self.assertEqual(self.request()["status"],200)
            self.assertEqual(self.request()["status"],200)
            self.assertEqual(self.count(),1)

        def test_collision_rolls_back_entire_real_batch(self):
            self.assertEqual(self.request()["status"],200)
            r=self.request(payload([event("wamid.NEW00002"),event(timestamp="1792750001")]))
            self.assertEqual(r["status"],400)
            self.assertEqual(self.count(),1)

        def test_database_permission_error_never_acknowledges(self):
            with patch.dict(os.environ,{"NEXUS_META_POSTGRES_DSN":denied_dsn}):
                r=self.request()
            self.assertEqual(r["status"],503)
            self.assertEqual(self.count(),0)

        def test_invalid_signature_cannot_reach_storage(self):
            self.assertEqual(self.request(signature="sha256="+"0"*64)["status"],403)
            self.assertEqual(self.count(),0)

        def test_wrong_sender_and_phone_rejected_before_write(self):
            self.assertEqual(self.request(payload([event(sender="5511000000002")]))["status"],403)
            self.assertEqual(self.request(payload(phone="9999999999999999"))["status"],403)
            self.assertEqual(self.count(),0)

        def test_parallel_redelivery_uses_independent_transactions(self):
            with ThreadPoolExecutor(max_workers=4) as pool:
                codes=list(pool.map(lambda _:self.request()["status"],range(4)))
            self.assertEqual(codes,[200]*4)
            self.assertEqual(self.count(),1)

        def test_server_restart_preserves_ack_and_replay(self):
            self.assertEqual(self.request()["status"],200)
            subprocess.run(ctl+["stop","-m","fast","-w"],check=True,capture_output=True)
            subprocess.run(ctl+["-l",str(root/"server.log"),"start","-w"],check=True,capture_output=True)
            self.assertEqual(self.count(),1)
            self.assertEqual(self.request()["status"],200)
            self.assertEqual(self.count(),1)

        def test_existing_four_patient_postgres_smoke(self):
            r=run_postgres_family_smoke(dsn)
            self.assertTrue(r["ok"])
            self.assertEqual(r["fictional_patients"],4)
            self.assertEqual(r["real_whatsapp_messages_sent"],0)

        def test_existing_signed_family_smoke_and_cleanup(self):
            r=run_signed_family_pilot_smoke(dsn)
            self.assertTrue(r["passed"])
            self.assertEqual(r["meta_api_calls"],0)
            with psycopg.connect(dsn) as db:
                for table in ("nexus_family_pilot_contacts","nexus_family_pilot_sessions",
                              "nexus_family_pilot_bookings","nexus_family_pilot_events"):
                    self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)

    return unittest.defaultTestLoader.loadTestsFromTestCase(WebhookPostgresTests)
