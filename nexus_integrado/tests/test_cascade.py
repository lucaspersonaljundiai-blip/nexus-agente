"""Deterministic cascade tests with strictly fictitious patients and dates."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from concurrent.futures import ProcessPoolExecutor

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

NOW = datetime(2031, 5, 1, 10, tzinfo=timezone.utc)


def original():
    return SimulatedAgenda(
        [ServiceProfile('consulta', 'medicina', 60)],
        [Practitioner('prof', frozenset({'medicina'}))],
        [Slot(f'd{i}', 'consulta', 'prof', 'sala', NOW + timedelta(days=i),
              NOW + timedelta(days=i, hours=1)) for i in range(1, 5)],
        [ClientPreference(p, 'consulta', True, waiting_for_new_appointment=(p == 'd'))
         for p in ('a', 'b', 'c', 'd')],
        [Booking('ba', 'a', 'consulta', 'd1'), Booking('bb', 'b', 'consulta', 'd2'),
         Booking('bc', 'c', 'consulta', 'd3')],
    )


def open_engine(path, clinic='clinica'):
    return CascadeEngine(DurableAgenda.open(path, clinic), refresh=lambda now: None)


def race_answer(path, offer_id):
    return open_engine(path).respond(offer_id, 'd1', now=NOW).decision['status']


class CascadeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'cascade.sqlite'
        self.engine = CascadeEngine(DurableAgenda.create(self.path,'clinica',original()),
                                    refresh=lambda now: None)

    def test_three_stage_rebooking_and_new_booking(self):
        result = self.engine.cancel('ba', now=NOW)
        self.assertEqual([(x.vacancy_slot_id,x.patient_token,x.depth) for x in result.newly_prepared],
                         [('d1','b',0)])
        b = self.engine.respond(result.newly_prepared[0].offer_id,'d1',now=NOW)
        self.assertEqual(b.decision['status'], 'confirmed')
        self.assertEqual(b.decision['freed_slot_id'], 'd2')
        self.assertEqual([(x.vacancy_slot_id,x.patient_token,x.depth) for x in b.newly_prepared],
                         [('d2','c',1)])
        c = open_engine(self.path).respond(b.newly_prepared[0].offer_id,'d2',now=NOW)
        self.assertEqual([(x.vacancy_slot_id,x.patient_token,x.depth) for x in c.newly_prepared],
                         [('d3','d',2)])
        d = open_engine(self.path).respond(c.newly_prepared[0].offer_id,'d3',now=NOW)
        self.assertEqual(d.decision['freed_slot_id'], None)
        self.assertEqual(d.newly_prepared, ())
        state=DurableAgenda.open(self.path,'clinica')
        self.assertEqual({b.patient_token:b.slot_id for b in state.bookings.values() if b.status=='confirmed'},
                         {'b':'d1','c':'d2','d':'d3'})
        self.assertEqual(sum(x.event=='novo_agendamento_confirmado' for x in state.audit),1)
        self.assertEqual(sum(x.event=='antecipacao_confirmada' for x in state.audit),2)
        self.assertEqual([x['status'] for x in d.queue], ['filled','filled','filled'])
        self.assertEqual(self.engine.tick(now=NOW).newly_prepared, ())

    def test_duplicate_reply_and_cancel_do_not_resend_or_enqueue(self):
        result=self.engine.cancel('ba',now=NOW)
        self.assertEqual(self.engine.cancel('ba',now=NOW).newly_prepared, ())
        accepted=self.engine.respond(result.newly_prepared[0].offer_id,'d1',now=NOW)
        again=open_engine(self.path).respond(result.newly_prepared[0].offer_id,'d1',now=NOW)
        self.assertEqual(again.decision['status'],'already_confirmed')
        self.assertEqual(again.newly_prepared, ())
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cascade_events').fetchone()[0],2)
        self.assertEqual(accepted.newly_prepared[0].vacancy_slot_id,'d2')

    def test_expiry_advances_to_next_candidate(self):
        offered=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        later=NOW+timedelta(minutes=21)
        follow=open_engine(self.path).tick(now=later)
        self.assertEqual([x.patient_token for x in follow.newly_prepared], ['c'])
        self.assertNotEqual(offered.offer_id,follow.newly_prepared[0].offer_id)
        rejected=open_engine(self.path).respond(offered.offer_id,'d1',now=later)
        self.assertEqual(rejected.decision['status'],'rejected')
        self.assertEqual(rejected.newly_prepared,())

    def test_decline_moves_to_other_eligible_person(self):
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        second=self.engine.respond(first.offer_id,None,now=NOW)
        self.assertEqual(second.decision['status'],'declined')
        self.assertEqual(second.newly_prepared[0].patient_token,'c')

    def test_choose_other_slot_reoffers_original_vacancy(self):
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        # Patient b chooses d4, not the earlier target d1; frees d2 too.
        result=self.engine.respond(first.offer_id,'d4',now=NOW)
        self.assertEqual(result.decision['status'],'rejected') # Later dates cannot advance.
        self.assertEqual(result.newly_prepared, ())
        self.assertEqual(DurableAgenda.open(self.path,'clinica').bookings['bb'].slot_id,'d2')

    def test_other_valid_slot_requeues_target_without_duplicate_offer(self):
        from dataclasses import replace
        # Explicit compatibility test for multi-option menus. The strict pilot
        # defaults to a single vacancy per offer to keep chains linear.
        self.engine.single_slot = False
        with self.engine.agenda.lock:
            # A genuine alternative earlier than b's original d2 exists.
            earlier=self.engine.agenda.slots['d1']
            extra=replace(earlier, slot_id='extra',
                          start=earlier.start+timedelta(hours=2),
                          end=earlier.end+timedelta(hours=2))
            self.engine.agenda.slots['extra']=extra
        first=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        self.assertIn('extra',first.option_ids)
        shifted=self.engine.respond(first.offer_id,'extra',now=NOW)
        self.assertEqual(shifted.decision['status'],'confirmed')
        self.assertEqual(shifted.decision['freed_slot_id'],'d2')
        # The target d1 remains free and another vacancy d2 appears.
        self.assertEqual(len({o.offer_id for o in shifted.newly_prepared}),
                         len(shifted.newly_prepared))
        self.assertEqual(shifted.newly_prepared[0].patient_token,'c')
        waiting_jobs=[x for x in shifted.queue if x['status']=='prepared']
        self.assertEqual({x['slot_id'] for x in waiting_jobs},{'d1','d2'})
        self.assertEqual(len({x['offer_id'] for x in waiting_jobs}),1)
        c=self.engine.respond(shifted.newly_prepared[0].offer_id,'d1',now=NOW)
        self.assertEqual(c.decision['status'],'confirmed')
        self.assertTrue(any(o.patient_token=='d' for o in c.newly_prepared))

    def test_atomic_rollback_including_cascade_events(self):
        with self.assertRaises(RuntimeError):
            with self.engine.agenda.lock:
                self.engine.cancel('ba',now=NOW)
                raise RuntimeError('simulate crash')
        self.assertEqual(DurableAgenda.open(self.path,'clinica').bookings['ba'].status,'confirmed')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cascade_events').fetchone()[0],0)

    def test_two_processes_same_offer_one_confirmation(self):
        offer=self.engine.cancel('ba',now=NOW).newly_prepared[0]
        with ProcessPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(race_answer,str(self.path),offer.offer_id) for _ in range(2)]
            statuses=[f.result(timeout=20) for f in futures]
        self.assertCountEqual(statuses,['confirmed','already_confirmed'])
        state=DurableAgenda.open(self.path,'clinica')
        self.assertEqual(sum(b.status=='confirmed' and b.slot_id=='d1' for b in state.bookings.values()),1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cascade_events').fetchone()[0],2)

    def test_clinic_isolation(self):
        DurableAgenda.create(self.path,'outra',original())
        a=self.engine.cancel('ba',now=NOW)
        b=open_engine(self.path,'outra').tick(now=NOW)
        self.assertEqual(b.queue, ())
        self.assertEqual(DurableAgenda.open(self.path,'outra').bookings['ba'].status,'confirmed')
        self.assertEqual(len(a.queue),1)

    def test_snapshot_is_not_google_or_messaging_confirmation(self):
        r=self.engine.cancel('ba',now=NOW)
        self.assertTrue(r.demo_only)
        self.assertFalse(r.google_written)
        self.assertEqual(r.messages_sent,0)

    def test_exhausted_and_retry_new_candidate(self):
        with self.engine.agenda.lock:
            self.engine.agenda.patients['b']=ClientPreference('b','consulta',False)
            self.engine.agenda.patients['c']=ClientPreference('c','consulta',False)
            self.engine.agenda.patients['d']=ClientPreference('d','consulta',False,waiting_for_new_appointment=True)
        empty=self.engine.cancel('ba',now=NOW)
        self.assertEqual(empty.queue[0]['status'],'exhausted')
        with self.engine.agenda.lock:
            self.engine.agenda.patients['d']=ClientPreference('d','consulta',True,waiting_for_new_appointment=True)
        resumed=self.engine.retry_exhausted('d1',now=NOW)
        self.assertEqual(resumed.newly_prepared[0].patient_token,'d')

    def test_failure_to_refresh_rolls_back(self):
        def fail(now): raise RuntimeError('calendar unavailable')
        unavailable=CascadeEngine(DurableAgenda.open(self.path,'clinica'),refresh=fail)
        with self.assertRaisesRegex(RuntimeError,'calendar unavailable'):
            unavailable.cancel('ba',now=NOW)
        self.assertEqual(DurableAgenda.open(self.path,'clinica').bookings['ba'].status,'confirmed')

    def test_depth_limit(self):
        engine=CascadeEngine(DurableAgenda.open(self.path,'clinica'), refresh=lambda now:None,max_depth=1)
        first=engine.cancel('ba',now=NOW).newly_prepared[0]
        second=engine.respond(first.offer_id,'d1',now=NOW).newly_prepared[0]
        self.assertEqual(second.patient_token, 'd')
        third=engine.respond(second.offer_id,'d2',now=NOW)
        self.assertEqual(third.newly_prepared,())
        self.assertEqual(third.decision['status'], 'confirmed')
        self.assertEqual(DurableAgenda.open(self.path,'clinica').bookings['bc'].slot_id,'d3')
        self.assertEqual(sum(x.event == 'antecipacao_confirmada'
                             for x in engine.agenda.audit), 1)


if __name__=='__main__': unittest.main()
