"""Reproduce an offline signed-status roundtrip. NO real WhatsApp I/O."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0,str(Path(__file__).parent/'tests'))
from test_cascade import NOW, original  # fictitious fixture, never patient data

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox


def demonstrate():
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'nexus.sqlite'
        engine=CascadeEngine(DurableAgenda.create(db,'clinic_demo',original()),
                             refresh=lambda _:None,hold_uncertain_delivery=True)
        engine.cancel('ba',now=NOW)
        lease=engine.claim_outbox(now=NOW)[0]
        mock=WhatsAppSandbox(db,'clinic_demo',phone_number_id='11223344556677',
                             app_secret=b'LOCAL-ONLY-DUMMY-SECRET-DO-NOT-DEPLOY-123456')
        dispatched=mock.mock_handoff(offer_id=lease.offer_id,
                                      claim_token=lease.claim_token,now=NOW)
        ident=dispatched['mock_message_id']
        def receive(status,at):
            body,sig=mock.signed_status_fixture(mock_message_id=ident,status=status,
                                                timestamp=int(at.timestamp()))
            return mock.receive_status_fixture(body,sig,now=at)
        first=receive('sent',NOW)
        duplicate=receive('sent',NOW)
        delivered=receive('delivered',NOW+timedelta(seconds=2))
        old_status=receive('sent',NOW+timedelta(seconds=3))
        return {'scope':'offline_sandbox_only','mock_handoff_created':not dispatched['already_recorded'],
                'signed_status_accepted':first['recorded']==1,
                'duplicate_ignored':duplicate['duplicates']==1,
                'delivery_status_progressed':delivered['recorded']==1,
                'out_of_order_ignored':old_status['unchanged']==1,
                'local_status_counts':mock.stats()['states'],
                'local_queue_counts':engine.outbox_status(now=NOW+timedelta(seconds=5)),
                'messages_sent':0,'google_writes':0,'external_provider_called':False,
                'public_webhook_endpoint_exposed':False,'production_ready':False}


if __name__=='__main__':
    print(json.dumps(demonstrate(),ensure_ascii=False,indent=2,sort_keys=True))
