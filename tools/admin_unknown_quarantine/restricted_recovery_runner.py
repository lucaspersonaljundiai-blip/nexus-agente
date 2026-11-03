"""Owner-injected, default-off administrative continuation. Never starts runtime199.

CLOSE must already have its exact durable pipeline ACK. No stage shortcut,
HTTP mutation, schema creation, provider refresh, retry, or activation here.
"""
import re
import deterministic_authorities as authorities
import closed_successor
from pipeline_ledger import PipelineLedger
from transaction_guard import require_transactional

SUCCESS=dict(status='SUCCESSOR_STAGED_BLOCKED',ready=False,create_enabled=False,provider_write=False,retry_allowed=False)

def run(*,ledger,env,old_wiring,bridge,execute=False):
    if execute is not True:raise PermissionError('Restricted recovery disabled')
    if type(ledger) is not PipelineLedger:raise PermissionError('Concrete protected ledger required')
    plan=ledger.plan
    if plan.get('order')!=['close','materialize_successor','successor'] or set(plan.get('step_digests',{}))!=set(plan['order']):
        raise PermissionError('Exact restricted order required')
    x,_=authorities.templates(plan)
    if not closed_successor.create_disabled_target(x['packet_template']) or plan['child_authority_templates']['allow_activation_authority'] is not False:
        raise PermissionError('Exact CREATE-disabled candidate required')
    phase='verify_close_ack'
    try:
        connection=ledger.connect();require_transactional(connection,idle=True)
        try:
            with connection.cursor() as cur:
                authorities.parent(cur,ledger)
                authorities.acknowledged(cur,ledger,'close')
            connection.rollback()
        finally:connection.close()
        phase='materialize_successor'
        def materialize():
            value=authorities.materialize_successor(ledger=ledger,env=env,old_wiring=old_wiring,bridge=bridge,execute=True)
            if (type(value) is not dict or set(value)!={'status','authority_id','purpose','payload_sha256'} or
                value['status']!='CHILD_AUTHORITY_CREATED' or value['authority_id']!=plan['successor_id'] or
                value['purpose']!='SUCCEED_CLOSED_ONLY' or not re.fullmatch('[0-9a-f]{64}',value['payload_sha256'])):
                raise PermissionError('Materialization not acknowledged')
            return value
        h=plan['step_digests'][phase]
        ledger.permit(phase,h).execute(h,materialize)
        phase='successor'
        def apply():
            value=closed_successor.apply_once(connect=ledger.connect,env=env,wiring=old_wiring,bridge=bridge,authority_id=plan['successor_id'],execute=True)
            if value!=SUCCESS:raise PermissionError('Successor not acknowledged')
            return value
        h=plan['step_digests'][phase]
        ledger.permit(phase,h).execute(h,apply)
        # Returning requires the ledger's ACK commit as well as apply_once's
        # independent DB readback. No success inferred from a local stage call.
        return dict(SUCCESS)
    except Exception:
        # No automatic replay, cleanup mutation, authority renewal or provider call.
        return dict(status='HELD_NO_RETRY',phase=phase,ready=False,create_enabled=False,retry_allowed=False)
