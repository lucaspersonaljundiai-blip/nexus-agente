"""Offline signed booking-selection fields must have unambiguous JSON semantics.

A fixture can re-sign arbitrary payloads; no Google writes or actual booking.
"""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.availability_contract import (
    CalendarSlot, CalendarView, seal_slot_selection,
    revalidate_slot_selection,
)

TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026,10,21,10,tzinfo=TZ)
KEY = b"fictional-calendar-selection-signing-secret-00000000"
START = NOW + timedelta(days=2)


def view(*, fetched):
    return CalendarView("fictional-clinic-a", fetched,
                        (CalendarSlot("slot-1","professional-1",
                                      START,START+timedelta(minutes=60)),))


class SignedSelectionCanonicalJSONTests(unittest.TestCase):
    def setUp(self):
        self.original=view(fetched=NOW-timedelta(seconds=3))
        self.fresh=view(fetched=NOW+timedelta(seconds=1))
        self.token=seal_slot_selection(
            self.original,slot_id="slot-1",patient_reference="fictional-patient",
            now=NOW,secret=KEY)

    def resign(self, raw):
        encoded=base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        mac=hmac.new(KEY,encoded.encode("ascii"),hashlib.sha256).hexdigest()
        return encoded+"."+mac

    def payload(self):
        part=self.token.split(".",1)[0]
        return base64.urlsafe_b64decode(part+"="*(-len(part)%4))

    def check(self, token=None):
        return revalidate_slot_selection(
            token or self.token,self.fresh,
            patient_reference="fictional-patient",
            now=NOW+timedelta(seconds=2),secret=KEY)

    def duplicated(self, key, value):
        raw=self.payload()
        return self.resign(raw[:-1]+b',"'+key.encode()+b'":'+
                           json.dumps(value).encode()+b'}')

    def test_01_valid_signed_token_allows_first_click_only(self):
        out=self.check()
        self.assertTrue(out["first_click_valid"])
        self.assertFalse(out["booking_confirmed"])

    def test_02_duplicate_clinic_conflicting_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("clinic","fictional-clinic-b"))

    def test_03_duplicate_clinic_same_value_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("clinic","fictional-clinic-a"))

    def test_04_duplicate_patient_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("patient","fake-digest"))

    def test_05_duplicate_slot_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("slot","slot-2"))

    def test_06_duplicate_professional_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("professional","professional-2"))

    def test_07_duplicate_version_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("v",3))

    def test_08_duplicate_snapshot_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("snapshot",NOW.isoformat()))

    def test_09_duplicate_issue_time_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("issued",NOW.isoformat()))

    def test_10_duplicate_expiration_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("expires",NOW.isoformat()))

    def test_11_duplicate_start_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("start",START.isoformat()))

    def test_12_duplicate_end_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.duplicated("end",(START+timedelta(hours=1)).isoformat()))

    def test_13_nonfinite_nan_denied_even_with_valid_signature(self):
        raw=self.payload().replace(b'"v":3',b'"v":NaN')
        self.assertNotEqual(raw,self.payload())
        with self.assertRaises(ValueError):
            self.check(self.resign(raw))

    def test_14_nonfinite_infinity_denied(self):
        raw=self.payload().replace(b'"v":3',b'"v":Infinity')
        with self.assertRaises(ValueError):
            self.check(self.resign(raw))

    def test_15_negative_infinity_denied(self):
        raw=self.payload().replace(b'"v":3',b'"v":-Infinity')
        with self.assertRaises(ValueError):
            self.check(self.resign(raw))

    def test_16_order_independent_valid_signed_claims(self):
        record=json.loads(self.payload())
        changed=json.dumps(dict(reversed(tuple(record.items()))),
                           separators=(",",":")).encode()
        self.assertTrue(self.check(self.resign(changed))["first_click_valid"])

    def test_17_extra_private_claim_denied(self):
        token=self.resign(self.payload()[:-1]+b',"phone":"NOT_REAL_PRIVATE_NUMBER"}')
        with self.assertRaises(ValueError) as error:
            self.check(token)
        self.assertNotIn("NOT_REAL_PRIVATE_NUMBER",str(error.exception))

    def test_18_ambiguous_signed_token_never_confirms_booking(self):
        self.assertEqual(self.check()["booking_confirmed"],False)
        with self.assertRaises(ValueError):
            self.check(self.duplicated("slot","slot-for-another-patient"))

    def test_19_signed_token_does_not_contain_raw_patient_id(self):
        self.assertNotIn(b"fictional-patient",self.payload())

    def test_20_malformed_signed_json_denied(self):
        with self.assertRaises(ValueError):
            self.check(self.resign(b'{"v":3,"clinic":'))

if __name__ == "__main__":
    unittest.main()
