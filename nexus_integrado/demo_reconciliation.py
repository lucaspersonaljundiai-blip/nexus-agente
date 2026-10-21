"""Cenários NEXUS: somente dados fictícios, nenhuma rede ou escrita no Google."""
from __future__ import annotations
import json
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.reconciliation import VerifiedMirrorLink, reconcile
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar, CalendarWriteConflict
from nexus_adaptacao.rules import Appointment, ServiceProfile, Practitioner, Slot
from nexus_adaptacao.workflow import ClientPreference, Booking, SimulatedAgenda


def run_demo():
    now = datetime(2026, 10, 20, 16, tzinfo=timezone.utc)
    begin = now + timedelta(days=2)
    scope = CalendarScope('nexus-ficticio@group.calendar.google.com', 'med-ficticio', 'unidade-ficticia')
    service = ServiceProfile('consulta-ficticia','Medicina',60)
    appointment = Appointment('google:hash-ficticio-1','google:anon','med-ficticio',
                              'unidade-ficticia',begin,begin+timedelta(hours=1))
    def snapshot(blockers):
        return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,scope.unit_id,
                 now-timedelta(hours=1),now+timedelta(days=10),now,
                 tuple(blockers),'fingerprint-ficticio')
    with TemporaryDirectory() as t:
        agenda=DurableAgenda.create(Path(t)/'nexus.sqlite','clinic-ficticia',SimulatedAgenda(
           [service], [Practitioner('med-ficticio',frozenset({'Medicina'}))],
           [Slot('vaga-original','consulta-ficticia','med-ficticio','unidade-ficticia',
                 begin,begin+timedelta(hours=1))],
           [ClientPreference('paciente-ficticio','consulta-ficticia',True)],
           bookings=[Booking('booking-ficticio','paciente-ficticio','consulta-ficticia','vaga-original')]))
        link=VerifiedMirrorLink('booking-ficticio',scope.calendar_id,appointment.appointment_id)
        matched=reconcile(agenda,[scope],[snapshot([appointment])],[link],now=now)
        shifted=replace(appointment,appointment_id='google:hash-ficticio-movido',
                        start=begin+timedelta(minutes=15))
        stale=reconcile(agenda,[scope],[snapshot([shifted])],[link],now=now)
        provider=SQLiteMockCalendar(Path(t)/'provider-ficticio.sqlite')
        args={'calendar_id':'nexus-ficticio','event_id':'reserva-A',
              'professional_id':'med-ficticio','unit_id':'unidade-ficticia',
              'start':begin,'end':begin+timedelta(hours=1),
              'idempotency_key':'req-A','expected_revision':0}
        ok=provider.change(operation='create',**args)
        recovered=SQLiteMockCalendar(Path(t)/'provider-ficticio.sqlite').change(operation='create',**args)
        conflicting='not_tested'
        try:
            provider.change(operation='create',**(args|{
                'event_id':'reserva-B','idempotency_key':'req-B','expected_revision':0}))
        except CalendarWriteConflict:
            conflicting='rejected_stale_revision'
        result={
            'scenario':'100% ficticio',
            'reconciliation_exact':{'status':matched.status,'mirrors_validated':matched.mirrors_validated},
            'reconciliation_moved':{'status':stale.status,'issue_codes':stale.issues},
            'mock_write':{'revision':ok.revision,'google_written':ok.google_written,
                          'replay_identical':ok==recovered,'parallel_stale_conflict':conflicting},
            'production_calendar_changes':0,
            'messages_sent':0,
        }
        assert matched.status=='consistent_mirrors'
        assert stale.status=='attention_required'
        assert ok==recovered and conflicting=='rejected_stale_revision'
        return result

if __name__ == '__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
