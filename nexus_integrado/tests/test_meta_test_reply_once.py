"""Offline-only preflight checks for the one-shot Meta TEST reply."""
import json
import unittest
from unittest.mock import patch
from nexus_adaptacao import meta_test_reply_once as one

CLINIC = "nexus-lab"
PHONE = "1368227223044885"
SENDER = "5511999991111"


def fake_config():
    return {
        "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "1",
        "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "1",
        "NEXUS_META_SANDBOX_ACK": "1",
        "NEXUS_META_TEST_CLINIC_ID": CLINIC,
        "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
        "NEXUS_META_ALLOWED_TEST_SENDER": SENDER,
        "NEXUS_META_GRAPH_VERSION": "v25.0",
        "NEXUS_META_ACCESS_TOKEN": "fictional-unit-test-token-not-a-real-credential",
        "NEXUS_META_EVENT_DIGEST_KEY": "fictional-independent-hmac-key-long-1234567",
        "NEXUS_META_POSTGRES_DSN": "postgresql://localhost.invalid/test",
        "NEXUS_META_CLINIC_PHONE_IDS_JSON": json.dumps({CLINIC: PHONE}),
    }


class MetaReplyPreflightTests(unittest.TestCase):
    def test_disabled_when_any_gate_is_missing(self):
        for field in ("NEXUS_META_REPLY_ONE_SHOT_ENABLED",
                      "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL",
                      "NEXUS_META_SANDBOX_ACK"):
            env = fake_config()
            env[field] = "0"
            with self.subTest(field=field), self.assertRaises(PermissionError):
                one.preflight(env)

    def test_restrict_tenant_to_single_test_phone(self):
        env = fake_config()
        env["NEXUS_META_CLINIC_PHONE_IDS_JSON"] = "{}"
        with self.assertRaises(PermissionError):
            one.preflight(env)

    def test_real_business_number_is_never_a_test_channel(self):
        env = fake_config()
        env["NEXUS_META_TEST_PHONE_NUMBER_ID"] = "9999999999999999"
        env["NEXUS_META_CLINIC_PHONE_IDS_JSON"] = json.dumps(
            {CLINIC: "9999999999999999"})
        with self.assertRaises(ValueError):
            one.preflight(env)

    def test_fixed_https_destination_and_single_recipient(self):
        result = one.preflight(fake_config())
        self.assertEqual(result["url"],
            "https://graph.facebook.com/v25.0/" + PHONE + "/messages")
        self.assertEqual(result["sender"], SENDER)

    def test_reject_invalid_provider_version_and_unapproved_sender(self):
        for key, value in (("NEXUS_META_GRAPH_VERSION", "v25.0/extra"),
                           ("NEXUS_META_ALLOWED_TEST_SENDER", "+5511999991111"),
                           ("NEXUS_META_ACCESS_TOKEN", "short")):
            env = fake_config()
            env[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                one.preflight(env)

    def test_denied_reply_never_accesses_database_or_provider(self):
        env = fake_config()
        env["NEXUS_META_OUTBOUND_OPERATOR_APPROVAL"] = "0"
        with patch.object(one, "_claim_one_receipt") as claim:
            with self.assertRaises(PermissionError):
                one.send_operator_approved_test_reply(env)
            claim.assert_not_called()


if __name__ == "__main__":
    unittest.main()
