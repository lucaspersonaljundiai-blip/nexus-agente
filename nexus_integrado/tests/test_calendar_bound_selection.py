"""Adversarial mock calendar-of-origin binding before a separate confirmation."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.calendar_bound_selection import (
    seal_calendar_bound_selection, revalidate_calendar_bound_selection,
)

TZ=timezone(timedelta(hours=-3))
NOW=datetime(2026,10,21,13,0,tzinfo=TZ)
START=datetime(2026,10,23,10,0,tzinfo=TZ)
KEY=b"fictional-selection-calendar-secret-" + b"k"*32


def synthetic(*, fetched, clinic="clinicA", calendar="calA",
              provider="offline_mock", professional="prof1", start=START,
              slot_id="slot1", read=True, revoked=False):
    source=CalendarSource(
        clinic,calendar,provider,"rev1",read,fetched,revoked)
    view=CalendarView(
        clinic,fetched,(CalendarSlot(
            slot_id,professional,start,start+timedelta(minutes=60)),))
    return view,source


class CalendarOriginBoundTests(unittest.TestCase):
    def setUp(self):
        self.initial_view,self.initial_source=synthetic(
            fetched=NOW-timedelta(seconds=2))
        self.current_view,self.current_source=synthetic(
            fetched=NOW+timedelta(seconds=1))
        self.token=seal_calendar_bound_selection(
            view=self.initial_view,source=self.initial_source,
            clinic_id="clinicA",allowed_calendar_ids=("calA","calB"),
            slot_id="slot1",patient_reference="fake-patient",
            now=NOW,secret=KEY)

    def check(self, **kwargs):
        data=dict(
            token=self.token,refreshed_view=self.current_view,
            refreshed_source=self.current_source,clinic_id="clinicA",
            allowed_calendar_ids=("calA","calB"),
            patient_reference="fake-patient",now=NOW+timedelta(seconds=2),
            secret=KEY)
        data.update(kwargs)
        return revalidate_calendar_bound_selection(**data)

    def test_valid_same_calendar_same_professional_same_slot(self):
        output=self.check()
        self.assertTrue(output["calendar_id_bound"])
        self.assertTrue(output["professional_bound"])
        self.assertEqual(output["selected_slot_id"],"slot1")
        self.assertFalse(output["booking_confirmed"])
        self.assertFalse(output["google_oauth_verified"])

    def test_different_calendar_same_clinic_and_slot_id_blocked(self):
        view,source=synthetic(fetched=NOW+timedelta(seconds=1),calendar="calB")
        with self.assertRaises(PermissionError):
            self.check(refreshed_view=view,refreshed_source=source)

    def test_changed_professional_same_calendar_denied(self):
        view,source=synthetic(fetched=NOW+timedelta(seconds=1),professional="prof2")
        with self.assertRaises(ValueError):
            self.check(refreshed_view=view,refreshed_source=source)

    def test_changed_slot_time_same_calendar_denied(self):
        view,source=synthetic(
            fetched=NOW+timedelta(seconds=1),start=START+timedelta(hours=1))
        with self.assertRaises(ValueError):
            self.check(refreshed_view=view,refreshed_source=source)

    def test_unlisted_calendar_rejected_even_if_token_valid(self):
        with self.assertRaises(PermissionError):
            self.check(allowed_calendar_ids=("calB",))

    def test_revoked_source_rejected(self):
        with self.assertRaises(PermissionError):
            self.check(refreshed_source=replace(self.current_source,revoked=True))

    def test_unsigned_read_source_rejected(self):
        with self.assertRaises(PermissionError):
            self.check(refreshed_source=replace(self.current_source,read_scope_attested=False))

    def test_claimed_google_source_cannot_pass_offline_gate(self):
        with self.assertRaises(PermissionError):
            self.check(refreshed_source=replace(self.current_source,provider="google"))

    def test_other_clinic_denied(self):
        view,source=synthetic(fetched=NOW+timedelta(seconds=1),clinic="clinicB")
        with self.assertRaises(PermissionError):
            self.check(clinic_id="clinicB",refreshed_view=view,
                       refreshed_source=source)

    def test_other_contact_denied_even_for_correct_calendar(self):
        with self.assertRaises(PermissionError):
            self.check(patient_reference="fake-patient-B")

    def test_earlier_snapshot_cannot_be_reused(self):
        with self.assertRaises(ValueError):
            self.check(refreshed_view=self.initial_view,
                       refreshed_source=self.initial_source)

    def test_signed_message_does_not_grant_live_write(self):
        output=self.check()
        self.assertEqual(output["messages_sent"],0)
        self.assertEqual(output["patients_billed"],0)
        self.assertFalse(output["external_calendar_write_authorized"])
        self.assertTrue(output["requires_separate_explicit_confirmation"])

    def test_new_revision_same_calendar_can_pass_after_verified_mock_refresh(self):
        updated=replace(self.current_source,revision="rev2")
        self.assertTrue(self.check(refreshed_source=updated)["first_click_valid"])

    def test_expired_first_click_denied(self):
        future=NOW+timedelta(minutes=5)
        view,source=synthetic(fetched=future-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            self.check(refreshed_view=view,refreshed_source=source,now=future)

    def test_tampered_outer_hmac_rejected(self):
        token=self.token[:-1]+("0" if self.token[-1]!="0" else "1")
        with self.assertRaises(PermissionError):
            self.check(token=token)

    def test_explicit_but_wrong_calendar_binding_cannot_override_hmac(self):
        raw,_=self.token.split(".",1)
        d=json.loads(base64.urlsafe_b64decode(raw+"="*(-len(raw)%4)))
        d["calendar_binding"]="1"*64
        encoded=base64.urlsafe_b64encode(json.dumps(
            d,sort_keys=True,separators=(",",":")).encode()).rstrip(b"=").decode()
        new=encoded+"."+hmac.new(KEY,encoded.encode(),hashlib.sha256).hexdigest()
        with self.assertRaises(PermissionError):
            self.check(token=new)

    def test_unsigned_or_wrong_key_fails(self):
        with self.assertRaises(PermissionError):
            self.check(secret=b"different-synthetic-key-32-chars-long")

    def test_original_source_claiming_google_is_rejected_before_sealing(self):
        bad=replace(self.initial_source,provider="google")
        with self.assertRaises(PermissionError):
            seal_calendar_bound_selection(
                view=self.initial_view,source=bad,clinic_id="clinicA",
                allowed_calendar_ids=("calA",),slot_id="slot1",
                patient_reference="fake-patient",now=NOW,secret=KEY)

    def test_output_contains_no_contact_or_clinical_data(self):
        result=repr(self.check())
        self.assertNotIn("fake-patient",result)
        self.assertNotIn("phone",result.lower())
        self.assertNotIn("clinical",result.lower())

    def test_wrong_kind_of_token_rejected(self):
        with self.assertRaises(ValueError):
            self.check(token={"token":self.token})

    def test_same_token_again_is_only_read_check_not_booking(self):
        self.assertEqual(self.check(),self.check())
        self.assertFalse(self.check()["booking_confirmed"])


if __name__=="__main__":
    unittest.main()
