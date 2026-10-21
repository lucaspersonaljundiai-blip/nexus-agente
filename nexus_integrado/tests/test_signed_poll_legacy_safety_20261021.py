"""OFFLINE NEXUS — adversarial signed polls and legacy supersession.

No messages, appointments, clinic data, or external provider calls. Both
changes keep original HMAC integrity AND reject ambiguous/obsolete choices.
"""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context, validate_menu_context

NOW = datetime(2026, 10, 21, 16, tzinfo=timezone.utc)
SIGN_KEY = b"fictional-poll-signing-key-for-tests-001"
DIGEST_KEY = b"fictional-durable-key-for-synthetic-002"
CLINIC = "clinic-synthetic"
CONTACT = "fictional-contact"


def menu():
    return plan_interactive_menu("Qual dia fica melhor?", (
        MenuChoice("day:1", "Dia 1"),
        MenuChoice("day:2", "Dia 2"),
        MenuChoice("day:3", "Dia 3"),
    ))


def sign(m=None, at=NOW):
    return seal_menu_context(
        menu() if m is None else m, clinic_id=CLINIC,
        contact_reference=CONTACT, issued_at=at, secret=SIGN_KEY)


def raw_json(token):
    encoded, _ = token.rsplit(".", 1)
    return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()


def valid_hmac_for_malformed_json(raw):
    encoded = base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")
    return encoded + "." + hmac.new(SIGN_KEY, encoded.encode("ascii"), hashlib.sha256).hexdigest()


def inspect(token):
    return validate_menu_context(
        token, menu(), "day:1", clinic_id=CLINIC,
        contact_reference=CONTACT, now=NOW+timedelta(seconds=2),
        secret=SIGN_KEY)


class SignedPollCanonicalityTests(unittest.TestCase):
    def test_01_valid_original_menu_token_is_accepted(self):
        verdict = inspect(sign())
        self.assertTrue(verdict["requires_second_click"])
        self.assertFalse(verdict["booking_confirmed"])

    def test_02_identical_duplicate_clinic_claim_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        bad = raw[:-1] + ',"clinic":"clinic-synthetic"}'
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(bad))

    def test_03_conflicting_duplicate_clinic_claim_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        bad = raw[:-1] + ',"clinic":"another-clinic"}'
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(bad))

    def test_04_duplicate_nonce_claim_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        bad = raw[:-1] + ',"nonce":"00000000000000000000000000000000"}'
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(bad))

    def test_05_duplicate_expiry_claim_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        bad = raw[:-1] + ',"expires":"2099-10-21T16:00:00+00:00"}'
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(bad))

    def test_06_duplicate_version_claim_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        bad = raw[:-1] + ',"v":2}'
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(bad))

    def test_07_nonfinite_nan_version_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        self.assertIn('"v":2', raw)
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(raw.replace('"v":2', '"v":NaN')))

    def test_08_nonfinite_infinity_version_rejected_with_valid_hmac(self):
        raw = raw_json(sign())
        with self.assertRaises(ValueError):
            inspect(valid_hmac_for_malformed_json(raw.replace('"v":2', '"v":Infinity')))

    def test_09_tampered_signature_stays_denied(self):
        original = sign()
        with self.assertRaises(PermissionError):
            inspect(original[:-1] + ("0" if original[-1] != "0" else "1"))


class LegacyPollSupersessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "polls.sqlite"
        self.ledger = DemoMenuReplyLedger(self.path, digest_key=DIGEST_KEY)

    def activate(self, token, at=NOW):
        return self.ledger.activate_demo_menu(
            token=token, menu=menu(), clinic_id=CLINIC,
            contact_reference=CONTACT, now=at+timedelta(seconds=1),
            signing_secret=SIGN_KEY)

    def receive(self, token, choice="day:1", at=NOW):
        return self.ledger.receive_demo_reply(
            token=token, menu=menu(), reply_id=choice,
            clinic_id=CLINIC, contact_reference=CONTACT,
            now=at+timedelta(seconds=2), signing_secret=SIGN_KEY)

    def test_10_legacy_without_any_active_menu_preserves_offline_compatibility(self):
        result = self.receive(sign())
        self.assertTrue(result["first_reply_registered"])
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 1)

    def test_11_legacy_reply_matching_active_generation_is_accepted_once(self):
        tok = sign()
        self.activate(tok)
        self.assertTrue(self.receive(tok)["first_reply_registered"])
        self.assertTrue(self.receive(tok)["identical_replay_detected"])
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 1)

    def test_12_old_token_cannot_use_legacy_receiver_after_supersession(self):
        old, current = sign(), sign(at=NOW+timedelta(microseconds=1))
        self.activate(old)
        self.activate(current)
        with self.assertRaises(PermissionError):
            self.receive(old)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 0)
        self.assertTrue(self.receive(current)["first_reply_registered"])

    def test_13_old_token_identical_replay_denied_after_supersession(self):
        old, current = sign(), sign(at=NOW+timedelta(microseconds=1))
        self.activate(old)
        self.receive(old)
        self.activate(current)
        with self.assertRaises(PermissionError):
            self.receive(old)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 1)

    def test_14_stale_legacy_reply_denied_after_database_reopen(self):
        old, current = sign(), sign(at=NOW+timedelta(microseconds=1))
        self.activate(old)
        self.activate(current)
        restarted = DemoMenuReplyLedger(self.path, digest_key=DIGEST_KEY)
        with self.assertRaises(PermissionError):
            restarted.receive_demo_reply(
                token=old, menu=menu(), reply_id="day:2",
                clinic_id=CLINIC, contact_reference=CONTACT,
                now=NOW+timedelta(seconds=2), signing_secret=SIGN_KEY)
        self.assertEqual(restarted.count(clinic_id=CLINIC), 0)

    def test_15_equal_timestamp_cannot_displace_active_legacy_route(self):
        first, second = sign(at=NOW), sign(at=NOW)
        self.activate(first)
        with self.assertRaises(ValueError):
            self.activate(second)
        self.assertTrue(self.receive(first)["first_reply_registered"])
        with self.assertRaises(PermissionError):
            self.receive(second)

    def test_16_invalid_signed_duplicate_does_not_record_first_reply(self):
        token = sign()
        raw = raw_json(token)
        with self.assertRaises(ValueError):
            self.receive(valid_hmac_for_malformed_json(
                raw[:-1] + ',"clinic":"clinic-synthetic"}'))
        self.assertEqual(self.ledger.count(clinic_id=CLINIC), 0)


if __name__ == "__main__":
    unittest.main()
