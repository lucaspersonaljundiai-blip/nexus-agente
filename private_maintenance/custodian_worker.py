"""Private service wrapper. Work is finite; terminal parking performs no I/O.

No restart can reuse a committed approval claim. Default is read-only. Do not
interpret a running process or terminal parking as operational readiness.
"""
from safe_diagnostics import safe_fields
import argparse
import json
import os
import signal
import time
import custodian_cli as cli

class WorkerTermination(BaseException):
    """Bypasses broad Exception recovery so cancellation cannot resume effects."""

def terminate(signum,frame):
    raise WorkerTermination()

def park():
    """No DB, OAuth, heartbeat, retry, new run or Render API activity."""
    while True:time.sleep(3600)

def main(argv=None):
    previous={s:signal.signal(s,terminate) for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        status='STOPPED_RECONCILIATION_REQUIRED_NO_RETRY'
        phase='worker_arguments'
        details={}
        try:
            parser=argparse.ArgumentParser(description=__doc__)
            parser.add_argument('--manifest',required=True)
            parser.add_argument('--run',action='store_true')
            parser.add_argument('--include-changes',action='store_true')
            args=parser.parse_args(argv)
            phase='manifest_validation'
            manifest=cli.load_manifest(args.manifest)
            phase='process_lock'
            with cli.exclusive_process(args.manifest):
                phase='cli_execute'
                result=cli.execute(manifest,run=args.run,env=dict(os.environ),
                                   changes_enabled=args.include_changes)
            observed=result.get('status') if type(result) is dict else None
            details=safe_fields(result)
            allowed={'fence_pause_drain','fence_claim_refresh','fence_resume','fence_readiness','pause_and_drain','precheck','disable_create_cas','renew_read','renew_write','verify_both','restore_create_cas','verify_restore','fenced_private_attempt','claim_execution','post_claim_approval','gate_construction','finite_time_guard','loop_approval','gate_snapshot','credential_metadata','refresh_cycle','heartbeat'}
            if type(result) is dict and type(result.get('stage')) is str and result['stage'] in allowed:phase=result['stage']
            if observed in ('FINITE_RUN_ENDED','READ_ONLY_BINDINGS_VALIDATED_NOT_READY'):
                status=observed
        except (Exception,SystemExit):
            pass  # Fixed status only, never raw exception/env/token logging.
        print(status,flush=True)
        if status=='STOPPED_RECONCILIATION_REQUIRED_NO_RETRY':
            print(json.dumps({'status':status,'phase':phase,**details}),flush=True)
        park()
    except WorkerTermination:
        # No cleanup that releases claims/fence/unknown holds and no retry.
        print('TERMINATED_NO_RETRY',flush=True)
        return 0
    finally:
        for s,handler in previous.items():signal.signal(s,handler)

if __name__=='__main__':
    raise SystemExit(main())
