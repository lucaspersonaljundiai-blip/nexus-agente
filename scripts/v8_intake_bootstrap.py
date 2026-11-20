"""Prepare one explicitly authorized new intake; no send, refresh or booking.

Migrations are reviewed and applied separately. The caller supplies the unique
administrative request reference and a bounded deadline. Actual questionnaire
answers must still arrive as new signed WhatsApp messages.
"""
import argparse
import base64
import json
import os

from .v6_private_pilot_runtime import WORKER, owner_connection
from .v6_private_credential_preflight import configuration
from .v8_intake_store import V8IntakeStore
from .v8_session_protocol import sender_digest
from .v8_session_wsgi import session_binding


def prepare(env, *, request_ref, expires_at, protocol_version=1):
    if (env.get('RENDER_SERVICE_ID') != WORKER
            or env.get('NEXUS_V8_FRESH_INTAKE_PREPARATION_APPROVED') != 'YES'
            or env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') != 'YES'
            or env.get('NEXUS_V8_SESSION_IMAGE_ENABLED') != 'YES'):
        raise PermissionError('Explicit new solo intake preparation required')
    if type(protocol_version) is not int or protocol_version not in (1, 2):
        raise PermissionError('Exact intake protocol version required')
    if protocol_version == 2:
        from pathlib import Path
        from .v8_intake_audio import readiness
        if (env.get('NEXUS_V8_INTAKE_MODE_ENABLED') != 'YES'
                or readiness(Path(__file__).resolve().parents[1]).get('ready') is not True):
            return {'status': 'APPROVED_COMPLETE_VOICE_RELEASE_REQUIRED'}
    configured, _ = configuration(env)
    route = session_binding(env)
    if (configured['clinic_id'], configured['calendar_id']) != (route['clinic_id'], route['calendar_id']):
        raise PermissionError('Original isolated Calendar binding required')
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    if len(key) != 32:
        raise PermissionError('Exact sender digest key required')
    binding = {k: configured[k] for k in ('clinic_id', 'calendar_id', 'professional_id', 'unit_id')}
    binding.update(patient_sender=route['sender'], professional_sender=route['sender'],
        phone_id=route['phone_id'], sender_digest=sender_digest(digest_key=key,
            clinic_id=route['clinic_id'], sender=route['sender']))
    authority = lambda: (env.get('NEXUS_V8_FRESH_INTAKE_PREPARATION_APPROVED') == 'YES'
                        and env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') == 'YES')
    store = V8IntakeStore(lambda: owner_connection(env), current_authority=authority, enabled=True)
    result = store.prepare_once(route['session_id'], binding=binding, request_ref=request_ref,
                                expires_at=expires_at, self_review_approved=True,
                                protocol_version=protocol_version)
    safe = {'status': result['status']}
    if result.get('reason'):
        safe['reason'] = result['reason']
    if result.get('intake'):
        intake = result['intake']
        safe.update(intake_id=intake['intake_id'], stage=intake['state']['stage'],
            revision=intake['revision'], created_at=intake['created_at'], expires_at=intake['expires_at'])
    return safe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request-ref', required=True)
    parser.add_argument('--expires-at', required=True)
    parser.add_argument('--protocol-version', type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    try:
        result = prepare(dict(os.environ), request_ref=args.request_ref, expires_at=args.expires_at,
                         protocol_version=args.protocol_version)
    except Exception:
        result = {'status': 'INTAKE_PREPARATION_UNAVAILABLE'}
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['status'] in ('PREPARED', 'ALREADY_PREPARED') else 2


if __name__ == '__main__':
    raise SystemExit(main())
