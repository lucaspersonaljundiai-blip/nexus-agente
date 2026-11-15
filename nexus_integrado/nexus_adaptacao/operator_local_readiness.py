"""Authenticated, default-off, read-only diagnostics; never starts a host.

Only the existing current TEST target is accepted. Calendar/Meta transports
are forbidden and every composed repository connection is READ ONLY. The
result is local dependency readiness, not permission or an E2E success claim.
"""
from contextlib import closing
from copy import copy
import logging
from urllib.parse import urlsplit
from .google_write_enrollment_http import _reply

PAGE='/operator/pilot/readiness'
ENABLE='NEXUS_OPERATOR_LOCAL_READINESS_ENABLED'


def application(environ,start_response,*,runtime,env):
    if env.get(ENABLE)!='1':return _reply(start_response,'404 Not Found',{'error':'not_found'})
    origin='https://nexus-agenda-login-teste.onrender.com'
    if (env.get('RENDER_SERVICE_ID')!='srv-dbqgsqgn74is73c5hn40'
        or env.get('NEXUS_GOOGLE_ORIGIN')!=origin
        or environ.get('wsgi.url_scheme')!='https'
        or environ.get('HTTP_HOST')!=urlsplit(origin).netloc
        or environ.get('QUERY_STRING','')):
        return _reply(start_response,'403 Forbidden',{'error':'operator_required'})
    if environ.get('REQUEST_METHOD')!='GET':return _reply(start_response,'405 Method Not Allowed',{'error':'method_not_allowed'})
    host=None;stage='operator_session'
    try:
        from .google_oauth_backend_http import OperatorContext,VerifiedAccountBinding
        from .google_oauth_pg_storage import _binding
        from .google_host_read_reader import build_host_reader
        from .google_write_policy_pg import PostgresWritePolicyRepository
        from .google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from .pilot_refresh_fence_pg import PostgresPilotRefreshFence
        from .operator_pilot_scope_pg import ScopedOperatorHostBuilder
        from .operator_supervisor_control import OperatorSupervisorControl
        original=runtime.backend(environ)
        context=original.resolve_operator(environ)
        if type(context) is not OperatorContext:return _reply(start_response,'403 Forbidden',{'error':'operator_required'})
        def connect():
            con=original.vault._connect()
            try:
                if con.autocommit is not False:raise PermissionError()
                con.execute('SET TRANSACTION READ ONLY')
                row=con.execute("SELECT current_user='nexus_pilot_runtime_v1' AND session_user=current_user AND current_database()='nexus_whatsapp_inbox_teste' AND current_setting('transaction_read_only')='on'").fetchone()
                if row!=(True,):raise PermissionError()
                return con
            except BaseException:
                con.close();raise
        def forbidden(*args,**kwargs):raise PermissionError('Diagnostic transport forbidden')
        oauth=copy(original);oauth.vault=copy(original.vault);oauth.vault._connect=connect
        # The live READ authority requires one shared connection/key custody
        # across vault, policy and session store. Clone the resolver's storage
        # onto that same READ ONLY connection; never weaken the identity check.
        from .google_operator_login_pg import PostgresOperatorLoginStore
        sessions=PostgresOperatorLoginStore(connect,oauth.vault._cipher,index_key=oauth.vault._index_key)
        oauth.resolve_operator=copy(original.resolve_operator)
        oauth.resolve_operator._load=sessions.load_session_by_digest
        group=_binding(VerifiedAccountBinding(context.clinic_id,context.calendar_id,context.expected_google_account),oauth.vault._index_key)
        stage='quiet_expired_window'
        with connect() as con,closing(con.cursor()) as cur:
            cur.execute('''SELECT f.authority_until<=clock_timestamp(),w.closes_at<=clock_timestamp(),
                (f.refresh_ready_until IS NULL OR f.refresh_ready_until<=clock_timestamp()),
                NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations o WHERE o.group_id=f.group_id)
                FROM nexus_pilot_refresh_v1.fences f JOIN public.nexus_family_pilot_window w
                ON (w.clinic_id,w.active_run_id)=(f.clinic_id,f.run_id)
                WHERE f.group_id=%s AND f.clinic_id=%s AND f.run_id=%s AND f.state IN ('RUNNING','CLOSED')''',
                (group,context.clinic_id,env.get('NEXUS_OPERATOR_PILOT_RUN_ID')))
            if cur.fetchone()!=(True,True,True,True):raise PermissionError()
        stage='protected_host_inputs'
        reader=build_host_reader(oauth=oauth,page_loader=forbidden,enabled=True)
        gate=PostgresPilotRefreshFence(connect=connect,group_id=group,clinic_id=context.clinic_id,
            run_id=env['NEXUS_OPERATOR_PILOT_RUN_ID'],principal='nexus_pilot_runtime_v1',enabled=True)
        policies=PostgresWritePolicyRepository(connect,oauth.vault._cipher,index_key=oauth.vault._index_key,clock=oauth.clock)
        vault=PostgresWriteCredentialVault(connect,oauth.vault._cipher,index_key=oauth.vault._index_key,clock=oauth.clock)
        builder=ScopedOperatorHostBuilder(runtime=runtime,reader=reader,connect=connect,cipher=oauth.vault._cipher,
            index_key=oauth.vault._index_key,clock=oauth.clock,service_id='consulta-piloto',policies=policies,vault=vault,
            transport_factory=forbidden,capacity=1,enabled=True,admission=gate,cancel_enabled=True,reschedule_enabled=True,duration_seconds=300)
        host=builder(environ,context)
        candidate=host._worker._composition._adapter._candidate
        for operation in ('create','cancel','reschedule'):
            stage=operation+'_local_readiness'
            candidate.check_ready(operation=operation,require_execution=False)
        if original.resolve_operator(environ)!=context:raise PermissionError()
        return _reply(start_response,'200 OK','<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Prontidão NEXUS</title><h1>Prontidão local validada</h1><p>Sessão, configuração, READ e permissões de agendar, remarcar e cancelar verificadas. Ainda exige nova janela privada e partida confirmada. Nenhum evento, mensagem ou atendimento foi iniciado.</p></html>','text/html; charset=utf-8')
    except Exception:
        logging.getLogger('nexus.operator.readiness').warning('NEXUS_LOCAL_READINESS_REFUSED stage=%s',stage)
        return _reply(start_response,'503 Service Unavailable',{'error':'local_readiness_unavailable','stage':stage})
    finally:
        if host is not None:
            host.stop(timeout=0)
            OperatorSupervisorControl._clear_references(host)
