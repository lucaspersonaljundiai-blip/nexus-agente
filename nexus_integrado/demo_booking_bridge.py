"""Run the NEXUS requested -> held -> externally accepted -> locally confirmed demo.

Completely fictitious and OFFLINE. Only temporary SQLite files are used.
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from nexus_adaptacao.booking_bridge import BookingBridge, BridgeRejected
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.preference_polls import PreferencePolls
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import SimulatedAgenda, ClientPreference


def run():
    tz=ZoneInfo('America/Sao_Paulo')
    now=datetime(2026,10,20,8,tzinfo=tz)
    starts=datetime(2026,10,22,10,tzinfo=tz)
    slots=[Slot(f'vaga-{n}','fisio','fisio-1','unidade-1',
                starts+timedelta(hours=n),starts+timedelta(hours=n+1))
           for n in range(2)]
    fixture=SimulatedAgenda(
        [ServiceProfile('fisio','fisioterapia',60)],
        [Practitioner('fisio-1',frozenset({'fisioterapia'}))],slots,
        [ClientPreference('paciente-ficticio-A','fisio',True,waiting_for_new_appointment=True),
         ClientPreference('paciente-ficticio-B','fisio',True,waiting_for_new_appointment=True)])
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        agenda_path=root/'agenda.sqlite'
        saga_path=root/'saga.sqlite'
        provider_path=root/'mock_provider.sqlite'
        agenda=DurableAgenda.create(agenda_path,'clinica-demo',fixture)
        provider=SQLiteMockCalendar(provider_path)
        saga=CalendarSaga(saga_path,provider)
        bridge=BookingBridge(agenda_path,'clinica-demo',saga)
        menu=PreferencePolls(agenda,refresh=lambda _:None).choose(
            'paciente-ficticio-A',now=now,time='10:00')
        other=agenda.create_offer('paciente-ficticio-B',now=now)
        first=bridge.request(menu.offer_id,'vaga-0','rq-demo',now=now)
        assert first.status=='requested'
        second=bridge.stage(menu.offer_id,'vaga-0','rq-demo',now=now)
        assert second.status=='pending_external' and agenda.active_count()==0
        blocked=False
        try:
            bridge.stage(other.offer_id,'vaga-0','rq-contendente',now=now)
        except BridgeRejected:
            blocked=True
        assert blocked
        interrupted=False
        try:
            bridge.process('rq-demo',interrupt_at='after_external')
        except SimulatedInterruption:
            interrupted=True
        assert interrupted
        assert bridge.status('rq-demo').status=='pending_external'
        # Full restart: all three components are reconstructed from disk.
        provider=SQLiteMockCalendar(provider_path)
        saga=CalendarSaga(saga_path,provider)
        bridge=BookingBridge(agenda_path,'clinica-demo',saga)
        recovered=bridge.recover()
        assert len(recovered)==1 and recovered[0].status=='confirmed'
        new_agenda=DurableAgenda.open(agenda_path,'clinica-demo')
        assert new_agenda.active_count()==1
        assert new_agenda.internal_holds=={}
        assert inspect_agenda(new_agenda)['status']=='consistent_local_state'
        assert bridge.process('rq-demo').status=='confirmed'
        assert saga.summary('clinica-demo')=={'committed':1}
        result={
            'source':'synthetic_local_demo',
            'states':['requested','pending_external','confirmed'],
            'initial_active_bookings':0,
            'final_active_bookings':new_agenda.active_count(),
            'second_patient_blocked_on_held_slot':blocked,
            'simulated_crash_recovered':True,
            'mock_calendar_operations':1,
            'duplicate_bookings':0,
            'integrity':inspect_agenda(new_agenda)['status'],
            'stage_counts':bridge.summary(),
            'real_patients_used':False,
            'google_written':False,
            'messages_sent':0,
        }
        return result


if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
