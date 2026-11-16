"""No-network Meta Cloud API transport contract tests for V6."""
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

from scripts.v6_meta_test_transport import V6MetaTestTransport
from scripts.v6_meta_outbound_payload import build_v6_meta_button_payload
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import TEST_PHONE_ID as LEGACY_TEST_PHONE_ID

V6_CI_PHONE_ID = "123456789012345"


class FakeResponse:
    status = 200
    def __init__(self, body):
        self.body = body
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return False
    def read(self, maxbytes):
        return self.body


class V6MetaTestTransportTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 11, 16, 15, tzinfo=timezone.utc)
        offer = V6Offer(
            "nia-v6-meta-test", "ci-clinic", "a"*64, "ci-offer",
            now+timedelta(minutes=8),
            (("ci-slot", "2026-11-17T09:00:00-03:00"),))
        self.payload = build_v6_meta_button_payload(
            build_v6_slot_menu(offer, digest_key=b"ci-hmac-"+b"x"*32),
            recipient="5511999999999", allowed_recipient="5511999999999")
        self.token = "synthetic-meta-access-token-"+"k"*50

    def build(self, opener, *, enabled=True):
        return V6MetaTestTransport(
            access_token=self.token, graph_version="v22.0",
            test_phone_number_id=V6_CI_PHONE_ID,
            allowed_recipient="5511999999999",
            opener=opener, enabled=enabled)

    def test_one_meta_post_when_explicitly_enabled(self):
        observed = []
        def accepted(request, *, timeout):
            observed.append(request)
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(
                request.full_url,
                f"https://graph.facebook.com/v22.0/{V6_CI_PHONE_ID}/messages")
            self.assertEqual(timeout, 10)
            self.assertEqual(json.loads(request.data), self.payload)
            self.assertEqual(request.get_header("Authorization"),
                             "Bearer "+self.token)
            return FakeResponse(
                b'{"messages":[{"id":"wamid.TEST.abc"}]}')
        send = self.build(accepted)
        self.assertEqual(send.send_once(self.payload).state, "ACCEPTED")
        self.assertEqual(len(observed), 1)
        self.assertNotIn(self.token, repr(send))
        self.assertNotIn("wamid.", repr(send.send_once({})))

    def test_default_off_and_unapproved_payload_never_post(self):
        def reject(*args, **kwargs):
            self.fail("No Meta request must occur")
        self.assertEqual(self.build(reject, enabled=False).send_once(
            self.payload).state, "UNKNOWN")
        bad = dict(self.payload)
        bad["to"] = "5511888888888"
        self.assertEqual(self.build(reject).send_once(bad).state, "UNKNOWN")
        bad = dict(self.payload)
        bad["extra"] = "unexpected"
        self.assertEqual(self.build(reject).send_once(bad).state, "UNKNOWN")

    def test_timeout_once_unknown_no_retry(self):
        calls = []
        def outage(request, **kwargs):
            calls.append(request)
            raise OSError("secret text")
        result = self.build(outage).send_once(self.payload)
        self.assertEqual(result.state, "UNKNOWN")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("secret", repr(result))

    def test_redirect_and_rate_limit_never_auto_retry(self):
        for code in (302, 429, 503):
            calls = []
            def fail(req, **kwargs):
                calls.append(req)
                raise HTTPError(req.full_url, code, "redirect", {}, None)
            self.assertEqual(
                self.build(fail).send_once(self.payload).state, "UNKNOWN")
            self.assertEqual(len(calls), 1)

    def test_explicit_nonretryable_meta_denial(self):
        def bad(req, **kwargs):
            raise HTTPError(req.full_url, 403, "forbidden", {}, None)
        self.assertEqual(self.build(bad).send_once(self.payload).state,
                         "REJECTED")

    def test_malformed_response_never_accepted(self):
        for raw in (b"not-json",
                    b'{"messages":[]}',
                    b'{"messages":[{"id":"untrusted"}]}',
                    b"x"*8200):
            self.assertEqual(self.build(
                lambda req, **kwargs: FakeResponse(raw)
            ).send_once(self.payload).state, "UNKNOWN")

    def test_non_test_phone_is_refused(self):
        with self.assertRaises(PermissionError):
            V6MetaTestTransport(
                access_token=self.token, graph_version="v22.0",
                test_phone_number_id=LEGACY_TEST_PHONE_ID,
                allowed_recipient="5511999999999",
                opener=lambda *a, **kw: None, enabled=True)


if __name__ == "__main__":
    unittest.main()
