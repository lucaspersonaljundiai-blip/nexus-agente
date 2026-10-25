"""Opt-in WSGI gate for signed, read-only GitHub identity checks. No server startup."""
from dataclasses import dataclass
import hashlib
import math
import re
import threading
import time

from analyst.operational import identity_preflight
from analyst.operational.github_bridge import Ed25519Verifier
from analyst.operational.runtime import canonical, parse

DOMAIN = b'nexus-identity-read-v1\0'
FIELDS = {'operation', 'audience', 'account_login', 'account_id',
          'authorization_id', 'issued_at', 'expires_at'}
PATH = '/admin/github-identity-read'
MAX_BODY = 4096


@dataclass(frozen=True)
class Trust:
    audience: str
    account_login: str
    account_id: int
    public_key: bytes


class IdentityAdmin:
    """Host owns trust/capability, WSGI mounting and request-read timeouts.

    Cap is lifetime attempts per instance (1..10); one instance per process.
    Restart/multiple processes reset or multiply controls. Only outbound GET is
    allowed; no durable replay guarantee, task admission or outbound POST here.
    """
    authorization_fields = FIELDS
    domain = DOMAIN
    path = PATH
    operation = 'github_identity_read'

    def __init__(self, *, enabled=False, trust=None, authorization_header=None,
                 max_attempts=3, clock=time.time, capability_kind=None):
        self.active = False
        self.lock = threading.Lock()
        self.cache = {}
        self.attempts = 0
        if enabled is not True:
            return
        try:
            if (capability_kind != 'github_user' or type(capability_kind) is not str
                    or type(trust) is not Trust or type(trust.audience) is not str
                    or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', trust.audience)
                    or type(trust.account_login) is not str
                    or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}', trust.account_login)
                    or type(trust.account_id) is not int or trust.account_id <= 0
                    or type(trust.public_key) is not bytes or len(trust.public_key) != 32
                    or not callable(authorization_header) or not callable(clock)
                    or type(max_attempts) is not int or not 1 <= max_attempts <= 10):
                return
            self.verifier = Ed25519Verifier(trust.public_key)
            self.trust, self.header = trust, authorization_header
            self.clock, self.limit = clock, max_attempts
            self.active = True
        except Exception:
            pass  # Incomplete/invalid trust disables the route without diagnostics.

    def validate(self, auth):
        if type(auth) is not dict or auth.keys() != self.authorization_fields:
            raise ValueError()
        now = self.clock()
        if type(now) not in (int, float) or not math.isfinite(now):
            raise ValueError()
        if (any(type(auth[k]) is not str for k in
                ('operation','audience','account_login','authorization_id'))
                or any(type(auth[k]) is not int for k in ('account_id','issued_at','expires_at'))
                or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',auth['authorization_id'])
                or auth['operation'] != self.operation
                or auth['audience'] != self.trust.audience
                or auth['account_login'] != self.trust.account_login
                or auth['account_id'] != self.trust.account_id
                or not 0 < auth['issued_at'] <= now < auth['expires_at']
                or not 0 < auth['expires_at'] - auth['issued_at'] <= 60):
            raise ValueError()
        return now

    def empty_result(self):
        return {'status':'unverified','http_status':None,'account_matches':False}

    def perform_read(self):
        return identity_preflight.run_once(enabled=True,
            authorization_header=self.header, expected_login=self.trust.account_login,
            expected_id=self.trust.account_id)

    def sanitize_result(self, checked):
        result = self.empty_result()
        if type(checked) is dict:
            code = checked.get('http_status')
            if type(code) is int and 100 <= code <= 599:
                result['http_status'] = code
            if code == 200 and checked.get('status') == 'verified' and checked.get('account_matches') is True:
                result.update(status='verified',account_matches=True)
        return result

    @staticmethod
    def respond(start_response, status, result):
        body = canonical(result).encode()
        start_response(status, [('Content-Type','application/json'),
            ('Content-Length',str(len(body))),('Cache-Control','no-store'),
            ('X-Content-Type-Options','nosniff')])
        return [body]

    def __call__(self, environ, start_response):
        reply = lambda status, value: self.respond(start_response,status,value)
        if environ.get('PATH_INFO') == '/health' and environ.get('REQUEST_METHOD') == 'GET':
            return reply('200 OK',{'status':'ok'})
        if environ.get('PATH_INFO') != self.path:
            return reply('404 Not Found',{'status':'not_found'})
        if not self.active:
            return reply('503 Service Unavailable',{'status':'disabled'})
        if environ.get('REQUEST_METHOD') != 'POST':
            return reply('405 Method Not Allowed',{'status':'method_not_allowed'})
        try:
            size = environ.get('CONTENT_LENGTH','')
            if (type(size) is not str or not re.fullmatch(r'[0-9]{1,4}',size)
                    or not 0 < int(size) <= MAX_BODY
                    or environ.get('CONTENT_TYPE') != 'application/json'
                    or environ.get('QUERY_STRING','') or environ.get('HTTP_TRANSFER_ENCODING')):
                raise ValueError()
            raw = environ['wsgi.input'].read(int(size))
            if type(raw) is not bytes or len(raw) != int(size):
                raise ValueError()
            body = parse(raw)
            if type(body) is not dict or body.keys() != {'authorization','signature_hex'}:
                raise ValueError()
            auth, signature = body['authorization'], body['signature_hex']
            self.validate(auth)
            if type(signature) is not str or not re.fullmatch('[0-9a-f]{128}',signature):
                raise ValueError()
            signed = self.domain + canonical(auth).encode()
            self.verifier(signed, bytes.fromhex(signature))
            digest = hashlib.sha256(signed).hexdigest()
        except Exception:
            return reply('403 Forbidden',{'status':'rejected'})
        if not self.lock.acquire(blocking=False):
            return reply('429 Too Many Requests',{'status':'busy'})
        try:
            # Revalidate after verification/admission; cached calls must still be valid.
            try:
                now = self.validate(auth)
            except Exception:
                return reply('403 Forbidden',{'status':'rejected'})
            self.cache = {k:v for k,v in self.cache.items() if v[0] > now}
            key = auth['authorization_id']
            previous = self.cache.get(key)
            if previous:
                if previous[1] != digest:
                    return reply('409 Conflict',{'status':'authorization_conflict'})
                return reply('200 OK',previous[2])
            if self.attempts >= self.limit:
                return reply('429 Too Many Requests',{'status':'attempt_limit'})
            self.attempts += 1
            result = self.empty_result()
            # Reserve even failures before callback: no automatic retry for this ID.
            self.cache[key] = (auth['expires_at'],digest,result)
            try:
                result.update(self.sanitize_result(self.perform_read()))
            except Exception:
                pass
            return reply('200 OK',result)
        finally:
            self.lock.release()

