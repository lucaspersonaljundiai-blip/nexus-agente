"""One command to start a fresh test round: new session id + prepared intake.

Runs inside the worker (owner DSN stays there). Only changes the session_id of
the existing binding; sender, phone, clinic and calendar are copied untouched.
Never accepts or prints credentials. The protected session ids can never be
reused. --print-binding prints the new binding (identifiers only) so the same
value can be set on the receiver and worker.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone

PROTECTED = frozenset({'v8s-solo-20261119-a', 'v8s-solo-20261120-b'})
KEY = 'NEXUS_V8_SESSION_BINDING_JSON'


def new_binding(env, session_id):
    if session_id in PROTECTED or not re.fullmatch(r'v8s-[a-z0-9-]{8,80}', session_id or ''):
        raise PermissionError('Unprotected v8s session id required')
    binding = json.loads(env[KEY])
    if binding.get('session_id') == session_id:
        raise PermissionError('A new session id is required')
    binding['session_id'] = session_id
    return binding


def nova_rodada(env, session_id, *, prepare, now=None, hours=24):
    binding = new_binding(env, session_id)
    env2 = dict(env)
    env2[KEY] = json.dumps(binding, sort_keys=True)
    at = now or datetime.now(timezone.utc)
    expires = (at + timedelta(hours=hours) - timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    result = prepare(env2, request_ref='rodada-' + session_id, expires_at=expires)
    return result, binding


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('session_id')
    p.add_argument('--print-binding', action='store_true')
    a = p.parse_args(argv)
    import os
    from .v8_intake_bootstrap import prepare
    try:
        result, binding = nova_rodada(dict(os.environ), a.session_id, prepare=prepare)
    except Exception:
        result, binding = {'status': 'NOVA_RODADA_UNAVAILABLE'}, None
    if a.print_binding and binding and result.get('status') in ('PREPARED', 'ALREADY_PREPARED'):
        result['novo_vinculo'] = json.dumps(binding, sort_keys=True)
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result.get('status') in ('PREPARED', 'ALREADY_PREPARED') else 2


if __name__ == '__main__':
    sys.exit(main())
