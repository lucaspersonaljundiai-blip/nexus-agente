import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from test_google_flow import scenario, snapshot, event, NOW
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.preference_polls import PreferencePolls
from nexus_adaptacao.workflow import ClientPreference


def compete(path, offer_id):
    return DurableAgenda.open(path,'clinic-a').respond(offer_id,'10h',now=NOW).status


class DurableAgendaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.path,'clinic-a',scenario([]))
        self.patient='paciente-ficticio'

    def reopen(self):
        return DurableAgenda.open(self.path,'clinic-a')

    def test_poll_and_click_survive_restart(self):
        poll=PreferencePolls(self.agenda,refresh=lambda now:None).choose(self.patient,now=NOW,time='10:00')
        resumed=PreferencePolls(self.reopen(),refresh=lambda now:None)
        self.assertEqual(resumed.click(self.patient,poll,'10h',now=NOW).status,'confirmed')
        restarted=self.reopen()
        self.assertEqual(restarted.bookings['reserva'].slot_id,'10h')
        self.assertEqual(PreferencePolls(restarted,refresh=lambda now:None).click(self.patient,poll,'10h',now=NOW).status,'already_confirmed')
        self.assertEqual(restarted.active_count(),1)

    def test_other_process_state_is_refreshed(self):
        other=self.reopen()
        self.agenda.replace_external_blockers(snapshot([event('x',10)]).blockers,now=NOW)
        self.assertNotIn('10h',[s.slot_id for s in other.available_for(self.patient,now=NOW)])

    def test_failure_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with self.agenda.lock:
                self.agenda.confirm_cancel('reserva',now=NOW)
                raise RuntimeError('failure before commit')
        self.assertEqual(self.reopen().bookings['reserva'].status,'confirmed')
        self.assertEqual(self.agenda.bookings['reserva'].status,'confirmed')

    def test_expiration_survives_restart(self):
        offer=self.agenda.create_offer(self.patient,now=NOW,ttl_minutes=1)
        result=self.reopen().respond(offer.offer_id,'10h',now=NOW+timedelta(minutes=2))
        self.assertEqual(result.reason,'oferta_expirada')
        self.assertEqual(self.reopen().bookings['reserva'].slot_id,'original')

    def test_clinic_isolation_and_no_reset(self):
        offer=self.agenda.create_offer(self.patient,now=NOW)
        self.agenda.respond(offer.offer_id,'10h',now=NOW)
        again=DurableAgenda.create(self.path,'clinic-a',scenario([]))
        other=DurableAgenda.create(self.path,'clinic-b',scenario([]))
        self.assertEqual(again.bookings['reserva'].slot_id,'10h')
        self.assertEqual(other.bookings['reserva'].slot_id,'original')
        with self.assertRaises(ValueError):DurableAgenda.open(self.path,'missing')

    def test_backup_restores_idempotency(self):
        offer=self.agenda.create_offer(self.patient,now=NOW)
        self.agenda.respond(offer.offer_id,'10h',now=NOW)
        backup=self.agenda.backup(Path(self.tmp.name)/'backup.sqlite')
        restored=DurableAgenda.open(backup,'clinic-a')
        self.assertEqual(restored.bookings['reserva'].slot_id,'10h')
        self.assertEqual(restored.respond(offer.offer_id,'10h',now=NOW).status,'already_confirmed')
        with self.assertRaises(FileExistsError):self.agenda.backup(backup)

    def test_two_processes_one_slot(self):
        with self.agenda.lock:
            self.agenda.bookings={}
            self.agenda.patients={p:ClientPreference(p,'consulta',True,waiting_for_new_appointment=True) for p in ('a','b')}
        offers=[self.agenda.create_offer(p,now=NOW) for p in ('a','b')]
        with ProcessPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(compete,str(self.path),o.offer_id) for o in offers]
            results=[f.result(timeout=20) for f in futures]
        self.assertCountEqual(results,['confirmed','rejected'])
        self.assertEqual(self.reopen().active_count(),1)

    def test_conflict_preserves_original(self):
        offer=self.agenda.create_offer(self.patient,now=NOW)
        self.reopen().replace_external_blockers(snapshot([event('x',10)]).blockers,now=NOW)
        self.assertEqual(self.agenda.respond(offer.offer_id,'10h',now=NOW).status,'rejected')
        self.assertEqual(self.reopen().bookings['reserva'].slot_id,'original')

    def test_old_menu_invalid_after_restart(self):
        p=PreferencePolls(self.agenda,refresh=lambda now:None)
        old=p.choose(self.patient,now=NOW,time='10:00')
        p.choose(self.patient,now=NOW,time='11:00')
        self.assertEqual(PreferencePolls(self.reopen(),refresh=lambda now:None).click(self.patient,old,'10h',now=NOW).status,'rejected')

    def test_swallowed_nested_failure_cannot_look_committed(self):
        with self.assertRaises(RuntimeError):
            with self.agenda.lock:
                self.agenda.confirm_cancel('reserva',now=NOW)
                try:
                    with self.agenda.lock:
                        raise ValueError('nested failure')
                except ValueError:
                    pass
        self.assertEqual(self.reopen().bookings['reserva'].status,'confirmed')
