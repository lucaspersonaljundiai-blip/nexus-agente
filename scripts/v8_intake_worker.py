"""Owner coordinator for one new, independent solo intake.

No old answers or role decisions are carried into this questionnaire. The
existing booking coordinator takes over only after independently rechecking
the immutable signed questionnaire evidence. Network attempts are journaled
first and an uncertain attempt is never retried.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json

from .v8_intake_protocol import (allows_text_context, audio_enabled, build_message, initial_state, inspect_incoming,
                                 protocol_version, transition, transition_context, transition_voice, verify_reply)
from .v8_intake_voice_evidence import (
    _prompt, delivered_at, verify_audio_before_prompt, verify_audio_receipt, verify_voice_proof,
)
from .v8_media_contract import audio_key
from .v8_session_flow import instant
from .v8_session_presentation import resolve_presentation
from .v8_session_store import _hash
from .v8_session_worker import SessionHalted, accepted_send_ack


def utcnow():
    return datetime.now(timezone.utc)


def _inspect(row, snapshot, *, app_secret, digest_key, now, compound_start=True):
    raw = bytes(row['raw'])
    if (row.get('raw_sha256') is not None
            and not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), row['raw_sha256'])):
        raise PermissionError('Intake raw evidence mismatch')
    event = inspect_incoming(raw, row['signature'], app_secret=app_secret,
        digest_key=digest_key, clinic_id=snapshot['clinic_id'],
        phone_id=snapshot['phone_id'], sender=snapshot['patient_sender'], now=now,
        protocol_version=protocol_version(snapshot['state']),
        compound_start=compound_start and snapshot['state']['stage'] == 'WAIT_USER')
    if not hmac.compare_digest(row['event_digest'], event['event_digest']):
        raise PermissionError('Intake event identity mismatch')
    return event


def _reply(event, messages, snapshot, *, digest_key, now):
    matches = [message for message in messages if message.get('state') == 'ACCEPTED'
        and any(action.get('token') == event.get('token') for action in message['actions'])]
    if len(matches) != 1:
        raise PermissionError('One accepted current intake prompt required')
    return verify_reply(event, matches[0], snapshot, digest_key=digest_key, now=now)


def apply_input(snapshot, row, messages, *, app_secret, digest_key, now, voice=None, inbox=None,
                contextual=False, negation_v2=True, compound_start=True, v1_context=False):
    """Authenticate, reduce and label an envelope; invalid input is a no-op.

    ``v1_context`` lets V1 free text receive a contextual reply (#357/#364). It is
    a writer switch only: V1 states that already carry ``conversation`` stay valid
    and replayable whatever its value, so turning it off is the rollback path.
    """
    state = deepcopy(snapshot['state'])
    try:
        event = _inspect(row, snapshot, app_secret=app_secret, digest_key=digest_key, now=now,
                         compound_start=compound_start)
    except (PermissionError, ValueError, TypeError, KeyError):
        return state, 'INPUT_REJECTED'
    if event['kind'] == 'STATUS':
        return state, 'DELIVERY_STATUS'
    try:
        if event['kind'] == 'VOICE':
            proof = verify_voice_proof(voice, snapshot, row, messages, inbox,
                app_secret=app_secret, digest_key=digest_key, now=now)
            if proof['status'] == 'UNCLEAR':
                return state, 'VOICE_UNCLEAR'
            state = transition_voice(snapshot, event, choice=proof['choice'], now=now)
            return state, 'VOICE_' + proof['choice']
        if (contextual and allows_text_context(state)
                and (protocol_version(state) == 2 or v1_context)
                and event['kind'] in ('IGNORED', 'QUERY', 'START')):
            # Re-read only the exact authenticated envelope above. Persist bounded
            # categories, not free text; no choice or action token is manufactured.
            item = json.loads(bytes(row['raw']))['entry'][0]['changes'][0]['value']['messages'][0]
            if item.get('type') == 'text':
                state = transition_context(snapshot, event, item['text']['body'],
                    now=now, negation_v2=negation_v2)
                if protocol_version(state) == 1:
                    return state, 'TEXT_CONTEXT_V1'
                return state, 'TEXT_CONTEXT_V2' if negation_v2 else 'TEXT_CONTEXT'
        choice = (_reply(event, messages, snapshot, digest_key=digest_key, now=now)
                  if event['kind'] == 'ACTION' else None)
        state = transition(snapshot, event, choice=choice, now=now)
        return state, 'ACTION_' + choice if choice is not None else 'INPUT_' + event['kind']
    except (PermissionError, ValueError, TypeError, KeyError):
        return deepcopy(snapshot['state']), 'STALE_ACTION' if event['kind'] == 'ACTION' else 'INPUT_REJECTED'


def verify_intake_evidence(snapshot, evidence, *, app_secret, digest_key, now):
    """Replay the signed inbox and accepted prompts, without any provider I/O.

    A receiver row alone grants no authority. Every changed state must be
    explained by exactly one authenticated input and the matching immutable
    transition. Delivery callbacks and rejected inputs consume their journal
    entries without changing the revision of an outstanding prompt.
    """
    try:
        now = instant(now)
        version = protocol_version(snapshot['state'])
        fields = {'inbox', 'events', 'messages'} | ({'voice', 'audio'} if version == 2 else set())
        if (snapshot['state']['stage'] != 'COMPLETE'
                or not instant(snapshot['created_at']) <= now < instant(snapshot['expires_at'])
                or type(evidence) is not dict or set(evidence) != fields):
            return False
        inbox = {row['event_digest']: row for row in evidence['inbox']}
        if len(inbox) != len(evidence['inbox']):
            return False
        messages = evidence['messages']
        if (len({m['message_key'] for m in messages}) != len(messages)
                or any(m['state'] != 'ACCEPTED' for m in messages)
                or len({m['provider_id'] for m in messages}) != len(messages)):
            return False
        voice = {item['event_digest']: item for item in evidence.get('voice', [])}
        audio = evidence.get('audio', [])
        if version == 2 and (len(voice) != len(evidence['voice'])
                or type(audio) is not list or any(m['state'] != 'ACCEPTED' or m['scope'] != 'INTAKE' for m in audio)
                or len({m['message_key'] for m in audio}) != len(audio)
                or len({m['provider_id'] for m in messages + audio}) != len(messages) + len(audio)):
            return False
        replay = deepcopy(snapshot)
        replay.update(revision=0, state=initial_state(protocol_version=version))
        consumed, provider_events, completion = set(), set(), None
        revisions = {0: deepcopy(replay)}
        used_voice, unclear, changed_at = set(), [], []
        events = sorted(evidence['events'], key=lambda e: (instant(e['created_at']), e['event_ref']))
        for index, record in enumerate(events):
            digest = record.get('inbox_event_digest')
            if digest is None:
                if record['event_kind'] not in ('PREPARED', 'MESSAGE_PRESENTATION', 'PROMOTED'):
                    return False
                if record['from_revision'] != record['to_revision']:
                    return False
                continue
            if digest not in inbox or digest in consumed:
                return False
            processed = instant(record['created_at'])
            row = inbox[digest]
            if (not instant(snapshot['created_at']) <= instant(row['created_at']) <= processed <= now
                    or record['from_revision'] != replay['revision']):
                return False
            available = [m for m in messages if m.get('completed_at') is not None
                         and instant(m['completed_at']) <= processed]
            attestation = voice.get(digest)
            state, label = apply_input(replay, row, available, app_secret=app_secret,
                digest_key=digest_key, now=processed, voice=attestation,
                inbox=evidence['inbox'] if version == 2 else None,
                contextual=record['event_kind'] in ('TEXT_CONTEXT', 'TEXT_CONTEXT_V1', 'TEXT_CONTEXT_V2'),
                negation_v2=record['event_kind'] != 'TEXT_CONTEXT',
                compound_start=record['event_kind'] == 'INPUT_START',
                v1_context=record['event_kind'] == 'TEXT_CONTEXT_V1')
            changed = state != replay['state']
            revision = replay['revision'] + int(changed)
            data = record['data']
            if (record['to_revision'] != revision or record['event_kind'] != label
                    or data.get('from_stage') != replay['state']['stage']
                    or data.get('stage') != state['stage'] or data.get('state') != state):
                return False
            if changed:
                event = _inspect(row, replay, app_secret=app_secret, digest_key=digest_key, now=processed)
                if event['provider_event_id'] in provider_events:
                    return False
                provider_events.add(event['provider_event_id'])
                changed_at.append((index, processed))
                if state['stage'] == 'COMPLETE':
                    final_action = event['kind'] == 'ACTION' and label == 'ACTION_CONFIRM'
                    final_voice = (version == 2 and audio_enabled(replay['state'])
                                   and event['kind'] == 'VOICE' and label == 'VOICE_CONFIRM')
                    if (not (final_action or final_voice)
                            or replay['state']['stage'] != 'FINAL_REVIEW'
                            or state['completion_event_digest'] != digest
                            or instant(state['confirmed_at']) != instant(event['timestamp'])):
                        return False
                    completion = digest
            if label.startswith('VOICE_'):
                if attestation is None or attestation.get('created_at') is None:
                    return False
                used_voice.add(digest)
                if label == 'VOICE_UNCLEAR':
                    unclear.append((index, deepcopy(replay), attestation))
            replay.update(revision=revision, state=state)
            revisions[revision] = deepcopy(replay)
            consumed.add(digest)
        if version == 2:
            if used_voice != set(voice):
                return False
            used_audio = set()
            for message in messages:
                prepared = revisions.get(message.get('intake_revision', message.get('revision')))
                if prepared is None or prepared['state']['stage'] != message.get('stage'):
                    return False
                _prompt(prepared, [message], digest_key=digest_key, now=now)
                key = verify_audio_before_prompt(prepared, message, audio, evidence['inbox'],
                    app_secret=app_secret, digest_key=digest_key, now=now)
                if key is not None:
                    used_audio.add(key)
            for index, prepared, attestation in unclear:
                digest = attestation['event_digest']
                key = audio_key(prepared, purpose='RETRY', event_digest=digest)
                matches = [a for a in audio if a['message_key'] == key]
                if len(matches) != 1:
                    return False
                record = matches[0]
                verify_audio_receipt(prepared, record, purpose='RETRY', event_digest=digest, now=now)
                if instant(record['created_at']) < instant(attestation['created_at']):
                    return False
                cutoff = next((at for order, at in changed_at if order > index), now)
                delivery = delivered_at(prepared, evidence['inbox'], record['provider_id'],
                    app_secret=app_secret, digest_key=digest_key, now=cutoff)
                if (delivery is None or delivery < instant(record['attempted_at']).replace(microsecond=0)
                        or instant(record['completed_at']) > cutoff):
                    return False
                used_audio.add(key)
            if used_audio != {a['message_key'] for a in audio}:
                return False
        return (replay['revision'] == snapshot['revision']
                and replay['state'] == snapshot['state']
                and completion == snapshot['state']['completion_event_digest']
                and completion is not None)
    except Exception:
        return False


class FreshIntakeCoordinator:
    def __init__(self, *, store, intake_id, binding, app_secret, digest_key,
                 transport, session_coordinator, image_authority, clock=utcnow, media=None,
                 v1_context=False):
        if image_authority is None:
            raise PermissionError('NIA image required for this new test')
        self.store, self.intake_id, self.binding = store, intake_id, dict(binding)
        self.secret, self.key, self.transport = app_secret, digest_key, transport
        self.session, self.image_authority, self.clock = session_coordinator, image_authority, clock
        self.media = media
        # OFF by default: V1 contextual reply (#364) and compound opening (#365).
        self.v1_context = v1_context is True

    def snapshot(self):
        value, b = self.store.snapshot(self.intake_id), self.binding
        if (not value or value.get('self_review_approved') is not True
                or (value.get('intake_id'), value.get('clinic_id'), value.get('calendar_id'),
                    value.get('patient_sender'), value.get('professional_sender'), value.get('phone_id'))
                != (self.intake_id, b['clinic_id'], b['calendar_id'], b['sender'],
                    b.get('professional_sender', b['sender']), b['phone_id'])):
            raise SessionHalted('FRESH_INTAKE_BINDING_UNAVAILABLE')
        if protocol_version(value['state']) == 2 and (self.media is None or any(
                not callable(getattr(self.media, name, None)) for name in
                ('before_prompt', 'prepare_voice', 'unclear_reply', 'voice_pending_unclear'))):
            raise SessionHalted('FRESH_INTAKE_MEDIA_REQUIRED')
        return value

    def _normal_ready(self, snapshot):
        current = self.session.store.snapshot(self.intake_id)
        if current is None:
            return False
        confirmed = instant(snapshot['state']['confirmed_at']) if snapshot['state']['confirmed_at'] else None
        immutable = (dict(session_id=self.intake_id, binding=snapshot['binding'],
            answers=snapshot['state']['answers'], audio_enabled=audio_enabled(snapshot['state']),
            confirmed_at=confirmed.isoformat(), expires_at=(confirmed + timedelta(hours=24)).isoformat(),
            self_review_approved=True) if confirmed is not None else None)
        if (snapshot['state']['stage'] != 'COMPLETE'
                or immutable is None or current['binding_hash'] != _hash(immutable)
                or any(current[k] != v for k, v in immutable.items())):
            raise SessionHalted('FRESH_INTAKE_PROMOTION_MISMATCH')
        return True

    def _input(self, row):
        snapshot = self.snapshot()
        messages = self.store.list_messages(self.intake_id, with_presentation=True)
        voice, inbox = None, None
        if protocol_version(snapshot['state']) == 2:
            inbox = self.store.list_inbox(self.intake_id)
            try:
                event = _inspect(row, snapshot, app_secret=self.secret, digest_key=self.key, now=self.clock())
                if event['kind'] == 'VOICE' and audio_enabled(snapshot['state']):
                    voice = self.media.prepare_voice(snapshot, row, messages)
            except (PermissionError, ValueError, TypeError, KeyError):
                pass
        state, label = apply_input(snapshot, row, messages,
            app_secret=self.secret, digest_key=self.key, now=self.clock(), voice=voice, inbox=inbox, contextual=True,
            v1_context=self.v1_context, compound_start=self.v1_context)
        result = self.store.commit_state(self.intake_id, expected_revision=snapshot['revision'],
            state=state, event_ref='input:' + row['event_digest'], event_kind=label,
            inbox_event_digest=row['event_digest'])
        if result.get('status') not in ('COMMITTED', 'ALREADY_COMMITTED'):
            raise SessionHalted('FRESH_INTAKE_COMMIT_NOT_ACKNOWLEDGED')
        return result['intake']

    def _media_call(self, name, *args):
        from .v8_intake_audio import AudioUnavailable
        try:
            result = getattr(self.media, name)(*args)
        except AudioUnavailable as error:
            return error.status
        if type(result) is not str or not result or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ_' for c in result):
            raise SessionHalted('FRESH_INTAKE_MEDIA_RESULT_INVALID')
        return result

    def _pending_voice_retries(self, snapshot):
        if protocol_version(snapshot['state']) != 2:
            return 'READY'
        # The sidecar checks all uncertain audio first, including an older
        # revision, before returning current durable UNCLEAR recognition rows.
        pending = self.media.voice_pending_unclear(snapshot)
        if type(pending) is not list:
            raise SessionHalted('FRESH_INTAKE_VOICE_JOURNAL_INVALID')
        if not pending:
            return 'READY'
        inbox = self.store.list_inbox(self.intake_id)
        messages = self.store.list_messages(self.intake_id, with_presentation=True)
        for proof in pending:
            matches = [row for row in inbox if row['event_digest'] == proof['event_digest']]
            if len(matches) != 1:
                raise SessionHalted('FRESH_INTAKE_VOICE_ORIGIN_AMBIGUOUS')
            row = matches[0]
            try:
                verified = verify_voice_proof(proof, snapshot, row, messages, inbox,
                    app_secret=self.secret, digest_key=self.key, now=self.clock())
                if verified['status'] != 'UNCLEAR':
                    raise ValueError()
            except (PermissionError, ValueError, TypeError, KeyError):
                raise SessionHalted('FRESH_INTAKE_VOICE_PROOF_INVALID') from None
            result = self._media_call('unclear_reply', snapshot, row, proof)
            if result != 'READY':
                return result
        return 'READY'

    def _send(self, snapshot):
        now = self.clock()
        last = snapshot['state']['last_user_at']
        if (last is None or now >= instant(last) + timedelta(hours=24)
                or now >= instant(snapshot['expires_at'])):
            return 'WAIT_USER_MESSAGE'
        if protocol_version(snapshot['state']) == 2:
            media = self._media_call('before_prompt', snapshot)
            if media != 'READY':
                return media
        semantic = build_message(snapshot, digest_key=self.key, recipient=self.binding['sender'])
        existing = [m for m in self.store.list_messages(self.intake_id, with_presentation=True)
                    if m['message_key'] == semantic['message_key']]
        if len(existing) > 1:
            raise SessionHalted('FRESH_INTAKE_MESSAGE_AMBIGUOUS')
        if existing:
            message = existing[0]
            presentation = resolve_presentation(message, session_id=self.intake_id, digest_key=self.key)
        else:
            presentation = self.image_authority.resolve()
        if presentation is None:
            raise SessionHalted('FRESH_INTAKE_IMAGE_UNAVAILABLE')
        plan = build_message(snapshot, digest_key=self.key, recipient=self.binding['sender'],
                             presentation=presentation)
        if not existing:
            result = self.store.plan_message(self.intake_id, **plan, expected_revision=snapshot['revision'])
            if result.get('status') not in ('PLANNED', 'ALREADY_PLANNED'):
                raise SessionHalted('FRESH_INTAKE_PLAN_NOT_ACKNOWLEDGED')
            message = result['message']
        if (any(message.get(k) != plan[k] for k in ('message_key', 'payload', 'actions'))
                or instant(message['expires_at']) != instant(plan['expires_at'])
                or resolve_presentation(message, session_id=self.intake_id, digest_key=self.key) != presentation):
            raise SessionHalted('FRESH_INTAKE_PLAN_MISMATCH')
        if message['state'] == 'ACCEPTED':
            return 'ALREADY_SENT'
        if message['state'] != 'PLANNED':
            raise SessionHalted('FRESH_INTAKE_MESSAGE_REQUIRES_REVIEW')
        claim = self.store.claim_message_once(self.intake_id, plan['message_key'],
                                              expected_revision=snapshot['revision'])
        if claim.get('status') != 'CLAIMED':
            raise SessionHalted('FRESH_INTAKE_CLAIM_NOT_ACKNOWLEDGED')
        current, checked = self.snapshot(), self.clock()
        if (build_message(current, digest_key=self.key, recipient=self.binding['sender'],
                          presentation=presentation) != plan
                or checked >= instant(current['expires_at'])
                or checked >= instant(current['state']['last_user_at']) + timedelta(hours=24)):
            raise SessionHalted('FRESH_INTAKE_MESSAGE_CONTEXT_CHANGED')
        outcome = self.transport.send_intake_once(plan['payload'], snapshot=current,
                                                 digest_key=self.key, presentation=presentation)
        recorded = self.store.finish_message_once(self.intake_id, plan['message_key'],
            outcome=outcome.state, provider_id=outcome.provider_id)
        if not accepted_send_ack(self.store,self.intake_id,claim,outcome,recorded,finish=self.store.finish_message_once):
            raise SessionHalted('FRESH_INTAKE_SEND_REQUIRES_REVIEW')
        return 'SENT'

    def tick(self):
        # Intake and its future booking session share one lock namespace. Never
        # acquire the normal coordinator's lock while retaining this connection.
        ready = False
        with self.store.leadership(self.intake_id) as acquired:
            if not acquired:
                return 'OTHER_WORKER_ACTIVE'
            snapshot = self.snapshot()
            ready = self._normal_ready(snapshot)
            if not ready:
                messages = self.store.list_messages(self.intake_id, with_presentation=True)
                if any(m['state'] in ('ATTEMPTED', 'UNKNOWN', 'REJECTED') for m in messages):
                    return 'INTAKE_HOLD_MESSAGE_REVIEW'
                if self.clock() >= instant(snapshot['expires_at']):
                    return 'INTAKE_EXPIRED'
                pending = self._pending_voice_retries(snapshot)
                if pending != 'READY':
                    return 'INTAKE_' + pending
                for row in self.store.pending_inputs(self.intake_id, limit=50):
                    snapshot = self._input(row)
                    pending = self._pending_voice_retries(snapshot)
                    if pending != 'READY':
                        return 'INTAKE_' + pending
                if snapshot['state']['stage'] == 'COMPLETE':
                    result = self.store.promote_once(self.intake_id,
                        verify=lambda current, evidence: verify_intake_evidence(current, evidence,
                            app_secret=self.secret, digest_key=self.key, now=self.clock()))
                    if result.get('status')=='WAIT_PENDING_INPUTS':
                        return 'INTAKE_WAIT_PENDING_INPUTS'
                    if result.get('status') not in ('PROMOTED', 'ALREADY_PROMOTED'):
                        raise SessionHalted('FRESH_INTAKE_PROMOTION_NOT_ACKNOWLEDGED')
                    ready = self._normal_ready(self.snapshot())
                elif snapshot['state']['stage'] == 'WAIT_USER':
                    return 'INTAKE_WAIT_USER_MESSAGE'
                else:
                    sent = self._send(snapshot)
                    if protocol_version(snapshot['state']) == 2 and sent not in ('SENT', 'ALREADY_SENT'):
                        return 'INTAKE_' + sent
                    return 'INTAKE_' + snapshot['state']['stage']
        return self.session.tick() if ready else 'INTAKE_WAIT_USER_MESSAGE'
