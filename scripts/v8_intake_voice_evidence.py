"""Pure verification of signed voice evidence and audio-before-image ordering.

The owner may seal a local recognizer result only after authenticating the
original Meta envelope and its current prompt. Replay independently verifies
those bytes, delivery callbacks and exact immutable receipts. No helper here
downloads, transcribes, sends, writes, or fabricates a patient action.
"""
from copy import deepcopy
import hashlib
import hmac

from .v8_intake_protocol import (
    _snapshot, audio_enabled, build_message, inspect_incoming, protocol_version,
    verify_voice_reply, voice_input_enabled,
)
from .v8_live_voice import MODEL_SHA256
from .v8_media_contract import (
    audio_deadline, audio_fingerprint, audio_key, audio_payload, media_context,
)
from .v8_session_presentation import resolve_presentation
from .v8_session_protocol import _digest, _iso, _json, _key, _utc


_PROOF_DOMAIN = 'nexus-v8-intake-voice-proof-v1'
_PROOF_FIELDS = frozenset(('domain', 'version', 'intake_id', 'revision', 'stage',
    'event_digest', 'raw_sha256', 'media_id', 'media_sha256', 'prompt_key', 'prompt_id',
    'delivered_at', 'event_timestamp', 'model_sha256', 'status', 'choice', 'transcript_sha256'))
_AUTO_DELIVERY = object()


def authenticated_event(snapshot, row, *, app_secret, digest_key, now):
    """Authenticate exact stored bytes; suitable for intake or session STATUS."""
    try:
        raw = bytes(row['raw'])
        expected = hashlib.sha256(raw).hexdigest()
        if row.get('raw_sha256') is not None and not hmac.compare_digest(expected, row['raw_sha256']):
            raise ValueError()
        event = inspect_incoming(raw, row['signature'], app_secret=app_secret,
            digest_key=digest_key, clinic_id=snapshot['clinic_id'], phone_id=snapshot['phone_id'],
            sender=snapshot['patient_sender'], now=now,
            protocol_version=protocol_version(snapshot['state']))
        if not hmac.compare_digest(_digest(row['event_digest']), event['event_digest']):
            raise ValueError()
        return event
    except Exception:
        raise PermissionError('Original signed intake evidence required') from None


def _deliveries(snapshot, inbox, provider_id, *, app_secret, digest_key, now):
    if type(inbox) is not list:
        raise PermissionError('Original delivery inbox required')
    at = _utc(now)
    start = snapshot.get('created_at') or snapshot.get('confirmed_at')
    found = []
    for row in inbox:
        try:
            observed = _utc(row['created_at'])
            if observed > at or start is not None and observed < _utc(start):
                continue
            event = authenticated_event(snapshot, row, app_secret=app_secret,
                                         digest_key=digest_key, now=at)
            stamp = _utc(event['timestamp'])
            if (event['kind'] == 'STATUS' and event.get('status') in ('delivered', 'read')
                    and event['provider_event_id'] == provider_id and stamp <= at
                    and (start is None or stamp >= _utc(start).replace(microsecond=0))):
                found.append(stamp)
        except (PermissionError, ValueError, TypeError, KeyError):
            continue
    return found


def delivered_at(snapshot, inbox, provider_id, *, app_secret, digest_key, now):
    """Return a real provider delivery time already known by ``now``, or None."""
    found = _deliveries(snapshot, inbox, provider_id, app_secret=app_secret,
                         digest_key=digest_key, now=now)
    return min(found) if found else None


def _prompt(snapshot, messages, *, digest_key, now):
    base = _snapshot(snapshot, digest_key=digest_key, recipient=snapshot['patient_sender'])
    semantic = build_message(snapshot, digest_key=digest_key, recipient=base['patient_sender'])
    matches = [m for m in messages if m.get('message_key') == semantic['message_key']]
    if len(matches) != 1:
        raise PermissionError('One exact current prompt required')
    receipt = matches[0]
    if (receipt.get('state') != 'ACCEPTED'
            or not (_utc(snapshot['created_at']) <= _utc(receipt.get('created_at'))
                    <= _utc(receipt.get('attempted_at')) <= _utc(receipt.get('completed_at')) <= _utc(now))):
        raise PermissionError('Acknowledged current prompt required')
    presentation = resolve_presentation(receipt, session_id=base['intake_id'], digest_key=digest_key)
    if presentation is None:
        raise PermissionError('Original NIA image required for V2')
    expected = build_message(snapshot, digest_key=digest_key, recipient=base['patient_sender'],
                             presentation=presentation)
    if (_utc(receipt.get('expires_at')) != _utc(expected['expires_at'])
            or any(receipt.get(k) != v for k, v in expected.items() if k != 'expires_at')):
        raise PermissionError('Exact current prompt receipt required')
    return receipt


def _voice_binding(snapshot, row, messages, inbox, *, app_secret, digest_key, now,
                   wanted_delivery=_AUTO_DELIVERY):
    event = authenticated_event(snapshot, row, app_secret=app_secret, digest_key=digest_key, now=now)
    if event['kind'] != 'VOICE' or not voice_input_enabled(snapshot['state']):
        raise PermissionError('An opted-in real voice note is required')
    if _utc(row['created_at']) > _utc(now):
        raise PermissionError('Voice evidence cannot predate its inbox')
    receipt = _prompt(snapshot, messages, digest_key=digest_key, now=now)
    deliveries = _deliveries(snapshot, inbox, receipt['provider_id'], app_secret=app_secret,
                             digest_key=digest_key, now=now)
    if wanted_delivery is _AUTO_DELIVERY:
        delivery = min(deliveries) if deliveries else None
    elif wanted_delivery is None:
        delivery = None
    else:
        delivery = _utc(wanted_delivery)
        if delivery not in deliveries:
            raise PermissionError('Independent signed delivery callback required')
    descriptor = verify_voice_reply(event, receipt, snapshot, digest_key=digest_key,
                                    now=now, delivered_at=delivery)
    return dict(domain=_PROOF_DOMAIN, version=1, intake_id=snapshot['intake_id'],
        revision=snapshot['revision'], stage=snapshot['state']['stage'],
        event_digest=event['event_digest'], raw_sha256=hashlib.sha256(bytes(row['raw'])).hexdigest(),
        media_id=descriptor['media_id'], media_sha256=descriptor['media_sha256'],
        prompt_key=descriptor['prompt_key'], prompt_id=descriptor['prompt_id'],
        delivered_at=None if delivery is None else _iso(delivery), event_timestamp=_iso(event['timestamp']))


def _recognition_fields(proof):
    if (type(proof) is not dict or set(proof) != _PROOF_FIELDS
            or proof.get('domain') != _PROOF_DOMAIN
            or type(proof.get('version')) is not int or proof['version'] != 1
            or type(proof.get('revision')) is not int or proof['revision'] < 0
            or proof.get('model_sha256') != MODEL_SHA256
            or proof.get('status') not in ('RECOGNIZED', 'UNCLEAR')):
        raise PermissionError('Exact recognizer attestation required')
    for name in ('event_digest', 'raw_sha256', 'model_sha256'):
        _digest(proof[name])
    transcript = proof.get('transcript_sha256')
    if transcript is not None:
        _digest(transcript)
    if proof['status'] == 'RECOGNIZED':
        if type(proof.get('choice')) is not str or transcript is None:
            raise PermissionError('Recognized choice and transcript digest required')
    elif proof.get('choice') is not None:
        raise PermissionError('Unclear speech cannot carry an answer')


def _seal(proof, digest_key):
    _recognition_fields(proof)
    return hmac.new(_key(digest_key), _json(proof), hashlib.sha256).hexdigest()


def make_voice_proof(snapshot, row, messages, inbox, *, app_secret, digest_key, now,
                     model_sha256, status, choice=None, transcript=None):
    """Seal a local owner recognition result after checking its original input."""
    try:
        proof = _voice_binding(snapshot, row, messages, inbox, app_secret=app_secret,
                               digest_key=digest_key, now=now)
        if transcript is not None and (type(transcript) is not str or not transcript.strip()
                                      or len(transcript) > 8192):
            raise ValueError()
        proof.update(model_sha256=model_sha256, status=status, choice=choice,
            transcript_sha256=None if transcript is None else hashlib.sha256(transcript.encode('utf-8')).hexdigest())
        _recognition_fields(proof)
        if status == 'RECOGNIZED' and choice not in {a['choice'] for a in
                build_message(snapshot, digest_key=digest_key, recipient=snapshot['patient_sender'])['actions']}:
            raise ValueError()
        return dict(event_digest=proof['event_digest'], proof=proof, proof_hmac=_seal(proof, digest_key))
    except Exception:
        raise PermissionError('Voice proof unavailable') from None


def verify_voice_proof(voice, snapshot, row, messages, inbox, *, app_secret, digest_key, now):
    """Recheck the sealed recognition and independent raw provider evidence."""
    try:
        if type(voice) is not dict or set(voice) not in (
                {'event_digest', 'proof', 'proof_hmac'}, {'event_digest', 'proof', 'proof_hmac', 'created_at'}):
            raise ValueError()
        proof = voice['proof']
        _recognition_fields(proof)
        if (voice['event_digest'] != proof['event_digest']
                or not hmac.compare_digest(_digest(voice['proof_hmac']), _seal(proof, digest_key))):
            raise ValueError()
        cutoff = _utc(voice['created_at']) if voice.get('created_at') is not None else _utc(now)
        if not _utc(row['created_at']) <= cutoff <= _utc(now):
            raise ValueError()
        expected = _voice_binding(snapshot, row, messages, inbox, app_secret=app_secret,
            digest_key=digest_key, now=cutoff, wanted_delivery=proof['delivered_at'])
        expected.update({key: proof[key] for key in ('model_sha256', 'status', 'choice', 'transcript_sha256')})
        if expected != proof:
            raise ValueError()
        if proof['status'] == 'RECOGNIZED' and proof['choice'] not in {a['choice'] for a in
                build_message(snapshot, digest_key=digest_key, recipient=snapshot['patient_sender'])['actions']}:
            raise ValueError()
        return deepcopy(proof)
    except Exception:
        raise PermissionError('Verified voice proof unavailable') from None


def verify_audio_receipt(snapshot, audio, *, purpose, now, event_digest=None):
    """Check a historical owner audio receipt against its exact approved text."""
    try:
        from .v8_intake_audio import validate_descriptor_for_snapshot
        if type(audio) is not dict or audio.get('state') != 'ACCEPTED' or audio.get('scope') != 'INTAKE':
            raise ValueError()
        stage = snapshot['state']['stage']
        descriptor = validate_descriptor_for_snapshot(audio['descriptor'], snapshot, purpose=purpose)
        context = media_context(snapshot, purpose=purpose, event_digest=event_digest)
        expected_key = audio_key(snapshot, purpose=purpose, event_digest=event_digest)
        payload, expires = audio_payload(snapshot, descriptor), audio_deadline(snapshot, descriptor)
        fingerprint = audio_fingerprint(payload=payload, descriptor=descriptor, context_sha256=context,
            purpose=purpose, scope='INTAKE', stage=stage, expires_at=expires)
        if (audio.get('message_key') != expected_key or audio.get('intake_revision') != snapshot['revision']
                or type(audio.get('intake_revision')) is not int
                or audio.get('stage') != stage or audio.get('purpose') != purpose
                or audio.get('context_sha256') != context or audio.get('descriptor') != descriptor
                or audio.get('payload') != payload or audio.get('payload_sha256') != fingerprint
                or _utc(audio.get('expires_at')) != _utc(expires)):
            raise ValueError()
        created, attempted, completed = (_utc(audio[k]) for k in ('created_at', 'attempted_at', 'completed_at'))
        if (not _utc(snapshot['created_at']) <= created <= attempted <= completed <= _utc(now)
                or attempted < _utc(snapshot['state']['last_user_at']) or attempted >= _utc(expires)
                or type(audio.get('provider_id')) is not str or not audio['provider_id'].startswith('wamid.')):
            raise ValueError()
        return audio['message_key']
    except Exception:
        raise PermissionError('Historical approved audio receipt unavailable') from None


def verify_audio_before_prompt(snapshot, message, audio, inbox, *, app_secret, digest_key, now):
    """Require the opening, and opted-in prompts, to follow real audio delivery."""
    try:
        if protocol_version(snapshot['state']) != 2:
            return None
        purpose = 'OPENING' if snapshot['state']['stage'] == 'MODE' else (
            'PROMPT' if audio_enabled(snapshot['state']) else None)
        if purpose is None:
            return None
        key = audio_key(snapshot, purpose=purpose)
        matches = [m for m in audio if m.get('message_key') == key and m.get('scope') == 'INTAKE']
        if len(matches) != 1:
            raise ValueError()
        record = matches[0]
        verify_audio_receipt(snapshot, record, purpose=purpose, now=now)
        attempted = _utc(message['attempted_at'])
        delivery = delivered_at(snapshot, inbox, record['provider_id'], app_secret=app_secret,
                                digest_key=digest_key, now=attempted)
        if (delivery is None or delivery < _utc(record['attempted_at']).replace(microsecond=0)
                or _utc(record['completed_at']) > attempted or delivery > attempted):
            raise ValueError()
        return key
    except Exception:
        raise PermissionError('Audio must be delivered before its image prompt') from None
