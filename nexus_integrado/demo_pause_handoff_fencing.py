"""Offline demonstration, no external messages, no actual calendar writes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta, timezone
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda
from nexus_adaptacao.operational_safety import OperationalSafety

NOW=datetime(2031,5,1,10,tzinfo=timezone.utc)

def fixture():
    return SimulatedAgenda(
        [ServiceProfile('consulta','medicina',60)],
        [Practitioner('prof',frozenset({'medicina'}))],
        [Slot(f'd{i}','consulta','prof','sala',NOW+timedelta(days=i),
              NOW+timedelta(days=i,hours=1)) for i in range(1,5)],
        [ClientPreference(p,'consulta',True,waiting_for_new_appointment=(p=='d'))
         for p in ('a','b','c','d')],
        [Booking('ba','a','consulta','d1'),Booking('bb','b','consulta','d2'),
         Booking('bc','c','consulta','d3')],
    )

def run():
    with TemporaryDirectory(prefix='nexus-demo-') as temp:
        path=Path(temp)/'agenda.sqlite'
        agenda=DurableAgenda.create(path,'clinica-ficticia',fixture())
        engine=CascadeEngine(agenda,refresh=lambda _now:None)
        first=engine.cancel('ba',now=NOW).newly_prepared[0]
        leased=engine.claim_outbox(now=NOW)[0]
        preflight=engine.preflight_handoff(first.offer_id,leased.claim_token,now=NOW)
        safety=OperationalSafety(path,'clinica-ficticia')
        safety.pause(reason='manual_pause',now=NOW)
        status_during_pause=engine.outbox_status(now=NOW)
        held=safety.held_handoffs()
        resumed=safety.resume(now=NOW,review_acknowledged=True)
        old_token_rejected=False
        try:
            engine.preflight_handoff(first.offer_id,leased.claim_token,now=NOW)
        except ValueError:
            old_token_rejected=True
        discarded=safety.discard_held_handoff(first.offer_id,review_acknowledged=True,now=NOW)
        return {'preflight_before_pause':preflight['permitted_now'],
                'status_during_pause':status_during_pause,
                'held_count':held['count'],'resumed':resumed['state'],
                'preflight_of_old_token_rejected':old_token_rejected,
                'final_status':discarded['status'],
                'external_workers_fenced':False,
                'google_written':False,'messages_sent':0,'demo_only':True}

if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
