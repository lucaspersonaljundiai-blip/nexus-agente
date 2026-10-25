"""Offline-prepared identification only; no principal, login session or grants.

The injected store must durably issue/claim a supervisor challenge, bind it to
an independently protected browser secret, and atomically burn intents before
provider exchange. No memory store, HTTP route, issuer/provisioner or production
adapter is supplied here. Enablement is explicit; default does no I/O.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlsplit
import re
from .google_operator_login import (
    GoogleOperatorLogin, GoogleLoginIdentityVerifier, LoginIntent,
    _aware, _digest, _OPAQUE,
)
from .google_oauth_official_exchange import GoogleWebClientSecret

class IdentificationRejected(PermissionError): pass

@dataclass(frozen=True, repr=False)
class SupervisorChallenge:
    reference: str
    challenge_digest: bytes
    browser_digest: bytes
    created_at: datetime
    expires_at: datetime

@dataclass(frozen=True, repr=False)
class IdentificationIntent:
    login: LoginIntent
    supervision: SupervisorChallenge

@dataclass(frozen=True, repr=False)
class VerifiedIdentityCandidate:
    """Private review material, NOT an approval accepted by login or Calendar."""
    supervision_reference: str
    challenge_digest: bytes
    issuer: str
    subject: str
    verified_at: datetime
    expires_at: datetime
    operator_authenticated: bool = field(default=False, init=False)
    administrator_authorized: bool = field(default=False, init=False)


def _challenge(record, challenge_digest, browser_digest, now):
    if (type(record) is not SupervisorChallenge or type(record.reference) is not str
            or not 1 <= len(record.reference) <= 128
            or any(ord(c)<33 or ord(c)>126 for c in record.reference)
            or record.challenge_digest != challenge_digest
            or record.browser_digest != browser_digest
            or not _aware(record.created_at) or not _aware(record.expires_at)
            or not record.created_at <= now < record.expires_at
            or (record.expires_at-record.created_at).total_seconds()>300):
        raise ValueError()


class _BeginOnlyRepository:
    def __init__(self, store, supervision): self.store,self.supervision=store,supervision
    def put_intent(self, intent, now):
        intent=replace(intent,expires_at=min(intent.expires_at,self.supervision.expires_at))
        self.store.put_identification(IdentificationIntent(intent,self.supervision),now)
    def take_intent(self,*args,**kwargs): raise AssertionError('Identification cannot complete login')
    def commit_login(self,*args,**kwargs): raise AssertionError('Identification cannot authorize login')


class GoogleOperatorIdentification:
    """Reuses login begin + official identity verifier; never login complete.

    claim_supervisor must reject unknown/expired/revoked/consumed challenges and
    mismatched browser without burning the rightful challenge. take_identification
    must atomically burn state after all browser/CSRF/challenge digests match,
    including expired intents. Both use fresh transactional clocks. A failed or
    uncertain write/claim is NOT automatically retried. Provider tokens remain
    transient; candidate requires separate explicit supervisor approval.
    """
    def __init__(self, *, client, verifier, store, flow_factory,
                 clock=lambda:datetime.now(timezone.utc), enabled=False):
        if (type(client) is not GoogleWebClientSecret
                or type(verifier) is not GoogleLoginIdentityVerifier
                or client.client_id != verifier.client_id or type(enabled) is not bool
                or not callable(clock) or not callable(flow_factory)
                or urlsplit(client.redirect_uri).path != '/operator/identify/callback'
                or not all(callable(getattr(store,n,None)) for n in
                    ('claim_supervisor','put_identification','take_identification'))):
            raise ValueError('Explicit isolated identification dependencies required')
        self.client,self.verifier,self.store=client,verifier,store
        self.flow_factory,self.clock,self.enabled=flow_factory,clock,enabled

    def begin(self, *, supervisor_challenge, browser_secret):
        try:
            if not self.enabled:raise ValueError()
            now=self.clock()
            if not _aware(now) or now>=self.verifier.certificates_valid_until:raise ValueError()
            challenge=_digest(b'identification-supervisor',supervisor_challenge)
            browser=_digest(b'identification-browser',browser_secret)
            record=self.store.claim_supervisor(challenge,browser,now)
            fresh=self.clock()
            if not _aware(fresh) or fresh<now:raise ValueError()
            _challenge(record,challenge,browser,fresh)
            core=GoogleOperatorLogin(client=self.client,verifier=self.verifier,
                repository=_BeginOnlyRepository(self.store,record),
                flow_factory=self.flow_factory,clock=self.clock,enabled=True)
            started=core.begin()
            final=self.clock()
            if not _aware(final) or not fresh<=final<record.expires_at:raise ValueError()
            return replace(started, preauth_cookie=started.preauth_cookie.replace(
                "__Host-nexus_operator_login=", "__Host-nexus_operator_identification=", 1))
        except Exception:
            raise IdentificationRejected('Identification start rejected') from None

    def complete(self, *, raw_query, preauth_cookie, csrf_token,
                 supervisor_challenge, browser_secret):
        try:
            if not self.enabled:raise ValueError()
            now=self.clock()
            if not _aware(now):raise ValueError()
            if (type(raw_query) is not str or not 1<=len(raw_query)<=8192
                    or any(ord(c)<33 or ord(c)>126 for c in raw_query)
                    or re.search(r'%(?![0-9a-fA-F]{2})',raw_query)):raise ValueError()
            fields=parse_qsl(raw_query,keep_blank_values=True,strict_parsing=True,
                encoding='utf-8',errors='strict',max_num_fields=12)
            params=dict(fields)
            # Optional response issuer is checked exactly, never used as identity proof.
            if (len(params)!=len(fields) or not set(params)<={'state','code','error','scope','authuser','prompt','hd','iss'}
                    or any(not v or any(ord(c)<32 or ord(c)==127 for c in v) for v in params.values())
                    or ('iss' in params and params['iss']!='https://accounts.google.com')
                    or ('scope' in params and params['scope']!='openid')):raise ValueError()
            challenge=_digest(b'identification-supervisor',supervisor_challenge)
            browser=_digest(b'identification-browser',browser_secret)
            state=_digest(b'login-state',params.get('state'))
            preauth=_digest(b'login-preauth',preauth_cookie);csrf=_digest(b'login-csrf',csrf_token)
            record=self.store.take_identification(state,preauth,csrf,challenge,browser,now)
            if type(record) is not IdentificationIntent:raise ValueError()
            intent=record.login
            fresh=self.clock()
            if not _aware(fresh) or fresh<now:raise ValueError()
            _challenge(record.supervision,challenge,browser,fresh)
            if (type(intent) is not LoginIntent or intent.profile!='nexus-google-operator-login-v1'
                    or intent.bootstrap is not None or intent.previous_session_digest is not None
                    or type(intent.nonce) is not str or not _OPAQUE.fullmatch(intent.nonce)
                    or type(intent.verifier) is not str or not _OPAQUE.fullmatch(intent.verifier)
                    or intent.client_id!=self.client.client_id or intent.redirect_uri!=self.client.redirect_uri
                    or not intent.created_at<=now<=fresh<intent.expires_at
                    or intent.state_digest!=state or intent.preauth_digest!=preauth or intent.csrf_digest!=csrf
                    or fresh>=self.verifier.certificates_valid_until or 'error' in params
                    or type(params.get('code')) is not str or not 10<=len(params['code'])<=4096):raise ValueError()
            deadline=min(intent.expires_at,record.supervision.expires_at,self.verifier.certificates_valid_until)
            config={'web':{'client_id':self.client.client_id,'client_secret':self.client.client_secret,
                'auth_uri':'https://accounts.google.com/o/oauth2/v2/auth','token_uri':'https://oauth2.googleapis.com/token',
                'redirect_uris':[self.client.redirect_uri]}}
            flow=self.flow_factory(config,scopes=['openid'],state=params['state'],code_verifier=intent.verifier)
            flow.redirect_uri=self.client.redirect_uri
            # Construction can block; never exchange a burned/expired intent.
            before_fetch=self.clock()
            if not _aware(before_fetch) or not fresh<=before_fetch<deadline:raise ValueError()
            flow.fetch_token(code=params['code'],code_verifier=intent.verifier)
            credentials=flow.credentials
            if set(credentials.granted_scopes or ())!={'openid'} or getattr(credentials,'refresh_token',None) is not None:raise ValueError()
            after=self.clock()
            if not _aware(after) or not before_fetch<=after<deadline:raise ValueError()
            issuer,subject,expiry=self.verifier.verify(id_token=credentials.id_token,
                access_token=credentials.token,nonce=intent.nonce,now=after)
            final=self.clock()
            if not _aware(final) or not after<=final<min(deadline,expiry):raise ValueError()
            return VerifiedIdentityCandidate(record.supervision.reference,challenge,issuer,subject,final,min(deadline,expiry))
        except Exception:
            raise IdentificationRejected('Identification rejected; restart or reconcile') from None
