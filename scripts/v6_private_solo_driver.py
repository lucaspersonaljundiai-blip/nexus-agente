"""Private finite driver. Separate prepare/run/stop; never starts on import.

At most one action for each observed durable offer phase. No retry of SEND or
booking outcomes. Stops the run and closes its own CREATE grant on completion,
expiry or error. Deployment configuration secrets are removed by the operator.
"""
from contextlib import closing
from datetime import datetime,timezone,timedelta
import json
import os
import sys
import time

from .v6_private_pilot_config import SoloPilotConfig,unique
from .v6_private_pilot_runtime import V6PrivateSoloRuntime,owner_connection,WORKER
from .v6_private_pilot_provision import provision_once
from .v6_private_credential_preflight import configuration
from .v6_write_enrollment_policy_once import enrollment_payload
from .v6_private_pilot_host import Tick


def stop_once(env,config,binding,*,policy_revision=None):
    """Contain independently of expired/revoked Google access; preserve unknowns."""
    if env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES' or env.get('RENDER_SERVICE_ID')!=WORKER:
        return 'V6_STOP_DISABLED'
    try:
        locator,_=enrollment_payload(env)
        with closing(owner_connection(env)) as conn,conn,conn.cursor() as cur:
            cur.execute('SELECT opens_at,closes_at,authority_until,fence_state FROM nexus_v6_test.runs '
                'WHERE run_id=%s AND clinic_id=%s AND calendar_id=%s FOR UPDATE',
                (config.run_id,binding['clinic_id'],binding['calendar_id']))
            row=cur.fetchone()
            if row is None:return 'V6_STOP_NO_BOUND_RUN'
            if row[:3]!=(config.opens_at,config.closes_at,config.authority_until):raise ValueError()
            cur.execute("UPDATE nexus_v6_test.runs SET fence_state='HOLD',relay_enabled=FALSE WHERE run_id=%s AND fence_state<>'CLOSED'",
                        (config.run_id,))
            cur.execute('SELECT revision,create_authorized FROM nexus_v6_google_write_policy_v1.policies WHERE binding_hash=%s FOR UPDATE',(locator,))
            policy=cur.fetchone()
            if policy is None:raise ValueError()
            if policy[1] is True:
                if policy_revision is None or policy[0]!=policy_revision:
                    return 'V6_RUN_HELD_POLICY_CHANGED_REVIEW'
                cur.execute('UPDATE nexus_v6_google_write_policy_v1.policies SET create_authorized=FALSE '
                    'WHERE binding_hash=%s AND revision=%s RETURNING revision',(locator,policy_revision))
                if cur.fetchone() is None:raise ValueError()
            cur.execute("SELECT to_regclass('nexus_v6_test.media_attempts')")
            media_table=cur.fetchone()
            if media_table!=(None,):
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts WHERE run_id=%s "
                    "AND state IN ('ATTEMPTED','UNKNOWN'))",(config.run_id,))
                if cur.fetchone()!=(False,):return 'V6_RUN_HELD_RECONCILIATION_REQUIRED'
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.bookings WHERE run_id=%s AND state<>'CONFIRMED') "
                "OR EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE run_id=%s AND state='ACTIVE') "
                "OR EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE run_id=%s AND state IN ('ATTEMPTED','UNKNOWN'))",
                (config.run_id,)*3)
            if cur.fetchone()!=(False,):return 'V6_RUN_HELD_RECONCILIATION_REQUIRED'
            # Only fully known local/provider outcomes may close this V6 run.
            cur.execute("UPDATE nexus_v6_test.runs SET fence_state='CLOSED',relay_enabled=FALSE WHERE run_id=%s AND fence_state='HOLD'",
                        (config.run_id,))
        return 'V6_RUN_CLOSED_CREATE_DISABLED'
    except Exception:return 'V6_STOP_UNKNOWN_PRIVATE_REVIEW'


def drive(runtime,*,sleep=time.sleep,emit=print):
    c=runtime.config
    started=runtime.start_once()
    if started!='STARTED':return 'V6_START_DENIED_NO_RETRY'
    if runtime.issue_offer_once()!='ISSUED':return 'V6_OFFER_DENIED_NO_SEND'
    last=None
    while runtime.clock()<c.closes_at:
        snapshot=runtime.offers.current(c.offer_ref)
        if snapshot is None:return 'V6_OFFER_EXPIRED_OR_REVOKED'
        if snapshot.state!=last:
            if (last,snapshot.state) not in ((None,'OFFERED'),('OFFERED','SELECTED'),('SELECTED','CONFIRMED')):
                return 'V6_PHASE_CHANGED_PRIVATE_REVIEW'
            result=runtime.tick_once()
            emit('V6_PHASE_'+snapshot.state+'_'+result.detail,flush=True)
            expected={'OFFERED':Tick.SLOT_SEND_ATTEMPTED,'SELECTED':Tick.CONFIRM_PROMPT_ATTEMPTED,
                      'CONFIRMED':Tick.BOOKING_CONFIRMED_RECEIPT_ATTEMPTED}[snapshot.state]
            if result.step!=expected or result.detail!='ACCEPTED_BY_META':
                return 'V6_PHASE_NOT_ACKNOWLEDGED_NO_RETRY'
            if snapshot.state=='SELECTED' and callable(getattr(runtime,'welcome_once',None)):
                # This signed first click plus accepted confirmation text is
                # required before optional media. No retry, even after unknown.
                emit(runtime.welcome_once(),flush=True)
            last=snapshot.state
            if last=='CONFIRMED':return 'V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED'
        sleep(3)
    return 'V6_TEST_WINDOW_ENDED'


def main(env=None,args=None):
    env=os.environ if env is None else env
    args=sys.argv[1:] if args is None else args
    if (env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES' or env.get('RENDER_SERVICE_ID')!=WORKER
            or args not in (['prepare'],['run'],['stop'])):
        print('V6_PRIVATE_DRIVER_DISABLED');return 2
    if args==['prepare']:
        receipt={}
        result=provision_once(env,receipt=receipt);print(json.dumps({'status':result,**receipt}),flush=True)
        return 0 if result=='V6_PILOT_READY_COMMIT_ACK_NO_START' else 2
    runtime=None;config=None;binding=None;revision=None
    result='V6_PRIVATE_DRIVER_UNAVAILABLE'
    try:
        raw=env['NEXUS_V6_PILOT_CONFIG_JSON']
        # STOP may be required after expiry. Revalidate the original finite
        # configuration at its opening instant without extending its deadline.
        at=datetime.now(timezone.utc) if args==['run'] else datetime.fromisoformat(json.loads(raw)['opens_at'])
        config=SoloPilotConfig.parse(raw,now=at)
        binding,_=configuration(env)
        text=env.get('NEXUS_V6_PILOT_APPROVED_POLICY_REVISION','')
        if text.isdigit() and int(text)>0:revision=int(text)
        if args==['run']:
            runtime=V6PrivateSoloRuntime(env)
            result=drive(runtime)
        else:
            result='V6_PRIVATE_STOP_REQUESTED'
    except Exception:
        result='V6_PRIVATE_DRIVER_UNKNOWN_NO_RETRY'
    finally:
        print(result,flush=True)
        if config is not None and binding is not None:
            print(stop_once(env,config,binding,policy_revision=revision),flush=True)
    return 0 if result=='V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED' else 2


if __name__=='__main__':raise SystemExit(main())
