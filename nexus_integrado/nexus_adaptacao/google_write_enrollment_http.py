"""Default-off first-party WRITE enrollment adapter; host dispatch is gated.

No Calendar mutation/CREATE route. No admin policy changes, retries or token echo.
Host/proxy must redact callback queries/cookies; response headers cannot enforce
upstream logging policy. Core checks current enrollment-only policy at every step.
"""
from types import MappingProxyType
from urllib.parse import urlsplit
import json
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_write_vault_pg import WriteStorageReceipt
from .google_write_enrollment import GoogleWriteEnrollment,WriteEnrollmentStart

def _reply(start,status,body,kind='application/json',headers=()):
    payload=body.encode() if isinstance(body,str) else json.dumps(body,separators=(',',':')).encode()
    start(status,[('Content-Type',kind),('Content-Length',str(len(payload))),('Cache-Control','no-store'),
        ('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),
        ('Content-Security-Policy',"default-src 'none'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),*headers])
    return [payload]


PAGE='/operator/calendar/write'
CALLBACK=PAGE+'/callback'
WRITE_ENROLLMENT_ROUTES={PAGE:'GET',PAGE+'/script':'GET',PAGE+'/session':'POST',
                         PAGE+'/start':'POST',CALLBACK:'GET'}
SCRIPT="""'use strict';
if(document.getElementById('write-completed')){history.replaceState(null,'','/operator/calendar/write');}
else{
const button=document.getElementById('write-consent'),out=document.getElementById('write-status');
let busy=false,generation=0;
window.addEventListener('pageshow',()=>{generation++;busy=false;button.disabled=false;out.textContent='O consentimento de escrita exige revisão e permissão separadas; não cria agendamento.';});
window.addEventListener('pagehide',()=>{generation++;button.disabled=true;});
button.onclick=async()=>{
if(busy)return;busy=true;button.disabled=true;const mine=generation;out.textContent='Verificando permissão para solicitar consentimento…';
try{
const session=await fetch('/operator/calendar/write/session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Write-UI':'1'},redirect:'error'});
if(!session.ok)throw Error();const proof=await session.json();if(mine!==generation)return;
const response=await fetch('/operator/calendar/write/start',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token},redirect:'error'});
if(!response.ok)throw Error();const next=await response.json();if(mine!==generation)return;
const target=new URL(next.redirect);if(target.origin!=='https://accounts.google.com'||target.pathname!=='/o/oauth2/v2/auth')throw Error();
window.location.assign(target.href);
}catch(e){if(mine===generation)out.textContent='Solicitação indisponível. Não repita automaticamente; solicite revisão privada da sessão, política ou resultado anterior.';}
};
}
"""


def application(environ,start_response):
    return _reply(start_response,'503 Service Unavailable',{'error':'write_enrollment_disabled'})


class GoogleWriteEnrollmentHTTP:
    """Immutable exact server binding dispatch; request IDs are never authority."""
    def __init__(self,*,origin,resolve_operator,cores,enabled=False):
        if (type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or type(enabled) is not bool or type(cores) is not dict or not cores
                or any(type(key) is not tuple or len(key)!=4 or type(core) is not GoogleWriteEnrollment
                       or core._expected_binding!=key or core._client.redirect_uri!=origin+CALLBACK
                       for key,core in cores.items())
                or origin!='https://'+resolve_operator._host):
            raise ValueError('Exact server WRITE enrollment HTTP dependencies required')
        self._origin,self._resolve,self._cores,self._enabled=origin,resolve_operator,MappingProxyType(dict(cores)),enabled
    def __repr__(self):return 'GoogleWriteEnrollmentHTTP(<trusted bindings>)'

    def __call__(self,environ,start_response):
        prepared=[]
        def prepare(status,headers):prepared.append((status,headers))
        try:
            body=self._handle(environ,prepare)
            if len(prepared)!=1:raise ValueError()
        except Exception:
            prepared=[]
            body=_reply(prepare,'503 Service Unavailable',{'error':'write_enrollment_unavailable','review_required':True})
        # Transport errors must not cause enrollment/exchange/storage replay.
        start_response(*prepared[0]);return body

    def _select(self,environ):
        context=self._resolve(environ)
        key=(context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)
        core=self._cores.get(key)
        if core is None:raise ValueError()
        return core

    def _handle(self,e,start):
        if not self._enabled:return application(e,start)
        path=e.get('PATH_INFO')
        if path not in WRITE_ENROLLMENT_ROUTES:return _reply(start,'404 Not Found',{'error':'not_found'})
        if e.get('REQUEST_METHOD')!=WRITE_ENROLLMENT_ROUTES[path]:
            return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(self._origin).netloc
                or e.get('HTTP_ORIGIN') not in (None,self._origin)):
            return _reply(start,'400 Bad Request',{'error':'invalid_origin'})
        if e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0'):
            return _reply(start,'400 Bad Request',{'error':'unexpected_body'})
        query=e.get('QUERY_STRING','')
        if type(query) is not str or len(query)>8192 or (path!=CALLBACK and query):
            return _reply(start,'400 Bad Request',{'error':'unexpected_query'})
        if path==PAGE+'/script':return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if path==PAGE:
            html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Consentimento de escrita — NEXUS</title><h1>Consentimento separado para escrita na Agenda</h1><p>Esta etapa solicita ao Google permissão para criar, alterar e excluir eventos, mas o NEXUS não executa essas ações aqui. Exige política administrativa e consentimento da clínica próprios. A criação de consultas continua bloqueada até aprovação separada.</p><button id="write-consent">Solicitar consentimento Google para escrita de eventos</button><p id="write-status">Nenhuma agenda será consultada ou alterada ao abrir esta página.</p><script src="/operator/calendar/write/script" defer></script></html>'
            return _reply(start,'200 OK',html,'text/html; charset=utf-8')
        if path in (PAGE+'/session',PAGE+'/start') and e.get('HTTP_ORIGIN')!=self._origin:
            return _reply(start,'403 Forbidden',{'error':'write_request_rejected'})
        if path==PAGE+'/session' and e.get('HTTP_X_NEXUS_WRITE_UI')!='1':
            return _reply(start,'403 Forbidden',{'error':'write_request_rejected'})
        try:core=self._select(e)
        except Exception:return _reply(start,'401 Unauthorized',{'error':'operator_required'})
        if path==PAGE+'/session':
            try:context=core.check_enrollment_authorization(e)
            except Exception:return _reply(start,'403 Forbidden',{'error':'write_enrollment_policy_required'})
            return _reply(start,'200 OK',{'csrf_token':context.csrf_token})
        if path==PAGE+'/start':
            consent=core.begin(e)
            if type(consent) is not WriteEnrollmentStart:raise ValueError()
            url=urlsplit(consent.authorization_url)
            if (url.scheme!='https' or url.netloc!='accounts.google.com'
                    or url.path!='/o/oauth2/v2/auth' or url.fragment):raise ValueError()
            return _reply(start,'200 OK',{'redirect':consent.authorization_url})
        try:
            receipt=core.complete(e,query)
            if type(receipt) is not WriteStorageReceipt or receipt.storage_acknowledged is not True:raise ValueError()
            result={'storage_acknowledged':True,'reconciliation_required':receipt.reconciliation_required,
                    'create_authorized':False,'calendar_writes':0}
            status='200 OK'
            message=('Armazenamento reconhecido; revisão privada necessária. Não repita o consentimento.'
                if receipt.reconciliation_required else
                'Armazenamento da credencial reconhecido. Criar consultas continua sem autorização; nenhuma alteração de agenda foi realizada.')
        except Exception:
            result={'error':'write_enrollment_unavailable','review_required':True,
                    'create_authorized':False,'calendar_writes':0}
            status='503 Service Unavailable'
            message='Resultado não confirmado. Não repita automaticamente; solicite revisão privada antes de nova tentativa.'
        if 'text/html' in e.get('HTTP_ACCEPT','').split(','):
            html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Resultado de consentimento — NEXUS</title><h1>Resultado de armazenamento</h1><p id="write-completed">'+message+'</p><a href="/operator/calendar/write">Voltar à etapa de escrita</a><script src="/operator/calendar/write/script" defer></script></html>'
            return _reply(start,status,html,'text/html; charset=utf-8')
        return _reply(start,status,result)
