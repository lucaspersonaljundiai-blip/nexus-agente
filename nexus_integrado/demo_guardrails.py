"""End-to-end failure-control demonstration (ALL fictitious and offline).

python demo_guardrails.py --directory ./new_demo_directory
"""
import argparse
import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from demo_cascata import seed
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.cascade_outbox import OutboxRetryPolicy
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import LocalIntegrityError, inspect_agenda


def run(directory: Path, now: datetime):
    directory.mkdir(parents=True, exist_ok=True)
    agenda = seed(directory, now)
    policy = OutboxRetryPolicy(max_attempts=3, base_delay_seconds=15, max_delay_seconds=30)
    engine = CascadeEngine(agenda, refresh=lambda _: None, retry_policy=policy)
    offer = engine.cancel('reserva-A', now=now).newly_prepared[0]

    first = engine.claim_outbox(now=now,lease_seconds=10)[0]
    release = engine.release_handoff(first.offer_id,first.claim_token,now=now)
    immediate = engine.claim_outbox(now=now)
    restored = CascadeEngine(DurableAgenda.open(directory/'cascata.sqlite','clinica-ficticia'),
                             refresh=lambda _:None,retry_policy=policy)
    after_backoff=restored.claim_outbox(now=now+timedelta(seconds=15))
    assert release['status']=='retry_scheduled'
    assert not immediate and len(after_backoff)==1
    ack=restored.acknowledge_handoff(after_backoff[0].offer_id,
                                    after_backoff[0].claim_token,
                                    now=now+timedelta(seconds=15))
    assert ack['status']=='local_handoff_recorded'

    before=inspect_agenda(agenda)
    assert before['status']=='consistent_local_state'
    # Intentionally corrupt only fictional SQLite state to verify fail-closed.
    with agenda.lock:
        old=agenda.bookings['reserva-C']
        agenda.bookings['reserva-C']=replace(old,slot_id='vaga-2')
    corrupt=inspect_agenda(agenda)
    blocked=False
    try:
        engine.respond(offer.offer_id,'vaga-1',now=now)
    except LocalIntegrityError:
        blocked=True
    assert blocked and corrupt['issues']['duplicate_active_slot']==1
    assert DurableAgenda.open(directory/'cascata.sqlite','clinica-ficticia').bookings['reserva-B'].slot_id=='vaga-2'
    return {
        'mode':'DEMONSTRACAO_LOCAL_FICTICIA',
        'backoff_prevented_immediate_retry':len(immediate)==0,
        'retry_after_15_seconds':len(after_backoff)==1,
        'simulated_handoff_recorded':ack['status']=='local_handoff_recorded',
        'healthy_before':before['status'],
        'detected_issues_after_simulated_corruption':corrupt['issues'],
        'confirmation_blocked_for_review':blocked,
        'messages_sent':0,
        'google_written':False,
        'real_patients_used':False,
    }


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=run(args.directory,datetime.now(ZoneInfo('America/Sao_Paulo')))
    report=json.dumps(result,indent=2,ensure_ascii=False)
    print(report)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(report+'\n',encoding='utf-8')
