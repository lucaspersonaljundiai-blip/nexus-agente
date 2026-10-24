"""First-party Calendar consent UI; existing session/CSRF/backend remain authority.

No credentials, grants, session renewal, database or provider transport here.
The runtime's independent Calendar flag and explicit bindings gate this adapter.
"""
import json
from urllib.parse import urlsplit
from .google_oauth_backend_http import GoogleOAuthBackend, OperatorContext
from .google_operator_ceremony import _reply

PAGE = '/operator/calendar'
ROUTES = {PAGE: 'GET', PAGE+'/script': 'GET',
          PAGE+'/session': 'POST', PAGE+'/start': 'POST'}
SCRIPT = """'use strict';
if(document.getElementById('completed')){history.replaceState(null,'','/operator/calendar');}
else{
const button=document.getElementById('consent'),out=document.getElementById('status');
let busy=false;
window.addEventListener('pageshow',()=>{busy=false;button.disabled=false;out.textContent='O consentimento exige uma sessão válida e aprovação separada.';});
button.onclick=async()=>{
if(busy)return;busy=true;button.disabled=true;out.textContent='Preparando consentimento…';
try{
const session=await fetch('/operator/calendar/session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Calendar-UI':'1'},redirect:'error'});
if(!session.ok)throw Error();const proof=await session.json();
const response=await fetch('/operator/calendar/start',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token},redirect:'error'});
if(!response.ok)throw Error();const next=await response.json();
const target=new URL(next.redirect);if(target.origin!=='https://accounts.google.com')throw Error();
window.location.assign(target.href);
}catch(e){out.textContent='Consentimento indisponível. Não repita automaticamente; solicite revisão da sessão, configuração ou resultado anterior ao operador.';}
};
}
"""

class CalendarHandoff:
    def __init__(self, backend):
        if type(backend) is not GoogleOAuthBackend:
            raise TypeError('Existing reviewed OAuth backend required')
        self.backend = backend

    def __call__(self, environ, start_response):
        prepared=[]
        def capture(status, headers):prepared.append((status,headers))
        try:
            body=self._handle(environ,capture)
            if len(prepared)!=1:raise ValueError()
        except Exception:
            prepared=[]
            body=_reply(capture,'503 Service Unavailable',{'error':'calendar_handoff_unavailable'})
        start_response(*prepared[0])
        return body

    def _handle(self,e,start):
        backend=self.backend;path=e.get('PATH_INFO')
        if backend.enabled is not True:
            return _reply(start,'503 Service Unavailable',{'error':'calendar_handoff_disabled'})
        if (e.get('wsgi.url_scheme')!='https' or
                e.get('HTTP_HOST')!=urlsplit(backend.origin).netloc or
                e.get('HTTP_ORIGIN') not in (None,backend.origin)):
            return _reply(start,'400 Bad Request',{'error':'invalid_origin'})
        if path not in ROUTES and path!=backend.callback_path:
            return _reply(start,'404 Not Found',{'error':'not_found'})
        if e.get('REQUEST_METHOD')!=ROUTES.get(path,'GET'):
            return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        if e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0'):
            return _reply(start,'400 Bad Request',{'error':'unexpected_body'})
        if path in ROUTES and e.get('QUERY_STRING',''):
            return _reply(start,'400 Bad Request',{'error':'unexpected_query'})
        if path==PAGE+'/script':return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if path==PAGE:
            html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Agenda Google — NEXUS</title><h1>Consentimento separado da Agenda Google</h1><p>O login não autorizou a Agenda. Continuar solicita acesso somente de leitura à agenda previamente aprovada; não cria eventos.</p><button id="consent">Continuar para consentimento Google</button><p id="status">O consentimento exige uma sessão válida e aprovação separada.</p><a href="/operator/enroll">Voltar ao cadastro supervisionado</a><script src="/operator/calendar/script" defer></script></html>'
            return _reply(start,'200 OK',html,'text/html; charset=utf-8')
        if path==PAGE+'/session':
            # A non-simple header plus exact Origin excludes cross-site form/GET
            # acquisition. No CORS response. Never return the session cookie/id.
            if e.get('HTTP_ORIGIN')!=backend.origin or e.get('HTTP_X_NEXUS_CALENDAR_UI')!='1':
                return _reply(start,'403 Forbidden',{'error':'session_proof_rejected'})
            try:
                context=backend.resolve_operator(e)
                now=backend.clock()
                if (type(context) is not OperatorContext or now>=context.expires_at or
                        context.calendar_id not in backend.preflight.allowed.get(context.clinic_id,())):
                    raise ValueError()
            except Exception:
                return _reply(start,'401 Unauthorized',{'error':'operator_required'})
            return _reply(start,'200 OK',{'csrf_token':context.csrf_token})
        captured=[]
        def capture(status,headers):captured.append((status,headers))
        target='/oauth/google/start' if path==PAGE+'/start' else path
        body=backend(dict(e,PATH_INFO=target),capture)
        if len(captured)!=1:raise ValueError()
        status,headers=captured[0]
        if path==PAGE+'/start':
            if status.startswith('303'):
                locations=[v for k,v in headers if k.lower()=='location']
                if len(locations)!=1:raise ValueError()
                parsed=urlsplit(locations[0])
                if parsed.scheme!='https' or parsed.netloc!='accounts.google.com':raise ValueError()
                return _reply(start,'200 OK',{'redirect':locations[0]})
            start(status,headers);return body
        result=json.loads(b''.join(body))
        if status.startswith('200'):
            if (result.get('oauth_code_exchanged') is not True or
                    result.get('account_binding_verified') is not True or
                    result.get('token_storage_acknowledged') is not True or
                    result.get('google_connected') is not False or
                    result.get('calendar_reads')!=0 or result.get('calendar_writes')!=0):raise ValueError()
            message='Consentimento verificado e armazenamento reconhecido. A leitura da Agenda ainda não foi testada; nenhum evento foi criado.'
        elif result.get('reconciliation_required') is True or result.get('error')=='enrollment_pending_reconciliation':
            message='Resultado pendente de reconciliação privada. Não repita o consentimento.'
        else:
            message='Consentimento não concluído. Pode ter sido recusado, expirado ou rejeitado. Solicite revisão ao operador antes de iniciar outra tentativa.'
        html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Resultado Agenda — NEXUS</title><h1>Resultado do consentimento</h1><p id="completed">'+message+'</p><a href="/operator/calendar">Voltar à etapa da Agenda</a><script src="/operator/calendar/script" defer></script></html>'
        return _reply(start,status,html,'text/html; charset=utf-8',
                      [(k,v) for k,v in headers if k.lower()=='set-cookie'])
