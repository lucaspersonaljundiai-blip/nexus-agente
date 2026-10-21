"""Short-lived signed clinic-to-lead scope, all identifiers synthetic."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import unittest

from nexus_adaptacao.lead_tenant_binding import (
    seal_mock_lead_scope, validate_mock_lead_scope,
)

NOW=datetime(2026,10,21,12,tzinfo=timezone.utc)
SECRET=b"fully-fictional-b2b-fixture-secret-for-tests-" + b"z"*32


class LeadBindingContractTests(unittest.TestCase):
    def seal(self, **overrides):
        p=dict(clinic_id="clinicA",lead_id="leadA",now=NOW,secret=SECRET)
        p.update(overrides)
        return seal_mock_lead_scope(**p)

    def verify(self, token=None, **overrides):
        p=dict(token=token if token is not None else self.seal(),
               clinic_id="clinicA",lead_id="leadA",
               now=NOW+timedelta(seconds=1),secret=SECRET)
        p.update(overrides)
        return validate_mock_lead_scope(**p)

    def repack(self, token, update):
        encoded,_=token.split(".",1)
        d=json.loads(base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4)))
        update(d)
        raw=json.dumps(d,sort_keys=True,separators=(",",":")).encode("utf-8")
        body=base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        return body+"."+hmac.new(SECRET,body.encode(),hashlib.sha256).hexdigest()

    def test_valid_pair_has_no_permission_grants(self):
        x=self.verify()
        self.assertTrue(x["clinic_and_lead_bound"])
        self.assertFalse(x["business_contact_permission_verified_here"])
        self.assertFalse(x["real_pilot_authorized"])
        self.assertEqual(x["outbound_contacts"],0)

    def test_different_clinic_rejected(self):
        with self.assertRaises(PermissionError):
            self.verify(clinic_id="clinicB")

    def test_different_lead_rejected(self):
        with self.assertRaises(PermissionError):
            self.verify(lead_id="leadB")

    def test_wrong_key_rejected(self):
        with self.assertRaises(PermissionError):
            self.verify(secret=b"alternate-fixture-secret-"+b"k"*40)

    def test_tampered_signature_rejected(self):
        x=self.seal()
        bad=x[:-1]+("a" if x[-1]!="a" else "b")
        with self.assertRaises(PermissionError):
            self.verify(token=bad)

    def test_expired_token_denied(self):
        old=self.seal(now=NOW-timedelta(hours=2))
        with self.assertRaises(ValueError):
            self.verify(token=old)

    def test_future_issue_time_denied(self):
        future=self.seal(now=NOW+timedelta(minutes=1))
        with self.assertRaises(ValueError):
            self.verify(token=future)

    def test_lifetime_over_hour_denied(self):
        with self.assertRaises(ValueError):
            self.seal(lifetime_seconds=3601)

    def test_boolean_lifetime_denied(self):
        with self.assertRaises(ValueError):
            self.seal(lifetime_seconds=True)

    def test_short_key_denied(self):
        with self.assertRaises(ValueError):
            self.seal(secret=b"too-short")

    def test_bool_key_denied(self):
        with self.assertRaises(ValueError):
            self.seal(secret=True)

    def test_invalid_lead_id_denied(self):
        with self.assertRaises(ValueError):
            self.seal(lead_id="patient contact with spaces")

    def test_invalid_clinic_id_denied(self):
        with self.assertRaises(ValueError):
            self.seal(clinic_id="other clinic with spaces")

    def test_duplicate_payload_fields_denied_even_correctly_signed(self):
        valid=self.seal()
        encoded,_=valid.split(".",1)
        d=json.loads(base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4)))
        raw=json.dumps(d,separators=(",",":"))
        raw=raw.replace('"lead":"leadA"','"lead":"leadA","lead":"leadB"')
        self.assertNotEqual(raw.count('"lead"'),1)
        body=base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()
        altered=body+"."+hmac.new(SECRET,body.encode(),hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.verify(token=altered)

    def test_correctly_signed_changed_lead_still_denied(self):
        x=self.repack(self.seal(),lambda d:d.update(lead="leadB"))
        with self.assertRaises(PermissionError):
            self.verify(token=x)

    def test_correctly_signed_changed_clinic_still_denied(self):
        x=self.repack(self.seal(),lambda d:d.update(clinic="clinicB"))
        with self.assertRaises(PermissionError):
            self.verify(token=x)

    def test_payload_does_not_contain_patient_contact(self):
        token=self.seal()
        self.assertNotIn("patient",token)
        self.assertNotIn("phone",token)
        self.assertNotIn("clinicA",token)  # body is base64-encoded, not cleartext

    def test_missing_token_denied(self):
        with self.assertRaises(ValueError):
            self.verify(token={})

    def test_token_cannot_be_used_at_expiration_instant(self):
        token=self.seal(lifetime_seconds=2)
        with self.assertRaises(ValueError):
            self.verify(token=token,now=NOW+timedelta(seconds=2))


if __name__=="__main__":
    unittest.main()
