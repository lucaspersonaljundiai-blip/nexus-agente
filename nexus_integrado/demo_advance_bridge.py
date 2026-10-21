"""Two protected OFFLINE advances + one new booking from their cascade vacancies."""
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
import json

from nexus_adaptacao.advance_bridge import AdvanceBridge
from nexus_adaptacao.booking_bridge import BookingBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda
from nexus_adaptacao.integrity import inspect_agenda


def run():
    tz=ZoneInfo('America/Sao_Paulo')
    now=datetime(2026,10,20,8,tzinfo=tz)
    start=datetime(2026,10,22,10,tzinfo=tz)
    with TemporaryDirectory() as t:
        root=Path(t)
        svc=ServiceProfile('therapy','physiotherapy',60)
        professional=Practitioner('prof-a',frozenset({'physiotherapy'}))
        slots=[Slot(f'h{i}','therapy','prof-a','unit-a',start+timedelta(hours=i),
                    start+timedelta(hours=i+1)) for i in range(5)]
        people=[ClientPreference(f'pt{i}','therapy',True,waiting_for_new_appointment=True)
                for i in range(3)]
        agenda=DurableAgenda.create(root/'agenda.sqlite','clinic-demo',
                                   SimulatedAgenda([svc],[professional],slots,people))
        provider=SQLiteMockCalendar(root/'mock-provider.sqlite')
        saga=CalendarSaga(root/'saga.sqlite',provider)
        booking=BookingBridge(root/'agenda.sqlite','clinic-demo',saga)
        advance=AdvanceBridge(root/'agenda.sqlite','clinic-demo',saga)
        starts=[]
        for person,slot in [('pt0','h3'),('pt1','h4')]:
            offer=agenda.create_offer(person,now=now)
            result=booking.submit(offer.offer_id,slot,f'create-{person}',now=now)
            assert result.status=='confirmed',result
            starts.append((person,slot))
        first=agenda.create_offer('pt0',now=now)
        a=advance.submit(first.offer_id,'h0','advance-pt0',now=now)
        assert a.status=='confirmed',a
        tick=advance.cascade.tick(now=now)
        prepared=[x for x in tick.newly_prepared if x.vacancy_slot_id=='h3']
        assert prepared and prepared[0].patient_token=='pt1',tick
        b=advance.submit(prepared[0].offer_id,'h3','advance-pt1',now=now)
        assert b.status=='confirmed',b
        tick2=advance.cascade.tick(now=now)
        prepared2=[x for x in tick2.newly_prepared if x.vacancy_slot_id=='h4']
        assert prepared2 and prepared2[0].patient_token=='pt2',tick2
        c=booking.submit(prepared2[0].offer_id,'h4','create-pt2',now=now)
        assert c.status=='confirmed',c
        final=DurableAgenda.open(root/'agenda.sqlite','clinic-demo')
        statuses={b.patient_token:b.slot_id for b in final.bookings.values() if b.status=='confirmed'}
        assert statuses=={'pt0':'h0','pt1':'h3','pt2':'h4'},statuses
        errors=inspect_agenda(final)['issues']
        assert not errors,errors
        with final.lock:
            original_raw=final.lock.db.execute("""SELECT command_json FROM booking_bridge
               WHERE clinic_id='clinic-demo' AND request_id='create-pt0' """).fetchone()[0]
        cal=booking.saga._deserialize(original_raw).calendar_id
        return {
            'demo_only': True, 'google_written': False, 'messages_sent': 0,
            'initial_bookings': starts,
            'protected_advances': [
                {'request':'advance-pt0','status':a.status,'from':a.freed_slot_id,'to':'h0'},
                {'request':'advance-pt1','status':b.status,'from':b.freed_slot_id,'to':'h3'}],
            'new_booking_after_cascade': {'request':'create-pt2','status':c.status,'slot':'h4'},
            'final_bookings':statuses,
            'active_local_count':final.active_count(),
            'errors':errors,
            'external_mock_revision':provider.revision(cal),
            'conclusion':'2 advances are NOT 2 additional appointments; 1 new booking fills freed slot'
        }

if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
