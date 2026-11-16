"""Offline HTTP boundary tests; fabricated envelopes, no Meta/Google/DB."""
import hashlib
import hmac
import io
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from scripts.v6_meta_webhook_wsgi import make_v6_meta_wsgi
from scripts.v6_private_pilot_composition import V6PrivatePilotComposition

_TOKEN = "only-for-ci-" + "r" * 44
_SECRET = b"only-fabricated-ci-meta-secret" + b"k" * 32


def request(app, *, method="GET", path="/webhooks/whatsapp", body=b"",
            signature=None, query="", length=None, stream=None):
    result = {}

    def start(status, headers):
        result["status"] = status
        result["headers"] = dict(headers)

    env = {"REQUEST_METHOD": method, "PATH_INFO": path,
           "QUERY_STRING": query, "wsgi.input": io.BytesIO(body) if stream is None else stream,
           "CONTENT_LENGTH": str(len(body) if length is None else length)}
    if signature is not None:
        env["HTTP_X_HUB_SIGNATURE_256"] = signature
    result["body"] = b"".join(app(env, start))
    return result


class WSGIV6IngressTests(unittest.TestCase):
    def test_post_never_reads_beyond_content_length(self):
        body = b'{"object":"whatsapp_business_account"}'

        class StrictInput(io.BytesIO):
            def read(self, size=-1):
                if size < 0 or size > len(body) - self.tell():
                    raise AssertionError("Read exceeds declared CONTENT_LENGTH")
                return super().read(size)

        stream = StrictInput(body + b"unrelated trailing bytes")
        with patch.object(V6PrivatePilotComposition, "receive_click",
                          return_value="CONFIRMED_CLICK") as receive:
            result = request(self.app, method="POST", body=body,
                             stream=stream, signature="sha256=" + "a" * 64)
        self.assertTrue(result["status"].startswith("200 "))
        self.assertEqual(stream.tell(), len(body))
        self.assertEqual(receive.call_args.args[0], body)

    def setUp(self):
        # Fabricated trusted host only. The actual composed private pilot has
        # its own PostgreSQL + HMAC tests; this suite covers the WSGI boundary.
        self.pilot = object.__new__(V6PrivatePilotComposition)
        self.pilot._enabled = True
        self.offer_ref = "ci-single-offer"
        self.app = make_v6_meta_wsgi(
            self.pilot, offer_ref=self.offer_ref,
            verify_token=_TOKEN, enabled=True)

    def test_disabled_default_rejects_webhooks(self):
        app = make_v6_meta_wsgi(
            None, offer_ref=self.offer_ref, verify_token=_TOKEN)
        self.assertTrue(request(app)["status"].startswith("503 "))
        self.assertTrue(request(
            app, method="POST", body=b"private")["status"].startswith("503 "))

    def test_health_is_not_readiness(self):
        a = request(self.app, path="/healthz")
        b = request(self.app, path="/readyz")
        self.assertTrue(a["status"].startswith("200 "))
        self.assertIn(b"NOT_READY", a["body"])
        self.assertTrue(b["status"].startswith("503 "))
        self.assertEqual(a["headers"]["Cache-Control"], "no-store")

    def test_meta_get_requires_valid_token_and_challenge(self):
        query = urlencode({"hub.mode": "subscribe", "hub.verify_token": _TOKEN,
                           "hub.challenge": "1234567890"})
        r = request(self.app, query=query)
        self.assertTrue(r["status"].startswith("200 "))
        self.assertEqual(r["body"], b"1234567890")
        for bad in (
            urlencode({"hub.mode": "subscribe", "hub.verify_token": "bad",
                       "hub.challenge": "1234567890"}),
            urlencode({"hub.mode": "wrong", "hub.verify_token": _TOKEN,
                       "hub.challenge": "123"}),
            urlencode({"hub.mode": "subscribe", "hub.verify_token": "é",
                       "hub.challenge": "123"}),
            urlencode({"hub.mode": "subscribe", "hub.verify_token": _TOKEN,
                       "hub.challenge": "not-a-number"}),
            "hub.mode=subscribe&hub.verify_token=" + _TOKEN + "&hub.challenge=11&hub.challenge=22",
        ):
            self.assertTrue(request(self.app, query=bad)["status"].startswith("403 "))

    def test_invalid_hmac_envelope_format_rejected_before_adapter(self):
        with patch.object(V6PrivatePilotComposition, "receive_click",
                          side_effect=AssertionError("Must not be called")):
            for signature in (None, "sha256=abc", "sha1="+"a"*40):
                self.assertTrue(request(
                    self.app, method="POST", body=b"fabricated",
                    signature=signature)["status"].startswith("403 "))

    def test_ack_only_after_private_ingress_commits(self):
        body = b'{"object":"whatsapp_business_account"}'
        sig = "sha256=" + hmac.new(_SECRET, body, hashlib.sha256).hexdigest()
        received = []

        def committed(pilot, raw, signature, *, offer_ref, now):
            received.append((raw, signature, offer_ref))
            if signature != sig:
                return "DENIED"
            return "CONFIRMED_CLICK"

        with patch.object(V6PrivatePilotComposition, "receive_click", committed):
            a = request(self.app, method="POST", body=body, signature=sig)
            b = request(self.app, method="POST", body=body,
                        signature="sha256="+"f"*64)
        self.assertTrue(a["status"].startswith("200 "))
        self.assertEqual(a["body"], b"ACCEPTED")
        self.assertTrue(b["status"].startswith("403 "))
        self.assertEqual(len(received), 2)
        self.assertEqual(received[0][2], self.offer_ref)

    def test_db_outage_fails_closed(self):
        body = b"synthetic"
        sig = "sha256="+"a"*64
        with patch.object(V6PrivatePilotComposition, "receive_click",
                          side_effect=OSError("No database")):
            r = request(self.app, method="POST", body=body, signature=sig)
        self.assertTrue(r["status"].startswith("503 "))
        self.assertNotIn(b"database", r["body"].lower())

    def test_body_limits_fail_closed_before_private_adapter(self):
        with patch.object(V6PrivatePilotComposition, "receive_click",
                          side_effect=AssertionError("Must not be called")):
            for size in ("9"*5000, "65537"):
                r = request(self.app, method="POST", body=b"a",
                            signature="sha256="+"a"*64, length=size)
                self.assertTrue(r["status"].startswith(("403 ", "413 ")))
            r = request(self.app, method="POST", body=b"a",
                        signature="sha256="+"a"*64, length=3)
            self.assertTrue(r["status"].startswith("400 "))

    def test_no_public_booking_or_operator_start(self):
        for path in ("/book", "/start", "/admin", "/oauth", "/"):
            self.assertTrue(request(self.app, method="POST", path=path,
                                    body=b"x")["status"].startswith("404 "))


if __name__ == "__main__":
    unittest.main()

