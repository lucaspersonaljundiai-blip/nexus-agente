"""Isolated identification HTTP only; no public supervisor issuer or enrollment.

Host must provision a short-lived challenge bound to the dedicated Secure,
HttpOnly, SameSite=Lax browser cookie beforehand. Neither is issued here.
The private candidate sink MUST NOT promote a candidate to approval/session.
No production sink, host route, proxy trust or activation is supplied.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlsplit
import secrets

from .google_oauth_backend_http import _response
from .google_operator_identification import GoogleOperatorIdentification, VerifiedIdentityCandidate
from .google_operator_login_http import (
    _cookies, _aware, _OPAQUE, BrowserCallbackState, ConsumedStartChallenge,
)

BROWSER_COOKIE = '__Host-nexus_identification_browser'
START_COOKIE = '__Host-nexus_identification_start'
PREAUTH_COOKIE = '__Host-nexus_operator_identification'
BASE = '/operator/identify'


def _opaque(value):
    if type(value) is not str or not _OPAQUE.fullmatch(value):
        raise ValueError()
    return value


def _key(label, value, browser):
    return sha256(b'nexus-identification-http-v1\x00' + label + b'\x00' +
                  _opaque(value).encode() + b'\x00' + _opaque(browser).encode()).digest()


def _reply(start_response, status, payload, headers=()):
    return _response(start_response, status, dict(payload,
        operator_authenticated=False, administrator_authorized=False,
        google_connected=False, production_ready=False), list(headers))


class GoogleOperatorIdentificationHTTP:
    """Trusted, pre-provisioned ceremony; default closed, no ambient config.

    supervisor_challenge is SERVER injection, never URL/form/header input.
    browser_store reuses the existing encrypted browser-state persistence.
    candidate_sink(candidate) is private review intake only, not approval. It
    must persist bounded TTL data and return True only after definite success.
    No automatic retries are made after uncertain claims, exchange or intake.
    """
    def __init__(self, *, core, browser_store, supervisor_challenge,
                 candidate_sink, clock=lambda: datetime.now(timezone.utc), enabled=False):
        if (type(core) is not GoogleOperatorIdentification or type(enabled) is not bool
                or not callable(clock) or not callable(candidate_sink)
                or not all(callable(getattr(browser_store, n, None)) for n in
                    ('put_start', 'consume_start', 'put_callback', 'load_callback'))
                or (enabled and core.enabled is not True)):
            raise ValueError('Explicit identification HTTP dependencies required')
        _opaque(supervisor_challenge)
        callback = urlsplit(core.client.redirect_uri)
        if callback.scheme != 'https' or callback.path != BASE + '/callback':
            raise ValueError('Dedicated HTTPS identification callback required')
        self.core, self.browser_store = core, browser_store
        self._challenge, self._sink = supervisor_challenge, candidate_sink
        self.clock, self.enabled = clock, enabled
        self.origin = 'https://' + callback.netloc

    def __call__(self, environ, start_response):
        prepared = []
        try:
            body = self._handle(environ, lambda status, headers: prepared.append((status, headers)))
            if len(prepared) != 1:
                raise ValueError()
        except Exception:
            return _reply(start_response, '503 Service Unavailable',
                          {'error': 'identification_unavailable'})
        # Server output errors propagate, never restart application work.
        start_response(*prepared[0])
        return body

    def _handle(self, environ, start_response):
        if not self.enabled:
            return _reply(start_response, '503 Service Unavailable',
                          {'error': 'identification_not_configured'})
        routes = {BASE: 'GET', BASE + '/start': 'POST', BASE + '/callback': 'GET'}
        path, method = environ.get('PATH_INFO'), environ.get('REQUEST_METHOD')
        if path not in routes:
            return _reply(start_response, '404 Not Found', {'error': 'not_found'})
        if method != routes[path]:
            return _reply(start_response, '405 Method Not Allowed',
                          {'error': 'method_not_allowed'}, [('Allow', routes[path])])
        if (environ.get('wsgi.url_scheme') != 'https'
                or environ.get('HTTP_HOST') != urlsplit(self.origin).netloc
                or environ.get('HTTP_ORIGIN') not in (None, self.origin)):
            return _reply(start_response, '400 Bad Request', {'error': 'invalid_origin'})
        if (environ.get('CONTENT_LENGTH', '0') not in ('', '0')
                or environ.get('HTTP_TRANSFER_ENCODING')):
            return _reply(start_response, '400 Bad Request', {'error': 'unexpected_body'})
        query = environ.get('QUERY_STRING', '')
        if path != BASE + '/callback' and query:
            return _reply(start_response, '400 Bad Request', {'error': 'unexpected_query'})
        try:
            cookies = _cookies(environ.get('HTTP_COOKIE'))
            browser = _opaque(cookies.get(BROWSER_COOKIE))
            now = self.clock()
            if not _aware(now):
                raise ValueError()
            if path == BASE:
                start, csrf = (secrets.token_urlsafe(32) for _ in range(2))
                expiry = now + timedelta(minutes=5)
                self.browser_store.put_start(_key(b'start', start, browser),
                    _key(b'csrf', csrf, browser), expiry, now)
                after = self.clock()
                if not _aware(after) or not now <= after < expiry:
                    raise ValueError()
                return _reply(start_response, '200 OK', {'csrf_token': csrf}, [
                    ('Set-Cookie', START_COOKIE + '=' + start +
                     '; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=300')])
            if path == BASE + '/start':
                if environ.get('HTTP_ORIGIN') != self.origin:
                    raise ValueError()
                consumed = self.browser_store.consume_start(
                    _key(b'start', cookies.get(START_COOKIE), browser),
                    _key(b'csrf', environ.get('HTTP_X_CSRF_TOKEN'), browser), now)
                fresh = self.clock()
                if (type(consumed) is not ConsumedStartChallenge
                        or not _aware(consumed.expires_at) or not _aware(fresh)
                        or not now <= fresh < consumed.expires_at):
                    raise ValueError()
                started = self.core.begin(supervisor_challenge=self._challenge,
                                          browser_secret=browser)
                after = self.clock()
                if not _aware(after) or not fresh <= after < consumed.expires_at:
                    raise ValueError()
                preauth = started.preauth_cookie.split(';', 1)[0].split('=', 1)[1]
                self.browser_store.put_callback(_key(b'callback', preauth, browser),
                    BrowserCallbackState(started.csrf_token, consumed.expires_at), after)
                saved = self.clock()
                if not _aware(saved) or not after <= saved < consumed.expires_at:
                    raise ValueError()
                return _reply(start_response, '303 See Other',
                    {'state': 'google_identification_required'}, [
                    ('Location', started.authorization_url), ('Set-Cookie', started.preauth_cookie),
                    ('Set-Cookie', START_COOKIE + '=; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=0')])
            preauth = _opaque(cookies.get(PREAUTH_COOKIE))
            callback = self.browser_store.load_callback(_key(b'callback', preauth, browser), now)
            fresh = self.clock()
            if (type(callback) is not BrowserCallbackState or not _aware(callback.expires_at)
                    or not _aware(fresh) or not now <= fresh < callback.expires_at):
                raise ValueError()
            _opaque(callback.csrf_token)
            candidate = self.core.complete(raw_query=query, preauth_cookie=preauth,
                csrf_token=callback.csrf_token, supervisor_challenge=self._challenge,
                browser_secret=browser)
            after = self.clock()
            if (type(candidate) is not VerifiedIdentityCandidate
                    or candidate.operator_authenticated or candidate.administrator_authorized
                    or not _aware(candidate.verified_at) or not _aware(candidate.expires_at)
                    or not _aware(after)
                    or not fresh <= candidate.verified_at <= after < min(candidate.expires_at, callback.expires_at)):
                raise ValueError()
            if self._sink(candidate) is not True:
                raise ValueError()
            final = self.clock()
            if not _aware(final) or not after <= final < min(candidate.expires_at, callback.expires_at):
                raise ValueError()
            return _reply(start_response, '200 OK', {'state': 'awaiting_private_supervisor_review'}, [
                ('Set-Cookie', PREAUTH_COOKIE + '=; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age=0')])
        except Exception:
            return _reply(start_response, '403 Forbidden', {'error': 'identification_rejected'})
