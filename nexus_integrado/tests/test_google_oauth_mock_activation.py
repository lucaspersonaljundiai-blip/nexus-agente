"""No-network Google OAuth synthetic code -> fake SDK -> agenda E2E tests."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, unquote
import unittest

from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
from nexus_adaptacao.google_oauth_mock_activation import (
    MockGoogleSDKReceipt, complete_mock_google_oauth,
)
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_scoped_refresh_offline import refresh_scoped_google_fixtures
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda

NOW = datetime(2026,10,21,18,0,tzinfo=timezone.utc)
SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
CLIENT = "fake-client-123.apps.googleusercontent.com"
CALA = "mock-cal-a@group.calendar.google.com"
CALB = "mock-cal-b@group.calendar.google.com"
SA = CalendarScope(CALA,"practitioner-a","unit-a")
SB = CalendarScope(CALB,"practitioner-b","unit-b")
SUBJECT = "mock.google.subject."+"1"*32
TOKEN = "mock.google.access."+"a"*32
CODE = "mock.google.code."+"b"*32
START = NOW+timedelta(days=1)


def agenda_state():
    return SimulatedAgenda(
        [ServiceProfile("consulta","Medicina",60)],
        [Practitioner("practitioner-a",frozenset({"Medicina"})),
         Practitioner("practitioner-b",frozenset({"Medicina"}))],
        [Slot("sa","consulta","practitioner-a","unit-a",START,
              START+timedelta(hours=1)),
         Slot("sb","consulta","practitioner-b","unit-b",START,
              START+timedelta(hours=1))],
        [ClientPreference("mockpatient","consulta",True,
                          waiting_for_new_appointment=True)],
    )


class OfflineGoogleMockActivationTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"oauth.sqlite"
        self.broker=GoogleOAuthReadOnlyPreflight(
            self.path, client_id=CLIENT,
            redirect_uri="https://nexus.example.invalid/google/callback",
            allowed_calendars_by_clinic={"clinic-a":(CALA,CALB),
                                          "clinic-b":("other@group.calendar.google.com",)})
        self.start=self.broker.begin(
            clinic_id="clinic-a",calendar_id=CALA,now=NOW,
            operator_authorized_upstream=True)
        self.receipt=MockGoogleSDKReceipt(
            access_token=TOKEN,token_type="Bearer",scopes=(SCOPE,),
            expires_in=3600,audience_client_id=CLIENT,
            google_subject_fixture=SUBJECT)

    def activation(self, **changes):
        params=dict(
            preflight=self.broker,
            raw_query=urlencode({"state":self.start.state,"code":CODE,
                                 "scope":SCOPE}),
            trusted_state=self.start.state,
            server_pkce_verifier=self.start.pkce_verifier,
            clinic_id="clinic-a",selected_calendar=CALA,
            calendar_scopes=(SA,SB),receipt=self.receipt,
            trusted_mock_subject=SUBJECT,now=NOW+timedelta(minutes=1),
            operator_authorized_upstream=True,
            clinic_consented_upstream=True)
        params.update(changes)
        return complete_mock_google_oauth(**params)

    def test_offline_completion_returns_fake_grant_not_real_connection(self):
        result=self.activation()
        self.assertTrue(result.fixture_grant_ready)
        self.assertTrue(result.state_consumed)
        self.assertFalse(result.google_connected)
        self.assertFalse(result.provider_identity_verified)
        self.assertFalse(result.token_exchange_performed)
        self.assertEqual(result.provider_calls_made,0)
        self.assertEqual(result.calendar_writes,0)
        self.assertTrue(result.simulation_only)
        grant=result.test_grant
        self.assertEqual(grant.calendar_ids,(CALA,CALB))
        self.assertEqual(grant.granted_scopes,(SCOPE,))
        self.assertEqual(grant.bearer_token,TOKEN)
        self.assertFalse(grant.integration_paused)
        self.assertTrue(grant.fixture_only)
        self.assertNotIn(TOKEN,repr(result))
        self.assertNotIn(TOKEN,repr(self.receipt))

    def test_state_consumed_once_cannot_reactivate(self):
        self.activation()
        with self.assertRaises(PermissionError):
            self.activation()

    def test_wrong_session_state_denies_without_consumption(self):
        for state in (None,1,"wrong", "mock.google.state.invalid"):
            with self.subTest(state=state),self.assertRaises(PermissionError):
                self.activation(trusted_state=state)
        self.assertTrue(self.activation().state_consumed)

    def test_wrong_pkce_denies_without_consumption(self):
        with self.assertRaises(PermissionError):
            self.activation(server_pkce_verifier="A"*86)
        self.assertTrue(self.activation().state_consumed)

    def test_google_denial_cannot_be_turned_into_grant(self):
        query=urlencode({"state":self.start.state,"error":"access_denied"})
        with self.assertRaises(PermissionError):
            self.activation(raw_query=query)
        with self.assertRaises(PermissionError):
            self.activation()

    def test_real_auth_code_is_never_accepted(self):
        raw=urlencode({"state":self.start.state,"code":"4/REAL_GOOGLE_CODE_EXAMPLE"})
        with self.assertRaises(PermissionError):
            self.activation(raw_query=raw)
        self.assertTrue(self.activation().state_consumed)

    def test_cross_clinic_injection_denied_before_consuming_state(self):
        with self.assertRaises(PermissionError):
            self.activation(clinic_id="clinic-b")
        with self.assertRaises(PermissionError):
            self.activation(selected_calendar="private-calendar")
        self.assertTrue(self.activation().state_consumed)

    def test_provider_receipt_wrong_audience_burns_state(self):
        receipt=replace(self.receipt,
                        audience_client_id="other.apps.googleusercontent.com")
        with self.assertRaises(PermissionError):
            self.activation(receipt=receipt)
        with self.assertRaises(PermissionError):
            self.activation()

    def test_provider_receipt_wrong_identity_burns_state(self):
        receipt=replace(self.receipt,
                        google_subject_fixture="mock.google.subject."+"2"*32)
        with self.assertRaises(PermissionError):
            self.activation(receipt=receipt)
        with self.assertRaises(PermissionError):
            self.activation()

    def test_provider_scope_escalation_is_rejected(self):
        receipt=replace(self.receipt,scopes=(
            SCOPE,"https://www.googleapis.com/auth/calendar.events"))
        with self.assertRaises(PermissionError):
            self.activation(receipt=receipt)
        with self.assertRaises(PermissionError):
            self.activation()

    def test_provider_write_only_scope_is_rejected(self):
        receipt=replace(self.receipt,scopes=(
            "https://www.googleapis.com/auth/calendar.events",))
        with self.assertRaises(PermissionError):
            self.activation(receipt=receipt)

    def test_provider_token_type_and_malformed_expiry_rejected(self):
        for receipt in (
            replace(self.receipt,token_type="Basic"),
            replace(self.receipt,expires_in=True),
            replace(self.receipt,expires_in=180),
            replace(self.receipt,expires_in=3601),
            replace(self.receipt,access_token="real-provider-token"),
        ):
            with self.subTest(receipt=repr(receipt)):
                self.start=self.broker.begin(
                    clinic_id="clinic-a",calendar_id=CALA,now=NOW,
                    operator_authorized_upstream=True)
                with self.assertRaises(PermissionError):
                    self.activation(receipt=receipt)
                # Invalid receipt burns the issued consent; cannot retry it.
                with self.assertRaises(PermissionError):
                    self.activation()

    def test_owner_or_clinic_consent_denied(self):
        for changes in (
            {"operator_authorized_upstream":False},
            {"operator_authorized_upstream":1},
            {"clinic_consented_upstream":False},
            {"clinic_consented_upstream":"yes"},
        ):
            with self.subTest(changes=changes),self.assertRaises(PermissionError):
                self.activation(**changes)
        self.assertTrue(self.activation().state_consumed)

    def test_calendar_professional_unit_mapping_is_complete(self):
        for scopes in ((SA,), (SA, SA),
                       (SA,CalendarScope(CALB,"practitioner-a","unit-a")),
                       (SA,CalendarScope("other-calendar","practitioner-b","unit-b")),
                       [SA,SB]):
            with self.subTest(scopes=scopes),self.assertRaises(
                    (ValueError,PermissionError)):
                self.activation(calendar_scopes=scopes)
        self.assertTrue(self.activation().state_consumed)

    def test_fixture_token_not_stored_in_sqlite(self):
        self.activation()
        data=self.path.read_bytes()
        for forbidden in (TOKEN.encode(),CODE.encode(),SUBJECT.encode(),
                          b"Bearer ", b"refresh_token"):
            self.assertNotIn(forbidden,data)

    def test_mock_grant_e2e_busy_filters_slots_without_google_calls(self):
        result=self.activation()
        local=Path(self.path.parent)/"slots.sqlite"
        agenda=DurableAgenda.create(local,"clinic-a",agenda_state())
        busy={
            "id":"fixture-not-real","status":"confirmed",
            "summary":"INTERNAL_FAKE_CLINICAL_TITLE",
            "start":{"dateTime":START.isoformat()},
            "end":{"dateTime":(START+timedelta(hours=1)).isoformat()},
        }
        calls=[]
        def fake_pages(url, headers):
            calls.append(url)
            self.assertEqual(headers["Authorization"],"Bearer "+TOKEN)
            decoded_url=unquote(url)
            if CALA in decoded_url:
                return {"items":[busy]}
            if CALB in decoded_url:
                return {"items":[]}
            raise AssertionError("Unknown calendar")
        report=refresh_scoped_google_fixtures(
            agenda=agenda,clinic_id="clinic-a",grant=result.test_grant,
            scopes=(SA,SB),now=NOW+timedelta(minutes=1),
            page_loader=fake_pages)
        self.assertEqual(report.blockers_loaded,1)
        self.assertEqual(report.calendar_writes,0)
        with agenda.lock:
            offered={s.slot_id for s in
                     agenda.available_for("mockpatient",now=NOW)}
            self.assertFalse(agenda.bookings)
        self.assertEqual(offered,{"sb"})
        self.assertEqual(len(calls),2)
        self.assertEqual(result.provider_calls_made,0)

    def test_wrong_mock_scope_cannot_read_from_other_professional(self):
        result=self.activation()
        grant=result.test_grant
        self.assertEqual(grant.calendar_scopes,(SA,SB))
        self.assertFalse(any(s.calendar_id=="primary" for s in grant.calendar_scopes))

    def test_wrong_subject_trusted_expectation_blocks(self):
        with self.assertRaises(PermissionError):
            self.activation(trusted_mock_subject="mock.google.subject."+"9"*32)

    def test_receipt_is_required_type_not_untrusted_dict(self):
        with self.assertRaises(PermissionError):
            self.activation(receipt={"access_token":TOKEN})
        with self.assertRaises(PermissionError):
            self.activation()

    def test_expiry_of_state_blocks_grant(self):
        with self.assertRaises(PermissionError):
            self.activation(now=NOW+timedelta(minutes=10))


if __name__=="__main__":
    unittest.main()
