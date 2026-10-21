"""Demonstração offline do Assistente NEXUS com a agenda fictícia do projeto.

Executar: python demo_agenda_ics.py
NÃO altera calendários, não envia mensagens e não usa dados reais.
"""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nexus_adaptacao.calendar_ics import import_ics_busy_events
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

TZ = ZoneInfo('America/Sao_Paulo')
ICS_FILE = Path(__file__).parent / 'tests' / 'fixture_agenda_nexus_teste.ics'
blockers = import_ics_busy_events(
    ICS_FILE.read_text(encoding='utf-8'),
    professional_id='profissional_a', unit_id='unidade_teste',
)
service = ServiceProfile('consulta', 'medicina', 60)
professional = Practitioner('profissional_a', frozenset({'medicina'}))


def slot(name, day, hour):
    return Slot(name, 'consulta', 'profissional_a', 'unidade_teste',
                datetime(2026, 10, day, hour, tzinfo=TZ),
                datetime(2026, 10, day, hour+1, tzinfo=TZ))


agenda = SimulatedAgenda(
    [service], [professional],
    [slot('dia22_9h', 22, 9), slot('dia22_10h', 22, 10),
     slot('dia22_11h', 22, 11), slot('dia29_14h', 29, 14),
     slot('dia30_14h', 30, 14)],
    [ClientPreference('paciente_ficticio', 'consulta', True)],
    [Booking('consulta_original', 'paciente_ficticio', 'consulta', 'dia30_14h')],
    external_blockers=blockers,
)
now = datetime(2026, 10, 20, 8, tzinfo=TZ)
print(f'Eventos externos ocupados reconhecidos: {len(blockers)}')
for busy in blockers:
    print('Bloqueado:', busy.start.astimezone(TZ).strftime('%d/%m/%Y %H:%M'))
options = agenda.available_for('paciente_ficticio', now=now)
print(f'Opções de antecipação válidas: {len(options)}')
for option in options:
    print('Disponível:', option.start.astimezone(TZ).strftime('%d/%m/%Y %H:%M'))
offer = agenda.create_offer('paciente_ficticio', now=now)
print('Mensagem simulada:')
print(agenda.offer_message(offer.offer_id))
result = agenda.respond(offer.offer_id, 'dia22_11h', now=now)
print(f'Resposta simulada: {result.status} | vaga liberada: {result.freed_slot_id}')
print('Nenhum calendário real ou aplicativo de mensagem foi modificado.')
