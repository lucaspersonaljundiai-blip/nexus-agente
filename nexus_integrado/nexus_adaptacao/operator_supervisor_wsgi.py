"""Opt-in executable composition for the short-lived operator supervisor.

Import is pure: no DB, certificates, provider calls, threads or credential
provisioning. This does not change the deployed Render command. A separately
approved deployment may use gunicorn_meta_lab_conf.py, one worker, two threads,
without preload, and nexus_adaptacao.operator_supervisor_wsgi:application.

Uses ONLY the existing explicit enrollment runtime DSN, never Meta/admin DSNs.
The expected role name is not proof of ACLs: SCRAM identity checks and protected
repositories remain mandatory; schemas, policies and privileges are external.
"""
import base64
import html
import hashlib
import json
import logging
import os
from threading import RLock
from .google_integration_runtime import (GoogleIntegrationRuntime, build_runtime,
    bounded_flow, fetch_google_certificates, pilot_session_seconds)
from .google_operator_ceremony import _reply
from .operator_supervisor_control import OperatorSupervisorControl

DSN_SETTING = 'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
ENABLE_SETTING = 'NEXUS_OPERATOR_SUPERVISOR_ENABLED'
SERVICE_SETTING = 'NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID'
CAPACITY_SETTING = 'NEXUS_OPERATOR_SUPERVISOR_CAPACITY'
REFRESH_SETTING = 'NEXUS_OPERATOR_PILOT_REFRESH_ENABLED'
RUN_SETTING = 'NEXUS_OPERATOR_PILOT_RUN_ID'
CANCEL_SETTING = 'NEXUS_OPERATOR_PILOT_CANCEL_ENABLED'
RESCHEDULE_SETTING = 'NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED'

PAGE = '/operator/pilot/supervisor'
_SCRIPT = """document.querySelectorAll('button[data-action]').forEach(function(button) {
button.addEventListener('click', async function() {
 document.querySelectorAll('button').forEach(b => b.disabled = true);
 try {
  const response = await fetch('/operator/pilot/supervisor/' + button.dataset.action,
   {method:'POST', credentials:'same-origin', headers:{'X-CSRF-Token':
    document.querySelector('meta[name="csrf-token"]').content}});
  document.getElementById('status').textContent = response.ok ?
   (button.dataset.action === 'start' ? 'Supervisor iniciado.' : 'Supervisor parado; verifique pendências antes de reiniciar.') :
   'Indisponível. Verifique sessão e autorizações existentes.';
 } catch (_) { document.getElementById('status').textContent = 'Resultado incerto; verifique antes de repetir.'; }
 document.querySelectorAll('button').forEach(b => b.disabled = false);
});
});
document.getElementById('readiness-check').addEventListener('click',async function(){
 const button=this,out=document.getElementById('status');button.disabled=true;
 try{
  const response=await fetch('/operator/pilot/supervisor/readiness',{
   method:'GET',credentials:'same-origin',cache:'no-store',redirect:'error'});
  if(!response.ok)throw Error();
  const result=await response.json();
  const messages={
   session_unavailable:'Sessão não disponível; solicite revisão privada.',
   reply_privileges_unavailable:'Permissões restritas do banco ainda não confirmadas.',
   calendar_read_authorization_unavailable:'Autorização de leitura da Agenda ainda não confirmada.',
   pilot_window_unavailable:'Janela do piloto ainda não está pronta.',
   fence_requires_private_reconciliation:'Controle de execução exige reconciliação privada.',
   preliminary_checks_passed:'Verificações iniciais passaram. Isso não autoriza iniciar o supervisor.'
  };
  out.textContent=messages[result.gate]||'Verificação inconclusiva; solicite revisão privada.';
 }catch(e){out.textContent='Verificação indisponível; nenhuma ativação foi realizada.';}
 finally{button.disabled=false;}
});
"""


def _page(control, environ, start_response):
    from urllib.parse import urlsplit
    from .google_oauth_backend_http import OperatorContext
    try:
        if (environ.get('REQUEST_METHOD') != 'GET' or environ.get('QUERY_STRING', '') or
                environ.get('wsgi.url_scheme') != 'https' or
                environ.get('HTTP_HOST') != urlsplit(control._origin).netloc):
            raise PermissionError()
        context = control._resolver(environ)
        if type(context) is not OperatorContext: raise PermissionError()
        control._narrow(environ)
        csrf = html.escape(context.csrf_token, quote=True)
    except Exception:
        return _reply(start_response, '403 Forbidden', {'error':'operator_required'})
    body = ('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
        '<meta name="csrf-token" content="' + csrf + '">'
        '<title>Supervisor NEXUS</title><h1>Supervisor temporário</h1>'
        '<p>Usa somente a sessão atual e autorizações já existentes. Não concede acesso à agenda.</p>'
        '<button data-action="start">Iniciar</button> <button data-action="stop">Parar</button> '
        '<button id="readiness-check">Verificar preparação</button>'
        '<p id="status" role="status">Nenhuma ação solicitada nesta página.</p><script>' + _SCRIPT + '</script></html>').encode()
    digest = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    start_response('200 OK', [('Content-Type','text/html; charset=utf-8'),
        ('Content-Length',str(len(body))), ('Cache-Control','no-store'),
        ('Referrer-Policy','no-referrer'), ('X-Content-Type-Options','nosniff'),
        ('Content-Security-Policy', "default-src 'none'; script-src 'sha256-" + digest +
         "'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")])
    return [body]



READINESS = PAGE + '/readiness'


def _readiness(control, environ, start_response):
    """Read-only triage for an already authorized operator, never an activation."""
    from urllib.parse import urlsplit
    from .google_oauth_backend_http import OperatorContext
    from .operator_pilot_scope_pg import ScopedOperatorHostBuilder
    try:
        if (environ.get('REQUEST_METHOD') != 'GET'
                or environ.get('QUERY_STRING', '')
                or environ.get('wsgi.url_scheme') != 'https'
                or environ.get('HTTP_HOST') != urlsplit(control._origin).netloc):
            raise PermissionError()
        context=control._resolver(environ)
        if type(context) is not OperatorContext:
            raise PermissionError()
        control._narrow(environ)
    except Exception:
        return _reply(start_response,'403 Forbidden',{'error':'operator_required'})
    try:
        builder=control._builder
        if type(builder) is not ScopedOperatorHostBuilder:
            raise ValueError()
        gate=builder.readiness(control._narrow(environ),context)
        if gate not in (
            'session_unavailable','reply_privileges_unavailable',
            'calendar_read_authorization_unavailable','pilot_window_unavailable',
            'fence_requires_private_reconciliation','preliminary_checks_passed'):
            raise ValueError()
    except Exception:
        gate='readiness_unavailable'
    # Even a preliminary pass cannot assert that START is safe or guaranteed.
    return _reply(start_response,'200 OK',{
        'readiness_checked': True, 'supervisor_started': False,
        'start_authorized': False, 'gate': gate})


class OperatorSupervisorApplication:
    """Lazy, process-local owner. No session/token input is accepted at build."""
    def __init__(self, env, *, cert_fetch=fetch_google_certificates,
                 flow_factory=bounded_flow, connect=None, page_loader=None,
                 transport_factory=None):
        # Injection is trusted host/test construction only, never HTTP input.
        self._env = env
        self._cert_fetch, self._flow = cert_fetch, flow_factory
        self._connect, self._page, self._transport = connect, page_loader, transport_factory
        self._pid = os.getpid()
        self._lock = RLock()
        self._worker = None
        self._closed = False
        self._control = None
        self._admission = None
        self._fingerprint = None

    def __repr__(self): return 'OperatorSupervisorApplication(<protected>)'

    def initialize_worker(self, worker):
        cfg = getattr(worker, 'cfg', None)
        if (os.getpid() != self._pid or self._closed or
                getattr(cfg, 'workers', None) != 1 or getattr(cfg, 'threads', None) != 2 or
                getattr(cfg, 'preload_app', False) is not False):
            raise PermissionError('Single non-preloaded supervised worker required')
        self._worker = worker

    def _snapshot(self):
        # Include every application setting: provider flags and binding/key/DSN
        # changes invalidate old capabilities, including background DB/HTTP use.
        values = {k: v for k, v in self._env.items() if k.startswith('NEXUS_')}
        return values, hashlib.sha256(json.dumps(values, sort_keys=True,
            separators=(',', ':')).encode()).digest()

    def _discard(self):
        control, self._control = self._control, None
        self._fingerprint = None
        self._admission = None
        if control is not None: control.close()

    def close(self):
        with self._lock:
            self._closed = True
            self._discard()

    def _compose(self, environ, env, fingerprint):
        from psycopg.conninfo import conninfo_to_dict
        from .google_service_scram_pg import connect_service
        from .google_host_read_reader import build_host_reader
        from .google_readonly import _http_get_json
        from .google_calendar_http_transport import GoogleCalendarHttpTransport
        from .google_write_policy_pg import PostgresWritePolicyRepository
        from .google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from .operator_pilot_scope_pg import ScopedOperatorHostBuilder
        dsn = env.get(DSN_SETTING)
        if (type(dsn) is not str or not dsn.startswith(('postgresql://', 'postgres://')) or
                conninfo_to_dict(dsn).get('user') != 'nexus_pilot_runtime_v1'):
            raise ValueError('Explicit restricted runtime DSN required')
        service = env[SERVICE_SETTING]
        capacity = int(env.get(CAPACITY_SETTING, '32'))
        # Never expose legacy/admin connection configuration to child runtimes.
        runtime_env = {k: v for k, v in env.items() if k not in
            ('NEXUS_META_POSTGRES_DSN', 'NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN',
             'NEXUS_GOOGLE_ENROLLMENT_ENABLED', 'NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN')}
        def guard():
            if (self._closed or os.getpid() != self._pid or
                    self._snapshot()[1] != fingerprint):
                raise PermissionError('Supervisor configuration changed')
        def connect():
            guard()
            if self._connect is not None: return self._connect()
            return connect_service(dsn, sslmode='require', connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000', autocommit=False)
        def cert_fetch(now):
            guard()
            return self._cert_fetch(now)
        def flow_factory(*args, **kwargs):
            guard()
            return self._flow(*args, **kwargs)
        def builder(config, **kwargs):
            guard()
            return build_runtime(config, connect=connect, flow_factory=flow_factory, **kwargs)
        def page_loader(*args, **kwargs):
            guard()
            return (self._page or _http_get_json)(*args, **kwargs)
        def transport_factory(grant):
            guard()
            transport = (self._transport(grant) if self._transport is not None else
                         GoogleCalendarHttpTransport(grant, enabled=True))
            def send(request):
                guard()
                return transport(request)
            return send
        def config_approval_factory():
            guard()
            from .google_service_config_approval_ui import build_service_config_approval_application
            approval_env = {key: env.get(key) for key in (
                'NEXUS_SERVICE_CONFIG_APPROVAL_ENABLED','NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN',
                'NEXUS_SERVICE_CONFIG_PROPOSAL_JSON','NEXUS_SERVICE_CONFIG_EXPECTED_CURRENT_REVISION',
                'NEXUS_GOOGLE_ORIGIN','NEXUS_GOOGLE_BINDINGS_JSON',
                'NEXUS_GOOGLE_ENCRYPTION_KEY_B64','NEXUS_GOOGLE_INDEX_KEY_B64')}
            return build_service_config_approval_application(approval_env, guard=guard)
        runtime = GoogleIntegrationRuntime(runtime_env, cert_fetch=cert_fetch,
            builder=builder, dsn_setting=DSN_SETTING, write_connect=connect,
            config_approval_factory=config_approval_factory,
            read_reader_factory=lambda oauth: build_host_reader(oauth=oauth,
                page_loader=page_loader, enabled=True))
        oauth = runtime.backend(environ)
        reader = build_host_reader(oauth=oauth, page_loader=page_loader, enabled=True)
        custody = oauth.vault
        policies = PostgresWritePolicyRepository(custody._connect, custody._cipher,
            index_key=custody._index_key, clock=oauth.clock)
        vault = PostgresWriteCredentialVault(custody._connect, custody._cipher,
            index_key=custody._index_key, clock=oauth.clock)
        admission=None
        refresh=env.get(REFRESH_SETTING)
        if refresh not in (None,'','0','1'):raise ValueError('Invalid refresh profile')
        if refresh=='1':
            if pilot_session_seconds(runtime_env)!=8100:raise ValueError('Finite pilot profile required')
            rows=json.loads(runtime_env['NEXUS_GOOGLE_BINDINGS_JSON'])
            if len(rows)!=1:raise ValueError('Single audited shared credential group required')
            operator,clinic,calendar,subject=rows[0]
            from .google_oauth_backend_http import VerifiedAccountBinding
            from .google_oauth_pg_storage import _binding
            from .pilot_refresh_fence_pg import PostgresPilotRefreshFence
            admission=PostgresPilotRefreshFence(connect=connect,
                group_id=_binding(VerifiedAccountBinding(clinic,calendar,subject),custody._index_key),
                clinic_id=clinic,run_id=env[RUN_SETTING],principal='nexus_pilot_runtime_v1',enabled=True)
        change_flags=[]
        for setting in (CANCEL_SETTING,RESCHEDULE_SETTING):
            value=env.get(setting)
            if value not in (None,'','0','1'):raise ValueError('Invalid change profile')
            change_flags.append(value=='1')
        if any(change_flags) and admission is None:raise ValueError('Changes require finite shared custody')
        self._admission=admission
        host_builder = ScopedOperatorHostBuilder(runtime=runtime, reader=reader,
            connect=custody._connect, cipher=custody._cipher, index_key=custody._index_key,
            clock=oauth.clock, service_id=service, policies=policies, vault=vault,
            transport_factory=transport_factory, capacity=capacity, enabled=True, admission=admission,
            cancel_enabled=change_flags[0],reschedule_enabled=change_flags[1])
        control = OperatorSupervisorControl(runtime=runtime, resolver=oauth.resolve_operator,
            origin=runtime_env['NEXUS_GOOGLE_ORIGIN'], clock=oauth.clock,
            host_builder=host_builder, enabled=True,
            two_hour_profile=pilot_session_seconds(runtime_env) is not None, admission=admission)
        guard()
        control.initialize_worker(self._worker)
        return control

    def __call__(self, environ, start_response):
        # Liveness only: never fetch certificates, connect or imply readiness.
        if environ.get('PATH_INFO') == '/healthz':
            if environ.get('REQUEST_METHOD') != 'GET':
                return _reply(start_response, '405 Method Not Allowed',
                              {'error':'method_not_allowed'})
            return _reply(start_response, '200 OK',
                          {'alive':True, 'production_ready':False})
        try:
            with self._lock:
                if self._closed or self._worker is None or os.getpid() != self._pid:
                    raise PermissionError()
                env, fingerprint = self._snapshot()
                # Explicit mutually-exclusive consent intake: no supervisor/OAuth composition.
                from .family_consent_only import ENABLE as CONSENT_ONLY, application as consent_only
                if env.get(CONSENT_ONLY) not in (None, '', '0'):
                    if self._control is not None or self._admission is not None:
                        raise PermissionError()
                    return consent_only(environ, start_response, env)
                if fingerprint != self._fingerprint: self._discard()
                if env.get(ENABLE_SETTING) != '1': raise PermissionError()
                if self._control is None:
                    try:
                        self._control = self._compose(environ, env, fingerprint)
                    except Exception:
                        # Classify only composition, not guards or host dispatch.
                        # No exception text/traceback, environment or request data.
                        logging.getLogger('nexus.operator.supervisor').warning(
                            'NEXUS_SUPERVISOR_UNAVAILABLE reason=composition_failed')
                        raise
                    self._fingerprint = fingerprint
                control = self._control
                admission = self._admission
            def dispatch(respond):
                if environ.get("PATH_INFO") == PAGE:
                    return _page(control,environ,respond)
                if environ.get("PATH_INFO") == READINESS:
                    return _readiness(control,environ,respond)
                return control(environ,respond)
            # This diagnostic performs only authenticated SELECT queries, not
            # credential/provider work. A stale fence may block START while the
            # operator still needs to identify prerequisites without ledger writes.
            if environ.get("PATH_INFO") == READINESS:
                return dispatch(start_response)
            if admission is None:return dispatch(start_response)
            def body():
                started=False;response=None;stage='admission_enter'
                def respond(status,headers,*args):
                    nonlocal started
                    started=True
                    return start_response(status,headers,*args)
                try:
                    # Holds admission across response iteration and any synchronous
                    # READ/WRITE/Meta, including READ UI and enrollment routes.
                    with admission.operation(kind='request'):
                        stage='admission_dispatch'
                        try:
                            response=dispatch(respond)
                            yield from response
                        finally:
                            if response is not None and callable(getattr(response,'close',None)):response.close()
                except Exception:
                    if started:raise
                    if environ.get('PATH_INFO') == '/operator/pilot/supervisor/start':
                        # No exception, state, request, token or identity in the log.
                        logging.getLogger('nexus.operator.supervisor').warning(
                            'NEXUS_SUPERVISOR_START_REJECT stage=%s',stage)
                    yield from _reply(start_response,'503 Service Unavailable',{'error':'pilot_fenced'})
            return body()
        except Exception:
            if environ.get('PATH_INFO') == '/operator/pilot/supervisor/start':
                logging.getLogger('nexus.operator.supervisor').warning(
                    'NEXUS_SUPERVISOR_START_REJECT stage=application_boundary')
            return _reply(start_response, '503 Service Unavailable',
                          {'error': 'supervisor_unavailable'})


application = OperatorSupervisorApplication(os.environ)

