"""Proposed readonly wrapper; NOT deployed, no route installed on import.

Wrap the SAME live OperatorSupervisorApplication, never instantiate a second
application and infer the running process is stopped from its empty fields.
Uses existing authenticated operator session/identity, no new role or secret.
No fence queries/provider calls/START/STOP; metadata DB reads belong to the
existing session loader (SELECT only, no FOR UPDATE). Owner DB stays private.
"""
import json,os,inspect
from pathlib import Path
from datetime import datetime,timezone

PATH='/operator/pilot/admin-observation'

def compose_existing_host_observer(*,application,env,source_root):
    """Future deployment factory using ONLY existing runtime configuration.

    No certificate fetch, OAuth flow, session issuance or privilege changes.
    The role is the existing restricted pilot role, never the private owner.
    """
    from psycopg.conninfo import conninfo_to_dict
    from nexus_adaptacao.google_service_scram_pg import connect_service
    from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
    from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
    from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
    if env is not application._env:raise PermissionError('Same actual host configuration required')
    dsn=env['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
    if conninfo_to_dict(dsn).get('user')!='nexus_pilot_runtime_v1':raise PermissionError('Existing restricted identity required')
    rows=json.loads(env['NEXUS_GOOGLE_BINDINGS_JSON'])
    if type(rows) is not list or len(rows)!=1 or type(rows[0]) is not list or len(rows[0])!=4:raise PermissionError('Exact single existing binding required')
    keys=('operator_id','clinic_id','calendar_id','expected_google_account')
    fingerprint=application._snapshot()[1]
    def connect_readonly():
        if application._snapshot()[1]!=fingerprint:raise PermissionError('Session custody configuration changed')
        return connect_service(dsn,sslmode='require',connect_timeout=2,autocommit=False,
            options='-c default_transaction_read_only=on -c statement_timeout=2000 -c lock_timeout=1000')
    deps=build_storage_dependencies(env,connect=connect_readonly,dsn=dsn)
    sessions=PostgresOperatorLoginStore(connect_readonly,deps.cipher,index_key=deps.index_key)
    resolver=GoogleOAuthOperatorSessionResolver(origin=env['NEXUS_GOOGLE_ORIGIN'],load_session_by_digest=sessions.load_session_by_digest,clock=deps.clock)
    return HostObservationApplication(application=application,session_store=sessions,resolver=resolver,
        service_id=env['RENDER_SERVICE_ID'],expected_binding=dict(zip(keys,rows[0])),source_root=source_root,clock=deps.clock)

class HostObservationApplication:
    def __init__(self,*,application,session_store,resolver,service_id,expected_binding,source_root,clock=None):
        from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
        if type(application) is not OperatorSupervisorApplication or type(session_store) is not PostgresOperatorLoginStore or type(resolver) is not GoogleOAuthOperatorSessionResolver:raise PermissionError('Existing concrete host/session custody required')
        if getattr(resolver._load,'__self__',None) is not session_store or getattr(resolver._load,'__func__',None) is not PostgresOperatorLoginStore.load_session_by_digest:raise PermissionError('Existing readonly session loader required')
        if set(expected_binding)!= {'operator_id','clinic_id','calendar_id','expected_google_account'} or any(type(v) is not str or not v for v in expected_binding.values()):raise PermissionError('Exact existing principal binding required')
        from verify_runtime62 import verify,BASE
        verify(source_root)
        loaded=Path(inspect.getfile(OperatorSupervisorApplication)).resolve()
        expected=Path(source_root).resolve()/'nexus_integrado/nexus_adaptacao/operator_supervisor_wsgi.py'
        if loaded!=expected:raise PermissionError('Loaded runtime differs from verified source')
        if not service_id.startswith('srv-') or application._env.get('RENDER_SERVICE_ID')!=service_id:raise PermissionError('Deployment identity required')
        code_sha=BASE
        self.app=application;self.resolve=resolver;self.service=service_id;self.binding=dict(expected_binding);self.code=code_sha
        self.clock=clock or (lambda:datetime.now(timezone.utc))
    def initialize_worker(self,worker):return self.app.initialize_worker(worker)
    def close(self):return self.app.close()
    def observe(self,environ):
        from nexus_adaptacao.google_oauth_backend_http import OperatorContext
        if environ.get('REQUEST_METHOD')!='GET' or environ.get('QUERY_STRING',''):raise PermissionError('Readonly exact path required')
        # Authentication occurs before host locks; no owner credentials are used.
        context=self.resolve(environ)
        if type(context) is not OperatorContext or any(getattr(context,k)!=v for k,v in self.binding.items()):raise PermissionError('Foreign operator')
        a=self.app
        with a._lock:
            if a._env.get('RENDER_SERVICE_ID')!=self.service:raise PermissionError('Service identity changed')
            cfg=getattr(a._worker,'cfg',None)
            if a._pid!=os.getpid() or a._closed or getattr(cfg,'workers',None)!=1 or getattr(cfg,'threads',None)!=2 or getattr(cfg,'preload_app',False):raise PermissionError('Live single-worker identity required')
            env,fingerprint=a._snapshot()
            control=a._control
            if control is not None:
                # Never report stale control as current after a config change.
                if a._fingerprint!=fingerprint:raise PermissionError('Configuration transition')
                with control._lock:
                    if control._pid!=os.getpid() or control._closed or not control._worker_ready:raise PermissionError('Control lifecycle ambiguous')
                    running=control._host is not None or control._starting
            else:running=False
            flags={}
            for key,name in [('NEXUS_OPERATOR_SUPERVISOR_ENABLED','supervisor_enabled'),('NEXUS_OPERATOR_PILOT_REFRESH_ENABLED','refresh_enabled'),('NEXUS_OPERATOR_PILOT_CANCEL_ENABLED','cancel_enabled'),('NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED','reschedule_enabled')]:
                value=env.get(key)
                if value not in (None,'','0','1'):raise PermissionError('Unknown gate value')
                flags[name]=value=='1'
            now=self.clock()
            if now>=context.expires_at:raise PermissionError('Session expired during inspection')
            run=env.get('NEXUS_OPERATOR_PILOT_RUN_ID')
            gate=getattr(a,'_admission',None)
            if gate is not None and gate.run_id!=run:raise PermissionError('Admission context changed')
            return dict(protocol_version=1,service_id=self.service,code_sha=self.code,
                supervisor_running=running,run_id=run,admission_configured=flags['refresh_enabled'],
                admission_enabled=gate is not None,observed_at=now.isoformat(),**flags)
    def __call__(self,environ,start_response):
        if environ.get('PATH_INFO')!=PATH:return self.app(environ,start_response)
        try:result=self.observe(environ);status='200 OK'
        except Exception:result={'error':'operator_observation_unavailable'};status='403 Forbidden'
        body=json.dumps(result,separators=(',',':')).encode()
        start_response(status,[('Content-Type','application/json'),('Content-Length',str(len(body))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff')])
        return [body]
