"""Offline scheduling safety: signed first click binds exact professional."""
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path

from nexus_adaptacao.availability_contract import (
    CalendarSlot, CalendarView, seal_slot_selection, revalidate_slot_selection,
)

TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026, 10, 21, 13, 0, tzinfo=TZ)
START = datetime(2026, 10, 22, 9, 0, tzinfo=TZ)
KEY = b"offline-slot-test-secret-32-bytes-plus-000000"
PATIENT = "fictional-local-patient"


def view(*, fetched, clinic="clinicA", professional="docA",
         start=START, duration=60, slot_id="slot1"):
    return CalendarView(
        clinic, fetched, (CalendarSlot(
            slot_id, professional, start, start + timedelta(minutes=duration)),))


def repack(token, edit):
    """Make a correctly signed fixture for malformed/legacy token checks."""
    encoded, _ = token.split(".", 1)
    decoded = json.loads(base64.urlsafe_b64decode(
        encoded + "="*(-len(encoded) % 4)))
    edit(decoded)
    raw = json.dumps(decoded, sort_keys=True, separators=(",", ":")).encode()
    new_encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return (new_encoded + "." +
            hmac.new(KEY, new_encoded.encode(), hashlib.sha256).hexdigest())


class SignedProfessionalTests(unittest.TestCase):
    def setUp(self):
        self.initial = view(fetched=NOW-timedelta(seconds=2))
        self.first_click = seal_slot_selection(
            self.initial, slot_id="slot1", patient_reference=PATIENT,
            now=NOW, secret=KEY)
        self.new_time = NOW+timedelta(seconds=2)

    def checked(self, new_view=None, **kwargs):
        return revalidate_slot_selection(
            kwargs.pop("token", self.first_click),
            new_view if new_view is not None else view(
                fetched=NOW+timedelta(seconds=1)),
            patient_reference=kwargs.pop("patient_reference", PATIENT),
            now=kwargs.pop("now", self.new_time),
            secret=kwargs.pop("secret", KEY))

    def test_original_professional_and_time_accept_new_view(self):
        result = self.checked()
        self.assertTrue(result["first_click_valid"])
        self.assertTrue(result["requires_separate_explicit_confirmation"])
        self.assertFalse(result["booking_confirmed"])
        self.assertFalse(result["external_calendar_revalidated_by_this_module"])
        self.assertEqual(result["slot_id"], "slot1")

    def test_same_slot_id_same_time_different_professional_denied(self):
        new = view(fetched=NOW+timedelta(seconds=1),professional="docB")
        with self.assertRaises(ValueError):
            self.checked(new)

    def test_other_professional_cannot_be_revalidated_by_new_patient(self):
        other = view(fetched=NOW+timedelta(seconds=1),professional="docB")
        with self.assertRaises((ValueError,PermissionError)):
            self.checked(other,patient_reference="another-patient")

    def test_v3_token_includes_professional_identifier(self):
        encoded, _ = self.first_click.split(".", 1)
        data=json.loads(base64.urlsafe_b64decode(
            encoded+"="*(-len(encoded)%4)))
        self.assertEqual(data["v"],3)
        self.assertEqual(data["professional"],"docA")
        self.assertNotIn(PATIENT,json.dumps(data))
        self.assertNotIn("phone",json.dumps(data).lower())

    def test_legacy_v2_token_without_professional_is_rejected(self):
        def downgrade(d):
            d["v"]=2
            del d["professional"]
        old=repack(self.first_click,downgrade)
        with self.assertRaises(ValueError):
            self.checked(token=old)

    def test_correctly_signed_professional_change_cannot_override_new_calendar(self):
        tampered=repack(self.first_click,lambda d:d.update(professional="docB"))
        with self.assertRaises(ValueError):
            self.checked(token=tampered)

    def test_changed_start_with_same_professional_is_denied(self):
        newer=view(fetched=NOW+timedelta(seconds=1),
                   start=START+timedelta(hours=1))
        with self.assertRaises(ValueError):
            self.checked(newer)

    def test_changed_end_with_same_professional_is_denied(self):
        newer=view(fetched=NOW+timedelta(seconds=1),duration=30)
        with self.assertRaises(ValueError):
            self.checked(newer)

    def test_removed_slot_is_denied(self):
        newer=CalendarView("clinicA",NOW+timedelta(seconds=1),())
        with self.assertRaises(ValueError):
            self.checked(newer)

    def test_other_clinic_view_is_denied(self):
        newer=view(fetched=NOW+timedelta(seconds=1),clinic="clinicB")
        with self.assertRaises(PermissionError):
            self.checked(newer)

    def test_other_patient_cannot_confirm_same_first_click(self):
        with self.assertRaises(PermissionError):
            self.checked(patient_reference="another-patient")

    def test_unupdated_view_is_denied(self):
        with self.assertRaises(ValueError):
            self.checked(self.initial)

    def test_view_with_freshness_before_issued_is_denied(self):
        earlier=view(fetched=NOW-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            self.checked(earlier)

    def test_expired_click_is_denied_even_when_professional_matches(self):
        later=NOW+timedelta(minutes=6)
        updated=view(fetched=later-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            self.checked(updated,now=later)

    def test_wrong_signing_secret_is_denied(self):
        with self.assertRaises(PermissionError):
            self.checked(secret=b"alternate-offline-secret-more-than-32-bytes")

    def test_replay_stays_only_a_check_not_a_booking(self):
        first=self.checked()
        again=self.checked()
        self.assertEqual(first,again)
        self.assertFalse(first["booking_confirmed"])
        self.assertNotIn("provider_message_id",first)

    def test_boolean_like_professional_does_not_satisfy_identifier(self):
        with self.assertRaises(ValueError):
            view(fetched=NOW+timedelta(seconds=1),professional=True)


if __name__ == "__main__":
    unittest.main()
