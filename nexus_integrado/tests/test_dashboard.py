"""Testes para painel e métricas sintéticas (nenhuma conexão real)."""
import json
import sys
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.dashboard import (
    OperationalEvent, SlotState, build_report, from_simulated_agenda,
)
from nexus_adaptacao.rules import ServiceProfile, Practitioner, Slot, Appointment
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda
from demo_painel import get_demo_data

T = ZoneInfo("America/Sao_Paulo")
START = datetime(2026,10,20,9,tzinfo=T)


def e(kind="new_booking_confirmed", event_id="e1", clinic="c1", at=START,
      area="Fisioterapia", booking="b1", origin="cancelamento", price="200.00"):
    if kind != "new_booking_confirmed":
        origin = None
        price = None
    return OperationalEvent(event_id,clinic,at,kind,area,booking,origin,price)


def s(id="s1",clinic="c1",at=START,area="Fisioterapia",state="livre"):
    return SlotState(id,clinic,at,area,state)


class TestDashboard(unittest.TestCase):
    def test_empty(self):
        r=build_report([],[])
        self.assertEqual(r['new_bookings'],0)
        self.assertEqual(r['potential_brl'],'0.00')
        self.assertTrue(r['demo_only'])

    def test_new_bookings(self):
        self.assertEqual(build_report([e()],[])['new_bookings'],1)

    def test_gross_potential(self):
        self.assertEqual(build_report([e()],[])['potential_brl'],'200.00')

    def test_money_decimal(self):
        self.assertEqual(build_report([e(price=Decimal('18.10'))],[])['potential_brl'],'18.10')

    def test_money_rounding(self):
        self.assertEqual(build_report([e(price='1.005')],[])['potential_brl'],'1.01')

    def test_no_price_is_zero(self):
        r=build_report([e(price=None)],[])
        self.assertEqual(r['potential_brl'],'0.00')
        self.assertEqual(r['without_price'],1)

    def test_valued_count(self):
        r=build_report([e(),e(event_id='e2',booking='b2',price=None)],[])
        self.assertEqual(r['priced_new_bookings'],1)

    def test_advances_not_revenue(self):
        r=build_report([e(kind='advance_confirmed')],[])
        self.assertEqual(r['advances'],1)
        self.assertEqual(r['new_bookings'],0)
        self.assertEqual(r['potential_brl'],'0.00')

    def test_new_recovered_on_cancel(self):
        self.assertEqual(build_report([e()],[])['recovered'],1)

    def test_new_recovered_on_cascade(self):
        self.assertEqual(build_report([e(origin='cascata')],[])['recovered'],1)

    def test_preexisting_not_recovered(self):
        r=build_report([e(origin='vaga_preexistente')],[])
        self.assertEqual(r['recovered'],0)
        self.assertEqual(r['direct_or_preexisting'],1)

    def test_breakdown(self):
        r=build_report([e(),e(event_id='2',booking='2',origin='cascata'),e(event_id='3',booking='3',origin='vaga_preexistente')],[])
        self.assertEqual(sum(r['by_origin'].values()),r['new_bookings'])

    def test_dedupe_new_by_booking(self):
        r=build_report([e(),e(event_id='e2')],[])
        self.assertEqual(r['new_bookings'],1)
        self.assertEqual(r['potential_brl'],'200.00')

    def test_dedupe_advances_by_booking(self):
        r=build_report([e(kind='advance_confirmed'),e(kind='advance_confirmed',event_id='e2')],[])
        self.assertEqual(r['advances'],1)
        self.assertEqual(sum(d['advances'] for d in r['timeline']),1)

    def test_unique_event_id_same_clinic_rejected(self):
        with self.assertRaises(ValueError):build_report([e(),e()],[])

    def test_same_event_id_different_clinics_allowed(self):
        r=build_report([e(),e(clinic='c2')],[])
        self.assertEqual(r['new_bookings'],2)

    def test_unique_new_booking_id_per_clinic(self):
        r=build_report([e(),e(clinic='c2',event_id='e2')],[])
        self.assertEqual(r['new_bookings'],2)

    def test_clinic_filter(self):
        r=build_report([e(),e(clinic='c2',event_id='e2')],[],clinic_id='c1')
        self.assertEqual(r['new_bookings'],1)

    def test_specialty_filter(self):
        r=build_report([e(),e(area='Medicina',event_id='e2',booking='b2')],[],specialty='Medicina')
        self.assertEqual(r['new_bookings'],1)

    def test_both_filters(self):
        r=build_report([e(),e(area='Medicina',event_id='e2',booking='b2'),e(clinic='c2',event_id='e3',booking='b3')],[],clinic_id='c1',specialty='Fisioterapia')
        self.assertEqual(r['new_bookings'],1)

    def test_start_inclusive(self):
        self.assertEqual(build_report([e()],[],start=START)['new_bookings'],1)

    def test_end_exclusive(self):
        self.assertEqual(build_report([e()],[],end=START)['new_bookings'],0)

    def test_invalid_window(self):
        with self.assertRaises(ValueError):build_report([],[],start=START,end=START)

    def test_naive_window_rejected(self):
        with self.assertRaises(ValueError):build_report([],[],start=datetime(2026,10,20))

    def test_naive_event_rejected(self):
        with self.assertRaises(ValueError):e(at=datetime(2026,10,20))

    def test_invalid_type_rejected(self):
        with self.assertRaises(ValueError):e(kind='bad')

    def test_negative_money_rejected(self):
        with self.assertRaises(ValueError):e(price='-3')

    def test_nan_money_rejected(self):
        with self.assertRaises(ValueError):e(price='NaN')

    def test_infinite_money_rejected(self):
        with self.assertRaises(ValueError):e(price='Infinity')

    def test_bad_money_rejected(self):
        with self.assertRaises(ValueError):e(price='abc')

    def test_non_new_money_rejected(self):
        with self.assertRaises(ValueError):OperationalEvent('id','c1',START,'advance_confirmed','Medicina',value_brl='1')

    def test_missing_new_booking_id_rejected(self):
        with self.assertRaises(ValueError):e(booking=None)

    def test_missing_origin_rejected(self):
        with self.assertRaises(ValueError):e(origin=None)

    def test_slot_counts(self):
        r=build_report([],[s(),s('s2',state='ocupado'),s('s3',state='bloqueado')])
        self.assertEqual([r['free_slots'],r['occupied_slots'],r['blocked_slots']], [1,1,1])

    def test_duplicate_slot_rejected(self):
        with self.assertRaises(ValueError):build_report([],[s(),s()])

    def test_slot_scope_date(self):
        self.assertEqual(build_report([],[s()],start=START+timedelta(days=1))['free_slots'],0)

    def test_slot_scope_clinic(self):
        self.assertEqual(build_report([],[s(),s('s1','c2')],clinic_id='c2')['free_slots'],1)

    def test_invalid_slot_state(self):
        with self.assertRaises(ValueError):s(state='reservado')

    def test_cancel_count(self):
        self.assertEqual(build_report([e(kind='cancel_confirmed')],[])['cancellations'],1)

    def test_offers_count(self):
        self.assertEqual(build_report([e(kind='offer_prepared')],[])['offers_prepared'],1)

    def test_declined_count(self):
        self.assertEqual(build_report([e(kind='offer_declined')],[])['offers_declined'],1)

    def test_expired_count(self):
        self.assertEqual(build_report([e(kind='offer_expired')],[])['offers_expired'],1)

    def test_human_count(self):
        self.assertEqual(build_report([e(kind='human_escalation')],[])['human_escalations'],1)

    def test_timeline_sorted(self):
        r=build_report([e(at=START+timedelta(days=1)),e(event_id='e2',booking='b2')],[])
        self.assertLess(r['timeline'][0]['date'],r['timeline'][1]['date'])

    def test_timeline_dedupe_booking(self):
        r=build_report([e(),e(event_id='e2')],[])
        self.assertEqual(sum(x['new'] for x in r['timeline']),1)

    def test_demo_no_patient_identity(self):
        data=get_demo_data();content=json.dumps(data,ensure_ascii=False)
        self.assertNotIn('telefone',content.lower())
        self.assertNotIn('cpf',content.lower())
        self.assertTrue(all(r['demo_only'] for r in data['matrix'].values()))

    def test_demo_filter_matrix_complete(self):
        data=get_demo_data()
        self.assertEqual(len(data['matrix']),(len(data['clinics'])+1)*(len(data['specialties'])+1)*3)

    def test_demo_specialties_sum(self):
        data=get_demo_data();m=data['matrix'];grand=m['todas|todas|30']
        self.assertEqual(sum(m[f'todas|{s}|30']['new_bookings'] for s in data['specialties']),grand['new_bookings'])

    def test_demo_clinics_sum(self):
        data=get_demo_data();m=data['matrix'];grand=m['todas|todas|30']
        self.assertEqual(sum(m[f'{c}|todas|30']['new_bookings'] for c in data['clinics']),grand['new_bookings'])

    def test_demo_origin_count(self):
        data=get_demo_data();r=data['matrix']['todas|todas|30']
        self.assertEqual(sum(r['by_origin'].values()),r['new_bookings'])

    def test_demo_potential_nonnegative(self):
        data=get_demo_data()
        self.assertTrue(all(Decimal(r['potential_brl'])>=0 for r in data['matrix'].values()))

    def test_demo_7_14_30_nondecreasing(self):
        data=get_demo_data()['matrix']
        self.assertLessEqual(data['todas|todas|7']['new_bookings'],data['todas|todas|14']['new_bookings'])
        self.assertLessEqual(data['todas|todas|14']['new_bookings'],data['todas|todas|30']['new_bookings'])

    def test_adapter_empty_simulated_agenda(self):
        agenda=SimulatedAgenda([],[],[],[])
        ev,sl=from_simulated_agenda(agenda,clinic_id='piloto',specialty='Fisioterapia')
        self.assertEqual((ev,sl),([],[]))

    def test_adapter_existing_appointment_occupied(self):
        service=ServiceProfile('cons','Fisioterapia',30)
        practitioner=Practitioner('p',frozenset({'Fisioterapia'}))
        slot=Slot('a','cons','p','u',START,START+timedelta(minutes=30))
        agenda=SimulatedAgenda([service],[practitioner],[slot],[ClientPreference('pac','cons',True)],[Booking('book','pac','cons','a')])
        ev,sl=from_simulated_agenda(agenda,clinic_id='piloto',specialty='Fisioterapia')
        self.assertEqual(sl[0].state,'ocupado')
        self.assertEqual(build_report(ev,sl)['new_bookings'],0)

    def test_adapter_external_busy(self):
        service=ServiceProfile('cons','Fisioterapia',30)
        practitioner=Practitioner('p',frozenset({'Fisioterapia'}))
        slot=Slot('a','cons','p','u',START,START+timedelta(minutes=30))
        block=Appointment('b','token','p','u',START,START+timedelta(minutes=30))
        agenda=SimulatedAgenda([service],[practitioner],[slot],[],external_blockers=[block])
        _,sl=from_simulated_agenda(agenda,clinic_id='piloto',specialty='Fisioterapia')
        self.assertEqual(sl[0].state,'bloqueado')

    def test_adapter_cascade_additional_once(self):
        service=ServiceProfile('consulta','Fisioterapia',30)
        pract=Practitioner('p',frozenset({'Fisioterapia'}))
        slots=[Slot(f's{n}','consulta','p','u',START+timedelta(days=n),
                    START+timedelta(days=n,minutes=30)) for n in range(3)]
        patients=[ClientPreference('P1','consulta',True),ClientPreference('P2','consulta',True),
                  ClientPreference('NOVO','consulta',True,waiting_for_new_appointment=True)]
        agenda=SimulatedAgenda([service],[pract],slots,patients,[Booking('B1','P1','consulta','s1'),
                                                             Booking('B2','P2','consulta','s2')])
        now=START-timedelta(days=1)
        for who,slot_id in [('P1','s0'),('P2','s1'),('NOVO','s2')]:
            offer=agenda.create_offer(who,now=now)
            self.assertIsNotNone(offer)
            result=agenda.respond(offer.offer_id,slot_id,now=now)
            self.assertEqual(result.status,'confirmed')
        audit,states=from_simulated_agenda(agenda,clinic_id='piloto',specialty='Fisioterapia',value_brl='150.00')
        report=build_report(audit,states)
        self.assertEqual(report['advances'],2)
        self.assertEqual(report['new_bookings'],1)
        self.assertEqual(report['by_origin']['cascata'],1)
        self.assertEqual(report['potential_brl'],'150.00')
        self.assertEqual(report['occupied_slots'],3)

    def test_adapter_unavailable_slot_blocked(self):
        service=ServiceProfile('cons','Fisioterapia',30)
        practitioner=Practitioner('p',frozenset({'Fisioterapia'}))
        slot=Slot('a','cons','p','u',START,START+timedelta(minutes=30),status='blocked')
        agenda=SimulatedAgenda([service],[practitioner],[slot],[])
        _,sl=from_simulated_agenda(agenda,clinic_id='piloto',specialty='Fisioterapia')
        self.assertEqual(sl[0].state,'bloqueado')


if __name__=='__main__':unittest.main()
