"""Offline verification: a Google calendar grant pins professional and unit.

The test loader is fictitious. No Google OAuth grant, patient or network.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from nexus_adaptacao.google_clinic_reader import (
    ClinicGoogleReadGrant, read_scoped_google_busy,
)
from nexus_adaptacao.google_gate import CalendarScope


TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026, 10, 21, 10, tzinfo=TZ)
TOKEN = "FIXTURE_ONLY_READONLY_OAUTH_NEVER_REAL"
READ = "https://www.googleapis.com/auth/calendar.events.readonly"
A = CalendarScope("clinic-calendar-a@example.com", "professional-a", "unit-a")
B = CalendarScope("clinic-calendar-b@example.com", "professional-b", "unit-b")


class ScopeBoundGrantTests(unittest.TestCase):
    def setUp(self):
        self.pages = []
        self.grant = ClinicGoogleReadGrant(
            clinic_id="clinic-a", calendar_ids=(A.calendar_id, B.calendar_id),
            granted_scopes=(READ,), bearer_token=TOKEN,
            expires_at=NOW + timedelta(hours=1),
            clinic_consented_upstream=True,
            operator_authorized_upstream=True,
            integration_paused=False, calendar_scopes=(A, B),
        )

    def load(self, url, headers):
        self.pages.append((url, headers))
        return {"items": []}

    def read(self, scope=A, grant=None):
        return read_scoped_google_busy(
            grant=grant or self.grant, clinic_id="clinic-a", scope=scope,
            now=NOW, period_start=NOW + timedelta(hours=1),
            period_end=NOW + timedelta(hours=3),
            page_loader=self.load,
        )

    def test_allow_exact_professional_unit_calendar_binding(self):
        result = self.read(A)
        self.assertEqual(result.calendar_id, A.calendar_id)
        self.assertEqual((result.professional_id, result.unit_id),
                         (A.professional_id, A.unit_id))
        self.assertEqual(len(self.pages), 1)

    def test_two_scoped_calendars_may_be_read_separately(self):
        self.read(A)
        self.read(B)
        self.assertEqual(len(self.pages), 2)

    def test_professional_substitution_is_rejected_before_transport(self):
        forged = CalendarScope(A.calendar_id, "professional-b", "unit-a")
        with self.assertRaises(PermissionError):
            self.read(forged)
        self.assertEqual(self.pages, [])

    def test_unit_substitution_is_rejected_before_transport(self):
        forged = CalendarScope(A.calendar_id, "professional-a", "unit-b")
        with self.assertRaises(PermissionError):
            self.read(forged)
        self.assertEqual(self.pages, [])

    def test_swapped_professionals_across_whitelisted_calendars_fail(self):
        forged = CalendarScope(B.calendar_id, A.professional_id, B.unit_id)
        with self.assertRaises(PermissionError):
            self.read(forged)
        self.assertEqual(self.pages, [])

    def test_missing_scope_bindings_cannot_create_grant(self):
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=())
        self.assertEqual(self.pages, [])

    def test_missing_calendar_in_scope_map_is_rejected(self):
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=(A,))

    def test_scope_not_present_in_calendar_allowlist_is_rejected(self):
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=(A, B,
                    CalendarScope("unlisted@example.com", "prof-c", "unit-c")))

    def test_duplicate_calendar_binding_rejected(self):
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=(A, A))

    def test_duplicate_professional_unit_on_different_calendars_denied(self):
        forged = CalendarScope(B.calendar_id, A.professional_id, A.unit_id)
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=(A, forged))

    def test_wrong_type_binding_rejected(self):
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=[A, B])
        with self.assertRaises(ValueError):
            replace(self.grant, calendar_scopes=(A, {"calendar_id": B.calendar_id}))

    def test_grant_cannot_be_reissued_to_unlisted_calendar(self):
        other = CalendarScope("unlisted@example.com", A.professional_id, A.unit_id)
        with self.assertRaises(PermissionError):
            self.read(other)
        self.assertEqual(self.pages, [])

    def test_paused_clinic_blocks_even_valid_scope_before_transport(self):
        with self.assertRaises(PermissionError):
            self.read(A, grant=replace(self.grant, integration_paused=True))
        self.assertEqual(self.pages, [])

    def test_other_clinic_cannot_borrow_grant_even_valid_calendar(self):
        with self.assertRaises(PermissionError):
            self.read(A, grant=replace(self.grant, clinic_id="clinic-b"))
        self.assertEqual(self.pages, [])


if __name__ == "__main__":
    unittest.main()
