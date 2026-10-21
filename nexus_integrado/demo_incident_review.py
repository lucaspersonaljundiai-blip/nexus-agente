"""End-to-end fictitious incident inbox demonstration (no network writes)."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from demo_operational_safety import NOW, sample
from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.operational_safety import OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService


def run():
    with TemporaryDirectory() as work:
        work=Path(work)
        database=work/'clinic.sqlite'
        agenda=DurableAgenda.create(database,'clinic-demo',sample())
        access=AccessStore(work/'access.sqlite')
        token=access.issue('clinic-demo',role='clinic_admin',now=NOW)
        admin=access.authenticate(token.secret,now=NOW)
        service=SchedulingService(database,lambda agenda,now:None)
        call=lambda action,payload={}:service.execute(admin,action,payload,now=NOW)
        call('safety_pause',{'reason':'calendar_unavailable'})
        before=call('incident_queue')
        call('incident_ack',{'pause_sequence':1,'review_acknowledged':True})
        after_ack=call('incident_queue')
        stopped=call('safety_status')['state']=='paused'
        call('safety_resume',{'review_acknowledged':True})
        # Simulated external scenario: local record points at missing slot.
        with agenda.lock:
            agenda.bookings['booking-a']=replace(agenda.bookings['booking-a'],
                                                 slot_id='invalid-slot')
        blocked=False
        try:
            call('begin',{'patient':'fictional-patient'})
        except OperationsPaused:
            blocked=True
        after_failure=call('incident_queue')
        with_records=call('incident_queue',{'include_resolved':True})
        return {
            'initial_urgent':before['unacknowledged_urgent_count'],
            'repeated_push_messages':before['messages_sent'],
            'urgent_after_ack':after_ack['unacknowledged_urgent_count'],
            'pause_preserved_after_ack':stopped,
            'integrity_error_stopped_operation':blocked,
            'latest_incident_priority':after_failure['incidents'][0]['priority'],
            'total_incidents':len(with_records['incidents']),
            'first_incident_closed':any(x['state']=='resolved' for x in with_records['incidents']),
            'audit_second_episode':len(call('incident_audit',{'pause_sequence':3})['events']),
            'doctor_notifications_sent':after_failure['doctor_notifications_sent'],
            'google_written':False,
            'messages_sent':0,
            'demo_only':True,
        }

if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
