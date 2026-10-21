import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import timedelta, date
from test_google_flow import scenario, snapshot, event, NOW
import test_briefing_view
from nexus_adaptacao.briefing_view import build_briefing_view
from nexus_adaptacao.integrated_google import read_with_historical_oauth, persist_configured_scope
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.persistence import NexusStore
from nexus_adaptacao.preference_polls import PreferencePolls, professional_menu
from nexus_google_v09 import READ_SCOPES
from nexus_engine import ScheduleError


class IntegrationTests(unittest.TestCase):
    def read(self, **overrides):
        args = dict(state_dir='/unused', calendar_id='test@invalid.example',
                    professional_id='p', unit_id='u', period_start=NOW,
                    period_end=NOW + timedelta(days=7), fetched_at=NOW,
                    credential_provider=lambda **kw: SimpleNamespace(scopes=READ_SCOPES, token='fake'),
                    page_loader=lambda *a: {'items': [event('busy', 9)]})
        args.update(overrides)
        return read_with_historical_oauth(**args)

    def test_historical_auth_feeds_current_reader(self):
        self.assertEqual(len(self.read().blockers), 1)

    def test_primary_rejected_before_credentials(self):
        with self.assertRaises(ScheduleError):
            self.read(calendar_id='primary', credential_provider=lambda **kw: self.fail())

    def test_write_scope_rejected(self):
        with self.assertRaises(CalendarReadOnlyError):
            self.read(credential_provider=lambda **kw: SimpleNamespace(scopes=['calendar'], token='fake'))

    def test_snapshot_persists_after_reopen_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'db.sqlite'
            snap = self.read()
            slots = list(scenario([]).slots.values())[:3]
            for _ in range(2):
                persist_configured_scope(NexusStore(path),snap,slots,clinic_id='a',specialty='medicina',now=NOW)
            report = NexusStore(path).report(clinic_id='a',end=NOW)
            self.assertEqual(report['occupied_slots'],1)
            self.assertEqual(report['free_slots'],2)
            self.assertEqual(NexusStore(path).report(clinic_id='b',end=NOW)['slots_sampled'],0)

    def test_stale_or_incomplete_snapshot_does_not_replace(self):
        with tempfile.TemporaryDirectory() as d:
            store=NexusStore(Path(d)/'db')
            with self.assertRaises(CalendarReadOnlyError):
                persist_configured_scope(store,self.read(),[],clinic_id='a',specialty='medicina',now=NOW+timedelta(hours=1))
            with self.assertRaises(CalendarReadOnlyError):
                persist_configured_scope(store,self.read(),scenario([]).slots.values(),clinic_id='a',specialty='medicina',now=NOW)
            self.assertTrue(store.report(clinic_id='a',end=NOW)['snapshot_missing'])


class PollTests(unittest.TestCase):
    def setUp(self):
        self.agenda=scenario([])
        self.calls=[]
        self.p=PreferencePolls(self.agenda,refresh=lambda now:self.calls.append(now))
        self.patient='paciente-ficticio'

    def test_interest_checks_calendar_and_asks_preference(self):
        poll=self.p.begin(self.patient,now=NOW)
        self.assertEqual(len(self.calls),1)
        self.assertIn('dia ou horário',poll.question)

    def test_day_shows_times_and_time_shows_days(self):
        by_day=self.p.choose(self.patient,now=NOW,day=date(2026,10,22))
        self.assertEqual([o.label for o in by_day.options],['09:00','10:00','11:00'])
        by_time=self.p.choose(self.patient,now=NOW,time='10:00')
        self.assertEqual([o.label for o in by_time.options],['22/10/2026 às 10:00'])
        self.assertEqual(self.p.click(self.patient,by_day,'9h',now=NOW).status,'rejected')

    def test_conflict_between_offer_and_click(self):
        poll=self.p.choose(self.patient,now=NOW,time='10:00')
        self.p.refresh=lambda now:self.agenda.replace_external_blockers(snapshot([event('x',10)]).blockers,now=now)
        self.assertEqual(self.p.click(self.patient,poll,'10h',now=NOW).status,'rejected')
        self.assertEqual(self.agenda.bookings['reserva'].slot_id,'original')

    def test_duplicate_click_and_other_patient(self):
        poll=self.p.choose(self.patient,now=NOW,time='10:00')
        with self.assertRaises(PermissionError):self.p.click('other',poll,'10h',now=NOW)
        self.assertEqual(self.p.click(self.patient,poll,'10h',now=NOW).status,'confirmed')
        self.assertEqual(self.p.click(self.patient,poll,'10h',now=NOW).status,'already_confirmed')

    def test_failed_refresh_never_confirms(self):
        poll=self.p.choose(self.patient,now=NOW,time='10:00')
        def unavailable(now):raise CalendarReadOnlyError('offline')
        self.p.refresh=unavailable
        with self.assertRaises(CalendarReadOnlyError):self.p.click(self.patient,poll,'10h',now=NOW)
        self.assertEqual(self.agenda.bookings['reserva'].slot_id,'original')

    def test_professional_buttons(self):
        self.assertEqual([o.id for o in professional_menu().options],['briefing','history','team'])


class BriefingContractTests(unittest.TestCase):
    def test_exact_three_fields(self):
        fixture=test_briefing_view.BriefingViewTests()
        fixture.setUp()
        try:
            fixture.context('motivo_informado','Retorno','reason')
            fixture.context('exames_previstos','Não','exam')
            result=build_briefing_view(fixture.s,fixture.doc,'c2')
            self.assertEqual(set(result['resumo_whatsapp']),{'motivo','retorno','exames'})
        finally:
            fixture.doCleanups()
