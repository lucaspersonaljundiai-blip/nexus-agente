"""Real local HTTP tests for synthetic-only Meta webhook ingress.

All traffic stays on 127.0.0.1 using fake secrets, phone IDs and opaque IDs.
No Meta network, tokens, AI credits, patient records, or live calendars.
"""
from datetime import datetime
from hashlib import sha256
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode
import hmac
import json
import sqlite3
import unittest

from nexus_adaptacao.meta_loopback_http_sandbox import (
    make_local_meta_webhook_handler,
)
from nexus_adaptacao.meta_mock_durable_inbox import MockMetaDurableInbox

SECRET = b"fictional-meta-app-secret-at-least-thirty-two-bytes"
VERIFY = "fictional-verify-token-at-least-thirty-two-characters"
PHONE_A = "123456789012345"
PHONE_B = "987654321098765"
MID1 = "mock.inbound."+"a"*32
MID2 = "mock.inbound."+"b"*32
ROUTE = "/integrations/meta/webhook"


def signed_mock(messages=None, *, phone=PHONE_A):
    if messages is None:
        messages = [{"id": MID1, "type": "mock_only"}]
    packet = {
        "object":"whatsapp_business_account",
        "entry":[{"changes":[{"field":"messages", "value":{
            "messaging_product":"whatsapp",
            "metadata":{"phone_number_id":phone},
            "messages":messages,
        }}]}],
    }
    raw = json.dumps(packet, separators=(",", ":"), sort_keys=True).encode()
    sign = "sha256="+hmac.new(SECRET, raw, sha256).hexdigest()
    return raw, sign


class LocalWebhookHTTPTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mock.sqlite"
        self.inbox = MockMetaDurableInbox(
            self.path, app_secret=SECRET,
            clinic_phone_ids={"clinic-a":PHONE_A,"clinic-b":PHONE_B})
        self.handler = make_local_meta_webhook_handler(
            self.inbox, verify_token=VERIFY)
        self.server = ThreadingHTTPServer(("127.0.0.1",0),self.handler)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, *, method="POST", path=ROUTE, body=None,
             signed=None, headers=(), drop=()):
        if body is None:
            body, default_signature = signed_mock()
        else:
            default_signature = (
                "sha256="+hmac.new(SECRET,body,sha256).hexdigest())
        sign = default_signature if signed is None else signed
        conn=HTTPConnection("127.0.0.1",self.server.server_port,timeout=5)
        conn.putrequest(method,path,skip_host=True,skip_accept_encoding=True)
        base=[
            ("Host", f"127.0.0.1:{self.server.server_port}"),
            ("Content-Type","application/json"),
            ("Content-Length",str(len(body))),
            ("X-Hub-Signature-256",sign),
        ]
        for k,v in base:
            if k not in drop: conn.putheader(k,v)
        for k,v in headers:
            conn.putheader(k,v)
        conn.endheaders()
        if method=="POST" and body: conn.send(body)
        response=conn.getresponse()
        status,received=response.status,response.read()
        header_items=dict(response.getheaders())
        conn.close()
        return status,received,header_items

    def get_challenge(self, *, token=VERIFY, extras=(), headers=(), drop=()):
        query=urlencode({"hub.mode":"subscribe","hub.verify_token":token,
                        "hub.challenge":"001277"})
        if extras: query+="&"+"&".join(extras)
        return self.call(method="GET",path=ROUTE+"?"+query,
                         drop=("Content-Type","Content-Length",
                               "X-Hub-Signature-256",*drop),headers=headers)

    def test_valid_get_challenge_no_subscriptions(self):
        status,body,headers=self.get_challenge()
        self.assertEqual(status,200)
        self.assertEqual(body,b"001277")
        self.assertEqual(headers["Cache-Control"],"no-store, private")
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_wrong_token_and_duplicate_query_denied(self):
        self.assertEqual(self.get_challenge(token="invalid-long-token")[0],403)
        self.assertEqual(self.get_challenge(extras=("hub.challenge=22",))[0],403)

    def test_one_signed_synthetic_post_is_durably_stored(self):
        status,body,headers=self.call()
        self.assertEqual(status,202)
        self.assertEqual(body,b"synthetic_persisted")
        self.assertEqual(headers["X-Content-Type-Options"],"nosniff")
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),1)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-b"),0)

    def test_signed_synthetic_replay_no_duplicate(self):
        self.assertEqual(self.call()[0],202)
        self.assertEqual(self.call()[0],202)
        reopened=MockMetaDurableInbox(
            self.path,app_secret=SECRET,
            clinic_phone_ids={"clinic-a":PHONE_A,"clinic-b":PHONE_B})
        self.assertEqual(reopened.mock_counts(clinic_id="clinic-a"),1)

    def test_two_clinics_routed_without_crossover(self):
        self.call()
        other,_ = signed_mock(phone=PHONE_B)
        self.assertEqual(self.call(body=other)[0],202)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),1)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-b"),1)

    def test_real_patient_message_cannot_receive_positive_ack(self):
        body,_=signed_mock(messages=[{
            "id":"wamid.real-example-id",
            "type":"text", "from":"551199998888",
            "text":{"body":"Sensitive fictitious symptom"}
        }])
        status,response,_=self.call(body=body)
        self.assertEqual(status,503)
        self.assertEqual(response,b"real_inbox_not_ready")
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)
        self.assertNotIn(b"Sensitive fictitious symptom",self.path.read_bytes())

    def test_invalid_signed_payload_rejected(self):
        body,_=signed_mock()
        self.assertEqual(self.call(body=body+b" ", signed="sha256="+"0"*64)[0],403)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_missing_or_duplicate_signature_denied(self):
        self.assertEqual(self.call(drop=("X-Hub-Signature-256",))[0],403)
        _,sig=signed_mock()
        self.assertEqual(self.call(headers=(("X-Hub-Signature-256",sig),))[0],403)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_missing_or_duplicate_host_rejected(self):
        self.assertEqual(self.call(drop=("Host",))[0],403)
        host=f"127.0.0.1:{self.server.server_port}"
        self.assertEqual(self.call(headers=(("Host",host),))[0],403)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_spoofed_host_and_forwarded_headers_denied(self):
        for extra in (
            (("Host","attacker.example"),),
            (("X-Forwarded-Proto","https"),),
            (("X-Forwarded-Host","attacker.example"),),
            (("Forwarded","for=1.1.1.1;proto=https"),),
            (("Origin","https://attacker.example"),),
            (("Cookie","session=example"),),
            (("Authorization","Bearer example"),),
        ):
            with self.subTest(extra=extra):
                self.assertEqual(self.call(headers=extra)[0],403)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_invalid_content_length_fail_closed(self):
        for headers in (
            (("Content-Length","1"),),
            (("Content-Length","99999999999"),),
        ):
            with self.subTest(headers=headers):
                status,_,_=self.call(headers=headers)
                self.assertIn(status,(411,413))
        self.assertEqual(self.call(drop=("Content-Length",))[0],411)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_unbounded_content_length_digits_fail_closed(self):
        # Never call int() with thousands of untrusted digits.
        for value in ("9"*5000, "0"*5000, "000000001", "123456789"):
            with self.subTest(length=value[:15]):
                code, _, _ = self.call(
                    drop=("Content-Length",),
                    headers=(("Content-Length", value),))
                self.assertEqual(code, 411)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"), 0)

    def test_absolute_and_network_path_requests_denied(self):
        for path in ("http://example.org"+ROUTE,
                     "https://example.org"+ROUTE,
                     "//example.org"+ROUTE):
            with self.subTest(path=path):
                self.assertEqual(self.call(path=path)[0], 404)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"), 0)

    def test_expect_100_continue_is_rejected_before_body_or_ack(self):
        code, body, _ = self.call(
            headers=(("Expect", "100-continue"),))
        self.assertEqual(code, 417)
        self.assertEqual(body, b"blocked")
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"), 0)

    def test_transfer_encoding_is_not_accepted(self):
        self.assertEqual(self.call(headers=(("Transfer-Encoding","chunked"),))[0],403)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_wrong_content_type_rejected(self):
        self.assertEqual(self.call(headers=(("Content-Type","text/plain"),))[0],415)
        self.assertEqual(self.call(drop=("Content-Type",))[0],415)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_query_on_post_and_wrong_path_rejected(self):
        self.assertEqual(self.call(path=ROUTE+"?patient=secret")[0],404)
        self.assertEqual(self.call(path="/simulacao")[0],404)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_methods_other_than_get_and_post_rejected(self):
        for method in ("HEAD","PUT","DELETE","OPTIONS","PATCH"):
            with self.subTest(method=method):
                self.assertEqual(self.call(method=method)[0],405)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_storage_failure_never_acknowledges_even_fake_webhook(self):
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER reject_mock BEFORE INSERT ON meta_mock_inbox
                BEGIN SELECT RAISE(ABORT,'mock-storage-failure'); END""")
        code,reply,_=self.call()
        self.assertEqual(code,503)
        self.assertEqual(reply,b"storage_unavailable")
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-a"),0)

    def test_strict_init_and_no_0_0_0_0_exposure(self):
        with self.assertRaises(ValueError):
            make_local_meta_webhook_handler(self.inbox,verify_token="too-short")
        with self.assertRaises(TypeError):
            make_local_meta_webhook_handler(object(),verify_token=VERIFY)
        # A handler attached to a server that claims public bind address
        # must deny, even if the client itself connects via localhost.
        original=self.server.server_address
        try:
            self.server.server_address=("0.0.0.0",self.server.server_port)
            self.assertEqual(self.call()[0],403)
        finally:
            self.server.server_address=original

    def test_no_raw_ids_or_patient_text_in_database(self):
        self.assertEqual(self.call()[0],202)
        raw=self.path.read_bytes()
        self.assertNotIn(MID1.encode(),raw)
        self.assertNotIn(b"patient",raw)
        self.assertNotIn(b"wamid.",raw)


if __name__=="__main__":
    unittest.main()
