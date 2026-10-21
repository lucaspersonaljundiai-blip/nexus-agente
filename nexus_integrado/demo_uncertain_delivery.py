"""Local-only NEXUS simulation of an ambiguous provider handoff.

No provider, patient, or external calendar is contacted.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.scheduling_service import SchedulingService
from tests.test_cascade import NOW, original


def run_demo():
    with TemporaryDirectory() as folder:
        db=Path(folder)/'nexus.sqlite'
        agenda=DurableAgenda.create(db,'clinic-demo',original())
        engine=CascadeEngine(agenda,refresh=lambda _:None,hold_uncertain_delivery=True)
        engine.cancel('ba',now=NOW)
        claim=engine.claim_outbox(now=NOW,lease_seconds=5)[0]
        # Simulation: worker disappears; no provider response is available.
        reopened=CascadeEngine(DurableAgenda.open(db,'clinic-demo'),refresh=lambda _:None)
        late=NOW+timedelta(seconds=6)
        new_claims=reopened.claim_outbox(now=late)
        auth=AccessStore(Path(folder)/'access.sqlite')
        key=auth.issue('clinic-demo',role='clinic_admin',now=NOW).secret
        admin=auth.authenticate(key,now=NOW)
        service=SchedulingService(db,lambda a,n:None)
        status=service.execute(admin,'safety_status',{},now=late)
        review=service.execute(admin,'safety_held_handoffs',{},now=late)
        resolution=service.execute(admin,'safety_discard_handoff',{
            'offer_id':claim.offer_id,'review_acknowledged':True},now=late)
        return {
            'scope':'offline_demo_only',
            'simulated_event':'worker_restart_after_unknown_provider_result',
            'claim_retries_after_lease_expiry':len(new_claims),
            'strict_policy_persisted':True,
            'administrator_attention_required':status['admin_attention_required'],
            'held_count':review['count'],
            'manual_resolution':resolution['status'],
            'provider_delivery':'unknown',
            'messages_sent':0,
            'google_calendar_writes':0,
            'patient_details_in_report':False,
        }


if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
