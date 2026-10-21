"""NEXUS — seleção + confirmação explícita, 100% OFFLINE / fictício."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile

from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda
from nexus_adaptacao.whatsapp_confirmation import WhatsAppConfirmationSandbox
from nexus_adaptacao.whatsapp_replies import WhatsAppReplySandbox
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox

now=datetime(2031,5,1,10,tzinfo=timezone.utc)
secret=b'only-a-nexus-demo-secret-not-a-real-credential'
clinic='demo-clinic'
phone='11223344556677'
sender='mock.sender.demo-patient'
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    db=root/'nexus.sqlite'
    start=now+timedelta(days=3)
    initial=SimulatedAgenda(
        [ServiceProfile('service','medicine',60)],
        [Practitioner('professional',frozenset({'medicine'}))],
        [Slot('free-10h','service','professional','unit',start,start+timedelta(hours=1))],
        [ClientPreference('patient-a','service',True,waiting_for_new_appointment=True)])
    agenda=DurableAgenda.create(db,clinic,initial)
    cascade=CascadeEngine(agenda,refresh=lambda _:None,hold_uncertain_delivery=True)
    with agenda.lock:
        cascade._enqueue('free-10h','demo-free-slot',now=now,depth=0)
    cascade.tick(now=now)
    offer=cascade.claim_outbox(now=now)[0]
    channel=WhatsAppSandbox(db,clinic,phone_number_id=phone,app_secret=secret)
    channel.mock_handoff(offer_id=offer.offer_id,claim_token=offer.claim_token,now=now)
    reply=WhatsAppReplySandbox(db,clinic,phone_number_id=phone,app_secret=secret)
    reply.bind_sender(offer.offer_id,sender,now=now)
    selection_raw,selection_sig=reply.signed_button_fixture(
        offer_id=offer.offer_id,slot_id='free-10h',sender=sender,
        inbound_id='mock.inbound.'+'1'*32,timestamp=int(now.timestamp()))
    selection=reply.receive_button_fixture(selection_raw,selection_sig,now=now)
    count_after_selection=agenda.active_count()
    confirmation=WhatsAppConfirmationSandbox(db,clinic,phone_number_id=phone,
        app_secret=secret,bridge=BookingBridge(db,clinic,CalendarSaga(
            root/'saga.sqlite',SQLiteMockCalendar(root/'provider.sqlite'))))
    prompt=confirmation.prepare_prompt(offer.offer_id,now=now)
    confirm_raw,confirm_sig=confirmation.signed_confirmation_fixture(
        offer_id=offer.offer_id,sender=sender,
        inbound_id='mock.inbound.'+'2'*32,timestamp=int(now.timestamp()))
    result=confirmation.receive_confirmation_fixture(confirm_raw,confirm_sig,now=now)
    replay=confirmation.receive_confirmation_fixture(confirm_raw,confirm_sig,now=now)
    print(json.dumps({
        'selected_slot':'free-10h',
        'first_click_status':selection['status'],
        'bookings_after_first_click':count_after_selection,
        'local_confirmation_prompt_created':prompt['status'],
        'confirmation_status':result['status'],
        'duplicate_status':replay['status'],
        'same_booking_on_duplicate':result['mock_booking_id']==replay['mock_booking_id'],
        'confirmed_mock_bookings':agenda.active_count(),
        'whatsapp_messages_sent':0,
        'real_google_events_written':0,
        'demo_only':True
    },indent=2,ensure_ascii=False))
