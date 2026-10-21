"""Fail closed on ambiguously signed Meta-like JSON, before tenant routing.

All data are fictional and signed with a disposable fixture secret. There is
no WhatsApp API, public webhook endpoint, patient or actual message delivery.
"""
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger


KEY=b"offline-meta-webhook-fixture-signing-only-" + b"x"*32
MAP={"clinicA":"12345678901","clinicB":"12345678902"}
MID="wamid.testfictitious123456"


def base():
    return {"object":"whatsapp_business_account","entry":[{
        "changes":[{"field":"messages","value":{
            "messaging_product":"whatsapp",
            "metadata":{"phone_number_id":"12345678901"},
            "statuses":[{"id":MID,"status":"delivered","timestamp":"1792600000"}],
        }}]}]}


def sign(raw):
    return "sha256="+hmac.new(KEY,raw,hashlib.sha256).hexdigest()


def body():
    return json.dumps(base(),sort_keys=True,separators=(",",":")).encode()


class SignedWebhookAmbiguityTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger=ProviderReceiptLedger(Path(folder.name)/"provider.db",
                                         digest_key=b"d"*40)

    def inspect(self, raw, signature=None):
        return inspect_signed_webhook(
            raw, signature or sign(raw), app_secret=KEY,clinic_phone_ids=MAP)

    def ingest(self, raw, signature=None):
        return self.ledger.ingest(
            raw=raw,signature=signature or sign(raw),
            app_secret=KEY,clinic_phone_ids=MAP)

    def duplicate(self, old, new):
        original=body()
        assert old in original
        altered=original.replace(old,new,1)
        assert altered != original
        return altered

    def test_valid_unambiguous_status_routes_one_clinic(self):
        routed=self.inspect(body())
        self.assertEqual(routed["clinic_id"],"clinicA")
        self.assertEqual(routed["item_count"],1)
        self.assertTrue(routed["signature_verified"])

    def test_valid_status_registers_only_digest_and_zero_billable(self):
        output=self.ingest(body())
        self.assertEqual(output["accepted_receipts"],1)
        self.assertEqual(output["patient_billable_count"],0)
        self.assertTrue(output["offline_only"])
        self.assertEqual(self.ledger.state(
            clinic_id="clinicA",external_message_id=MID),"delivered")

    def test_top_level_object_duplicate_is_denied(self):
        raw=self.duplicate(b'"object":"whatsapp_business_account"',
            b'"object":"whatsapp_business_account","object":"whatsapp_business_account"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_top_level_entry_duplicate_is_denied(self):
        raw=self.duplicate(b'"entry":[',
            b'"entry":[],"entry":[')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_change_field_duplicate_is_denied(self):
        raw=self.duplicate(b'"field":"messages"',
            b'"field":"messages","field":"messages"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_phone_id_duplicate_is_denied_even_if_same_value(self):
        raw=self.duplicate(b'"phone_number_id":"12345678901"',
            b'"phone_number_id":"12345678901","phone_number_id":"12345678901"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_phone_id_duplicate_cannot_route_to_other_clinic(self):
        raw=self.duplicate(b'"phone_number_id":"12345678901"',
            b'"phone_number_id":"12345678901","phone_number_id":"12345678902"')
        with self.assertRaises(ValueError):
            self.inspect(raw)
        self.assertIsNone(self.ledger.state(
            clinic_id="clinicA",external_message_id=MID))
        self.assertIsNone(self.ledger.state(
            clinic_id="clinicB",external_message_id=MID))

    def test_duplicate_messages_status_field_is_denied(self):
        raw=self.duplicate(b'"statuses":[',
            b'"statuses":[],"statuses":[')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_duplicate_delivery_state_denied(self):
        raw=self.duplicate(b'"status":"delivered"',
            b'"status":"failed","status":"delivered"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_duplicate_message_id_denied(self):
        raw=self.duplicate(b'"id":"'+MID.encode()+b'"',
            b'id' if False else b'"id":"'+MID.encode()+b'","id":"'+MID.encode()+b'"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_duplicate_timestamp_denied(self):
        raw=self.duplicate(b'"timestamp":"1792600000"',
            b'"timestamp":"1792600000","timestamp":"1792600000"')
        with self.assertRaises(ValueError):
            self.inspect(raw)

    def test_well_signed_duplicate_never_mutates_provider_ledger(self):
        raw=self.duplicate(b'"status":"delivered"',
            b'"status":"read","status":"delivered"')
        with self.assertRaises(ValueError):
            self.ingest(raw)
        self.assertIsNone(self.ledger.state(
            clinic_id="clinicA",external_message_id=MID))
        self.assertEqual(self.ledger.unresolved_conflicts(clinic_id="clinicA"),0)

    def test_bad_signature_is_denied_before_json_duplicate_error(self):
        raw=self.duplicate(b'"status":"delivered"',
            b'"status":"failed","status":"delivered"')
        with self.assertRaises(PermissionError):
            self.inspect(raw,signature="sha256="+"0"*64)

    def test_unmodified_signed_body_accepts_single_then_deduplicates(self):
        first=self.ingest(body())
        second=self.ingest(body())
        self.assertEqual(first["accepted_receipts"],1)
        self.assertEqual(second["duplicate_receipts"],1)

    def test_extra_clinic_in_same_signed_batch_denied(self):
        doc=base()
        second=json.loads(json.dumps(doc["entry"][0]))
        second["changes"][0]["value"]["metadata"]["phone_number_id"]="12345678902"
        doc["entry"].append(second)
        raw=json.dumps(doc).encode()
        with self.assertRaises(PermissionError):
            self.inspect(raw)

    def test_duplicate_key_rejection_applies_to_empty_object_too(self):
        raw=self.duplicate(b'"metadata":{"phone_number_id":',
            b'"metadata":{},"metadata":{"phone_number_id":')
        with self.assertRaises(ValueError):
            self.inspect(raw)


if __name__=="__main__":
    unittest.main()
