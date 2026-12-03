"""Pure bindings shared by the versioned voice journal and its verifier."""
from copy import deepcopy
from datetime import timedelta
import re

from .v8_intake_protocol import audio_enabled, protocol_version, validate_state
from .v8_session_protocol import _KINDS, session_message_identity
from .v8_session_store import _hash, _iso, _time


def media_context(snapshot, *, scope='INTAKE', purpose='PROMPT', stage=None,
                  event_digest=None):
    if scope not in ('INTAKE', 'SESSION') or purpose not in ('OPENING', 'PROMPT', 'RETRY'):
        raise PermissionError('Exact media scope required')
    identity = snapshot['intake_id' if scope == 'INTAKE' else 'session_id']
    if scope == 'INTAKE':
        if protocol_version(snapshot['state']) != 2:
            raise PermissionError('Versioned intake required')
        validate_state(snapshot['state'])
        current_stage = snapshot['state']['stage']
        if stage is None:
            stage = current_stage
        if stage != current_stage:
            raise PermissionError('Current intake stage required')
        if purpose == 'OPENING' and current_stage != 'MODE':
            raise PermissionError('Opening belongs to the mode prompt')
        mode_retry = purpose == 'RETRY' and current_stage == 'MODE'
        if purpose != 'OPENING' and not mode_retry and (not audio_enabled(snapshot['state'])
                or current_stage in ('WAIT_USER', 'MODE', 'COMPLETE')):
            raise PermissionError('Current chosen-audio prompt required')
    else:
        if snapshot.get('audio_enabled') is not True or purpose != 'PROMPT':
            raise PermissionError('Chosen session audio required')
        if type(stage) is not str or stage not in {kind.upper() for kind in _KINDS}:
            raise PermissionError('Exact session message kind required')
        if stage == 'PROFESSIONAL_REVIEW':
            raise PermissionError('Patient format cannot authorize professional audio')
    if purpose == 'RETRY':
        if type(event_digest) is not str or not re.fullmatch(r'[0-9a-f]{64}', event_digest):
            raise PermissionError('Real unclear voice event required')
    elif event_digest is not None:
        raise PermissionError('Unexpected voice event')
    context = dict(domain='nexus-v8-media-context-v1', scope=scope,
        identity=identity, binding_hash=snapshot['binding_hash'], purpose=purpose, stage=stage,
        event_digest=event_digest)
    if scope == 'INTAKE':
        # Preserve the released intake identity exactly.
        context.update(revision=snapshot['revision'], state=deepcopy(snapshot['state']))
    else:
        # Delivery/status bookkeeping does not create a second message. Reuse
        # the full canonical business request behind the image/action plan.
        context['semantic_message'] = session_message_identity(snapshot, stage.lower())
    return _hash(context)


def audio_key(snapshot, *, scope='INTAKE', purpose='PROMPT', stage=None, event_digest=None):
    context = media_context(snapshot, scope=scope, purpose=purpose, stage=stage,
                            event_digest=event_digest)
    version = snapshot['revision'] if scope == 'INTAKE' else snapshot['generation']
    return f"audio:{scope.lower()}:{version}:{purpose.lower()}:{context[:20]}"


def audio_payload(snapshot, descriptor):
    from .v8_intake_audio import validate_descriptor
    canonical = validate_descriptor(descriptor)
    if canonical != descriptor:
        raise PermissionError('Canonical approved audio descriptor required')
    return dict(messaging_product='whatsapp', recipient_type='individual',
        to=snapshot['patient_sender'], type='audio', audio=dict(id=descriptor['media_id']))


def audio_deadline(snapshot, descriptor, *, scope='INTAKE', stage=None):
    last = snapshot['state'].get('last_user_at')
    if last is None:
        raise PermissionError('A real incoming message is required')
    deadlines = [_time(snapshot['expires_at']), _time(last) + timedelta(hours=24),
                 _time(descriptor['expires_at'])]
    if scope == 'SESSION':
        stage = stage or descriptor['stage']
        deadlines.append(_time(session_message_identity(snapshot, stage.lower())['expires_at']))
    elif scope != 'INTAKE':
        raise PermissionError('Exact media scope required')
    return _iso(min(deadlines))


def audio_fingerprint(*, payload, descriptor, context_sha256, purpose, scope, stage, expires_at):
    return _hash(dict(payload=payload, descriptor=descriptor, context_sha256=context_sha256,
        purpose=purpose, scope=scope, stage=stage, expires_at=_iso(_time(expires_at))))
