"""Offline tests: no Meta network and no real database connections."""
import json
import unittest
import urllib.error
from unittest.mock import patch
from nexus_adaptacao import meta_test_reply_once as one
from test_meta_test_reply_once import fake_config, PHONE, SENDER


class FakeResponse:
    status = 200
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, length):
        return json.dumps({"messages": [{"id": "wamid.synthetic.outgoing"}]}).encode()


class FakeOpener:
    def __init__(self, *, error=False):
        self.error = error
        self.requests = []
    def open(self, req, timeout=10):
        self.requests.append(req)
        if self.error:
            raise urllib.error.URLError("offline network failure")
        return FakeResponse()


class MetaOneShotTransportTests(unittest.TestCase):
    def test_one_send_after_claim_and_no_patient_automation(self):
        opener = FakeOpener()
        order = []
        def claim(*args, **kwargs):
            order.append("claim")
            return "hashed-inbound-event"
        def create_opener(*args):
            order.append("transport")
            return opener
        with patch.object(one, "_claim_one_receipt", side_effect=claim), \
             patch.object(one, "_record_result") as record, \
             patch.object(one.urllib.request, "build_opener", side_effect=create_opener):
            result = one.send_operator_approved_test_reply(fake_config(),
                                                            now=1792600000)
        self.assertEqual(order, ["claim", "transport"])
        self.assertEqual(result["external_attempts"], 1)
        self.assertTrue(result["provider_accepted"])
        self.assertFalse(result["delivery_confirmed"])
        self.assertFalse(result["automated_patient_reply"])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(len(opener.requests), 1)
        req = opener.requests[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertTrue(req.full_url.startswith("https://graph.facebook.com/"))
        self.assertEqual(json.loads(req.data)["text"]["body"], "NEXUS TESTE OK")
        self.assertEqual(json.loads(req.data)["to"], SENDER)
        self.assertEqual(record.call_args.args[2], "accepted")
        self.assertEqual(len(record.call_args.args[3]), 64)
        self.assertNotIn(SENDER, str(result))

    def test_failed_provider_reply_cannot_be_automatically_retried(self):
        opener = FakeOpener(error=True)
        with patch.object(one, "_claim_one_receipt", return_value="hashed-event"), \
             patch.object(one, "_record_result") as record, \
             patch.object(one.urllib.request, "build_opener", return_value=opener):
            result = one.send_operator_approved_test_reply(fake_config(),
                                                            now=1792600000)
        self.assertFalse(result["provider_accepted"])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(len(opener.requests), 1)
        self.assertEqual(record.call_args.args[2], "unknown")

    def test_no_recent_verified_inbound_means_no_provider_request(self):
        with patch.object(one, "_claim_one_receipt",
                          side_effect=PermissionError("no test receipt")), \
             patch.object(one.urllib.request, "build_opener") as sender:
            with self.assertRaises(PermissionError):
                one.send_operator_approved_test_reply(fake_config(),
                                                        now=1792600000)
            sender.assert_not_called()


if __name__ == "__main__":
    unittest.main()
