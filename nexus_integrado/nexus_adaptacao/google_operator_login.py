"""Separate Google OIDC login core; no Calendar scope and no deployed login.

All persistence is an explicit transactional host interface. No implementation
or schema for production is supplied. The test repository is only a locked fake.
A first administrator requires prior supervised subject enrollment: never accept
an email, domain, authuser or first-arrival account as authorization. Production
must independently supply that approval, official rotating Google certificates,
confidential client, transport and durable state/session/bootstrap transactions.
No ambient secret loading, grant activation, network or migration on import.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from base64 import urlsafe_b64encode
from types import MappingProxyType
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit
import re
import secrets
import logging

from .google_oauth_backend_http import OperatorContext
from .google_oauth_operator_session import AuthenticatedOperatorSession, COOKIE_NAME
from .google_oauth_official_exchange import GoogleWebClientSecret

PREAUTH_COOKIE = '__Host-nexus_operator_login'
_OPAQUE = re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
_SCOPE = ('openid',)


class LoginRejected(PermissionError):
    """All public failures omit provider payloads, secrets and identity details."""


def _aware(now):
    return type(now) is datetime and now.tzinfo is not None and now.utcoffset() is not None


def _text(value):
    return type(value) is str and 1 <= len(value) <= 512 and all(ord(c)>=32 and ord(c)!=127 for c in value)


def _digest(purpose, value):
    if type(value) is not str or not _OPAQUE.fullmatch(value):
        raise ValueError()
    return sha256(purpose + b'\x00' + value.encode('ascii')).digest()


def session_digest(value):
    """Exactly the domain used by the existing session resolver."""
    return _digest(b'nexus-operator-session-v1', value)


@dataclass(frozen=True, repr=False)
class SupervisedFirstAdmin:
    """Host-approved enrollment record; NOT browser claims or an approval API.

    expected_subject must be independently established Google sub. This object
    never turns email into sub and never grants approval merely by construction.
    Repository must atomically validate its approved, unexpired, unconsumed row.
    """
    approval_id: str
    expected_subject: str
    operator_id: str
    clinic_id: str
    calendar_id: str
    expires_at: datetime

    def __post_init__(self):
        if (not all(_text(v) for v in (self.approval_id,self.expected_subject,
                 self.operator_id,self.clinic_id,self.calendar_id))
                or not _aware(self.expires_at)):
            raise ValueError('Invalid supervised enrollment')


@dataclass(frozen=True, repr=False)
class LoginIntent:
    state_digest: bytes
    preauth_digest: bytes
    csrf_digest: bytes
    nonce: str
    verifier: str
    client_id: str
    redirect_uri: str
    created_at: datetime
    expires_at: datetime
    bootstrap: SupervisedFirstAdmin | None
    previous_session_digest: bytes | None
    profile: str = 'nexus-google-operator-login-v1'


@dataclass(frozen=True, repr=False)
class LoginStart:
    """Host should deliver cookie/CSRF via no-store HTTPS response, never logs."""
    authorization_url: str
    preauth_cookie: str
    csrf_token: str
    # No Calendar read or grant; this URL alone is not authentication.


@dataclass(frozen=True, repr=False)
class LoginCompletion:
    session_cookie: str
    clear_preauth_cookie: str
    csrf_token: str
    session: AuthenticatedOperatorSession


class OperatorLoginRepository(Protocol):
    """Required durable server-side semantics; implementations need own tests.

    put_intent stores encrypted PKCE/nonce, finite expiry and full trusted intent.
    take_intent atomically burns state BEFORE provider exchange, only when all
    state/preauth/CSRF digests match; foreign browsers cannot consume it.
    commit_login is ONE durable transaction: verify principal authorization;
    for bootstrap verify exact approval record, subject and expiry, consume it
    once, enforce first-admin uniqueness by clinic AND issuer/subject (no
    replacement of an existing principal), create principal; for normal
    login require an existing active approved principal. Validate previous session
    ownership, revoke it, invalidate preauth, insert the new session bound to the
    verified subject. No auto-enrollment, upsert, retry or partial commit. Unknown
    commit outcome requires supervised reconciliation; do not mint on retry.
    deadline is an absolute upper bound, NOT an attestation that time is current.
    Implementation MUST read its own trusted transaction clock after lock waits,
    before mutations and immediately before COMMIT, rejecting/rolling back when
    deadline has passed. The caller's now is only a lower-bound audit timestamp.
    No automatic compensation or retry after uncertain commit. If the commit
    returns after the deadline, the core withholds the bearer and requires
    supervised reconciliation, even if storage reports a completed write.
    Store only digests of bearer cookies. Match issuer AND subject in principals.
    No supplied identity, bootstrap object or receipt is itself proof of approval.
    """
    def put_intent(self, intent: LoginIntent, now: datetime) -> None: ...
    def take_intent(self, state_digest: bytes, preauth_digest: bytes,
                    csrf_digest: bytes, now: datetime) -> LoginIntent: ...
    def commit_login(self, *, intent: LoginIntent, issuer: str, subject: str,
                     session_digest: bytes, session_id: str, csrf_token: str,
                     now: datetime, expires_at: datetime,
                     deadline: datetime) -> AuthenticatedOperatorSession: ...


class GoogleLoginIdentityVerifier:
    """Google official JWT verification for LOGIN, independent of Calendar grants."""
    def __init__(self, *, client_id, certificates, certificates_valid_until):
        if (not _text(client_id) or not _aware(certificates_valid_until)
                or type(certificates) is not dict or not 1 <= len(certificates) <= 32
                or any(not _text(k) or type(v) is not str or not 32<=len(v)<=16384
                       for k,v in certificates.items())):
            raise ValueError('Invalid login verifier configuration')
        self.client_id=client_id
        self.certificates=MappingProxyType(dict(certificates))
        self.certificates_valid_until=certificates_valid_until

    def verify(self, *, id_token, nonce, access_token, now):
        try:
            if (not _aware(now) or now>=self.certificates_valid_until
                    or type(id_token) is not str or not 1<=len(id_token)<=16384
                    or type(nonce) is not str or not _OPAQUE.fullmatch(nonce)):
                raise ValueError()
            from google.auth import jwt
            header=jwt.decode_header(id_token)
            if (header.get('alg')!='RS256' or header.get('kid') not in self.certificates
                    or any(k in header for k in ('crit','jku','jwk','x5u'))):
                raise ValueError()
            claims=jwt.decode(id_token, certs=dict(self.certificates), verify=True,
                              audience=self.client_id, clock_skew_in_seconds=0)
            if (claims.get('iss') not in ('accounts.google.com','https://accounts.google.com')
                    or claims.get('aud')!=self.client_id
                    or ('azp' in claims and claims['azp']!=self.client_id)
                    or type(claims.get('iat')) is not int or type(claims.get('exp')) is not int
                    or not claims['iat']<=now.timestamp()<claims['exp']
                    or ('nbf' in claims and (type(claims['nbf']) is not int or claims['nbf']>now.timestamp()))
                    or not _text(claims.get('sub')) or len(claims['sub'])>255
                    or not claims['sub'].isascii()
                    or type(claims.get('nonce')) is not str
                    or not secrets.compare_digest(claims['nonce'].encode(),nonce.encode())):
                raise ValueError()
            # Google documents at_hash in server flow with access_token. Keep
            # strict grant binding even though this login never stores that token.
            if 'at_hash' not in claims:raise ValueError()
            if 'at_hash' in claims:
                if type(access_token) is not str or not 1<=len(access_token)<=8192:
                    raise ValueError()
                expected=urlsafe_b64encode(sha256(access_token.encode('ascii')).digest()[:16]).rstrip(b'=').decode()
                if type(claims['at_hash']) is not str or not secrets.compare_digest(claims['at_hash'],expected):
                    raise ValueError()
            return 'https://accounts.google.com',claims['sub'],datetime.fromtimestamp(claims['exp'],timezone.utc)
        except Exception:
            raise LoginRejected('Google operator identity rejected') from None


def official_google_login_flow(config, **kwargs):
    """Explicit opt-in adapter; calling it may precede a real provider exchange.

    Never called by default, on import or during disabled setup. A reviewed host
    must opt into this transport only after credentials/consent authorization.
    """
    from google_auth_oauthlib.flow import Flow
    return Flow.from_client_config(config, **kwargs)


class GoogleOperatorLogin:
    """Server core, disabled by default; not an exposed HTTP login application.

    Host must enforce HTTPS, fixed origin, CSRF-protected POST before begin;
    store the returned CSRF token only in its protected prelogin server context;
    pass callback values + preauth cookie through strict HTTP parsing. The core
    itself binds all three digests. Never place CSRF/session bearer in callback
    URL. It is deliberately separate from Calendar OAuth and its OperatorContext.
    """
    def __init__(self, *, client, verifier, repository, flow_factory,
                 clock=lambda:datetime.now(timezone.utc), enabled=False,
                 app_session_seconds=None):
        if (type(client) is not GoogleWebClientSecret
                or type(verifier) is not GoogleLoginIdentityVerifier
                or verifier.client_id!=client.client_id
                or not all(callable(getattr(repository,n,None)) for n in
                           ('put_intent','take_intent','commit_login'))
                or not callable(flow_factory) or not callable(clock)
                or type(enabled) is not bool
                or (app_session_seconds is not None and
                    (type(app_session_seconds) is not int or app_session_seconds not in (7200,8100,86400)))
                or urlsplit(client.redirect_uri).path.startswith('/oauth/google/')):
            raise ValueError('Invalid isolated login configuration')
        self.client,self.verifier,self.repository=client,verifier,repository
        self.flow_factory,self.clock,self.enabled=flow_factory,clock,enabled
        # Reviewed host opt-in only; never accept this value from a request.
        # This grants NO Calendar authority and does not renew an existing session.
        self.app_session_seconds=app_session_seconds

    def begin(self, *, bootstrap=None, previous_session_cookie=None):
        try:
            if self.enabled is not True: raise ValueError()
            now=self.clock()
            if (not _aware(now) or now>=self.verifier.certificates_valid_until
                    or (bootstrap is not None and (type(bootstrap) is not SupervisedFirstAdmin
                                                  or now>=bootstrap.expires_at))):
                raise ValueError()
            state,preauth,csrf,nonce,pkce=(secrets.token_urlsafe(32) for _ in range(5))
            expiry=now+timedelta(minutes=5)
            if bootstrap:expiry=min(expiry,bootstrap.expires_at)
            intent=LoginIntent(_digest(b'login-state',state),_digest(b'login-preauth',preauth),
                _digest(b'login-csrf',csrf),nonce,pkce,self.client.client_id,self.client.redirect_uri,
                now,expiry,bootstrap,session_digest(previous_session_cookie) if previous_session_cookie is not None else None)
            self.repository.put_intent(intent,now)
            params=dict(client_id=self.client.client_id,redirect_uri=self.client.redirect_uri,
                response_type='code',scope='openid',state=state,nonce=nonce,
                code_challenge=urlsafe_b64encode(sha256(pkce.encode()).digest()).rstrip(b'=').decode(),
                code_challenge_method='S256',access_type='online',prompt='select_account')
            return LoginStart('https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(params),
                PREAUTH_COOKIE+'='+preauth+'; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age=300',csrf)
        except Exception:
            raise LoginRejected('Operator login unavailable') from None

    def complete(self, *, raw_query, preauth_cookie, csrf_token):
        stage = 'callback_input'
        try:
            if self.enabled is not True:raise ValueError()
            now=self.clock()
            if not _aware(now):raise ValueError()
            if (type(raw_query) is not str or not 1<=len(raw_query)<=8192
                    or any(ord(c)<33 or ord(c)>126 for c in raw_query)
                    or re.search(r'%(?![0-9a-fA-F]{2})',raw_query)):
                raise ValueError()
            fields=parse_qsl(raw_query,keep_blank_values=True,strict_parsing=True,
                             encoding='utf-8',errors='strict',max_num_fields=12)
            params=dict(fields)
            # Optional response issuer is checked exactly, never used as identity proof.
            if (len(params)!=len(fields) or not set(params)<={'state','code','error','scope','authuser','prompt','hd','iss'}
                    or any(not v or any(ord(c)<32 or ord(c)==127 for c in v) for v in params.values())
                    or ('iss' in params and params['iss']!='https://accounts.google.com')
                    or ('scope' in params and params['scope']!='openid')):
                raise ValueError()
            stage = 'claim_intent'
            intent=self.repository.take_intent(_digest(b'login-state',params.get('state')),
                _digest(b'login-preauth',preauth_cookie),_digest(b'login-csrf',csrf_token),now)
            if (type(intent) is not LoginIntent or intent.profile!='nexus-google-operator-login-v1'
                    or type(intent.nonce) is not str or not _OPAQUE.fullmatch(intent.nonce)
                    or type(intent.verifier) is not str or not _OPAQUE.fullmatch(intent.verifier)
                    or intent.client_id!=self.client.client_id or intent.redirect_uri!=self.client.redirect_uri
                    or not intent.created_at<=now<intent.expires_at
                    or intent.state_digest!=_digest(b'login-state',params.get('state'))
                    or intent.preauth_digest!=_digest(b'login-preauth',preauth_cookie)
                    or intent.csrf_digest!=_digest(b'login-csrf',csrf_token)
                    or 'error' in params or type(params.get('code')) is not str
                    or not 10<=len(params['code'])<=4096):
                raise ValueError()
            # Store locks/commit can consume the whole login window. Do not
            # contact the provider using request-start time after that I/O.
            stage = 'intent_validity'
            claimed_now=self.clock()
            if (not _aware(claimed_now) or not now<=claimed_now<intent.expires_at
                    or claimed_now>=self.verifier.certificates_valid_until
                    or (intent.bootstrap and claimed_now>=intent.bootstrap.expires_at)):raise ValueError()
            now=claimed_now
            config={'web':{'client_id':self.client.client_id,'client_secret':self.client.client_secret,
                'auth_uri':'https://accounts.google.com/o/oauth2/v2/auth',
                'token_uri':'https://oauth2.googleapis.com/token','redirect_uris':[self.client.redirect_uri]}}
            flow=self.flow_factory(config,scopes=list(_SCOPE),state=params['state'],code_verifier=intent.verifier)
            flow.redirect_uri=self.client.redirect_uri
            before_fetch=self.clock()
            if (not _aware(before_fetch) or not now<=before_fetch<intent.expires_at
                    or before_fetch>=self.verifier.certificates_valid_until
                    or (intent.bootstrap and before_fetch>=intent.bootstrap.expires_at)):raise ValueError()
            now=before_fetch
            stage = 'token_exchange'
            flow.fetch_token(code=params['code'],code_verifier=intent.verifier)
            credentials=flow.credentials
            # No Calendar scopes, even if previous app consent had broader grants.
            stage = 'login_scope_contract'
            if (set(credentials.granted_scopes or ())!={'openid'}
                    or getattr(credentials,'refresh_token',None) is not None):raise ValueError()
            after=self.clock()
            if not _aware(after) or not now<=after<intent.expires_at:raise ValueError()
            stage = 'identity_verification'
            issuer,subject,token_expiry=self.verifier.verify(id_token=credentials.id_token,
                access_token=credentials.token,nonce=intent.nonce,now=after)
            if intent.bootstrap and (subject!=intent.bootstrap.expected_subject
                                      or after>=intent.bootstrap.expires_at):raise ValueError()
            token,session_id,csrf=(secrets.token_urlsafe(32) for _ in range(3))
            expiry=(min(after+timedelta(minutes=15),token_expiry)
                    if self.app_session_seconds is None
                    else after+timedelta(seconds=self.app_session_seconds))
            # The ID token must remain valid throughout authentication/commit,
            # even when the subsequently established app session lasts longer.
            deadline=min(intent.expires_at,expiry,token_expiry)
            if intent.bootstrap:deadline=min(deadline,intent.bootstrap.expires_at)
            commit_requested_at=self.clock()
            if (not _aware(commit_requested_at) or not after<=commit_requested_at<deadline
                    or commit_requested_at>=self.verifier.certificates_valid_until):raise ValueError()
            # Repository must enforce deadline using its own fresh transactional
            # clock, not this timestamp. Unknown outcome is never retried here.
            stage = 'session_commit'
            record=self.repository.commit_login(intent=intent,issuer=issuer,subject=subject,
                session_digest=session_digest(token),session_id=session_id,csrf_token=csrf,
                now=commit_requested_at,expires_at=expiry,deadline=deadline)
            stage = 'session_readback'
            committed_now=self.clock()
            if (not _aware(committed_now)
                    or not commit_requested_at<=committed_now<deadline):raise ValueError()
            if (type(record) is not AuthenticatedOperatorSession or record.revoked is not False
                    or type(record.google_link_authorized) is not bool
                    or type(record.context) is not OperatorContext
                    or record.context.expected_google_account!=subject
                    or record.context.session_id!=session_id or record.context.csrf_token!=csrf
                    or record.context.expires_at!=expiry or not _aware(record.authenticated_at)
                    or not commit_requested_at<=record.authenticated_at<=committed_now):raise ValueError()
            if intent.bootstrap:
                for field in ('operator_id','clinic_id','calendar_id'):
                    if getattr(record.context,field)!=getattr(intent.bootstrap,field):raise ValueError()
            return LoginCompletion(COOKIE_NAME+'='+token+'; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age='+str(int((expiry-committed_now).total_seconds())),
                PREAUTH_COOKIE+'=; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age=0',csrf,record)
        except Exception:
            # Only a finite literal stage leaves the boundary. Never log the
            # exception, callback, identity, cookies, claims or credential values.
            allowed = {'callback_input', 'claim_intent', 'intent_validity',
                       'token_exchange', 'login_scope_contract', 'identity_verification',
                       'session_commit', 'session_readback'}
            try:
                safe_stage = stage if type(stage) is str and stage in allowed else 'unknown'
                logging.getLogger(__name__).warning('operator_login_failed stage=%s', safe_stage)
            except Exception:
                pass
            raise LoginRejected('Operator login rejected; restart or reconcile') from None



