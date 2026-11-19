"""One explicit adoption of the reviewed legacy pilot, without reopening it.

Apply the versioned migration separately with the protected owner connection.
This command only adopts the specific, already reviewed lineage below, and
never sends a message, refreshes a grant, provisions a run or books a slot.
"""
import base64
import json
import os

from .v6_private_pilot_runtime import WORKER, owner_connection
from .v6_private_credential_preflight import configuration
from .v8_session_protocol import sender_digest
from .v8_session_store import V8SessionStore
from .v8_session_wsgi import session_binding


SOURCE = 'nia-v6-v7-v8-20261119123938'
CARRIED = 'nia-v6-v7-v8-20261119162211'
SOURCE_REVISION = 21
SOURCE_SHA256 = 'ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9'


def adopt(env):
    if (env.get('RENDER_SERVICE_ID') != WORKER
            or env.get('NEXUS_V8_SESSION_ADOPTION_APPROVED') != 'YES'
            or env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') != 'YES'):
        raise PermissionError('Explicit reviewed Option A adoption required')
    b, _ = configuration(env)
    route = session_binding(env)
    if (b['clinic_id'], b['calendar_id']) != (route['clinic_id'], route['calendar_id']):
        raise PermissionError('Exact isolated calendar binding required')
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    if len(key) != 32:
        raise PermissionError('Exact sender digest key required')
    binding = {k: b[k] for k in ('clinic_id', 'calendar_id', 'professional_id', 'unit_id')}
    binding.update(patient_sender=route['sender'], professional_sender=route['sender'], phone_id=route['phone_id'],
        sender_digest=sender_digest(digest_key=key, clinic_id=route['clinic_id'], sender=route['sender']))
    store = V8SessionStore(lambda: owner_connection(env), current_authority=lambda: True, enabled=True)
    result = store.adopt_legacy_once(route['session_id'], source_run_id=SOURCE, carried_run_id=CARRIED,
        expected_source_revision=SOURCE_REVISION, expected_source_sha256=SOURCE_SHA256,
        binding=binding, self_review_approved=True)
    safe = {'status': result['status']}
    if result.get('reason'):
        safe['reason'] = result['reason']
    if result.get('session'):
        session = result['session']
        safe.update(session_id=session['session_id'], phase=session['phase'], revision=session['revision'],
                    confirmed_at=session['confirmed_at'], expires_at=session['expires_at'])
    return safe


def main():
    try:
        result = adopt(dict(os.environ))
    except Exception:
        result = {'status': 'ADOPTION_UNAVAILABLE'}
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['status'] in ('ADOPTED', 'ALREADY_ADOPTED') else 2


if __name__ == '__main__':
    raise SystemExit(main())
