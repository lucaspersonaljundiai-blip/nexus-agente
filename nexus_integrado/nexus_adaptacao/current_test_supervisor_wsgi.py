"""Explicit current TEST supervisor using the already registered login origin.

Import is inert. Gunicorn initializes one worker after fork; only the existing
restricted password is used, with exact internal host/database/role. Every Meta
request, including direct target requests, is signed and recipient restricted.
No token refresh, grants, schema, approval, START or network call on startup.
"""
import io
import logging
import os
import re
from urllib.parse import quote
from .operator_supervisor_wsgi import OperatorSupervisorApplication
from .test_signed_webhook_relay import PATH,MAX_BODY,inspect_solo_body
from .meta_webhook_application import _answer

ENABLE='NEXUS_CURRENT_TEST_SUPERVISOR_ENABLED'
SERVICE='srv-dbqgsqgn74is73c5hn40'
ORIGIN='https://nexus-agenda-login-teste.onrender.com'
HOST='dpg-dbqggalbedkc73dhkn30-a'
DATABASE='nexus_whatsapp_inbox_teste'
ROLE='nexus_pilot_runtime_v1'
REQUIRED={ENABLE:'1','NEXUS_OPERATOR_SUPERVISOR_ENABLED':'1',
    'NEXUS_OPERATOR_SUPERVISOR_SERVICE_ID':'consulta-piloto',
    'NEXUS_OPERATOR_PILOT_PROFILE':'twenty-four-hour-v1',
    'NEXUS_OPERATOR_RUN_PROFILE':'five-minute-v1',
    'NEXUS_OPERATOR_PILOT_REFRESH_ENABLED':'1',
    'NEXUS_OPERATOR_PILOT_CANCEL_ENABLED':'1',
    'NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED':'1',
    'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_FAMILY_PILOT_ENABLED':'1',
    'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1',
    'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_GOOGLE_ORIGIN':ORIGIN}


def prepared_environment(env):
    if (env.get('RENDER_SERVICE_ID')!=SERVICE
        or env.get('NEXUS_OPERATOR_RUN_PROFILE') not in ('five-minute-v1','ten-minute-v1')
        or any(env.get(k)!=v for k,v in REQUIRED.items() if k!='NEXUS_OPERATOR_RUN_PROFILE')):
        raise PermissionError('Exact current TEST supervisor configuration required')
    if (env.get('NEXUS_GOOGLE_ENROLLMENT_HOST')!=HOST or
        env.get('NEXUS_GOOGLE_READ_REFRESH_ENABLED') not in (None,'','0') or
        env.get('NEXUS_FAMILY_CONSENT_ONLY_ENABLED') not in (None,'','0') or
        env.get('NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN') or
        any(k.startswith('PILOT_') for k in env)):
        raise PermissionError('Restricted service custody required')
    password=env.get('NEXUS_GOOGLE_ENROLLMENT_PASSWORD')
    if type(password) is not str or not 32<=len(password)<=256 or any(not 33<=ord(c)<=126 for c in password):
        raise PermissionError('Existing restricted credential required')
    if not re.fullmatch('[0-9]{10,15}',env.get('NEXUS_SOLO_TEST_RECIPIENT','')):
        raise PermissionError('Explicit single test recipient required')
    if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',env.get('NEXUS_OPERATOR_PILOT_RUN_ID','')):
        raise PermissionError('Explicit finite run required')
    dsn='postgresql://'+ROLE+':'+quote(password,safe='')+'@'+HOST+'/'+DATABASE+'?sslmode=require&require_auth=scram-sha-256'
    for key in ('NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN','NEXUS_META_POSTGRES_DSN'):
        if env.get(key) not in (None,'',dsn):raise PermissionError('Conflicting runtime database configuration')
    result=dict(env)
    result['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']=dsn
    result['NEXUS_META_POSTGRES_DSN']=dsn
    return result


class CurrentTestSupervisor:
    def __init__(self,env):self._env=env;self._inner=None
    def __repr__(self):return 'CurrentTestSupervisor(<protected>)'
    def initialize_worker(self,worker):
        if self._inner is not None:raise PermissionError('Worker already initialized')
        configured=prepared_environment(self._env)
        # Meta's established adapters read these existing process settings.
        # Only the two constructed restricted DSNs are installed; no owner DSN.
        for key in ('NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN','NEXUS_META_POSTGRES_DSN'):
            self._env[key]=configured[key]
        inner=OperatorSupervisorApplication(self._env)
        try:inner.initialize_worker(worker)
        except PermissionError:
            cfg=getattr(worker,'cfg',None)
            logging.getLogger('nexus.current.test').warning(
                'NEXUS_CURRENT_TEST_WORKER_REFUSED same_process=%s open=%s workers_one=%s threads_two=%s no_preload=%s',
                os.getpid()==inner._pid,not inner._closed,getattr(cfg,'workers',None)==1,
                getattr(cfg,'threads',None)==2,getattr(cfg,'preload_app',False) is False)
            raise
        self._inner=inner
    def close(self):
        if self._inner is not None:self._inner.close()
    def __call__(self,environ,start_response):
        if self._inner is None:return _answer(start_response,'503 Service Unavailable',b'supervisor_unavailable')
        if environ.get('PATH_INFO')==PATH and environ.get('REQUEST_METHOD')=='POST':
            try:
                if environ.get('QUERY_STRING','') or environ.get('HTTP_TRANSFER_ENCODING'):raise PermissionError()
                if environ.get('CONTENT_TYPE','').lower().strip() not in ('application/json','application/json; charset=utf-8'):raise PermissionError()
                length=environ.get('CONTENT_LENGTH','')
                if type(length) is not str or not re.fullmatch('[0-9]{1,8}',length):raise PermissionError()
                size=int(length)
                if not 0<size<=MAX_BODY:raise PermissionError()
                raw=environ['wsgi.input'].read(size)
                if type(raw) is not bytes or len(raw)!=size:raise PermissionError()
                inspect_solo_body(raw,environ.get('HTTP_X_HUB_SIGNATURE_256',''),self._env)
                environ=dict(environ,**{'wsgi.input':io.BytesIO(raw)})
            except Exception:return _answer(start_response,'403 Forbidden',b'forbidden')
        return self._inner(environ,start_response)


application=CurrentTestSupervisor(os.environ)
