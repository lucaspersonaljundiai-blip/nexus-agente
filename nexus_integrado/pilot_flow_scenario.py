"""Executable synthetic pilot. Separate SQLite files; no network or real sends.

Run: python pilot_flow_scenario.py
The CLI uses a fresh temporary directory and prints its measured evidence.
Dates are a fixed test clock, never a real appointment or execution schedule.
"""
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from nexus_adaptacao.advance_bridge import AdvanceBridge
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.cancel_bridge import CancelBridge
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda
from pilot_fixture_contract import validate_pilot_fixture

FIXTURE = Path(__file__).parent / 'fixtures' / 'pilot_flow_20261024.json'


class PilotLab:
    """Fresh, disposable lab. Reopen components between every protected action."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        if any(self.root.iterdir()):
            raise ValueError('PilotLab requires an empty disposable directory')
        self.fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        validate_pilot_fixture(self.fixture)
        f = self.fixture
        self.now = datetime.fromisoformat(f['now'])
        self.clinic = f['clinic_id']
        self.path = self.root / 'agenda.sqlite'
        service = ServiceProfile(f['service']['id'], f['service']['specialty'],
                                 f['service']['duration_minutes'])
        professional = Practitioner(f['professional_id'], frozenset({service.specialty}))
        slots = {x['id']: Slot(x['id'], service.service_id, professional.professional_id,
                              f['unit_id'], datetime.fromisoformat(x['start']),
                              datetime.fromisoformat(x['end'])) for x in f['slots']}
        patients = [ClientPreference(
            x['token'], service.service_id, True, waiting_for_new_appointment=True,
            allowed_professional_ids=frozenset({professional.professional_id}),
            allowed_unit_ids=frozenset({f['unit_id']}),
            not_before=slots[x['first_acceptable_slot']].start,
            not_after=slots[x['last_acceptable_slot']].end) for x in f['patients']]
        DurableAgenda.create(self.path, self.clinic,
                             SimulatedAgenda([service], [professional], slots.values(), patients))
        self.reopen()
        self.initial_ids = {}
        for patient in f['patients']:
            if patient['initial_slot']:
                offer = self.agenda.create_offer(
                    patient['token'], now=self.now,
                    ttl_minutes=f['policy']['offer_ttl_minutes'])
                progress = self.booking.submit(offer.offer_id, patient['initial_slot'],
                                               'initial-' + patient['token'], now=self.now)
                if progress.status != 'confirmed':
                    raise AssertionError(progress)
                self.initial_ids[patient['token']] = progress.booking_id
        self.reopen()

    def reopen(self):
        self.agenda = DurableAgenda.open(self.path, self.clinic)
        self.provider = SQLiteMockCalendar(self.root / 'provider.sqlite')
        self.saga = CalendarSaga(self.root / 'saga.sqlite', self.provider)
        self.booking = BookingBridge(self.path, self.clinic, self.saga)
        self.advance = AdvanceBridge(self.path, self.clinic, self.saga)
        self.cancel = CancelBridge(self.path, self.clinic, self.saga)
        self.engine = CascadeEngine(self.agenda, refresh=lambda now: None,
                                    max_depth=2, waiting_list_first=True,
                                    single_slot=True, persist_single_slot=True,
                                    max_daily_contact_attempts=1,
                                    offer_ttl_minutes=self.fixture['policy']['offer_ttl_minutes'])
        self.advance.cascade = self.engine

    def positions(self):
        self.reopen()
        return {b.patient_token: b.slot_id for b in self.agenda.bookings.values()
                if b.status == 'confirmed'}

    def cancel_ana(self):
        return self.cancel.submit(self.initial_ids['ana'], 'cancel-ana', now=self.now)

    def next_offer(self, patient, slot, depth):
        self.reopen()
        tick = self.engine.tick(now=self.now)
        expected = [(patient, (slot,), depth)]
        actual = [(p.patient_token, p.option_ids, p.depth) for p in tick.newly_prepared]
        if actual != expected:
            raise AssertionError((actual, expected))
        return tick.newly_prepared[0]


def run():
    with TemporaryDirectory(prefix='nexus-pilot-') as temporary:
        lab = PilotLab(temporary)
        initial = lab.positions()
        timeline = []
        cancellation = lab.cancel_ana()
        if cancellation.status != 'confirmed':
            raise AssertionError(cancellation)
        timeline.append({'action': 'explicit_cancellation', 'patient': 'ana',
                         'status': cancellation.status, 'freed': 'H1'})
        for patient, target, old, depth in [('bruno', 'H1', 'H2', 0),
                                          ('carla', 'H2', 'H3', 1)]:
            offer = lab.next_offer(patient, target, depth)
            before = lab.positions()
            staged = lab.advance.stage(offer.offer_id, target, 'move-' + patient, now=lab.now)
            if staged.status != 'pending_external' or lab.positions() != before:
                raise AssertionError('Staging must not be described as confirmation')
            # Simulated patient acceptance above; restart before provider write.
            result = lab.advance.process('move-' + patient)
            if result.status != 'confirmed' or result.freed_slot_id != old:
                raise AssertionError(result)
            lab.reopen()
            if lab.advance.process('move-' + patient) != result:
                raise AssertionError('Replay changed result')
            timeline.append({'action': 'accepted_automatic_offer', 'patient': patient,
                             'from': old, 'to': target, 'parent_depth': depth,
                             'offer_expires_at': offer.expires_at,
                             'staged_status': staged.status, 'final_status': result.status,
                             'duplicate_replay': 'same_result'})
        offer = lab.next_offer('diego', 'H3', 2)
        result = lab.booking.submit(offer.offer_id, 'H3', 'new-diego', now=lab.now)
        if result.status != 'confirmed':
            raise AssertionError(result)
        timeline.append({'action': 'accepted_new_booking', 'patient': 'diego',
                         'to': 'H3', 'parent_depth': 2, 'status': result.status,
                         'offer_expires_at': offer.expires_at})
        final = lab.positions()
        if final != {'bruno': 'H1', 'carla': 'H2', 'diego': 'H3'}:
            raise AssertionError(final)
        final_tick = lab.engine.tick(now=lab.now)
        with lab.agenda.lock:
            offer_lifetimes = sorted({
                int((offer.expires_at - offer.created_at).total_seconds())
                for offer in lab.agenda.offers.values()})
            if offer_lifetimes != [lab.fixture['policy']['offer_ttl_minutes'] * 60]:
                raise AssertionError('Persisted offer lifetime disagrees with pilot policy')
            automatic = [asdict(x) for x in lab.agenda.audit if x.event == 'antecipacao_confirmada']
            lineage = lab.agenda.lock.db.execute(
                'SELECT depth FROM cascade_offer_lineage WHERE clinic_id=? ORDER BY depth',
                (lab.clinic,)).fetchall()
            command = lab.saga._deserialize(lab.agenda.lock.db.execute(
                'SELECT command_json FROM booking_bridge WHERE clinic_id=? AND request_id=?',
                (lab.clinic, 'new-diego')).fetchone()[0])
        errors = inspect_agenda(lab.agenda)['issues']
        external = lab.provider.events(command.calendar_id)
        if errors or len(external) != 3 or len(automatic) != 2 or final_tick.newly_prepared:
            raise AssertionError((errors, external, automatic, final_tick))
        return {
            'scenario': 'NEXUS-PILOT-FLOW-20261024', 'status': 'passed_offline',
            'synthetic_only': True, 'timezone': lab.fixture['timezone'],
            'fixture_clock': lab.now.isoformat(), 'production_ready': False,
            'google_written': False, 'clinic_system_written': False,
            'messages_sent': 0, 'whatsapp_delivery': 'not_exercised',
            'doctor_notification': 'not_exercised', 'postgres': 'not_exercised',
            'policy': lab.fixture['policy'], 'initial_bookings': initial,
            'observed_offer_ttl_seconds': offer_lifetimes,
            'timeline': timeline, 'final_bookings': final,
            'queue': list(final_tick.queue), 'offer_parent_depths': [x[0] for x in lineage],
            'automatic_moves': len(automatic), 'integrity_issues': errors,
            'mock_provider_active_events': len(external),
            'mock_provider_revision': lab.provider.revision(command.calendar_id),
            'metrics': {'occupied_slots_initial': 3, 'occupied_after_cancel_without_recovery': 2,
                        'occupied_slots_final': 3, 'recovered_vacancies_vs_cancel_only': 1,
                        'new_waitlist_bookings': 1, 'real_attendances': None,
                        'realized_revenue': None, 'incremental_revenue': None},
            'conclusion': 'Uma vaga recuperada; duas antecipações não são duas consultas adicionais.'
        }


if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False, indent=2))
