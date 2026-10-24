"""First-party Calendar consent UI; existing session/CSRF/backend remain authority.

No credentials, grants, session renewal, database or provider transport here.
The runtime's independent Calendar flag and explicit bindings gate this adapter.
"""
import json
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from .google_oauth_backend_http import GoogleOAuthBackend, OperatorContext
from .google_operator_ceremony import _reply
from .google_operator_calendar_reader import GoogleOperatorCalendarReader
from .google_oauth_pg_storage import _unique_object

PAGE = '/operator/calendar'
ROUTES = {PAGE: 'GET', PAGE+'/script': 'GET',
          PAGE+'/session': 'POST', PAGE+'/start': 'POST',
          PAGE+'/read-script': 'GET', PAGE+'/read-session': 'POST',
          PAGE+'/verify': 'POST'}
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

READ_SCRIPT = """'use strict';
const verifyButton=document.getElementById('verify-read'),readStatus=document.getElementById('read-status');
let generation=0,readBusy=false,readProof=null;
async function prepareRead(){
const mine=++generation;readBusy=false;readProof=null;verifyButton.hidden=true;verifyButton.disabled=true;
try{
const response=await fetch('/operator/calendar/read-session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Calendar-UI':'1'},redirect:'error'});
if(!response.ok)throw Error();const proof=await response.json();
if(mine!==generation)return;
if(proof.read_verification_allowed!==true||typeof proof.csrf_token!=='string')throw Error();
readProof=proof.csrf_token;verifyButton.hidden=false;verifyButton.disabled=false;
readStatus.textContent='Permissão de leitura verificada. Clique para consultar somente os bloqueios das próximas 24 horas.';
}catch(e){if(mine===generation)readStatus.textContent='Verificação indisponível. Solicite revisão da sessão, consentimento e permissão de leitura ao operador.';}
}
window.addEventListener('pageshow',prepareRead);
window.addEventListener('pagehide',()=>{generation++;readProof=null;verifyButton.disabled=true;});
verifyButton.onclick=async()=>{
if(readBusy||!readProof)return;readBusy=true;verifyButton.disabled=true;const mine=generation,proof=readProof;readProof=null;
readStatus.textContent='Verificando leitura…';
try{
const start=new Date(),end=new Date(start.getTime()+24*60*60*1000);
const response=await fetch('/operator/calendar/verify',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':proof},body:JSON.stringify({period_start:start.toISOString(),period_end:end.toISOString()}),redirect:'error'});
if(!response.ok)throw Error();const result=await response.json();if(mine!==generation)return;
if(result.read_verified!==true||!Number.isInteger(result.busy_intervals)||result.busy_intervals<0)throw Error();
readStatus.textContent='Leitura concluída: '+result.busy_intervals+' intervalos ocupados. Isso não indica vagas disponíveis e não criou eventos.';
}catch(e){if(mine===generation)readStatus.textContent='Leitura não confirmada. Não repita automaticamente; solicite revisão da sessão, permissão, credencial ou serviço ao operador.';}
};
"""

class CalendarHandoff:
    def __init__(self, backend, *, reader=None):
        if type(backend) is not GoogleOAuthBackend:
            raise TypeError('Existing reviewed OAuth backend required')
        if reader is not None and type(reader) is not GoogleOperatorCalendarReader:
            raise TypeError("Reviewed Calendar reader required")
        self.backend, self.reader = backend, reader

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
        if e.get('HTTP_TRANSFER_ENCODING') or (path!=PAGE+'/verify' and
                e.get('CONTENT_LENGTH','0') not in ('','0')):
            return _reply(start,'400 Bad Request',{'error':'unexpected_body'})
        if path in ROUTES and e.get('QUERY_STRING',''):
            return _reply(start,'400 Bad Request',{'error':'unexpected_query'})
        if path in (PAGE+'/read-script',PAGE+'/read-session',PAGE+'/verify'):
            return self._read_request(e,start)
        if path==PAGE+'/script':return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if path==PAGE:
            html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Agenda Google — NEXUS</title><h1>Consentimento separado da Agenda Google</h1><p>O login não autorizou a Agenda. Continuar solicita acesso somente de leitura à agenda previamente aprovada; não cria eventos.</p><button id="consent">Continuar para consentimento Google</button><p id="status">O consentimento exige uma sessão válida e aprovação separada.</p><a href="/operator/enroll">Voltar ao cadastro supervisionado</a><script src="/operator/calendar/script" defer></script></html>'
            if self.reader is not None:
                html=html.replace('</html>','<section><h2>Verificação somente de leitura</h2><button id="verify-read" hidden disabled>Verificar leitura das próximas 24 horas</button><p id="read-status">Verificando permissão local; nenhuma agenda foi consultada.</p></section><script src="/operator/calendar/read-script" defer></script></html>')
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

    def _read_request(self,e,start):
        if self.reader is None:
            return _reply(start,'503 Service Unavailable',{'error':'calendar_read_disabled'})
        path=e['PATH_INFO']
        if path==PAGE+'/read-script':
            return _reply(start,'200 OK',READ_SCRIPT,'application/javascript')
        if e.get('HTTP_ORIGIN')!=self.backend.origin:
            return _reply(start,'403 Forbidden',{'error':'read_request_rejected'})
        try:
            context=self.backend.resolve_operator(e)
            now=self.backend.clock()
            if (type(context) is not OperatorContext or now>=context.expires_at or
                    context.calendar_id not in self.backend.preflight.allowed.get(context.clinic_id,())):
                raise ValueError()
        except Exception:
            return _reply(start,'401 Unauthorized',{'error':'operator_required'})
        if path==PAGE+'/read-session':
            if e.get('HTTP_X_NEXUS_CALENDAR_UI')!='1':
                return _reply(start,'403 Forbidden',{'error':'read_request_rejected'})
            try:
                self.reader.check_read_authorization(e)
            except Exception:
                return _reply(start,'403 Forbidden',{'error':'calendar_read_policy_required'})
            return _reply(start,'200 OK',{'csrf_token':context.csrf_token,'read_verification_allowed':True})
        proof=e.get('HTTP_X_CSRF_TOKEN')
        if (type(proof) is not str or not 1<=len(proof)<=512 or
                not secrets.compare_digest(proof.encode('utf-8'),context.csrf_token.encode('utf-8'))):
            return _reply(start,'403 Forbidden',{'error':'read_request_rejected'})
        try:
            length=e.get('CONTENT_LENGTH')
            if (type(length) is not str or not 1<=len(length)<=3
                    or not length.isascii() or not length.isdecimal()
                    or not 1<=int(length)<=256 or e.get('CONTENT_TYPE')!='application/json'):
                raise ValueError()
            raw=e['wsgi.input'].read(int(length))
            if type(raw) is not bytes or len(raw)!=int(length):raise ValueError()
            params=json.loads(raw,object_pairs_hook=_unique_object)
            if type(params) is not dict or set(params)!={'period_start','period_end'}:raise ValueError()
            if any(type(value) is not str or len(value)>40 for value in params.values()):raise ValueError()
            begin=datetime.fromisoformat(params['period_start'].replace('Z','+00:00'))
            end=datetime.fromisoformat(params['period_end'].replace('Z','+00:00'))
            if (begin.tzinfo is None or end.tzinfo is None or begin.utcoffset() is None
                    or end.utcoffset() is None or not begin<end
                    or end-begin>timedelta(hours=24) or end<=now
                    or begin<now-timedelta(minutes=5) or end>now+timedelta(hours=24,minutes=5)):
                raise ValueError()
        except Exception:
            return _reply(start,'400 Bad Request',{'error':'invalid_read_window'})
        try:
            snapshot=self.reader.read(e,period_start=begin,period_end=end)
            return _reply(start,'200 OK',{'read_verified':True,
                'period_start':snapshot.period_start.astimezone(timezone.utc).isoformat(),
                'period_end':snapshot.period_end.astimezone(timezone.utc).isoformat(),
                'busy_intervals':len(snapshot.blockers),'calendar_writes':0})
        except Exception:
            return _reply(start,'503 Service Unavailable',{'error':'calendar_read_unavailable',
                'review_required':True})
