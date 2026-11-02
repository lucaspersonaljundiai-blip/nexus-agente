"""LOCAL complete administrative composition; explicit future execution only.

No autonomous restart recovery. No operational action happens on import/plan.
The vertical tests use a marked synthetic adapter, not production E2E evidence.
"""
import dataclasses,hashlib,json,shlex,time
from datetime import datetime,timezone
from pathlib import Path
from authenticated_bridge import AuthenticatedBridge
from control_plane import RenderControlPlane,COMMAND,MANIFEST
from pipeline_ledger import PipelineLedger,digest

def require(ok):
    if not ok:raise PermissionError('Administrative pipeline contract rejected')

def implementation_digest():
    root=Path(__file__).parent
    return digest({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.glob('*.py')) if not p.name.startswith('test_')})

def build_plan(*,control,old_run,new_run,close_id,successor_id,activation_id,worker_manifest,
               readonly_worker_command,start_before,stop_by,stop_authority_id,child_authority_templates,cleanup_until=None,cancel=False,reschedule=False):
    require(type(control) is RenderControlPlane and old_run!=new_run and worker_manifest['run_id']==new_run)
    require(type(cancel) is bool and type(reschedule) is bool)
    templates=child_authority_templates
    require(type(templates) is dict and templates.get('purpose')=='MATERIALIZE_PLANNED_RECOVERY_CHILDREN' and templates.get('allow_successor_authority') is True and templates.get('allow_activation_authority') is True)
    require(type(templates.get('implementation_sha256')) is str and len(templates['implementation_sha256'])==64)
    require(templates['successor']['authority_id']==successor_id and templates['activation']['authority_id']==activation_id)
    require(type(stop_authority_id) is str and len(stop_authority_id)==64 and all(c in '0123456789abcdef' for c in stop_authority_id))
    before=datetime.fromisoformat(start_before);stop=datetime.fromisoformat(stop_by)
    require(before.tzinfo is not None and stop.tzinfo is not None and before<stop)
    cleanup_until=cleanup_until or stop_by
    require(datetime.fromisoformat(cleanup_until)>=stop)
    # Safe bootstrap resumes ONLY a known original read-only command. No shell,
    # --run, dynamic substitution, second command, or caller-selected program.
    tokens=shlex.split(readonly_worker_command)
    require(len(tokens) in (5,6) and tokens[0] in ('python',control.python) and tokens[1:4]==['-B','private_maintenance/custodian_worker.py','--manifest'] and tokens[4].startswith('/') and (len(tokens)==5 or tokens[5]=='--include-changes'))
    def env(key,value):return {'action':'set_env_single','service':control.web,'key':key,'value':value}
    def deploy(service):return {'action':'deploy','service':service,'commitId':control.commit}
    actions={
      'web_disable':env('NEXUS_OPERATOR_SUPERVISOR_ENABLED','0'),
      'web_run':env('NEXUS_OPERATOR_PILOT_RUN_ID',new_run),
      'web_refresh':env('NEXUS_OPERATOR_PILOT_REFRESH_ENABLED','1'),
      'web_cancel':env('NEXUS_OPERATOR_PILOT_CANCEL_ENABLED','0'),
      'web_reschedule':env('NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED','0'),
      'web_stage_deploy':deploy(control.web),
      'worker_resume_readonly':{'action':'resume','service':control.worker},
      'worker_manifest':{'action':'set_env_single','service':control.worker,'key':MANIFEST,'value':json.dumps(worker_manifest,sort_keys=True)},
      'worker_command':{'action':'patch_worker_start','service':control.worker,'startCommand':COMMAND},
      'worker_deploy':deploy(control.worker),
      'web_enable':env('NEXUS_OPERATOR_SUPERVISOR_ENABLED','1'),
      'web_cancel_activate':env('NEXUS_OPERATOR_PILOT_CANCEL_ENABLED','1' if cancel else '0'),
      'web_reschedule_activate':env('NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED','1' if reschedule else '0'),
      'web_active_deploy':deploy(control.web),
      'emergency_worker_suspend':{'action':'suspend','service':control.worker},
      'emergency_web_disable':env('NEXUS_OPERATOR_SUPERVISOR_ENABLED','0'),
      'emergency_web_deploy':deploy(control.web)}
    local={'close':{'authority_id':close_id},'successor':{'authority_id':successor_id},
           'materialize_successor':{'template':templates['successor']},'materialize_activation':{'template':templates['activation']},
           'activate_policies':{'authority_id':activation_id},'ready':{'new_run':new_run},
           'start':{'authority_id':activation_id,'new_run':new_run}}
    order=['close','materialize_successor','successor','materialize_activation','web_disable','web_run','web_refresh','web_cancel','web_reschedule','web_stage_deploy',
           'activate_policies','worker_resume_readonly','worker_manifest','worker_command','worker_deploy','ready','web_cancel_activate','web_reschedule_activate','web_enable','web_active_deploy','start']
    return dict(old_run=old_run,new_run=new_run,close_id=close_id,successor_id=successor_id,activation_id=activation_id,
        readonly_worker_command=readonly_worker_command,start_before=start_before,stop_by=stop_by,cleanup_until=cleanup_until,stop_authority_id=stop_authority_id,child_authority_templates=templates,
        order=order,emergency_order=['emergency_worker_suspend','emergency_web_disable','emergency_web_deploy'],
        actions=actions,step_digests={**{k:control.plan(v).digest for k,v in actions.items()},**{k:digest(v) for k,v in local.items()}})

class ConcreteSteps:
    def __init__(self,*,connect,owner,runtime_role,old_wiring,new_wiring,new_env,bridge,control,pipeline_id,plan,csrf_token,execute=False):
        require(execute is True and type(bridge) is AuthenticatedBridge and type(control) is RenderControlPlane)
        self.connect,self.old,self.new,self.env=connect,old_wiring,new_wiring,new_env
        self.bridge,self.control,self.plan,self.csrf=bridge,control,plan,csrf_token
        manifest=json.loads(plan['actions']['worker_manifest']['value'])
        require(old_wiring.run_id==plan['old_run'] and new_wiring.run_id==plan['new_run'])
        require(manifest['custodian_nonce']==new_wiring.custodian_nonce and manifest['approved_by']==new_wiring.approved_by and manifest['code_hash']==new_wiring.code_hash and manifest['deployment_ref']==new_wiring.deployment_ref)
        self.ledger=PipelineLedger(connect=connect,owner=owner,runtime_role=runtime_role,pipeline_id=pipeline_id,plan=plan,implementation_sha256=implementation_digest(),execute=True)
        self.owner=owner
    def run(self,step):
        p=self.plan
        if step in p['actions']:
            if step=='worker_resume_readonly':
                service=self.control.inspect_service(self.control.worker)
                require(service['suspended']=='suspended')
                require(service['serviceDetails']['envSpecificDetails']['startCommand']==p['readonly_worker_command'])
            result=self.control.apply(p['actions'][step],capability=self.ledger.permit(step,p['step_digests'][step]),execute=True)
            if p['actions'][step]['action']=='deploy':self._await_deploy(p['actions'][step]['service'],result['id'],cleanup=step in p['emergency_order'])
            return result
        def call():
            if step=='close':
                from close_entrypoint import close_authorized_attempt
                from concrete_custody import implementation_digest as close_digest
                result=dataclasses.asdict(close_authorized_attempt(wiring=self.old,bridge=self.bridge,reconciliation_id=p['close_id'],expected_owner=self.owner,expected_implementation_sha256=close_digest(),execute=True))
                require(result['stage']=='closed_quarantined' and result['operational'] is False)
            elif step=='materialize_successor':
                from deterministic_authorities import materialize_successor
                result=materialize_successor(ledger=self.ledger,env=self.env,old_wiring=self.old,bridge=self.bridge,execute=True)
                require(result['status']=='CHILD_AUTHORITY_CREATED' and result['authority_id']==p['successor_id'])
            elif step=='materialize_activation':
                from deterministic_authorities import materialize_activation
                result=materialize_activation(ledger=self.ledger,new_wiring=self.new,bridge=self.bridge,execute=True)
                require(result['status']=='CHILD_AUTHORITY_CREATED' and result['authority_id']==p['activation_id'])
            elif step=='successor':
                from closed_successor import apply_once
                result=apply_once(connect=self.connect,env=self.env,wiring=self.old,bridge=self.bridge,authority_id=p['successor_id'],execute=True)
                require(result['status']=='SUCCESSOR_STAGED_BLOCKED')
            elif step=='activate_policies':
                from activation import activate_policies_once,verify_pipeline_window
                verify_pipeline_window(connect=self.connect,new_wiring=self.new,authority_id=p['activation_id'],start_before=p['start_before'],stop_by=p['stop_by'])
                result=activate_policies_once(connect=self.connect,env=self.env,new_wiring=self.new,bridge=self.bridge,authority_id=p['activation_id'],execute=True)
                require(result['status']=='POLICIES_ENABLED_WAIT_LEGITIMATE_CUSTODIAN')
            elif step=='ready':
                result=self._await_ready()
            elif step=='start':
                from activation import start_supervisor_once
                result=start_supervisor_once(connect=self.connect,new_wiring=self.new,bridge=self.bridge,authority_id=p['activation_id'],csrf_token=self.csrf,execute=True)
                require(result['status']=='SUPERVISOR_STARTED_VERIFIED')
            else:raise PermissionError('Unknown local step')
            return result
        return self.ledger.permit(step,p['step_digests'][step]).execute(p['step_digests'][step],call)
    def _await_deploy(self,service,deploy_id,cleanup=False):
        deadline=datetime.fromisoformat(self.plan['cleanup_until' if cleanup else 'start_before'])
        while datetime.now(timezone.utc)<deadline:
            data=self.control.poll_deploy(service,deploy_id)
            if data['status']=='live':return
            require(data['status'] not in ('deactivated','build_failed','update_failed','canceled','pre_deploy_failed'))
            time.sleep(2)
        raise TimeoutError('Approved START deadline passed; no extension')
    def _await_ready(self):
        from activation import verify_ready_once
        deadline=datetime.fromisoformat(self.plan['start_before'])
        # Readiness polling is readonly, never launches/retries the worker.
        while datetime.now(timezone.utc)<deadline:
            try:
                result=verify_ready_once(connect=self.connect,new_wiring=self.new,bridge=self.bridge,authority_id=self.plan['activation_id'],web_enabled=False)
                return {'new_run':self.plan['new_run'],'generation':result['generation'],'claim_nonce':result['claim_nonce']}
            except PermissionError:
                # Inspect real fence; UNKNOWN or non-new contexts are terminal.
                c=self.connect()
                try:
                    with c.cursor() as cur:
                        cur.execute('SELECT state,run_id,custodian_nonce,maintenance_until FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s',(self.new.read_hash,))
                        row=cur.fetchone();cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
                        require(row is not None and row[1:3]==(self.plan['new_run'],self.new.custodian_nonce))
                        require(row[0]=='RUNNING' or (row[0] in ('DRAINING','DRAINED','REFRESHING') and row[3] is not None and now<row[3]))
                finally:c.rollback();c.close()
            time.sleep(1)
        raise TimeoutError('No valid readiness before approved START deadline')

def _drive(steps,plan):
    """Internal sequencing also exercised by explicitly synthetic vertical tests."""
    completed=[]
    try:
        for step in plan['order']:
            steps.run(step);completed.append(step)
        return dict(status='SUPERVISOR_STARTED_NOT_APPOINTMENT_PROOF',completed=completed,provider_booking_proven=False)
    except BaseException as exc:
        failed_step=step;cleanup=[]
        for step in plan['emergency_order']:
            try:steps.run(step);cleanup.append(step)
            except BaseException:pass
        category=type(exc).__name__ if type(exc).__name__ in ('PermissionError','TimeoutError','ConnectionError','KeyboardInterrupt') else 'unclassified_failure'
        return dict(status='HELD_NO_RETRY',failed_step=failed_step,failure_category=category,completed=completed,cleanup_acknowledged=cleanup,
                    shutdown_verified=False,provider_booking_proven=False)

def execute_pipeline(steps,*,execute=False):
    require(execute is True and type(steps) is ConcreteSteps)
    return _drive(steps,steps.plan)

def supervise_authorized_window(steps,*,execute=False):
    """No new effects/renewals: watch new fence; stop approved service at bound.

    This is explicit administration, not Engenheiro's restart mechanism. Never
    restarts a worker or retries a provider operation. The only mutations are
    the preauthorized one-shot cleanup actions already in the pipeline plan.
    """
    require(execute is True and type(steps) is ConcreteSteps)
    deadline=datetime.fromisoformat(steps.plan['stop_by']);reason='approved_window_ended'
    try:
        while datetime.now(timezone.utc)<deadline:
            con=steps.connect()
            try:
                with con.cursor() as cur:
                    steps.ledger._grant(cur)
                    cur.execute('SELECT state,run_id,refresh_ready_until,maintenance_until FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s',(steps.new.read_hash,))
                    row=cur.fetchone();cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
                    require(row is not None and row[1]==steps.plan['new_run'])
                    if row[0]=='RUNNING':require(row[2] is not None and now<row[2])
                    else:require(row[0] in ('DRAINING','DRAINED','REFRESHING') and row[3] is not None and now<row[3])
            finally:con.rollback();con.close()
            time.sleep(min(5,max(0,(deadline-datetime.now(timezone.utc)).total_seconds())))
    except BaseException:reason='fence_or_authority_unavailable'
    acknowledged=[]
    for action in steps.plan['emergency_order']:
        try:steps.run(action);acknowledged.append(action)
        except BaseException:pass
    verified=False
    try:
        worker=steps.bridge.fetch_service(steps.control.worker)
        web=steps.bridge.fetch_runtime_state(steps.control.web)
        verified=worker['service']['suspended']=='suspended' and web['supervisor_enabled'] is False and web['supervisor_running'] is False
    except BaseException:pass
    return {'status':'WINDOW_STOP_VERIFIED' if verified else 'STOP_RECONCILIATION_REQUIRED_NO_RETRY','reason':reason,'cleanup_acknowledged':acknowledged,'shutdown_verified':verified}
