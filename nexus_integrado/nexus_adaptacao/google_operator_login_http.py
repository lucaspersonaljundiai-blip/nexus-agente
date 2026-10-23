"""Disabled-by-default WSGI boundary for the separate operator login core.

No deployment/configuration discovery or persistent store is supplied. Reverse
proxy/server MUST set trusted scheme/Host, reject ambiguous duplicate raw headers,
and omit query strings/cookies/CSRF/auth codes from access and exception logs.
Repository below must be durable, encrypted and bounded in a reviewed host;
test memory stores do not prove production persistence or cross-worker safety.
"""
from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from typing import Protocol
from urllib.parse import urlsplit
import re
import secrets

from .google_oauth_backend_http import _response
from .google_operator_login import GoogleOperatorLogin,LoginCompletion,LoginRejected,SupervisedFirstAdmin,PREAUTH_COOKIE
from .google_oauth_operator_session import COOKIE_NAME

START_COOKIE='__Host-nexus_operator_start'
_OPAQUE=re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
_NAME=re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def _digest(value):
    if type(value) is not str or not _OPAQUE.fullmatch(value):raise ValueError()
    return sha256(b'nexus-browser-login-v1\x00'+value.encode()).digest()


def _aware(now):
    return type(now) is datetime and now.tzinfo is not None and now.utcoffset() is not None


def _cookies(raw):
    if raw is None or raw=='':return {}
    if (type(raw) is not str or len(raw)>8192 or len(raw.split(';'))>64
            or any(ord(c)<32 or ord(c)>126 for c in raw)):raise ValueError()
    result={}
    for part in raw.split(';'):
        name,separator,value=part.strip(' ').partition('=')
        if (not separator or not _NAME.fullmatch(name) or name in result
                or any(c in value for c in ',"\\ ')):raise ValueError()
        result[name]=value
    return result


@dataclass(frozen=True,repr=False)
class ConsumedStartChallenge:
    expires_at:datetime


@dataclass(frozen=True,repr=False)
class BrowserCallbackState:
    csrf_token:str
    expires_at:datetime


class BrowserLoginStateStore(Protocol):
    """Trusted bounded host persistence, not a login or approval source.

    start cookie + CSRF digest are distinct columns, atomic single-use consume
    after checking current trusted clock. For callbacks store CSRF ENCRYPTED and
    keyed by preauth digest, with expiry. load_callback is read-only: an unrelated
    state from a different URL must not burn a legitimate browser's login. The
    core's atomic take_intent enforces one exchange. Expire records independently;
    never expose a dump, log sensitive values, or persist raw cookie bearer.
    """
    def put_start(self,cookie_digest,csrf_digest,expires_at,now): ...
    def consume_start(self,cookie_digest,csrf_digest,now)->ConsumedStartChallenge: ...
    def put_callback(self,preauth_digest,state:BrowserCallbackState,now): ...
    def load_callback(self,preauth_digest,now)->BrowserCallbackState|None: ...


def application(environ,start_response):
    return _response(start_response,'503 Service Unavailable',{
        'error':'operator_login_not_configured','operator_authenticated':False,
        'google_connected':False,'production_ready':False})


class GoogleOperatorLoginHTTP:
    """GET challenge -> same-origin POST start -> Google GET callback.

    bootstrap is injected only by supervised trusted host, never request fields.
    enabled defaults False independently of the core; no ambient activation.
    JSON challenge/CSRF endpoints require a future reviewed first-party UI.
    No CORS, iframe, arbitrary redirects or client-supplied enrollment are offered.
    """
    def __init__(self,*,core,browser_store,bootstrap=None,
                 clock=lambda:datetime.now(timezone.utc),enabled=False):
        if (type(core) is not GoogleOperatorLogin or type(enabled) is not bool
                or not callable(clock)
                or (bootstrap is not None and type(bootstrap) is not SupervisedFirstAdmin)
                or not all(callable(getattr(browser_store,n,None)) for n in
                           ('put_start','consume_start','put_callback','load_callback'))
                or (enabled and core.enabled is not True)):
            raise ValueError('Invalid login HTTP configuration')
        callback=urlsplit(core.client.redirect_uri)
        if callback.path in ('/operator/login','/operator/login/start'):
            raise ValueError('Dedicated operator callback required')
        self.core,self.browser_store,self.bootstrap=core,browser_store,bootstrap
        self.clock,self.enabled=clock,enabled
        self.origin='https://'+callback.netloc
        self.callback_path=callback.path

    def __call__(self,environ,start_response):
        # Prepare the small buffered response before crossing the WSGI server
        # boundary. Output errors must propagate, never become a second response
        # without exc_info or re-enter application/login error handlers.
        prepared=[]
        def prepare(status,headers):prepared.append((status,headers))
        try:
            body=self._handle(environ,prepare)
            if len(prepared)!=1:raise ValueError()
        except Exception:
            return _response(start_response,'503 Service Unavailable',{
                'error':'operator_login_unavailable','operator_authenticated':False,
                'google_connected':False,'production_ready':False})
        start_response(*prepared[0])
        return body

    def _handle(self,environ,start_response):
        if self.enabled is not True:return application(environ,start_response)
        path,method=environ.get('PATH_INFO'),environ.get('REQUEST_METHOD')
        routes={'/operator/login':'GET','/operator/login/start':'POST',self.callback_path:'GET'}
        if path not in routes:return _response(start_response,'404 Not Found',{'error':'not_found'})
        if method!=routes[path]:return _response(start_response,'405 Method Not Allowed',{
            'error':'method_not_allowed'},[('Allow',routes[path])])
        if (environ.get('wsgi.url_scheme')!='https' or environ.get('HTTP_HOST')!=urlsplit(self.origin).netloc
                or environ.get('HTTP_ORIGIN') not in (None,self.origin)):
            return _response(start_response,'400 Bad Request',{'error':'invalid_origin'})
        if (environ.get('CONTENT_LENGTH','0') not in ('','0') or environ.get('HTTP_TRANSFER_ENCODING')):
            return _response(start_response,'400 Bad Request',{'error':'unexpected_body'})
        query=environ.get('QUERY_STRING','')
        if path!=self.callback_path and query:
            return _response(start_response,'400 Bad Request',{'error':'unexpected_query'})
        try:
            cookies=_cookies(environ.get('HTTP_COOKIE'))
            now=self.clock()
            if not _aware(now):raise ValueError()
        except Exception:
            return _response(start_response,'403 Forbidden',{'error':'login_request_rejected'})
        if path=='/operator/login':
            challenge,csrf=(secrets.token_urlsafe(32) for _ in range(2))
            self.browser_store.put_start(_digest(challenge),_digest(csrf),now+timedelta(minutes=5),now)
            return _response(start_response,'200 OK',{
                'csrf_token':csrf,'operator_authenticated':False,'google_connected':False,
                'production_ready':False},[('Set-Cookie',START_COOKIE+'='+challenge+
                '; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=300')])
        if path=='/operator/login/start':
            try:
                if environ.get('HTTP_ORIGIN')!=self.origin:raise ValueError()
                consumed=self.browser_store.consume_start(_digest(cookies.get(START_COOKIE)),
                    _digest(environ.get('HTTP_X_CSRF_TOKEN')),now)
                # Timestamp after persistence I/O, not request-start only.
                after=self.clock()
                if (type(consumed) is not ConsumedStartChallenge or not _aware(consumed.expires_at)
                        or not _aware(after) or not now<=after<consumed.expires_at):raise ValueError()
                started=self.core.begin(bootstrap=self.bootstrap,
                    previous_session_cookie=cookies.get(COOKIE_NAME))
                preauth=started.preauth_cookie.split(';',1)[0].split('=',1)[1]
                callback_expiry=after+timedelta(minutes=5)
                if self.bootstrap:callback_expiry=min(callback_expiry,self.bootstrap.expires_at)
                self.browser_store.put_callback(_digest(preauth),
                    BrowserCallbackState(started.csrf_token,callback_expiry),after)
                saved=self.clock()
                if not _aware(saved) or not after<=saved<callback_expiry:raise ValueError()
                return _response(start_response,'303 See Other',{
                    'state':'google_login_required','operator_authenticated':False,
                    'google_connected':False,'production_ready':False},[
                    ('Location',started.authorization_url),('Set-Cookie',started.preauth_cookie),
                    ('Set-Cookie',START_COOKIE+'=; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=0')])
            except Exception:
                return _response(start_response,'403 Forbidden',{'error':'login_start_rejected'})
        try:
            preauth=cookies.get(PREAUTH_COOKIE)
            callback=self.browser_store.load_callback(_digest(preauth),now)
            fresh=self.clock()
            if (type(callback) is not BrowserCallbackState or not _aware(callback.expires_at)
                    or not _aware(fresh) or not now<=fresh<callback.expires_at
                    or type(callback.csrf_token) is not str or not _OPAQUE.fullmatch(callback.csrf_token)):
                raise ValueError()
            result=self.core.complete(raw_query=query,preauth_cookie=preauth,csrf_token=callback.csrf_token)
            if type(result) is not LoginCompletion:raise ValueError()
            # Re-check after core work before emitting the cookie to the browser.
            completed=self.clock()
            if not _aware(completed) or not fresh<=completed<min(callback.expires_at,result.session.context.expires_at):
                raise ValueError()
            return _response(start_response,'200 OK',{
                'operator_authenticated':True,'csrf_token':result.csrf_token,
                'google_connected':False,'production_ready':False},[
                ('Set-Cookie',result.session_cookie),('Set-Cookie',result.clear_preauth_cookie)])
        except Exception:
            return _response(start_response,'403 Forbidden',{
                'error':'login_callback_rejected','operator_authenticated':False,
                'google_connected':False})
