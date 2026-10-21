"""Full offline Google busy -> NEXUS slot options tests, no real OAuth/API."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit
import unittest

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_clinic_reader import ClinicGoogleReadGrant
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.google_scoped_refresh_offline import (
    refresh_scoped_google_fixtures,
)
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda

NOW = datetime(2026, 10, 21, 16, tzinfo=timezone.utc)
BASE = NOW + timedelta(days=1)
S1 = CalendarScope("nexus-a@group.calendar.google.com", "p1", "u1")
S2 = CalendarScope("nexus-b@group.calendar.google.com", "p2", "u2")
TOKEN = "NEXUS_FAKE_ONLY_NEVER_REAL_OAUTH_TOKEN_123"
READ = "https://www.googleapis.com/auth/calendar.events.readonly"


def make_state():
    return SimulatedAgenda(
        [ServiceProfile("consulta", "Medicina", 60)],
        [Practitioner("p1", frozenset({"Medicina"})),
         Practitioner("p2", frozenset({"Medicina"}))],
        [Slot("s1", "consulta", "p1", "u1", BASE, BASE+timedelta(hours=1)),
         Slot("s2", "consulta", "p2", "u2", BASE, BASE+timedelta(hours=1))],
        [ClientPreference("fakepatient", "consulta", True,
                          waiting_for_new_appointment=True)],
    )


def fake_busy(name: str):
    return {"id":name, "status":"confirmed",
            "summary":"FAKE_PRIVATE_PATIENT_TITLE_NOT_DISPLAYED",
            "description":"FAKE_PRIVATE_CLINICAL_NOTES_NOT_DISPLAYED",
            "start":{"dateTime":BASE.isoformat()},
            "end":{"dateTime":(BASE+timedelta(hours=1)).isoformat()}}


class FakeGooglePages:
    def __init__(self, responses=None):
        self.responses = responses or {S1.calendar_id: {"items":[]},
                                       S2.calendar_id: {"items":[]}}
        self.calls=[]

    def __call__(self, url, headers):
        self.calls.append((url,headers))
        if not url.startswith("https://www.googleapis.com/calendar/v3/calendars/"):
            raise RuntimeError("Apenas URL oficial simulada")
        prefix="/calendar/v3/calendars/"
        path=urlsplit(url).path
        calendar=unquote(path.split(prefix,1)[1].split("/events",1)[0])
        value=self.responses[calendar]
        if isinstance(value, Exception):
            raise value
        return value


class ScopedGoogleRefreshIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"nexus_calendar_fixtures.sqlite"
        self.agenda=DurableAgenda.create(self.path,"alpha",make_state())
        self.scope_map=(S1,S2)
        self.grant=ClinicGoogleReadGrant(
            clinic_id="alpha", calendar_ids=(S1.calendar_id,S2.calendar_id),
            calendar_scopes=self.scope_map,
            granted_scopes=(READ,),
            expires_at=NOW+timedelta(hours=1),
            bearer_token=TOKEN,clinic_consented_upstream=True,
            operator_authorized_upstream=True,integration_paused=False,
        )
        self.pages=FakeGooglePages()

    def refresh(self, **changes):
        args=dict(agenda=self.agenda,clinic_id="alpha",grant=self.grant,
                  scopes=self.scope_map,now=NOW,page_loader=self.pages)
        args.update(changes)
        return refresh_scoped_google_fixtures(**args)

    def available_ids(self):
        with self.agenda.lock:
            return {slot.slot_id for slot in
                    self.agenda.available_for("fakepatient", now=NOW)}

    def blocker_ids(self):
        with self.agenda.lock:
            return set(self.agenda.external_blockers)

    def test_no_busy_events_never_adds_appointment_slots(self):
        result=self.refresh()
        self.assertEqual(result.calendars_checked,2)
        self.assertEqual(result.blockers_loaded,0)
        self.assertEqual(result.future_slots_covered,2)
        self.assertEqual(self.available_ids(),{"s1","s2"})
        with self.agenda.lock:
            self.assertEqual(len(self.agenda.slots),2)
            self.assertFalse(self.agenda.bookings)
        self.assertTrue(result.demo_only)
        self.assertEqual(result.calendar_writes,0)
        self.assertEqual(len(self.pages.calls),2)

    def test_realistically_shaped_busy_event_removes_one_offer_option(self):
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("fixture-event")]}
        result=self.refresh()
        self.assertEqual(result.blockers_loaded,1)
        self.assertEqual(self.available_ids(),{"s2"})
        self.assertEqual(len(self.blocker_ids()),1)
        self.assertNotIn("FAKE_PRIVATE",repr(result))
        with self.agenda.lock:
            text=repr(self.agenda.external_blockers)
        self.assertNotIn("FAKE_PRIVATE",text)

    def test_unbusy_calendar_restores_locally_configured_slot(self):
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("fixture-event")]}
        self.refresh()
        self.assertEqual(self.available_ids(),{"s2"})
        self.pages.responses[S1.calendar_id]={"items":[]}
        self.refresh()
        self.assertEqual(self.available_ids(),{"s1","s2"})
        self.assertFalse(self.blocker_ids())

    def test_partial_google_failure_leaves_previous_blockers_unchanged(self):
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("fixture-event")]}
        self.refresh()
        original=self.blocker_ids()
        self.pages.responses[S1.calendar_id]={"items":[]}
        self.pages.responses[S2.calendar_id]=RuntimeError("SECRETS_MUST_NOT_LOG")
        with self.assertRaises(CalendarReadOnlyError) as caught:
            self.refresh()
        self.assertEqual(self.blocker_ids(),original)
        self.assertNotIn("SECRETS",str(caught.exception))
        self.assertNotIn(TOKEN,str(caught.exception))

    def test_partial_pagination_does_not_commit(self):
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("event-1")]}
        self.refresh()
        previous=self.blocker_ids()
        self.pages.responses[S1.calendar_id]={"items":[],"nextPageToken":"next"}
        self.pages.responses[S2.calendar_id]={"items":[]}
        with self.assertRaises(CalendarReadOnlyError):
            self.refresh()
        self.assertEqual(self.blocker_ids(),previous)

    def test_paused_clinic_denies_all_provider_reads(self):
        with self.assertRaises(PermissionError):
            self.refresh(grant=replace(self.grant,integration_paused=True))
        self.assertFalse(self.pages.calls)

    def test_unapproved_clinic_consent_denies_before_read(self):
        with self.assertRaises(PermissionError):
            self.refresh(grant=replace(self.grant,clinic_consented_upstream=False))
        self.assertFalse(self.pages.calls)

    def test_wrong_clinic_identity_cannot_borrow_token(self):
        with self.assertRaises(PermissionError):
            self.refresh(clinic_id="beta")
        self.assertFalse(self.pages.calls)

    def test_wrong_calendar_scope_binding_denied_before_reads(self):
        wrong=(S1,CalendarScope(S2.calendar_id,"p2","wrong_unit"))
        with self.assertRaises(PermissionError):
            self.refresh(scopes=wrong)
        self.assertFalse(self.pages.calls)

    def test_scope_order_can_change_without_changing_authorization(self):
        result=self.refresh(scopes=(S2,S1))
        self.assertEqual(result.calendars_checked,2)
        self.assertEqual(len(self.pages.calls),2)

    def test_expiring_credential_denies_all_reads(self):
        with self.assertRaises(PermissionError):
            self.refresh(grant=replace(
                self.grant,expires_at=NOW+timedelta(seconds=120)))
        self.assertFalse(self.pages.calls)

    def test_missing_test_transport_rejected_without_network(self):
        with self.assertRaises(TypeError):
            self.refresh(page_loader=None)
        self.assertFalse(self.pages.calls)

    def test_unmapped_professional_unit_is_denied_before_transport(self):
        with self.agenda.lock:
            self.agenda.slots["s3"]=Slot(
                "s3","consulta","p1","new_unit",BASE,BASE+timedelta(hours=1))
        with self.assertRaises(CalendarReadOnlyError):
            self.refresh()
        self.assertFalse(self.pages.calls)

    def test_one_calendar_missing_future_slot_denies_complete_round(self):
        with self.agenda.lock:
            del self.agenda.slots["s2"]
        with self.assertRaises(CalendarReadOnlyError):
            self.refresh()
        self.assertFalse(self.blocker_ids())

    def test_older_calendar_response_does_not_leak_patient_details(self):
        self.pages.responses[S1.calendar_id]={
            "items":[fake_busy("event-1")],
            "nextPageToken":"INCOMPLETE_MOCK_PAGE",
        }
        with self.assertRaises(CalendarReadOnlyError) as caught:
            self.refresh()
        self.assertNotIn("FAKE_PRIVATE",str(caught.exception))
        self.assertFalse(self.blocker_ids())

    def test_separate_clinic_database_state_unmodified(self):
        DurableAgenda.create(self.path,"beta",make_state())
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("fixture-event")]}
        self.refresh()
        other=DurableAgenda.open(self.path,"beta")
        with other.lock:
            self.assertFalse(other.external_blockers)
            self.assertEqual(len(other.slots),2)

    def test_mock_provider_never_writes_events_or_sends_whatsapp(self):
        self.pages.responses[S1.calendar_id]={"items":[fake_busy("fixture-event")]}
        self.refresh()
        for url, headers in self.pages.calls:
            self.assertIn("/events?",url)
            self.assertTrue(url.startswith("https://www.googleapis.com/"))
            self.assertEqual(headers["Authorization"],"Bearer "+TOKEN)
        with self.agenda.lock:
            self.assertFalse(self.agenda.bookings)
            self.assertFalse(self.agenda.offers)


    def test_cross_tenant_target_agenda_rejected_before_provider_read(self):
        beta = DurableAgenda.create(self.path, "beta", make_state())
        with self.assertRaisesRegex(PermissionError, "outra clínica"):
            self.refresh(agenda=beta)
        self.assertFalse(self.pages.calls)
        with beta.lock:
            self.assertFalse(beta.external_blockers)
            self.assertEqual(len(beta.slots), 2)

    def test_cross_tenant_refresh_cannot_erase_existing_busy_snapshot(self):
        beta = DurableAgenda.create(self.path, "beta", make_state())
        beta_grant = replace(self.grant, clinic_id="beta")
        self.pages.responses[S1.calendar_id] = {
            "items": [fake_busy("already-busy-beta")]}
        refresh_scoped_google_fixtures(
            agenda=beta, clinic_id="beta", grant=beta_grant,
            scopes=self.scope_map, now=NOW, page_loader=self.pages)
        with beta.lock:
            previous = tuple(sorted(beta.external_blockers))
        self.pages.calls.clear()
        self.pages.responses[S1.calendar_id] = {"items": []}
        with self.assertRaises(PermissionError):
            self.refresh(agenda=beta)
        self.assertFalse(self.pages.calls)
        with beta.lock:
            self.assertEqual(tuple(sorted(beta.external_blockers)), previous)

    def test_caller_cannot_swap_clinic_name_to_match_wrong_agenda(self):
        beta_grant = replace(self.grant, clinic_id="beta")
        with self.assertRaises(PermissionError):
            self.refresh(clinic_id="beta", grant=beta_grant)
        self.assertFalse(self.pages.calls)
        self.assertFalse(self.blocker_ids())

    def test_correctly_bound_second_clinic_remains_operational_in_mock(self):
        beta = DurableAgenda.create(self.path, "beta", make_state())
        beta_grant = replace(self.grant, clinic_id="beta")
        self.pages.responses[S1.calendar_id] = {
            "items": [fake_busy("beta-busy")]}
        outcome = self.refresh(agenda=beta, clinic_id="beta", grant=beta_grant)
        self.assertEqual(outcome.blockers_loaded, 1)
        with beta.lock:
            self.assertEqual(len(beta.external_blockers), 1)
        self.assertFalse(self.blocker_ids())

    def test_identical_scope_ids_do_not_override_tenant_binding(self):
        beta = DurableAgenda.create(self.path, "beta", make_state())
        # Same professional, unit, calendar and SQLite file do not prove
        # tenant identity; only durable agenda's tenant binding qualifies.
        self.assertEqual(
            {(s.professional_id, s.unit_id) for s in beta.slots.values()},
            {(s.professional_id, s.unit_id) for s in self.agenda.slots.values()},
        )
        with self.assertRaises(PermissionError):
            self.refresh(agenda=beta)
        self.assertEqual(len(self.pages.calls), 0)



if __name__=="__main__":
    unittest.main()
