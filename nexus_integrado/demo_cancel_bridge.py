"""Fully fictional: cancelled event -> durable recovery -> freed slot -> new booking."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from nexus_adaptacao.booking_bridge import BookingBridge, BridgeInterruption
from nexus_adaptacao.cancel_bridge import CancelBridge
from nexus_adaptacao.calendar_saga import CalendarSaga
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda


def run():
    tz=ZoneInfo('America/Sao_Paulo')
    now=datetime(2026,10,20,8,tzinfo=tz)
    start=datetime(2026,10,23,10,tzinfo=tz)
    with TemporaryDirectory() as root:
        a=Path(root)/'agenda.sqlite'
        c=Path(root)/'calendar.sqlite'
        j=Path(root)/'saga.sqlite'
        service=ServiceProfile('consult','physiotherapy',60)
        prof=Practitioner('specialist',frozenset({'physiotherapy'}))
        slots=[Slot(f'h{i}','consult','specialist','clinic-unit',
                    start+timedelta(hours=i),start+timedelta(hours=i+1)) for i in range(4)]
        people=[ClientPreference(f'fiction-{i}','consult',True,waiting_for_new_appointment=True)
                for i in range(3)]
        DurableAgenda.create(a,'clinic-demo',SimulatedAgenda([service],[prof],slots,people))
        provider=SQLiteMockCalendar(c)
        saga=CalendarSaga(j,provider)
        booker=BookingBridge(a,'clinic-demo',saga)
        agenda=DurableAgenda.open(a,'clinic-demo')
        initial=agenda.create_offer('fiction-0',now=now)
        original=booker.submit(initial.offer_id,'h2','book-1',now=now)
        assert original.status=='confirmed'
        canceller=CancelBridge(a,'clinic-demo',saga)
        canceller.stage(original.booking_id,'cancel-1',now=now)
        before=inspect_agenda(DurableAgenda.open(a,'clinic-demo'))
        interrupted=False
        try:
            canceller.process('cancel-1',interrupt_at='after_saga')
        except BridgeInterruption:
            interrupted=True
        assert interrupted
        assert DurableAgenda.open(a,'clinic-demo').bookings[original.booking_id].status=='pending_cancel'
        # Simulate process restart; provider, saga, agenda reopened from disk.
        provider=SQLiteMockCalendar(c)
        saga=CalendarSaga(j,provider)
        canceller=CancelBridge(a,'clinic-demo',saga)
        recovered=canceller.recover()
        assert len(recovered)==1 and recovered[0].status=='confirmed'
        cascade=CascadeEngine(DurableAgenda.open(a,'clinic-demo'),refresh=lambda _:None)
        offers=cascade.tick(now=now).newly_prepared
        match=next(o for o in offers if 'h2' in o.option_ids)
        booker=BookingBridge(a,'clinic-demo',saga)
        result=booker.submit(match.offer_id,'h2','book-2',now=now)
        assert result.status=='confirmed'
        final=DurableAgenda.open(a,'clinic-demo')
        final_report=inspect_agenda(final)
        assert not final_report['issues'],final_report
        active=[b for b in final.bookings.values() if b.status=='confirmed']
        assert len(active)==1 and active[0].slot_id=='h2'
        assert final.bookings[original.booking_id].status=='cancelled'
        with final.lock:
            cascade_events=final.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0]
        assert cascade_events==1
        return {
            'fictitious_only':True,'cancel_stage':'pending_external',
            'simulated_crash_after_external':interrupted,'recovery_status':recovered[0].status,
            'old_booking_cancelled':True,'freed_slot_queued':True,
            'new_booking_status':result.status,'reused_freed_slot':active[0].slot_id=='h2',
            'confirmed_active_bookings':len(active),'duplicate_bookings':0,
            'cascade_events':cascade_events,'integrity_issue_counts':final_report['issues'],
            'google_written':False,'messages_sent':0,
        }


if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2,sort_keys=True))
