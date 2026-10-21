"""Entirely synthetic one-click offer; no external calls, no real patients."""
from datetime import datetime,timezone
from pathlib import Path
import json
import tempfile

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox
from nexus_adaptacao.whatsapp_replies import WhatsAppReplySandbox
from nexus_adaptacao.rules import Practitioner,ServiceProfile,Slot
from nexus_adaptacao.workflow import ClientPreference,Booking,SimulatedAgenda

now=datetime(2031,5,1,10,tzinfo=timezone.utc)
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'nexus-demo.sqlite'
    base=SimulatedAgenda([ServiceProfile('consulta','medicina',60)],
        [Practitioner('medico',frozenset({'medicina'}))],
        [Slot('amanha','consulta','medico','sala',datetime(2031,5,2,10,tzinfo=timezone.utc),
              datetime(2031,5,2,11,tzinfo=timezone.utc)),
         Slot('depois','consulta','medico','sala',datetime(2031,5,3,10,tzinfo=timezone.utc),
              datetime(2031,5,3,11,tzinfo=timezone.utc))],
        [ClientPreference('a','consulta',True),ClientPreference('b','consulta',True)],
        [Booking('consulta-a','a','consulta','amanha'),
         Booking('consulta-b','b','consulta','depois')])
    engine=CascadeEngine(DurableAgenda.create(path,'clinica-ficticia',base),
                         refresh=lambda _:None,hold_uncertain_delivery=True)
    engine.cancel('consulta-a',now=now)
    lease=engine.claim_outbox(now=now)[0]
    secret=b'only-for-local-fixture-not-a-real-token'
    transport=WhatsAppSandbox(path,'clinica-ficticia',phone_number_id='11223344556677',
                              app_secret=secret)
    handoff=transport.mock_handoff(offer_id=lease.offer_id,claim_token=lease.claim_token,now=now)
    replies=WhatsAppReplySandbox(path,'clinica-ficticia',phone_number_id='11223344556677',
                                 app_secret=secret)
    replies.bind_sender(lease.offer_id,'mock.sender.pessoa-ficticia',now=now)
    body,sig=replies.signed_button_fixture(offer_id=lease.offer_id,slot_id='amanha',
             sender='mock.sender.pessoa-ficticia',inbound_id='mock.inbound.'+'a'*32,
             timestamp=int(now.timestamp()))
    selected=replies.receive_button_fixture(body,sig,now=now)
    replay=replies.receive_button_fixture(body,sig,now=now)
    state=DurableAgenda.open(path,'clinica-ficticia')
    result={'handoff_simulated':handoff['status'],
            'selection_status':selected['status'],
            'duplicate_status':replay['status'],
            'chosen_slot_id':selected['selected_slot_id'],
            'existing_booking_unchanged':state.bookings['consulta-b'].slot_id=='depois',
            'bookings_confirmed_by_click':selected['bookings_confirmed'],
            'messages_sent':0,'google_events_changed':0,'demo_only':True}
    print(json.dumps(result,ensure_ascii=False,indent=2))
