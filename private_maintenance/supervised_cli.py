#!/usr/bin/env python3
"""Private manually supervised maintenance. Never an automatic drain proof.

Parent MUST check authenticated Render control-plane evidence before launching
and between commands, maintain exclusion of concurrent admins, and retain
MaintenanceMode + gate=0 on any uncertainty. No automatic restore/resume/retry.
Default is one inspect phase using SELECTs only. See REVIEW_V4.txt.
"""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-root',type=Path,required=True)
    p.add_argument('--master',type=int,required=True);p.add_argument('--worker',type=int,required=True)
    p.add_argument('--master-cmd-sha',required=True);p.add_argument('--worker-cmd-sha',required=True)
    p.add_argument('--instance',required=True);p.add_argument('--service',required=True)
    p.add_argument('--port',type=int,required=True)
    p.add_argument('--launcher-cmd-sha')
    p.add_argument('--launcher-starttime',type=int)
    p.add_argument('--launcher-exe')
    p.add_argument('--supervised-session',action='store_true')
    args=p.parse_args()
    root=Path(__file__).resolve().parent
    conn=None;session=None
    try:
        from supervised_local import LocalChecks
        checks=LocalChecks(master=args.master,worker=args.worker,master_cmd_sha=args.master_cmd_sha,
            worker_cmd_sha=args.worker_cmd_sha,instance=args.instance,service=args.service,
            source_root=args.source_root,port=args.port,launcher_cmd_sha=args.launcher_cmd_sha,
            launcher_starttime=args.launcher_starttime,launcher_exe=args.launcher_exe)
        checks.check()
        # Verify deployed bytes before importing their application modules.
        sys.path.insert(0,str(args.source_root));sys.path.insert(0,str(root/'supplied'))
        from supervised_phases import SupervisedAdapter,SupervisedPhases
        import common
        from policy_adapter import CommitUncertain
        dsn,user,_=common.configuration(os.environ)
        payload=common.fixed.payload_from_env(os.environ)
        deps,vault,store=common.dependencies(os.environ,dsn,lambda:None)
        adapter=SupervisedAdapter(deps=deps,store=store,vault=vault,payload=payload,user=user,
            client_id=os.environ['NEXUS_GOOGLE_CLIENT_ID'],guard=checks)
        # Fresh dedicated connection; no caller transaction, no pooling.
        conn=common.connect_private(dsn)
        session=SupervisedPhases(adapter,conn,os.environ)
        print(json.dumps({'status':session.phase('inspect'),'external_supervision_required':True}),flush=True)
        if not args.supervised_session:return 0
        # Parent rechecks control plane BEFORE sending each exact phase command.
        # Command input is explicit administrative action, NOT evidence of drain.
        allowed={'disable-create','renew-read','renew-write','readback','restore-create','exit'}
        while True:
            print('AWAITING_SUPERVISED_PHASE',flush=True)
            line=sys.stdin.readline()
            if not line or line.strip()=='exit':break
            name=line.strip()
            common.require(name in allowed)
            try:status=session.restore() if name=='restore-create' else session.phase(name)
            except CommitUncertain:
                print('POLICY_COMMIT_OR_ROLLBACK_UNCERTAIN_KEEP_SERVICE_BLOCKED_DO_NOT_RETRY',flush=True)
                return 1
            print(status,flush=True)
            if session.failed:return 1
            if session.state=='restored':return 0
        print('SESSION_ENDED_NO_AUTOMATIC_RESTORE_KEEP_SERVICE_BLOCKED',flush=True)
        return 0 if session.state=='inspected' else 1
    except BaseException:
        print('PHASE_FAILED_KEEP_SERVICE_BLOCKED_PRIVATE_RECONCILIATION_NO_RETRY',flush=True)
        return 1
    finally:
        if conn is not None:
            try:conn.close()
            except Exception:pass


if __name__=='__main__':raise SystemExit(main())
