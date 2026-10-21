"""Demonstração totalmente fictícia: duas agendas, mudança externa e rejeição."""
from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from dataclasses import dataclass

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope, GoogleReadOnlyGate, make_scheduling_refresh
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.rules import Appointment, Practitioner, ServiceProfile, Slot
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda, Booking

ZONE = ZoneInfo('America/Sao_Paulo')
NOW = datetime(2026, 10, 20, 9, tzinfo=ZONE)
START = datetime(2026, 10, 22, 9, tzinfo=ZONE)
SCOPE1 = CalendarScope('agenda-ficticia-1@group.calendar.google.com','medico-1','unidade-1')
SCOPE2 = CalendarScope('agenda-ficticia-2@group.calendar.google.com','medico-2','unidade-2')


@dataclass(frozen=True)
class FakeIdentity:
    clinic_id: str = 'clinica-ficticia'
    role: str = 'operator'


def make_agenda():
    service=ServiceProfile('consulta','medicina',60)
    p1=Practitioner('medico-1',frozenset({'medicina'}))
    p2=Practitioner('medico-2',frozenset({'medicina'}))
    slots=[Slot('quinta-9h','consulta','medico-1','unidade-1',START,START+timedelta(hours=1)),
           Slot('quinta-10h','consulta','medico-1','unidade-1',START+timedelta(hours=1),START+timedelta(hours=2)),
           Slot('quinta-outro','consulta','medico-2','unidade-2',START,START+timedelta(hours=1)),
           Slot('consulta-antiga','consulta','medico-1','unidade-1',START+timedelta(days=7),START+timedelta(days=7,hours=1))]
    patient=ClientPreference('pessoa-ficticia','consulta',True)
    booking=Booking('agendamento-original','pessoa-ficticia','consulta','consulta-antiga')
    return SimulatedAgenda([service],[p1,p2],slots,[patient],[booking])


def main():
    with tempfile.TemporaryDirectory(prefix='nexus-google-gate-ficticio-') as tmp:
        db=Path(tmp)/'demo.sqlite'
        DurableAgenda.create(db,'clinica-ficticia',make_agenda())
        scope_map={SCOPE1:[],SCOPE2:[]}
        def reader(scope,now):
            return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,scope.unit_id,
                NOW-timedelta(hours=1),NOW+timedelta(days=60),now,
                tuple(scope_map[scope]),'demo-hash')
        service=SchedulingService(db,make_scheduling_refresh([SCOPE1,SCOPE2],reader))
        identity=FakeIdentity()
        menu=service.execute(identity,'options',{'patient':'pessoa-ficticia','time':'10:00'},now=NOW)
        assert {x['id'] for x in menu['options']} == {'quinta-10h'}
        print('Enquete local: o paciente recebeu 10h como opção, sem mensagem externa.')
        scope_map[SCOPE1]=[Appointment('google:exemplo','terceiro','medico-1','unidade-1',
                            START+timedelta(hours=1),START+timedelta(hours=2))]
        attempt=service.execute(identity,'click',{'patient':'pessoa-ficticia',
            'offer_id':menu['offer_id'],'option_id':'quinta-10h'},now=NOW)
        assert attempt['status']=='rejected'
        reopened=DurableAgenda.open(db,'clinica-ficticia')
        with reopened.lock:
            assert reopened.bookings['agendamento-original'].slot_id == 'consulta-antiga'
            assert len(reopened.external_blockers)==1
        print('Alteração externa simulada: 10h ocupado. Aceite REJEITADO.')
        print('Consulta original preservada, bloqueio persistido. Zero escritas Google; zero mensagens.')


if __name__=='__main__':main()
