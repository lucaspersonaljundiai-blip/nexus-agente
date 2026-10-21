"""Simulate a failed handoff, a lost ACK, and a crash/restart on fake data.

No WhatsApp, Telegram, Google, network or real patient is contacted.
Run: python demo_outbox_recovery.py --directory ./novo_diretorio_demonstracao
"""
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from demo_cascata import seed
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda


class FakeIdempotentTransport:
    def __init__(self):
        self.seen_ids=set()
        self.requests=0
        self.new_acceptances=0

    def submit(self, handoff):
        """Fake in-memory provider accepted the request; NOT a sent message."""
        self.requests+=1
        if handoff.offer_id in self.seen_ids:
            return False
        self.seen_ids.add(handoff.offer_id)
        self.new_acceptances+=1
        return True


def run(directory, now):
    directory.mkdir(parents=True,exist_ok=True)
    db=directory/'cascata.sqlite'
    engine=CascadeEngine(seed(directory,now),refresh=lambda _:None)
    original=engine.cancel('reserva-A',now=now).newly_prepared[0]
    gateway=FakeIdempotentTransport()

    # Worker gets offer, but fails BEFORE handing it to the fake transport.
    first=engine.claim_outbox(now=now,max_items=1,lease_seconds=20)[0]
    engine.release_handoff(first.offer_id,first.claim_token,now=now)

    # Worker tries again; fake transport accepts. Simulate crashing before ACK.
    second=CascadeEngine(DurableAgenda.open(db,'clinica-ficticia'),
                         refresh=lambda _:None).claim_outbox(
                             now=now,max_items=1,lease_seconds=20)[0]
    accepted_first=gateway.submit(second)
    assert accepted_first
    # NO acknowledge_handoff call here: equivalent to worker dying.

    later=now+timedelta(seconds=21)
    restarted=CascadeEngine(DurableAgenda.open(db,'clinica-ficticia'),refresh=lambda _:None)
    third=restarted.claim_outbox(now=later,max_items=1,lease_seconds=20)[0]
    accepted_again=gateway.submit(third)  # fake dedupes by offer_id
    ack=restarted.acknowledge_handoff(third.offer_id,third.claim_token,now=later)
    assert not accepted_again
    assert ack['status']=='local_handoff_recorded'
    assert restarted.claim_outbox(now=later)==()
    return {
        'mode':'SIMULACAO_LOCAL_SEM_ENVIO',
        'offer_id':original.offer_id,
        'attempts':third.attempts,
        'fake_transport_requests':gateway.requests,
        'fake_transport_unique_acceptances':gateway.new_acceptances,
        'status':restarted.outbox_status(now=later),
        'recorded_handoff':ack['status'],
        'no_real_messages_sent':True,
        'google_written':False,
        'no_real_patients':True,
        'requires_external_provider_idempotency':True,
    }


def main():
    parser=argparse.ArgumentParser(description='NEXUS outbox local fault-recovery demo')
    parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    report=run(args.directory,datetime.now(ZoneInfo('America/Sao_Paulo')))
    rendered=json.dumps(report,indent=2,ensure_ascii=False)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered+'\n',encoding='utf-8')

if __name__=='__main__':main()
