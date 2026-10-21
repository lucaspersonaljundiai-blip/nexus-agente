"""Strict clinic-bound Google read-only contract, all provider calls mocked."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from nexus_adaptacao.google_clinic_reader import (
    ClinicGoogleReadGrant, read_scoped_google_busy,
)
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import CalendarReadOnlyError

TZ=timezone(timedelta(hours=-3))
NOW=datetime(2026,10,21,10,0,tzinfo=TZ)
START=NOW+timedelta(days=1)
END=START+timedelta(days=3)
TOKEN="FAKE_READONLY_OAUTH_TOKEN_NEVER_USE_IN_PRODUCTION"
SCOPE="https://www.googleapis.com/auth/calendar.events.readonly"


class MockPages:
    def __init__(self, *pages):
        self.pages=list(pages)
        self.calls=[]

    def __call__(self, url, headers):
        self.calls.append((url,headers))
        if not self.pages:
            raise RuntimeError("No second Google response")
        result=self.pages.pop(0)
        if isinstance(result,Exception):
            raise result
        return result


class ClinicGoogleReaderTests(unittest.TestCase):
    def setUp(self):
        self.scope=CalendarScope("nexus-tests@example.com","prof1","unit1")
        self.grant=ClinicGoogleReadGrant(
            clinic_id="clinicA",
            calendar_ids=("nexus-tests@example.com","other@example.com"),
            granted_scopes=(SCOPE,),
            expires_at=NOW+timedelta(hours=1),
            bearer_token=TOKEN,clinic_consented_upstream=True,
            operator_authorized_upstream=True,
            integration_paused=False,
            calendar_scopes=(self.scope,CalendarScope("other@example.com","prof2","unit2")))
        self.pages=MockPages({"items":[]})

    def read(self, **changes):
        params=dict(grant=self.grant,clinic_id="clinicA",scope=self.scope,
                    period_start=START,period_end=END,now=NOW,
                    page_loader=self.pages)
        params.update(changes)
        return read_scoped_google_busy(**params)

    def test_only_authorized_calendar_is_read(self):
        snap=self.read()
        self.assertEqual(snap.calendar_id,self.scope.calendar_id)
        self.assertEqual(snap.professional_id,"prof1")
        self.assertEqual(snap.blockers,())
        self.assertEqual(len(self.pages.calls),1)
        self.assertIn("Bearer "+TOKEN,self.pages.calls[0][1]["Authorization"])

    def test_empty_busy_never_creates_available_appointment_slots(self):
        snap=self.read()
        self.assertEqual(snap.blockers,())
        self.assertFalse(hasattr(snap,"appointment_slots"))
        self.assertFalse(hasattr(snap,"available_slots"))

    def test_busy_event_blocks_without_patient_content(self):
        fake={"id":"fake-google-event","status":"confirmed",
              "summary":"Never disclose fake patient title",
              "description":"private test only",
              "start":{"dateTime":"2026-10-22T10:00:00-03:00"},
              "end":{"dateTime":"2026-10-22T11:00:00-03:00"}}
        self.pages=MockPages({"items":[fake]})
        snap=self.read()
        self.assertEqual(len(snap.blockers),1)
        self.assertNotIn("Never disclose",repr(snap))
        self.assertNotIn("private test",repr(snap))

    def test_credential_never_appears_in_repr(self):
        self.assertNotIn(TOKEN,repr(self.grant))
        self.assertNotIn(TOKEN,repr(self.read()))

    def test_two_pages_are_read_completely(self):
        self.pages=MockPages({"items":[],"nextPageToken":"more"},
                             {"items":[]})
        snap=self.read()
        self.assertEqual(snap.blockers,())
        self.assertEqual(len(self.pages.calls),2)
        self.assertIn("pageToken=more",self.pages.calls[1][0])

    def test_clinic_mismatch_blocks_before_transport(self):
        with self.assertRaises(PermissionError):
            self.read(clinic_id="clinicB")
        self.assertEqual(self.pages.calls,[])

    def test_other_calendar_same_clinic_not_whitelisted_blocks(self):
        with self.assertRaises(PermissionError):
            self.read(scope=CalendarScope("private@example.com","prof1","unit1"))
        self.assertEqual(self.pages.calls,[])

    def test_calendar_whitelist_is_independent_per_clinic(self):
        another=replace(self.grant,clinic_id="clinicB")
        with self.assertRaises(PermissionError):
            self.read(grant=another)

    def test_paused_integration_never_reads(self):
        with self.assertRaises(PermissionError):
            self.read(grant=replace(self.grant,integration_paused=True))
        self.assertEqual(self.pages.calls,[])

    def test_consent_not_attested_never_reads(self):
        with self.assertRaises(PermissionError):
            self.read(grant=replace(self.grant,clinic_consented_upstream=False))
        self.assertEqual(self.pages.calls,[])

    def test_operator_not_authorized_never_reads(self):
        with self.assertRaises(PermissionError):
            self.read(grant=replace(self.grant,operator_authorized_upstream=False))
        self.assertEqual(self.pages.calls,[])

    def test_short_lived_credential_never_reads(self):
        with self.assertRaises(PermissionError):
            self.read(grant=replace(self.grant,expires_at=NOW+timedelta(seconds=119)))
        self.assertEqual(self.pages.calls,[])

    def test_expired_credential_never_reads(self):
        with self.assertRaises(PermissionError):
            self.read(grant=replace(self.grant,expires_at=NOW-timedelta(hours=1)))
        self.assertEqual(self.pages.calls,[])

    def test_write_scope_denied_when_constructing_grant(self):
        with self.assertRaises(PermissionError):
            replace(self.grant,granted_scopes=(
                "https://www.googleapis.com/auth/calendar.events",))

    def test_read_and_write_scopes_together_denied(self):
        with self.assertRaises(PermissionError):
            replace(self.grant,granted_scopes=(
                SCOPE,"https://www.googleapis.com/auth/calendar"))

    def test_primary_calendar_is_not_allowed(self):
        with self.assertRaises(ValueError):
            replace(self.grant,calendar_ids=("primary",))

    def test_duplicate_calendar_ids_denied(self):
        with self.assertRaises(ValueError):
            replace(self.grant,calendar_ids=("nexus-tests@example.com",
                                            "nexus-tests@example.com"))

    def test_token_is_ascii_and_whitespace_free(self):
        for token in ("too-short","test token with space",True,None,"é"*32):
            with self.subTest(token_type=type(token)),self.assertRaises(ValueError):
                replace(self.grant,bearer_token=token)

    def test_forged_approval_flag_type_denied(self):
        with self.assertRaises(ValueError):
            replace(self.grant,operator_authorized_upstream=1)

    def test_invalid_naive_expiration_denied(self):
        with self.assertRaises(ValueError):
            replace(self.grant,expires_at=datetime(2026,10,21,11))

    def test_naive_now_denied_before_transport(self):
        with self.assertRaises(ValueError):
            self.read(now=datetime(2026,10,21,11))
        self.assertEqual(self.pages.calls,[])

    def test_past_query_window_denied_before_transport(self):
        with self.assertRaises(ValueError):
            self.read(period_start=NOW-timedelta(days=2),
                      period_end=NOW-timedelta(days=1))
        self.assertEqual(self.pages.calls,[])

    def test_excessively_long_query_window_denied(self):
        with self.assertRaises(ValueError):
            self.read(period_end=END+timedelta(days=50))
        self.assertEqual(self.pages.calls,[])

    def test_provider_failure_never_logs_credential(self):
        self.pages=MockPages(RuntimeError("SECRET_EXCEPTION_FROM_PROVIDER"))
        with self.assertRaises(CalendarReadOnlyError) as ctx:
            self.read()
        self.assertNotIn(TOKEN,str(ctx.exception))
        self.assertNotIn("SECRET_EXCEPTION",str(ctx.exception))

    def test_partial_google_response_fails_closed(self):
        self.pages=MockPages({"kind":"calendar#events"})
        with self.assertRaises(CalendarReadOnlyError):
            self.read()

    def test_lookalike_credentials_cannot_bypass_type(self):
        with self.assertRaises(TypeError):
            self.read(grant={"token":TOKEN,"clinic_id":"clinicA"})
        self.assertEqual(self.pages.calls,[])

    def test_reader_is_never_calendar_writer(self):
        snap=self.read()
        self.assertTrue(hasattr(snap,"require_fresh"))
        self.assertFalse(hasattr(snap,"insert"))
        self.assertFalse(hasattr(snap,"confirm"))
        self.assertNotIn("patient",repr(snap).lower())


if __name__=="__main__":
    unittest.main()
