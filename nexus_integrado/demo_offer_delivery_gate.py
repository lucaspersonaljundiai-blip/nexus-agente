"""Reproduce multi-option pre-handoff freshness protection with fake data only.

Run: python demo_offer_delivery_gate.py
No network, OAuth, real calendar, patient details or message sending.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope, GoogleReadOnlyGate
from nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_adaptacao.rules import Appointment, Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

now=datetime(2031,5,1,10,tzinfo=timezone.utc)
scope=CalendarScope('nexus-test@group.calendar.google.com','prof','unidade')
slot1=Slot('dia-1','consulta','prof','unidade',now+timedelta(days=1),
           now+timedelta(days=1,hours=1))
slot_alt=replace(slot1,slot_id='alternativo',start=slot1.start+timedelta(hours=2),
                 end=slot1.end+timedelta(hours=2))
slot2=replace(slot1,slot_id='dia-2',start=slot1.start+timedelta(days=1),
              end=slot1.end+timedelta(days=1))
slot3=replace(slot1,slot_id='dia-3',start=slot1.start+timedelta(days=2),
              end=slot1.end+timedelta(days=2))
initial=SimulatedAgenda(
    [ServiceProfile('consulta','Medicina',60)],
    [Practitioner('prof',frozenset({'Medicina'}))],
    [slot1,slot_alt,slot2,slot3],
    [ClientPreference('a','consulta',True), ClientPreference('b','consulta',True),
     ClientPreference('c','consulta',True), ClientPreference('d','consulta',True,
                                                        waiting_for_new_appointment=True)],
    [Booking('ba','a','consulta','dia-1'),Booking('bb','b','consulta','dia-2'),
     Booking('bc','c','consulta','dia-3')],
)

with tempfile.TemporaryDirectory() as tmp:
    agenda=DurableAgenda.create(Path(tmp)/'test.sqlite','fake-clinic',initial)
    external=[]
    def fake_reader(scope,stamp):
        return GoogleBusySnapshot(scope.calendar_id,scope.professional_id,scope.unit_id,
             now-timedelta(days=1),now+timedelta(days=5),stamp,tuple(external),'ficticio')
    engine=CascadeEngine(agenda,refresh=GoogleReadOnlyGate(agenda,[scope],fake_reader))
    start=engine.cancel('ba',now=now).newly_prepared[0]
    external.append(Appointment('google:unrelated-manual-booking','fake-external','prof',
            'unidade',slot_alt.start,slot_alt.end,status='confirmed'))
    # The main offered vacancy is still free, but another button is no longer free.
    claim=engine.claim_outbox(now=now)
    previous_status=agenda.offers[start.offer_id].status
    queue_status=engine.outbox_status(now=now)
    replacement=engine.tick(now=now).newly_prepared[0]
    fresh=engine.claim_outbox(now=now)
    result={
        'modo':'simulacao_local',
        'old_offer_options':list(start.option_ids),
        'external_edit_to':'alternativo',
        'old_offer_handoffs':len(claim),
        'old_offer_status':previous_status,
        'outbox_after_revalidation':queue_status,
        'replacement_options':list(replacement.option_ids),
        'replacement_handoffs':len(fresh),
        'stale_option_not_in_replacement':'alternativo' not in replacement.option_ids,
        'google_written':False,'messages_sent':0,
    }
    assert result['old_offer_handoffs']==0
    assert result['old_offer_status']=='stale'
    assert result['stale_option_not_in_replacement']
    assert result['replacement_handoffs']==1
    print(json.dumps(result,indent=2,ensure_ascii=False))
