"""Default-off service configuration approval through real session/role.

Fixed server proposal only. No CREATE, supervisor START, grants or provider I/O.
The dedicated approver connection is never the ordinary runtime or owner DSN.
"""
from datetime import datetime, timedelta
from html import escape
from hashlib import sha256
import json
import logging
import secrets
from urllib.parse import urlsplit, parse_qsl, quote
import base64

from .google_approved_service_config_pg import GoogleApprovedServiceConfigStore, ServiceConfigContent, _content_data
from .google_approved_scheduling_content import ApprovedSchedulingContent, ApprovedCandidateContent
from .google_oauth_pg_storage import _unique_object
from .google_write_enrollment_http import _reply

PAGE='/operator/pilot/config'
CONFIG_APPROVAL_ROUTES={PAGE:'GET',PAGE+'/script':'GET',PAGE+'/session':'POST',PAGE+'/approve':'POST'}
DSN_SETTING='NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN'
PASSWORD_SETTING='NEXUS_SERVICE_CONFIG_APPROVER_PASSWORD'
ENABLE_SETTING='NEXUS_SERVICE_CONFIG_APPROVAL_ENABLED'
PROPOSAL_SETTING='NEXUS_SERVICE_CONFIG_PROPOSAL_JSON'
EXPECTED_REVISION_SETTING='NEXUS_SERVICE_CONFIG_EXPECTED_CURRENT_REVISION'
ROLE='nexus_pilot_config_approver_v1'
HOST='dpg-dbcp0h7avr4c73ctspb0-a'
DB='nexus_whatsapp_test_inbox'
TARGET_SETTING='NEXUS_SERVICE_CONFIG_APPROVAL_TARGET'
TARGETS={'legacy-test-v1':(HOST,DB),
         'current-test-v1':('dpg-dbqggalbedkc73dhkn30-a','nexus_whatsapp_inbox_teste')}
CALENDAR='8f76086ae1974753d6c94bf59ecabca654c39f3196b64e194dd9740afe7ceda1@group.calendar.google.com'
SCRIPT="""'use strict';
const button=document.getElementById('approve-config'),out=document.getElementById('config-result');
let attempted=false;
button.onclick=async()=>{
if(attempted)return;attempted=true;button.disabled=true;
try{
const s=await fetch('/operator/pilot/config/session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Config-UI':'1','X-Nexus-Config-Proposal':button.dataset.proposal},redirect:'error'});
if(!s.ok)throw Error();const proof=await s.json();
const r=await fetch('/operator/pilot/config/approve',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token,'X-Nexus-Config-Proposal':button.dataset.proposal},redirect:'error'});
if(!r.ok)throw Error();const result=await r.json();if(result.approval_acknowledged!==true)throw Error();
out.textContent='Configuração aprovada e relida. Nenhum evento foi criado e o piloto não foi iniciado.';
}catch(e){out.textContent='Aprovação indisponível ou resultado não confirmado. Não repita; solicite reconciliação privada.';}
};
"""


def proposal_content(raw,*,target='legacy-test-v1'):
    if target not in TARGETS:raise ValueError('Explicit supported test target required')
    data=json.loads(raw,object_pairs_hook=_unique_object)
    if type(data) is not dict:raise ValueError()
    if set(data)=={'effective_from','slot_start','valid_until'}:
        starts=[data['slot_start']]
    elif set(data)=={'effective_from','slot_starts','valid_until'}:
        starts=data['slot_starts']
        if type(starts) is not list or not 2<=len(starts)<=4:raise ValueError()
    else:raise ValueError()
    values=[data['effective_from'],data['valid_until'],*starts]
    if any(type(v) is not str or len(v)>64 for v in values):raise ValueError()
    times=[datetime.fromisoformat(v) for v in values]
    if any(t.tzinfo is None or t.utcoffset() is None for t in times):raise ValueError()
    first,last,*slots=times
    if any(not first<=slot<slot+timedelta(minutes=15)<=last for slot in slots):raise ValueError()
    if any(left+timedelta(minutes=15)>right for left,right in zip(slots,slots[1:])):raise ValueError()
    prefix='nexus-teste-20261029-' if target=='legacy-test-v1' else 'nexus-pilot-slot-'
    candidates=tuple(ApprovedCandidateContent(prefix+'%02d'%(i+1),
        slot,slot+timedelta(minutes=15),frozenset(),'available') for i,slot in enumerate(slots))
    rules=ApprovedSchedulingContent('teste-ficticio',frozenset(),0,True,False,
        frozenset({'teste-ficticio'}),frozenset({'consulta-piloto'}),True,first,last,candidates)
    content=ServiceConfigContent('consulta-piloto','profissional-piloto','unidade-piloto',15,0,0,
        'America/Sao_Paulo',first,last,rules)
    _content_data(content)
    return content


def expected_revision(env):
    """Absent is first-only; replacement is an exact server-configured CAS pin."""
    raw=env.get(EXPECTED_REVISION_SETTING)
    if raw is None:return None
    if (type(raw) is not str or not raw.isascii() or not raw.isdecimal()
        or not 1<=len(raw)<=19 or raw.startswith('0')):raise ValueError()
    value=int(raw)
    if not 1<=value<9223372036854775807:raise ValueError()
    return value


def configuration(env):
    target=env.get(TARGET_SETTING,'legacy-test-v1')
    if target not in TARGETS:raise ValueError('Explicit supported test target required')
    host,database=TARGETS[target]
    rows=json.loads(env['NEXUS_GOOGLE_BINDINGS_JSON'],object_pairs_hook=_unique_object)
    if (type(rows) is not list or len(rows)!=1 or type(rows[0]) is not list or len(rows[0])!=4
        or tuple(rows[0][:3])!=('nexus-piloto-admin','nexus-piloto',CALENDAR)
        or type(rows[0][3]) is not str or not rows[0][3].isascii() or not rows[0][3].isdigit()
        or not 1<=len(rows[0][3])<=250):raise ValueError()
    if PASSWORD_SETTING in env:
        # Provider-generated secret stays in the backend. The target, database
        # and dedicated role are fixed; never derive these from an owner DSN.
        if target!='current-test-v1' or DSN_SETTING in env:raise ValueError()
        password=env[PASSWORD_SETTING]
        if (type(password) is not str or len(password)!=44 or
            len(base64.b64decode(password,validate=True))!=32 or
            base64.b64encode(base64.b64decode(password,validate=True)).decode()!=password):raise ValueError()
        dsn='postgresql://'+ROLE+':'+quote(password,safe='')+'@'+host+'/'+database+'?sslmode=require'
    else:dsn=env[DSN_SETTING]
    parsed=urlsplit(dsn)
    if (parsed.scheme not in ('postgres','postgresql') or parsed.hostname!=host
        or parsed.port not in (None,5432) or parsed.path!='/'+database or parsed.username!=ROLE
        or parsed.fragment or (parsed.query and parse_qsl(parsed.query,keep_blank_values=True)!=[('sslmode','require')])):raise ValueError()
    origin=env['NEXUS_GOOGLE_ORIGIN'];url=urlsplit(origin)
    if (url.scheme!='https' or not url.hostname or url.username or url.password
        or url.port not in (None,443) or url.path or url.query or url.fragment
        or any(not 33<=ord(c)<=126 for c in origin) or '\\' in origin):raise ValueError()
    return dsn,origin,tuple(rows[0]),proposal_content(env[PROPOSAL_SETTING],target=target)


class ServiceConfigApprovalUI:
    def __init__(self,*,store,origin,binding,content,guard,enabled=False,expected_current_revision=None):
        if (type(store) is not GoogleApprovedServiceConfigStore or type(content) is not ServiceConfigContent
            or type(binding) is not tuple or len(binding)!=4 or not callable(guard)
            or (expected_current_revision is not None and
                (type(expected_current_revision) is not int or not 1<=expected_current_revision<9223372036854775807))
            or enabled is not True or store._enabled is not True
            or store._reader._resolve._host!=urlsplit(origin).netloc):raise ValueError()
        self._expected_current_revision=expected_current_revision
        proposal={'content':_content_data(content),'expected_current_revision':expected_current_revision}
        self._proposal_digest=sha256(json.dumps(proposal,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        self._store,self._origin,self._binding,self._content,self._guard=store,origin,binding,content,guard

    def __repr__(self):return 'ServiceConfigApprovalUI(<protected>, first_only=%s)' % (self._expected_current_revision is None)

    def _current(self,e):
        self._guard()
        c=self._content
        context,authority,_,_=self._store._authority(e,c.service_id,c.professional_id,c.unit_id)
        if ((context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)!=self._binding
            or self._store._clock()>=min(context.expires_at,authority.valid_until,c.valid_until)):raise ValueError()
        return context

    def __call__(self,e,start):
        prepared=[]
        def capture(status,headers):prepared.append((status,headers))
        try:
            body=self._handle(e,capture)
            if len(prepared)!=1:raise ValueError()
        except Exception as exc:
            sites=[]
            current=exc
            for _ in range(4):
                if current is None:break
                tb=current.__traceback__
                while tb is not None:
                    module=tb.tb_frame.f_globals.get('__name__','')
                    if module in (__name__,'nexus_adaptacao.google_approved_service_config_pg'):
                        sites.append((module.rsplit('.',1)[-1],tb.tb_frame.f_code.co_name,tb.tb_lineno))
                    tb=tb.tb_next
                current=current.__context__
            logging.getLogger(__name__).warning('CONFIG_APPROVAL_REFUSED sites=%s',sites)
            prepared=[]
            body=_reply(capture,'503 Service Unavailable',{'error':'configuration_approval_unavailable','reconciliation_required':True})
        start(*prepared[0]);return body

    def _handle(self,e,start):
        self._guard()
        path=e.get('PATH_INFO');method=e.get('REQUEST_METHOD')
        if path not in CONFIG_APPROVAL_ROUTES:return _reply(start,'404 Not Found',{'error':'not_found'})
        if method!=CONFIG_APPROVAL_ROUTES[path]:return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(self._origin).netloc
            or e.get('HTTP_ORIGIN') not in (None,self._origin) or e.get('QUERY_STRING','')
            or e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0')):
            return _reply(start,'400 Bad Request',{'error':'invalid_request'})
        if path==PAGE+'/script':return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if method=='POST' and e.get('HTTP_ORIGIN')!=self._origin:
            return _reply(start,'403 Forbidden',{'error':'origin_required'})
        if path==PAGE+'/session' and e.get('HTTP_X_NEXUS_CONFIG_UI')!='1':
            return _reply(start,'403 Forbidden',{'error':'configuration_request_rejected'})
        if method=='POST' and e.get('HTTP_X_NEXUS_CONFIG_PROPOSAL')!=self._proposal_digest:
            return _reply(start,'409 Conflict',{'error':'configuration_proposal_changed'})
        context=self._current(e)
        if path==PAGE:
            from zoneinfo import ZoneInfo
            zone=ZoneInfo('America/Sao_Paulo');c=self._content;slots=c.scheduling_rules.candidates
            detail='; '.join(("Serviço consulta-piloto; profissional-piloto / unidade-piloto",
                'Agenda NEXUS — Testes; '+str(len(slots))+' horário(s) fictício(s) de 15 minutos; buffers zero',
                *('Horário '+str(i+1)+': '+slot.start.astimezone(zone).isoformat()+' até '+slot.end.astimezone(zone).isoformat() for i,slot in enumerate(slots)),
                'Vigência '+c.effective_from.astimezone(zone).isoformat()+' até '+c.valid_until.astimezone(zone).isoformat()))
            mode=('Primeira aprovação somente.' if self._expected_current_revision is None else
                  'Substituição somente da revisão '+str(self._expected_current_revision)+', preservando o histórico.')
            page='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Configuração piloto</title><h1>Aprovar configuração fictícia</h1><p>'+escape(detail)+'</p><p>'+escape(mode)+' Isto não confirma disponibilidade, não cria eventos e não inicia o piloto.</p><button id="approve-config" data-proposal="'+self._proposal_digest+'">Aprovar esta configuração</button><p id="config-result"></p><script src="'+PAGE+'/script" defer></script></html>'
            return _reply(start,'200 OK',page,'text/html; charset=utf-8')
        if path==PAGE+'/session':return _reply(start,'200 OK',{'csrf_token':context.csrf_token})
        token=e.get('HTTP_X_CSRF_TOKEN')
        if (type(token) is not str or len(token)>512
            or not secrets.compare_digest(token.encode(),context.csrf_token.encode())):
            return _reply(start,'403 Forbidden',{'error':'configuration_request_rejected'})
        result=self._store.approve(e,self._content,expected_current_revision=self._expected_current_revision)
        return _reply(start,'200 OK',{'approval_acknowledged':True,'revision':result.revision,
                                    'event_created':False,'pilot_started':False})


def build_service_config_approval_application(env,*,guard=lambda:None):
    if env.get(ENABLE_SETTING)!='1':
        return lambda e,start:_reply(start,'503 Service Unavailable',{'error':'configuration_approval_disabled'})
    try:
        guard();revision=expected_revision(env)
        dsn,origin,binding,content=configuration(env)
        from .google_integration_runtime import build_storage_dependencies
        from .google_service_scram_pg import connect_service
        from .google_operator_login_pg import PostgresOperatorLoginStore
        from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
        from .google_service_config_admin_pg import PostgresServiceConfigAdminReader
        def connect():
            guard()
            return connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,
                options='-c statement_timeout=5000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=10000')
        deps=build_storage_dependencies(env,connect=connect,dsn=dsn)
        sessions=PostgresOperatorLoginStore(connect,deps.cipher,index_key=deps.index_key)
        resolver=GoogleOAuthOperatorSessionResolver(origin=origin,load_session_by_digest=sessions.load_session_by_digest,clock=deps.clock)
        reader=PostgresServiceConfigAdminReader(session_store=sessions,resolve_operator=resolver,clock=deps.clock,enabled=True)
        store=GoogleApprovedServiceConfigStore(administrative_reader=reader,enabled=True,grant_lock_function=True)
        return ServiceConfigApprovalUI(store=store,origin=origin,binding=binding,content=content,guard=guard,enabled=True,expected_current_revision=revision)
    except Exception:
        raise ValueError('Service configuration approval setup unavailable') from None
