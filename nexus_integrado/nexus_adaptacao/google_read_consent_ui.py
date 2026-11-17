"""Browser bridge to the existing, separately authorized READ OAuth backend.

This is not a Calendar reader and does not create permissions or credentials.
The host must configure the existing OIDC verifier, session resolver and binding.
"""
import json
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from .google_operator_ceremony import _reply
from .google_oauth_backend_http import OperatorContext

PAGE = '/operator/calendar/read'
READ_UI_ROUTES = {PAGE: 'GET', PAGE+'/script': 'GET', PAGE+'/session': 'POST', PAGE+'/start': 'POST', PAGE+'/check': 'POST'}
SCRIPT = """'use strict';
const completed=document.getElementById('read-completed');
if(completed){history.replaceState(null,'','/operator/calendar/read');}
else{
const button=document.getElementById('read-consent'),check=document.getElementById('read-check'),out=document.getElementById('read-status');
let busy=false;
button.onclick=async()=>{
if(busy)return;busy=true;button.disabled=true;
try{
const s=await fetch('/operator/calendar/read/session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Read-UI':'1'},redirect:'error'});
if(!s.ok)throw Error();const proof=await s.json();
const r=await fetch('/operator/calendar/read/start',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token},redirect:'error'});
if(!r.ok)throw Error();const data=await r.json();const target=new URL(data.redirect);
if(target.origin!=='https://accounts.google.com'||target.pathname!=='/o/oauth2/v2/auth')throw Error();
window.location.assign(target.href);
}catch(e){out.textContent='Solicitação indisponível. Não repita automaticamente; peça revisão privada.';}
};
if(check)check.onclick=async()=>{
if(busy)return;busy=true;button.disabled=true;check.disabled=true;
try{
const s=await fetch('/operator/calendar/read/session',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-Nexus-Read-UI':'1'},redirect:'error'});
if(!s.ok)throw Error();const proof=await s.json();
const r=await fetch('/operator/calendar/read/check',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token},redirect:'error'});
if(!r.ok)throw Error();const result=await r.json();
if(result.read_confirmed!==true)throw Error();
out.textContent='Leitura concluída para as próximas 24 horas: '+result.busy_count+' bloqueio(s). Isso não confirma vagas.';
}catch(e){out.textContent='Leitura indisponível ou incompleta. Nenhuma vaga foi confirmada.';}
finally{busy=false;button.disabled=false;check.disabled=false;}
};
}
"""
HTML = '''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Agenda — consentimento de leitura</title><h1>Consentimento para leitura da Agenda</h1><p>Esta etapa solicita consentimento Google de leitura. Uma confirmação de armazenamento da credencial não comprova que a Agenda foi lida ou está conectada.</p><button id="read-consent">Solicitar consentimento de leitura</button><button id="read-check">Verificar leitura da agenda</button><p id="read-status">Nenhuma agenda foi consultada nesta página.</p><script src="/operator/calendar/read/script" defer></script></html>'''


_CHECK_BUTTON = '<button id="read-check">Verificar leitura da agenda</button>'


class ReadConsentUI:
    def __init__(self, oauth, reader=None, reader_factory=None, *, manual_read_check=True):
        if not oauth.enabled or not oauth.identity_profile_enabled or oauth.identity_verifier is None:
            raise ValueError('OIDC READ backend required')
        self.oauth = oauth
        self.reader = reader
        self.reader_factory = reader_factory
        self.manual_read_check = manual_read_check

    def __call__(self, e, start):
        prepared=[]
        def capture(status, headers): prepared.append((status, headers))
        try:
            body=self._handle(e, capture)
            if len(prepared)!=1: raise ValueError()
        except Exception:
            prepared=[]
            body=_reply(capture, '503 Service Unavailable', {'error': 'read_consent_unavailable'})
        start(*prepared[0])
        return body

    def callback(self, environ, start):
        # The backend owns state consumption, exchange and binding validation.
        # Render only fixed messages; never include callback inputs or tokens.
        prepared=[]
        body=self.oauth(environ,lambda status,headers:prepared.append((status,headers)))
        if len(prepared)!=1: raise ValueError()
        status,headers=prepared[0]
        outcome = {}
        try:
            outcome=json.loads(b''.join(body))
            acknowledged=(status.startswith('200') and
                outcome.get('token_storage_acknowledged') is True and
                outcome.get('account_binding_verified') is True)
        except Exception:
            acknowledged=False
        # Categorical private diagnostics only: never log callback parameters,
        # provider messages, tokens, identities or arbitrary backend strings.
        category = 'stored' if acknowledged else 'unclassified'
        if not acknowledged and type(outcome) is dict:
            error = outcome.get('error')
            if error in ('operator_required', 'callback_rejected',
                         'enrollment_pending_reconciliation',
                         'authorization_incomplete', 'account_binding_unverified',
                         'storage_outcome_unknown', 'oauth_backend_unavailable'):
                category = error
        logging.getLogger('nexus.google.read').warning(
            'NEXUS_READ_CALLBACK result=%s', category)
        message=('Armazenamento da credencial reconhecido. A Agenda ainda não foi lida; conexão operacional não foi comprovada.'
                 if acknowledged else 'Consentimento não concluído ou resultado não confirmado. Solicite revisão privada antes de tentar novamente.')
        page='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Resultado — leitura da Agenda</title><h1>Resultado do consentimento</h1><p id="read-completed">'+message+'</p><a href="/operator/calendar/read">Voltar</a><script src="/operator/calendar/read/script" defer></script></html>'
        return _reply(start,status,page,'text/html; charset=utf-8')

    def _handle(self, e, start):
        path=e.get('PATH_INFO'); method=e.get('REQUEST_METHOD')
        if path not in READ_UI_ROUTES: return _reply(start,'404 Not Found',{'error':'not_found'})
        if method != READ_UI_ROUTES[path]: return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        origin=self.oauth.origin
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(origin).netloc
                or e.get('HTTP_ORIGIN') not in (None, origin)
                or e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0')
                or e.get('QUERY_STRING','')):
            return _reply(start,'400 Bad Request',{'error':'invalid_request'})
        if path==PAGE:
            page = HTML if self.manual_read_check else HTML.replace(_CHECK_BUTTON, '')
            return _reply(start,'200 OK',page,'text/html; charset=utf-8')
        if path==PAGE+'/check' and not self.manual_read_check:
            return _reply(start,'404 Not Found',{'error':'not_found'})
        if path==PAGE+'/script': return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if e.get('HTTP_ORIGIN')!=origin:
            return _reply(start,'403 Forbidden',{'error':'origin_required'})
        if path==PAGE+'/session' and e.get('HTTP_X_NEXUS_READ_UI')!='1':
            return _reply(start,'403 Forbidden',{'error':'read_request_rejected'})
        try:
            context=self.oauth.resolve_operator(e)
            now=self.oauth.clock()
            if (type(context) is not OperatorContext or now>=context.expires_at or
                (context.operator_id,context.clinic_id,context.calendar_id,context.expected_google_account)
                    not in self.oauth.identity_verifier.allowlist or
                context.calendar_id not in self.oauth.preflight.allowed.get(context.clinic_id, ())):
                raise ValueError()
        except Exception:
            return _reply(start,'401 Unauthorized',{'error':'operator_required'})
        if path==PAGE+'/session':
            return _reply(start,'200 OK',{'csrf_token':context.csrf_token})
        if path==PAGE+'/check':
            from .google_operator_calendar_reader import GoogleOperatorCalendarReader
            token=e.get('HTTP_X_CSRF_TOKEN')
            if (type(token) is not str or len(token)>512 or
                    not secrets.compare_digest(token.encode('utf-8'),context.csrf_token.encode('utf-8'))):
                return _reply(start,'403 Forbidden',{'error':'read_request_rejected'})
            reader = self.reader if self.reader_factory is None else self.reader_factory(self.oauth)
            if (type(reader) is not GoogleOperatorCalendarReader or
                    reader._resolve is not self.oauth.resolve_operator or reader._enabled is not True):
                return _reply(start,'503 Service Unavailable',{'error':'calendar_reader_unavailable'})
            try:
                now=self.oauth.clock()
                snapshot=reader.read(e,period_start=now,period_end=now+timedelta(hours=24))
            except Exception:
                return _reply(start,'503 Service Unavailable',{'error':'calendar_read_incomplete','read_confirmed':False})
            return _reply(start,'200 OK',{'read_confirmed':True,'busy_count':len(snapshot.blockers),
                'period_start':snapshot.period_start.isoformat(),'period_end':snapshot.period_end.isoformat(),
                'fetched_at':snapshot.fetched_at.isoformat(),'availability_confirmed':False})
        # Existing backend independently re-resolves session and validates CSRF,
        # origin, intent, expiry and Google account; no credentials cross this UI.
        responses=[]
        body=self.oauth(dict(e,PATH_INFO='/oauth/google/start'),lambda status,headers:responses.append((status,headers)))
        if len(responses)!=1: raise ValueError()
        status,headers=responses[0]
        if not status.startswith('303'):
            start(status,headers);return body
        locations=[value for name,value in headers if name.lower()=='location']
        if len(locations)!=1: raise ValueError()
        target=urlsplit(locations[0])
        if target.scheme!='https' or target.netloc!='accounts.google.com' or target.path!='/o/oauth2/v2/auth': raise ValueError()
        return _reply(start,'200 OK',{'redirect':locations[0]})

