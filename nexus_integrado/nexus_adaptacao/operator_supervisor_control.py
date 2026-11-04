"""Explicit same-process control for a previously authorized operator session.

No route is mounted by import and no authority is provisioned here. A trusted,
independently reviewed builder must supply the concrete SupervisedHost; absent
builder/configuration fails closed. Timers are created only after an authorized
start. SQLite/fake-provider tests do not establish production authorization.
"""
import hmac
import logging
import os
from contextlib import closing
from datetime import datetime, timedelta
from threading import Lock, Timer
from urllib.parse import urlsplit
from .family_current_read_authority_pg import _cookie_digest
from .family_supervised_host import SupervisedHost
from .google_integration_runtime import GoogleIntegrationRuntime
from .google_oauth_backend_http import OperatorContext
from .google_oauth_operator_session import COOKIE_NAME, GoogleOAuthOperatorSessionResolver
from .google_operator_ceremony import _reply

START='/operator/pilot/supervisor/start'
STOP='/operator/pilot/supervisor/stop'


class OperatorSupervisorControl:
    def __init__(self, *, runtime, resolver, origin, clock, host_builder=None, enabled=False, two_hour_profile=False, admission=None):
        parsed=urlsplit(origin) if type(origin) is str else None
        if (enabled is not True or type(runtime) is not GoogleIntegrationRuntime
                or type(resolver) is not GoogleOAuthOperatorSessionResolver
                or parsed is None or parsed.scheme!='https' or parsed.netloc!=resolver._host
                or parsed.path or parsed.query or parsed.fragment or parsed.username is not None
                or runtime.env.get('NEXUS_GOOGLE_ORIGIN')!=origin or not callable(clock)
                or type(two_hour_profile) is not bool
                or (two_hour_profile and not callable(getattr(host_builder,'two_hour_deadline',None)))
                or (host_builder is not None and not callable(host_builder))):
            raise ValueError('Explicit protected supervisor control required')
        self._runtime,self._resolver,self._origin,self._clock=runtime,resolver,origin,clock
        self._admission=admission
        self._two_hour_profile=two_hour_profile
        self._builder=host_builder;self._pid=os.getpid();self._lock=Lock()
        self._host=None;self._starting=False;self._closed=False;self._worker_ready=False;self._expiry=None;self._watch=None

    def __repr__(self):return 'OperatorSupervisorControl(<protected>)'

    def initialize_worker(self,worker):
        # A session accepted in one worker must also serve the webhook. Never
        # rely on a process-local reference across Gunicorn workers or preload.
        cfg=getattr(worker,'cfg',None)
        if (os.getpid()!=self._pid or getattr(cfg,'workers',None)!=1
                or getattr(cfg,'threads',None)!=2):
            raise PermissionError('Single supervised worker required')
        with self._lock:
            if self._closed:raise PermissionError('Single supervised worker required')
            self._worker_ready=True

    def _narrow(self,environ):
        _cookie_digest(environ)  # validate full cookie header before narrowing
        cookies=dict(part.strip(' ').split('=',1) for part in environ['HTTP_COOKIE'].split(';'))
        return {'wsgi.url_scheme':'https','HTTP_HOST':environ['HTTP_HOST'],
                'HTTP_COOKIE':COOKIE_NAME+'='+cookies[COOKIE_NAME]}

    def _retire(self,host):
        with self._lock:
            if self._host is not host:return False
            self._host=None;expiry,watch=self._expiry,self._watch;self._expiry=self._watch=None
        if expiry is not None:expiry.cancel()
        if watch is not None:watch.cancel()
        try:complete=host.stop(timeout=.1)
        except Exception:complete=False
        finally:
            # Drops our live reference, not a guarantee of physical erasure or
            # interruption of already running provider requests.
            self._clear_references(host)
        return complete

    @staticmethod
    def _clear_references(host):
        candidate=host._worker._composition._adapter._candidate
        candidate._snapshot._environ.clear()
        candidate._authority._context=None
        candidate._supervised_owner=None

    def _watch_session(self,host,context):
        try:
            snapshot=host._worker._composition._adapter._candidate._snapshot
            if self._resolver(snapshot._environ)!=context:raise ValueError()
            gate=self._admission
            def config_check():
                with host._worker._provider.connect() as conn,closing(conn.cursor()) as cur:
                    host._worker._provider._config(cur,context.clinic_id)
            if gate is None or gate.has_current_operation():
                # START already holds the request lease; never nest admissions.
                config_check()
            else:
                lease=gate.operation(kind='request')
                try:lease.__enter__()
                except Exception:
                    # No config/provider call occurred. A concurrent pause may
                    # safely defer this read-only watcher, not operation checks.
                    fence=gate.snapshot()
                    if fence['state'] not in ('DRAINING','DRAINED','REFRESHING'):
                        raise ValueError()
                    if fence['state']!='DRAINING' and fence['inflight']!=0:
                        raise ValueError()
                else:
                    try:config_check()
                    except BaseException as exc:
                        lease.__exit__(type(exc),exc,exc.__traceback__)
                        raise
                    else:lease.__exit__(None,None,None)
        except Exception:
            self._retire(host);return
        with self._lock:
            if self._host is not host or self._closed:return
            timer=Timer(5,self._watch_session,args=(host,context));timer.daemon=True;self._watch=timer
        try:timer.start()
        except Exception:self._retire(host)

    def close(self):
        if os.getpid()!=self._pid:return
        with self._lock:self._closed=True;self._worker_ready=False;host=self._host
        if host is not None:self._retire(host)

    def _authenticate(self,environ):
        if (environ.get('REQUEST_METHOD')!='POST' or environ.get('wsgi.url_scheme')!='https'
                or environ.get('HTTP_HOST')!=urlsplit(self._origin).netloc
                or environ.get('HTTP_ORIGIN')!=self._origin or environ.get('QUERY_STRING','')
                or environ.get('CONTENT_LENGTH','0') not in ('','0') or environ.get('HTTP_TRANSFER_ENCODING')):
            raise PermissionError()
        context=self._resolver(environ);token=environ.get('HTTP_X_CSRF_TOKEN')
        if (type(context) is not OperatorContext or type(token) is not str or len(token)>512
                or not hmac.compare_digest(token.encode('utf-8'),context.csrf_token.encode('utf-8'))):
            raise PermissionError()
        return context,self._narrow(environ)

    def _start(self,environ,context):
        with self._lock:
            if self._closed or self._host is not None or self._starting or self._builder is None:
                logging.getLogger('nexus.operator.supervisor').warning('NEXUS_SUPERVISOR_START_REJECT stage=precondition')
                raise ValueError()
            self._starting=True
        host=None
        stage='host_builder'
        try:
            host=self._builder(environ,context)
            stage='host_binding'
            if type(host) is not SupervisedHost or host._runtime is not self._runtime:raise ValueError()
            candidate=host._worker._composition._adapter._candidate
            if (candidate._authority._context!=context or candidate._authority._reader._resolve is not self._resolver
                    or _cookie_digest(candidate._snapshot._environ)!=_cookie_digest(environ)):
                raise ValueError()
            # Reject an invalid pilot window before starting any local consumer.
            # The deadline preflight reads policy/authority, without host.start().
            stage='window_preflight'
            deadline=(self._builder.two_hour_deadline(environ,context,host)
                      if self._two_hour_profile else context.expires_at)
            now=self._clock()
            if (type(now) is not datetime or now.tzinfo is None or context.expires_at.tzinfo is None
                    or now>=deadline or deadline>context.expires_at
                    or (self._two_hour_profile and now>=deadline-timedelta(seconds=7200))):raise ValueError()
            stage='host_start'
            host.start()
            stage='session_recheck'
            if self._resolver(environ)!=context:raise ValueError()
            # Startup can cross the deadline; do not publish an expired host.
            stage='post_start_window'
            now=self._clock()
            if (type(now) is not datetime or now.tzinfo is None or now>=deadline
                    or (self._two_hour_profile and now>=deadline-timedelta(seconds=7200))):raise ValueError()
            stage='host_publish'
            expiry=Timer((deadline-now).total_seconds(),self._retire,args=(host,));expiry.daemon=True
            with self._lock:
                if self._closed or self._host is not None:raise ValueError()
                self._host=host;self._expiry=expiry
            stage='expiry_timer'
            expiry.start()
            stage='session_watcher'
            self._watch_session(host,context)
            stage='activation_recheck'
            with self._lock:
                if self._host is not host:raise ValueError()
        except Exception:
            # Constant-category only; never record exception, request, cookie or context.
            logging.getLogger('nexus.operator.supervisor').warning(
                'NEXUS_SUPERVISOR_START_REJECT stage=%s', stage)
            if type(host) is SupervisedHost:
                self._retire(host)
                try:host.stop(timeout=.1)
                except Exception:pass
                self._clear_references(host)
            raise
        finally:
            with self._lock:self._starting=False

    def __call__(self,environ,start_response):
        if os.getpid()!=self._pid or self._closed or not self._worker_ready:
            return _reply(start_response,'503 Service Unavailable',{'error':'supervisor_unavailable'})
        path=environ.get('PATH_INFO')
        if path in (START,STOP):
            try:context,narrow=self._authenticate(environ)
            except Exception:return _reply(start_response,'403 Forbidden',{'error':'operator_required'})
            if path==START:
                try:self._start(narrow,context)
                except Exception:return _reply(start_response,'503 Service Unavailable',{'error':'supervisor_unavailable'})
                return _reply(start_response,'200 OK',{'supervisor_active':True})
            with self._lock:host=self._host
            if host is None:return _reply(start_response,'503 Service Unavailable',{'error':'supervisor_unavailable'})
            try:
                candidate=host._worker._composition._adapter._candidate
                if candidate._authority._context!=context or _cookie_digest(candidate._snapshot._environ)!=_cookie_digest(narrow):raise ValueError()
                complete=self._retire(host)
            except Exception:return _reply(start_response,'503 Service Unavailable',{'error':'supervisor_unavailable'})
            return _reply(start_response,'200 OK',{'supervisor_active':False,'shutdown_complete':complete})
        with self._lock:host=self._host
        if host is not None:return host(environ,start_response)
        if path=='/webhooks/whatsapp':
            # Fixed category only: never log request, session or exception data.
            logging.getLogger('nexus.operator.supervisor').warning(
                'NEXUS_SUPERVISOR_UNAVAILABLE reason=supervisor_not_started')
            return _reply(start_response,'503 Service Unavailable',{'error':'supervisor_unavailable'})
        if path=='/healthz':
            from .meta_webhook_application import application
            return application(environ,start_response)
        return self._runtime(environ,start_response)

