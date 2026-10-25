"""Opt-in, fixed-destination identity transport; no keys or GitHub credentials.

The child preserves the operator's existing proxy/CA selection. It never adds a
route, disables TLS, follows redirects, retries, or prints payloads/exceptions.
"""
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request

BASE = 'https://nexus-github-diagnostico.onrender.com'
AUDIENCE = 'nexus-github-diagnostico.identity-read.v1'
LIMIT = 4096
DEADLINE = 20
AUTH_FIELDS = {'operation', 'audience', 'account_login', 'account_id',
               'authorization_id', 'issued_at', 'expires_at'}
ROUTE_ENV = ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy',
             'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
             'REQUEST_METHOD', 'SSL_CERT_FILE', 'SSL_CERT_DIR')


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def _valid_envelope(payload):
    try:
        if type(payload) is not bytes or not 0 < len(payload) <= LIMIT:
            return False
        data = _json(payload)
        auth, signature = data['authorization'], data['signature_hex']
        return (type(data) is dict and set(data) == {'authorization','signature_hex'}
            and type(signature) is str and bool(re.fullmatch('[0-9a-f]{128}', signature))
            and type(auth) is dict and set(auth) == AUTH_FIELDS
            and auth['operation'] == 'github_identity_read' and auth['audience'] == AUDIENCE
            and type(auth['account_login']) is str
            and bool(re.fullmatch('[A-Za-z0-9][A-Za-z0-9-]{0,38}',auth['account_login']))
            and type(auth['account_id']) is int and auth['account_id'] > 0
            and type(auth['authorization_id']) is str
            and bool(re.fullmatch('[A-Za-z0-9_.:-]{1,100}',auth['authorization_id']))
            and type(auth['issued_at']) is int and type(auth['expires_at']) is int
            and 0 < auth['issued_at'] < auth['expires_at'] <= auth['issued_at'] + 60)
    except Exception:
        return False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request(action, payload):
    """Child-only request. Parent enforces a wall deadline, including DNS/read."""
    if action not in ('health', 'submit') or (action == 'submit' and not _valid_envelope(payload)):
        return {'status':'request_rejected'}
    if action == 'health' and payload:
        return {'status':'request_rejected'}
    try:
        # Default ProxyHandler intentionally keeps the existing ambient route.
        opener = urllib.request.build_opener(NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        path = '/health' if action == 'health' else '/admin/github-identity-read'
        request = urllib.request.Request(BASE + path,
            data=None if action == 'health' else payload,
            method='GET' if action == 'health' else 'POST',
            headers={'Content-Type':'application/json',
                     'Accept':'application/json', 'User-Agent':'nexus-morpheus-identity-client'})
        with opener.open(request, timeout=8) as response:
            code, raw = response.status, response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return {'status':'invalid_response'}
        data = _json(raw)
        if action == 'health':
            return {'status':'ready' if code == 200 and data == {'status':'ok'} else 'not_ready'}
        if (code == 200 and type(data) is dict
                and set(data) == {'status','http_status','account_matches'}
                and data['status'] == 'verified' and type(data['http_status']) is int
                and data['http_status'] == 200 and data['account_matches'] is True):
            return {'status':'verified','http_status':200,'account_matches':True}
        return {'status':'unverified'}
    except urllib.error.HTTPError as exc:
        # Includes blocked redirects. Do not read/echo body or Location.
        return {'status':'http_rejected', 'http_status':exc.code}
    except Exception:
        return {'status':'not_ready' if action == 'health' else 'outcome_unknown'}


def _child(action):
    try:
        payload = sys.stdin.buffer.read(LIMIT + 1)
        result = _request(action, payload)
    except Exception:
        result = {'status':'outcome_unknown'}
    sys.stdout.write(json.dumps(result, separators=(',', ':')))


class IdentityHTTPS:
    """Trusted operator API. One health call and one submit per enabled object."""
    child_module = 'analyst.operational.identity_transport'
    deadline = DEADLINE
    valid_envelope = staticmethod(_valid_envelope)

    @staticmethod
    def clean_result(data):
        if data == {'status':'verified','http_status':200,'account_matches':True}:
            return data
        return None

    def __init__(self, *, enabled=False):
        self.enabled = enabled is True
        self.used = set()
        self.lock = threading.Lock()

    def _call(self, action, payload):
        with self.lock:
            if not self.enabled or action in self.used:
                return {'status':'transport_unavailable'}
            self.used.add(action)  # No retry even if spawning or validation fails.
        if action == 'submit' and not self.valid_envelope(payload):
            return {'status':'request_rejected'}
        try:
            # Do not copy arbitrary secrets/PYTHONPATH/loader settings to child.
            env = {name:os.environ[name] for name in ROUTE_ENV if name in os.environ}
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            result = subprocess.run([sys.executable, '-B', '-m',
                self.child_module, '--child', action],
                input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=Path(__file__).resolve().parents[2], env=env,
                close_fds=True, timeout=self.deadline, check=False)
            if result.returncode != 0 or len(result.stdout) > 512:
                return {'status':'outcome_unknown'}
            data = _json(result.stdout)
            cleaned = self.clean_result(data)
            if cleaned is not None:
                return cleaned
            allowed = {'ready','not_ready','request_rejected','invalid_response',
                       'unverified','outcome_unknown'}
            if type(data) is dict and set(data) == {'status'} and data['status'] in allowed:
                return data
            if (type(data) is dict and set(data) == {'status','http_status'}
                    and data['status'] == 'http_rejected' and type(data['http_status']) is int
                    and 100 <= data['http_status'] <= 599):
                return data
        except Exception:
            pass  # Includes TimeoutExpired: subprocess.run kills/reaps the child.
        return {'status':'outcome_unknown'}

    def health(self):
        return self._call('health', b'')

    def submit(self, payload):
        return self._call('submit', payload)


def run_once(issuer, transport, *, authorization_id):
    """After approved public policy deployment; do not create keys here."""
    try:
        if transport.health() != {'status':'ready'}:
            return {'status':'not_ready'}
        payload = issuer.issue(authorization_id=authorization_id, ttl_seconds=60)
        return transport.submit(payload)
    except Exception:
        return {'status':'outcome_unknown'}
    finally:
        issuer.close()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--child' and sys.argv[2] in ('health','submit'):
        _child(sys.argv[2])
    else:
        print('{"status":"transport_disabled"}')
