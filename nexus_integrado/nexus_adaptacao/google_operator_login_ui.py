"""Browser-only bridge for existing normal login; no enrollment or authority.

CSRF stays in same-origin browser memory; the existing backend owns challenges,
OIDC, sessions and cookies. No automatic start, retry, consent or Calendar I/O.
"""
import json
from urllib.parse import urlsplit
from .google_operator_ceremony import _reply
from .google_operator_login_http import GoogleOperatorLoginHTTP

PAGE = '/operator/login'
RENEW_PAGE = PAGE + '/renew'
SCRIPT_PATH = PAGE + '/script'
START = PAGE + '/ui-start'
LOGIN_UI_ROUTES = {SCRIPT_PATH: 'GET', START: 'POST', RENEW_PAGE: 'GET'}
SCRIPT = """'use strict';
if(document.getElementById('login-completed')){
 history.replaceState(null,'','/operator/login');
}else{
 const button=document.getElementById('login-google'),out=document.getElementById('login-status');
 let busy=false;
 button.onclick=async()=>{
  if(busy)return;busy=true;button.disabled=true;
  try{
   const pre=await fetch('/operator/login/renew',{credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'},redirect:'error'});
   if(!pre.ok)throw Error();const proof=await pre.json();
   const res=await fetch('/operator/login/ui-start',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':proof.csrf_token},redirect:'error'});
   if(!res.ok)throw Error();const next=await res.json();const target=new URL(next.redirect);
   if(target.origin!=='https://accounts.google.com'||target.pathname!=='/o/oauth2/v2/auth')throw Error();
   window.location.assign(target.href);
  }catch(e){out.textContent='Login indisponível ou resultado incerto. Não repita automaticamente; solicite revisão privada.';}
 };
}
"""
HTML = '''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Login NEXUS</title><h1>Renovar sessão NEXUS</h1><p>Use a conta Google já aprovada. O login não concede consentimento para a Agenda nem inicia o piloto.</p><button id="login-google">Entrar com Google</button><p id="login-status"></p><script src="/operator/login/script" defer></script></html>'''


class NormalLoginUI:
    def __init__(self, login):
        if type(login) is not GoogleOperatorLoginHTTP or login.enabled is not True or login.bootstrap is not None:
            raise ValueError('Existing normal login required')
        self.login = login

    def __call__(self, environ, start_response):
        # Server/output failures must never replay a consumed login challenge.
        prepared=[]
        def capture(status, headers): prepared.append((status, headers))
        try:
            body=self._handle(environ,capture)
            if len(prepared)!=1: raise ValueError()
        except Exception:
            prepared=[]
            body=_reply(capture,'503 Service Unavailable',{'error':'normal_login_ui_unavailable'})
        start_response(*prepared[0])
        return body

    def _handle(self, e, start):
        path=e.get('PATH_INFO')
        html='text/html' in e.get('HTTP_ACCEPT','')
        callback=path==self.login.callback_path and html
        handled=path in LOGIN_UI_ROUTES or path==PAGE and html or callback
        if not handled: return self.login(e,start)
        method='POST' if path==START else 'GET'
        if e.get('REQUEST_METHOD')!=method:
            return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(self.login.origin).netloc
                or e.get('HTTP_ORIGIN') not in (None,self.login.origin)
                or e.get('CONTENT_LENGTH','0') not in ('','0') or e.get('HTTP_TRANSFER_ENCODING')
                or (not callback and e.get('QUERY_STRING',''))):
            return _reply(start,'400 Bad Request',{'error':'invalid_request'})
        if path==PAGE: return _reply(start,'200 OK',HTML,'text/html; charset=utf-8')
        if path==SCRIPT_PATH: return _reply(start,'200 OK',SCRIPT,'application/javascript')
        if path==START and e.get('HTTP_ORIGIN')!=self.login.origin:
            return _reply(start,'403 Forbidden',{'error':'origin_required'})
        responses=[]
        target=dict(e,PATH_INFO=PAGE+'/start') if path==START else e
        body=self.login(target,lambda status,headers:responses.append((status,headers)))
        if len(responses)!=1: raise ValueError()
        status,headers=responses[0]
        cookies=[(k,v) for k,v in headers if k.lower()=='set-cookie']
        if path==START:
            if not status.startswith('303'):
                start(status,headers);return body
            locations=[v for k,v in headers if k.lower()=='location']
            if len(locations)!=1: raise ValueError()
            url=urlsplit(locations[0])
            if (url.scheme!='https' or url.netloc!='accounts.google.com'
                    or url.path!='/o/oauth2/v2/auth' or url.fragment): raise ValueError()
            return _reply(start,'200 OK',{'redirect':locations[0]},headers=cookies)
        # Never echo callback parameters, csrf, identity, or backend body in HTML.
        result=json.loads(b''.join(body))
        ok=status.startswith('200') and result.get('operator_authenticated') is True
        message=('Login concluído. Sua sessão foi renovada. A Agenda ainda não foi autorizada nesta etapa.'
                 if ok else 'Login não concluído. Solicite revisão privada antes de tentar novamente.')
        link='<p><a href="/operator/calendar/read">Continuar para consentimento de leitura da Agenda</a></p>' if ok else ''
        page='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Resultado do login</title><h1>Login NEXUS</h1><p id="login-completed">'+message+'</p>'+link+'<a href="/operator/login">Voltar</a><script src="/operator/login/script" defer></script></html>'
        return _reply(start,status,page,'text/html; charset=utf-8',headers=cookies)
