"""Long deterministic chains and safety invariant checks under fictitious loads."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

NOW=datetime(2031,1,10,9,tzinfo=timezone.utc)


def chain(n):
    # One cancelled booking, n-1 possible advances, one genuine waiting patient.
    svc=ServiceProfile('consulta','medicina',60)
    prac=Practitioner('prof',frozenset({'medicina'}))
    slots=[Slot(f'd{i}','consulta','prof','unidade',NOW+timedelta(days=i),
                NOW+timedelta(days=i,hours=1)) for i in range(1,n+1)]
    patients=[ClientPreference(f'p{i}','consulta',True) for i in range(1,n+1)]
    patients.append(ClientPreference('espera','consulta',True,waiting_for_new_appointment=True))
    bookings=[Booking(f'b{i}',f'p{i}','consulta',f'd{i}') for i in range(1,n+1)]
    return SimulatedAgenda([svc],[prac],slots,patients,bookings)


class StressCascadeTests(unittest.TestCase):
    def test_various_chain_lengths_and_novel_booking_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'stress.sqlite'
            for size in (1,2,5,10,20,30):
                clinic=f'clinic-{size}'
                eng=CascadeEngine(DurableAgenda.create(path,clinic,chain(size)),
                                  refresh=lambda moment:None, max_depth=max(1,size))
                result=eng.cancel('b1',now=NOW)
                for i in range(1,size+1):
                    self.assertEqual(len(result.newly_prepared),1)
                    offer=result.newly_prepared[0]
                    self.assertEqual(offer.vacancy_slot_id,f'd{i}')
                    self.assertEqual(offer.patient_token, f'p{i+1}' if i<size else 'espera')
                    result=eng.respond(offer.offer_id,f'd{i}',now=NOW)
                    self.assertEqual(result.decision['status'],'confirmed')
                self.assertEqual(result.newly_prepared,())
                state=DurableAgenda.open(path,clinic)
                active=[b for b in state.bookings.values() if b.status=='confirmed']
                self.assertEqual(len(active),size)
                self.assertEqual(len({b.patient_token for b in active}),size)
                self.assertEqual(len({b.slot_id for b in active}),size)
                self.assertEqual(sum(a.event=='antecipacao_confirmada' for a in state.audit),size-1)
                self.assertEqual(sum(a.event=='novo_agendamento_confirmado' for a in state.audit),1)
                self.assertEqual(state.bookings['b1'].status,'cancelled')
                self.assertEqual(sum(x['status']=='filled' for x in result.queue),size)
                self.assertEqual(eng.tick(now=NOW).newly_prepared,())

    def test_cancellation_pending_does_not_free_a_slot(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'pending.sqlite'
            agenda=DurableAgenda.create(path,'pending',chain(3))
            eng=CascadeEngine(agenda,refresh=lambda moment:None)
            agenda.mark_cancel_pending('b1',now=NOW)
            self.assertEqual(eng.tick(now=NOW).queue,())
            self.assertEqual(agenda.bookings['b1'].status,'pending_cancel')
            # Explicit confirmation from operator is necessary to start cascade.
            self.assertEqual(eng.cancel('b1',now=NOW).newly_prepared[0].patient_token,'p2')

    def test_backups_preserve_jobs_and_lineage(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'original.sqlite'
            eng=CascadeEngine(DurableAgenda.create(path,'backups',chain(3)),
                              refresh=lambda moment:None)
            first=eng.cancel('b1',now=NOW)
            backup=eng.agenda.backup(Path(folder)/'backup.sqlite')
            restored=CascadeEngine(DurableAgenda.open(backup,'backups'),refresh=lambda moment:None)
            self.assertEqual(restored.tick(now=NOW).newly_prepared,())
            next_result=restored.respond(first.newly_prepared[0].offer_id,'d1',now=NOW)
            self.assertEqual(next_result.newly_prepared[0].depth,1)
            self.assertEqual(next_result.newly_prepared[0].patient_token,'p3')

    def test_outdated_slot_does_not_produce_prepared_offer(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'stale.sqlite'
            agenda=DurableAgenda.create(path,'old',chain(2))
            eng=CascadeEngine(agenda,refresh=lambda moment:None)
            result=eng.cancel('b1',now=NOW+timedelta(days=10))
            self.assertFalse(result.newly_prepared)
            self.assertEqual(result.queue[0]['status'],'unavailable')


if __name__=='__main__':unittest.main()
