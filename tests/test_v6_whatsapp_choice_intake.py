import hashlib
import hmac
import json
import unittest

from scripts.v6_whatsapp_choice_intake import (
    V6IntakeRejected, V6VerifiedChoice, inspect_v6_choice,
)

SECRET = b"test-only-meta-secret-" + b"a" * 32
DIGEST = b"test-only-digest-key-" + b"b" * 32
PHONE = "123456789012345"
SENDER = "5511999999999"
CLINIC = "ci-clinic"
CHOICE = "NXS6." + "a" * 64


def signed_payload(*, sender=SENDER, kind="interactive", choice=CHOICE,
                   statuses=None, message_ref="wamid.TEST_v6.001"):
    message = {
        "id": message_ref, "from": sender, "type": kind,
        "interactive": {"type": "button_reply",
                        "button_reply": {"id": choice}},
    }
    value = {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": PHONE},
             "messages": [message], "statuses": statuses or []}
    payload = {"object": "whatsapp_business_account",
               "entry": [{"changes": [{"field": "messages", "value": value}]}]}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    return raw, signature


class V6IntakeTests(unittest.TestCase):
    def inspect(self, raw, signature, **changes):
        settings = dict(
            app_secret=SECRET, digest_key=DIGEST,
            clinic_phone_ids={CLINIC: PHONE}, clinic_id=CLINIC,
            test_phone_number_id=PHONE, allowed_sender=SENDER,
            enabled=True)
        settings.update(changes)
        return inspect_v6_choice(raw, signature, **settings)

    def test_valid_signed_selection_has_only_digests(self):
        raw, signature = signed_payload()
        result = self.inspect(raw, signature)
        self.assertIsInstance(result, V6VerifiedChoice)
        self.assertEqual(result.choice_id, CHOICE)
        self.assertEqual(result.clinic_id, CLINIC)
        self.assertRegex(result.event_digest, r"^[0-9a-f]{64}$")
        self.assertRegex(result.sender_digest, r"^[0-9a-f]{64}$")
        self.assertNotIn(SENDER, repr(result))

    def test_identical_replay_has_same_deduplication_key(self):
        raw, signature = signed_payload()
        a = self.inspect(raw, signature)
        b = self.inspect(raw, signature)
        self.assertEqual(a, b)

    def test_bad_signature_rejected(self):
        raw, signature = signed_payload()
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature[:-1] + ("0" if signature[-1] != "0" else "1"))

    def test_wrong_sender_rejected(self):
        raw, signature = signed_payload(sender="5511888888888")
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature)

    def test_noninteractive_text_rejected(self):
        raw, signature = signed_payload(kind="text")
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature)

    def test_tampered_choice_rejected(self):
        raw, signature = signed_payload(choice="NXS1." + "a" * 64)
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature)

    def test_delivery_receipt_not_a_booking_choice(self):
        raw, signature = signed_payload(statuses=[{"id": "wamid.STATUS",
                            "recipient_id": SENDER, "status": "delivered"}])
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature)

    def test_disabled_by_default(self):
        raw, signature = signed_payload()
        with self.assertRaises(V6IntakeRejected):
            self.inspect(raw, signature, enabled=False)

    def test_duplicate_json_keys_rejected_even_with_valid_signature(self):
        raw, _ = signed_payload()
        mutated = raw.replace(b'"messages":[', b'"messages":[],"messages":[')
        signed = "sha256=" + hmac.new(SECRET, mutated, hashlib.sha256).hexdigest()
        with self.assertRaises(V6IntakeRejected):
            self.inspect(mutated, signed)


if __name__ == "__main__":
    unittest.main()
