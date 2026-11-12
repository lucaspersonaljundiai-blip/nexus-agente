"""Opt-in browser ceremony using existing stores; never imports private authority.

Public pairing establishes possession only. Private operator authorization and
approval are separate transactions. No DDL, administrative DSN or grant here.
"""
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlsplit
from .google_operator_login import _digest, _aware
from .google_operator_login_http import _cookies
from .google_operator_identification_http import BROWSER_COOKIE, START_COOKIE as IDENT_START, PREAUTH_COOKIE as IDENT_PREAUTH
from .google_operator_login_http import START_COOKIE as LOGIN_START
from .google_operator_login import PREAUTH_COOKIE as LOGIN_PREAUTH
from .google_operator_login_pg import _approval, OperatorStorageRejected

PAGE='/operator/enroll'
STARTS={PAGE+'/identify-start':'/operator/identify/start',PAGE+'/login-start':'/operator/login/start'}
RESET=PAGE+'/reset'
# Inert possession cookie only. DB challenge/candidate/approval TTLs stay unchanged.
PAIRING_COOKIE_SECONDS=7200
ROUTES=frozenset((PAGE,PAGE+'/script',RESET,*STARTS))

def pairing_context(index_key,pair_id):
    if (type(index_key) is not bytes or len(index_key)!=32 or type(pair_id) is not str
            or not re.fullmatch('[0-9a-f]{64}',pair_id)):raise ValueError('Invalid private pairing context')
    def derive(label):
        return base64.urlsafe_b64encode(hmac.new(index_key,label+bytes.fromhex(pair_id),hashlib.sha256).digest()).decode().rstrip('=')
    challenge=derive(b'nexus-supervised-ceremony-challenge-v1\x00')
    return challenge,_digest(b'identification-supervisor',challenge),bytes.fromhex(pair_id),'pair-'+pair_id,derive(b'nexus-supervised-ceremony-approval-v1\x00')

def load_runtime_bootstrap(store,approval_id,clock):
    """Only existing runtime bootstrap SELECT privilege; snapshot, never approval."""
    try:
        now=clock();locator=store._index('approval',[approval_id])
        if not _aware(now):raise ValueError()
        with store._tx() as cur:
            cur.execute('SELECT expires_at,consumed_at,key_id,nonce,ciphertext '
                        'FROM nexus_operator_v1.bootstrap WHERE approval_hash=%s',(locator,))
            row=cur.fetchone()
            if row is None or row[1] is not None:raise ValueError()
            result=_approval(store._open('operator-bootstrap',locator,row[2:]))
            if result.approval_id!=approval_id or result.expires_at!=row[0]:raise ValueError()
            fresh=store._now(cur,now,result.expires_at)
        final=clock()
        if not _aware(final) or not fresh<=final<result.expires_at:raise ValueError()
        return result
    except Exception:raise OperatorStorageRejected('Approved enrollment unavailable') from None

def _reply(start,status,body,kind='application/json',headers=()):
    payload=body.encode() if isinstance(body,str) else json.dumps(body,separators=(',',':')).encode()
    start(status,[('Content-Type',kind),('Content-Length',str(len(payload))),('Cache-Control','no-store'),
        ('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),
        ('Content-Security-Policy',"default-src 'none'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),*headers])
    return [payload]

SCRIPT="""'use strict';
if(document.getElementById('completed')){history.replaceState(null,'','/operator/enroll');}else{
const out=document.getElementById('status');
const pairing=document.getElementById('pairing-id');
const copyStatus=document.getElementById('copy-status');
document.getElementById('copy-pairing').onclick=async()=>{
  try {
    await navigator.clipboard.writeText(pairing.value);
    copyStatus.textContent='Identificador copiado.';
  } catch (_) {
    pairing.focus();
    pairing.select();
    copyStatus.textContent='Identificador selecionado. Use o comando Copiar do dispositivo ou pressione Ctrl+C.';
  }
};
async function begin(kind){try{out.textContent='Preparando…';
const pre=await fetch('/operator/'+(kind==='identify'?'identify':'login'),{credentials:'same-origin',cache:'no-store'});
if(!pre.ok)throw pre;const data=await pre.json();
const res=await fetch('/operator/enroll/'+kind+'-start',{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':data.csrf_token},redirect:'error'});
if(!res.ok)throw res;const next=await res.json();
const url=new URL(next.redirect);if(url.origin!=='https://accounts.google.com')throw Error();window.location.assign(url.href);
}catch(e){
  if(kind==='login' && e && e.status===503){
    out.textContent='Login indisponível. Confira a aprovação no terminal privado. Aguarde a mensagem “Aprovação registrada” antes de tentar novamente nesta aba. Se o prazo tiver vencido, solicite novo pareamento ao operador.';
  }else{
    out.textContent='Etapa indisponível ou expirada. Solicite revisão ao operador.';
  }
}}
document.getElementById('identify').onclick=()=>begin('identify');
document.getElementById('login').onclick=()=>begin('login');
document.getElementById('reset').onclick=async()=>{try{const r=await fetch('/operator/enroll/reset',{method:'POST',credentials:'same-origin',headers:{'X-Nexus-Pairing-Reset':'1'}});if(!r.ok)throw Error();window.location.assign('/operator/enroll');}catch(e){out.textContent='Não foi possível iniciar novo pareamento.';}};
}
"""

class CeremonyApplication:
    """Dependency factory is server-owned and uses ONLY restricted runtime stores."""
    def __init__(self,*,origin,index_key,components,clock=lambda:datetime.now(timezone.utc),enabled=False):
        parsed=urlsplit(origin)
        if (parsed.scheme!='https' or not parsed.netloc or parsed.path or parsed.query or parsed.fragment
                or parsed.username or parsed.password or parsed.port not in (None,443)
                or type(index_key) is not bytes or len(index_key)!=32 or not callable(components)
                or type(enabled) is not bool):raise ValueError('Invalid ceremony configuration')
        self.origin,self.key,self.components,self.clock,self.enabled=origin,index_key,components,clock,enabled
    def __call__(self,environ,start_response):
        prepared=[]
        def capture(status,headers):prepared.append((status,headers))
        try:
            body=self._handle(environ,capture)
            if len(prepared)!=1:raise ValueError()
        except Exception:
            prepared=[];body=_reply(capture,'503 Service Unavailable',{'error':'ceremony_unavailable'})
        start_response(*prepared[0]);return body
    def _handle(self,e,start):
        if not self.enabled:return _reply(start,'503 Service Unavailable',{'error':'ceremony_disabled'})
        path=e.get('PATH_INFO');method=e.get('REQUEST_METHOD')
        if (e.get('wsgi.url_scheme')!='https' or e.get('HTTP_HOST')!=urlsplit(self.origin).netloc
                or e.get('HTTP_ORIGIN') not in (None,self.origin)):
            return _reply(start,'400 Bad Request',{'error':'invalid_origin'})
        if e.get('HTTP_TRANSFER_ENCODING') or e.get('CONTENT_LENGTH','0') not in ('','0'):
            return _reply(start,'400 Bad Request',{'error':'unexpected_body'})
        if path in ROUTES and e.get('QUERY_STRING',''):
            return _reply(start,'400 Bad Request',{'error':'unexpected_query'})
        if path in ROUTES and method!=('POST' if path in STARTS or path==RESET else 'GET'):
            return _reply(start,'405 Method Not Allowed',{'error':'method_not_allowed'})
        if path==PAGE+'/script':return _reply(start,'200 OK',SCRIPT,'application/javascript')
        cookies=_cookies(e.get('HTTP_COOKIE'));raw=cookies.get(BROWSER_COOKIE)
        if path==RESET:
            if e.get('HTTP_ORIGIN')!=self.origin or e.get('HTTP_X_NEXUS_PAIRING_RESET')!='1':
                return _reply(start,'403 Forbidden',{'error':'reset_rejected'})
            if raw is None:return _reply(start,'403 Forbidden',{'error':'pairing_required'})
            _digest(b'identification-browser',raw)
            renewed=secrets.token_urlsafe(32)
            # Inert browser/preauth cookies only. Never alter authenticated session,
            # old DB rows, supervisor state or existing grants.
            headers=[('Set-Cookie',BROWSER_COOKIE+'='+renewed+'; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age='+str(PAIRING_COOKIE_SECONDS))]
            headers += [('Set-Cookie',name+'=; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age=0')
                        for name in (IDENT_START,IDENT_PREAUTH,LOGIN_START,LOGIN_PREAUTH)]
            return _reply(start,'200 OK',{'state':'new_pairing_requires_private_authorization'},headers=headers)
        if path==PAGE:
            if raw is None:raw=secrets.token_urlsafe(32)
            pair_id=_digest(b'identification-browser',raw).hex()
            page=('''<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Cadastro supervisionado NEXUS</title>
<h1>Cadastro supervisionado</h1>
<label for="pairing-id">Identificador público de pareamento</label>
<p id="pairing-help">Copie os 64 caracteres e informe o identificador ao operador responsável pelo cadastro.</p>
<textarea id="pairing-id" readonly rows="3" cols="30" spellcheck="false" aria-describedby="pairing-help">'''
                  + pair_id + '''</textarea>
<button type="button" id="copy-pairing">Copiar identificador</button>
<p id="copy-status" role="status"></p>
<p>Você pode preparar este pareamento por até duas horas, sem receber acesso. Não use Novo pareamento durante a preparação. Após autorização privada, a identificação tem prazo curto próprio. Identifique sua conta. Após aprovação, conclua o login.</p>
<button id="identify">1. Identificar com Google</button><button id="login">2. Concluir login aprovado</button>
<p id="status" role="status"></p><button id="reset">Novo pareamento (requer nova autorização)</button>
<script src="/operator/enroll/script" defer></script></html>''')
            return _reply(start,'200 OK',page,'text/html; charset=utf-8',[
                ('Set-Cookie',BROWSER_COOKIE+'='+raw+'; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age='+str(PAIRING_COOKIE_SECONDS))])
        if raw is None:return _reply(start,'403 Forbidden',{'error':'pairing_required'})
        pair_id=_digest(b'identification-browser',raw).hex();context=pairing_context(self.key,pair_id)
        target=STARTS.get(path,path)
        if target not in ('/operator/identify','/operator/identify/start','/operator/identify/callback',
                           '/operator/login','/operator/login/start','/operator/login/callback'):
            return _reply(start,'404 Not Found',{'error':'not_found'})
        if path in STARTS and e.get('HTTP_ORIGIN')!=self.origin:
            return _reply(start,'403 Forbidden',{'error':'origin_required'})
        identify,login_factory,store=self.components(context)
        if target.startswith('/operator/identify'):app=identify
        else:
            # Callback carries the immutable approval in persisted login intent;
            # consumption must revalidate there, not by a second preload.
            approval=None if target.endswith('/callback') else load_runtime_bootstrap(store,context[4],self.clock)
            app=login_factory(approval)
        headers=[]
        def capture(status,values):headers.append((status,values))
        body=app(dict(e,PATH_INFO=target),capture)
        if len(headers)!=1:raise ValueError()
        status,values=headers[0]
        if path in STARTS and status.startswith('303'):
            locations=[v for k,v in values if k.lower()=='location']
            if len(locations)!=1 or urlsplit(locations[0]).netloc!='accounts.google.com' or urlsplit(locations[0]).scheme!='https':raise ValueError()
            return _reply(start,'200 OK',{'redirect':locations[0]},headers=[(k,v) for k,v in values if k.lower()=='set-cookie'])
        if target.endswith('/callback') and status.startswith('200'):
            outcome=json.loads(b''.join(body))
            if target.startswith('/operator/identify'):
                if outcome.get('state')!='awaiting_private_supervisor_review' or outcome.get('operator_authenticated') is not False:raise ValueError()
                message='Identificação verificada. Aguardando aprovação humana privada. Você ainda não recebeu acesso de administrador.'
            else:
                if outcome.get('operator_authenticated') is not True:raise ValueError()
                message='Login concluído. Sua sessão foi criada. Esta etapa não autoriza a Agenda Google.'
            read_link='' if target.startswith('/operator/identify') else '<p><a href="/operator/calendar/read">Solicitar consentimento de leitura da Agenda</a></p>'
            html='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Resultado NEXUS</title><h1>Resultado do cadastro</h1><p id="completed">'+message+'</p>'+read_link+'<a href="/operator/enroll">Voltar ao cadastro</a><script src="/operator/enroll/script" defer></script></html>'
            return _reply(start,'200 OK',html,'text/html; charset=utf-8',[(k,v) for k,v in values if k.lower()=='set-cookie'])
        start(status,values);return body
