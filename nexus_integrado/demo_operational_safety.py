"""Fictitious single-clinic emergency-stop demonstration; no external APIs."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda
from nexus_adaptacao.operational_safety import OperationsPaused
from nexus_adaptacao.scheduling_service import SchedulingService

NOW = datetime(2031, 5, 1, 10, tzinfo=timezone.utc)


def sample():
    svc=ServiceProfile('consult','medicine',60)
    prof=Practitioner('professional',frozenset({'medicine'}))
    slot=Slot('slot-a','consult','professional','unit',NOW+timedelta(days=2),
              NOW+timedelta(days=2,hours=1))
    p=ClientPreference('fictional-patient','consult',True)
    return SimulatedAgenda([svc],[prof],[slot],[p],[Booking('booking-a','fictional-patient','consult','slot-a')])


def run():
    with TemporaryDirectory() as tmp:
        db=Path(tmp)/'agenda.sqlite'
        agenda=DurableAgenda.create(db,'clinic-demo',sample())
        access=AccessStore(Path(tmp)/'access.sqlite')
        token=access.issue('clinic-demo',role='clinic_admin',now=NOW).secret
        admin=access.authenticate(token,now=NOW)
        service=SchedulingService(db,lambda a,n:None)
        before=service.execute(admin,'safety_status',{},now=NOW)
        paused=service.execute(admin,'safety_pause',{'reason':'manual_pause'},now=NOW)
        blocked=False
        try: service.execute(admin,'begin',{'patient':'fictional-patient'},now=NOW)
        except OperationsPaused: blocked=True
        after_restart=SchedulingService(db,lambda a,n:None).execute(
            admin,'safety_status',{},now=NOW)
        restarted=service.execute(admin,'safety_resume',{'review_acknowledged':True},now=NOW)
        # Introduce an intentionally invalid local booking reference to test
        # automatic suspension; no data leaves the temporary database.
        with agenda.lock:
            agenda.bookings['booking-a']=replace(agenda.bookings['booking-a'],slot_id='missing-slot')
        automatically_blocked=False
        try: service.execute(admin,'begin',{'patient':'fictional-patient'},now=NOW)
        except OperationsPaused: automatically_blocked=True
        final=service.execute(admin,'safety_status',{},now=NOW)
        return {
            'initial':before['state'], 'manually_paused':paused['state'],
            'operation_blocked':blocked,'restart_preserved_pause':after_restart['state']=='paused',
            'review_resumed':restarted['state']=='running',
            'corruption_autoblocked':automatically_blocked,
            'automatic_reason':final['reason'],
            'audit_events':len(service.execute(admin,'safety_history',{},now=NOW)['events']),
            'google_written':False,'messages_sent':0,'demo_only':True
        }


if __name__ == '__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
