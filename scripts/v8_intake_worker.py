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

from .v8_intake_protocol import (build_message, initial_state, inspect_incoming,
                                 transition, verify_reply)
from .v8_session_flow import instant
from .v8_session_presentation import resolve_presentation
from .v8_session_store import _hash
from .v8_session_worker import SessionHalted


def utcnow():
    return datetime.now(timezone.utc)


def _inspect(row, snapshot, *, app_secret, digest_key, now):
    raw = bytes(row['raw'])
    if (row.get('raw_sha256') is not None
            and not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), row['raw_sha256'])):
        raise PermissionError('Intake raw evidence mismatch')
    event = inspect_incoming(raw, row['signature'], app_secret=app_secret,
        digest_key=digest_key, clinic_id=snapshot['clinic_id'],
        phone_id=snapshot['phone_id'], sender=snapshot['patient_sender'], now=now)
    if not hmac.compare_digest(row['event_digest'], event['event_digest']):
        raise PermissionError('Intake event identity mismatch')
    return event


def _reply(event, messages, snapshot, *, digest_key, now):
    matches = [message for message in messages if message.get('state') == 'ACCEPTED'
        and any(action.get('token') == event.get('token') for action in message['actions'])]
    if len(matches) != 1:
        raise PermissionError('One accepted current intake prompt required')
    return verify_reply(event, matches[0], snapshot, digest_key=digest_key, now=now)


def apply_input(snapshot, row, messages, *, app_secret, digest_key, now):
    """Authenticate, reduce and label an envelope; invalid input is a no-op."""
    state = deepcopy(snapshot['state'])
    try:
        event = _inspect(row, snapshot, app_secret=app_secret, digest_key=digest_key, now=now)
    except (PermissionError, ValueError, TypeError, KeyError):
        return state, 'INPUT_REJECTED'
    if event['kind'] == 'STATUS':
        return state, 'DELIVERY_STATUS'
    try:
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
        if (snapshot['state']['stage'] != 'COMPLETE'
                or not instant(snapshot['created_at']) <= now < instant(snapshot['expires_at'])
                or type(evidence) is not dict or set(evidence) != {'inbox', 'events', 'messages'}):
            return False
        inbox = {row['event_digest']: row for row in evidence['inbox']}
        if len(inbox) != len(evidence['inbox']):
            return False
        messages = evidence['messages']
        if (len({m['message_key'] for m in messages}) != len(messages)
                or any(m['state'] != 'ACCEPTED' for m in messages)
                or len({m['provider_id'] for m in messages}) != len(messages)):
            return False
        replay = deepcopy(snapshot)
        replay.update(revision=0, state=initial_state())
        consumed, provider_events, completion = set(), set(), None
        events = sorted(evidence['events'], key=lambda e: (instant(e['created_at']), e['event_ref']))
        for record in events:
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
            state, label = apply_input(replay, row, available, app_secret=app_secret,
                                       digest_key=digest_key, now=processed)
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
                if state['stage'] == 'COMPLETE':
                    if (event['kind'] != 'ACTION' or label != 'ACTION_CONFIRM'
                            or replay['state']['stage'] != 'FINAL_REVIEW'
                            or state['completion_event_digest'] != digest
                            or instant(state['confirmed_at']) != instant(event['timestamp'])):
                        return False
                    completion = digest
            replay.update(revision=revision, state=state)
            consumed.add(digest)
        return (replay['revision'] == snapshot['revision']
                and replay['state'] == snapshot['state']
                and completion == snapshot['state']['completion_event_digest']
                and completion is not None)
    except Exception:
        return False


class FreshIntakeCoordinator:
    def __init__(self, *, store, intake_id, binding, app_secret, digest_key,
                 transport, session_coordinator, image_authority, clock=utcnow):
        if image_authority is None:
            raise PermissionError('NIA image required for this new test')
        self.store, self.intake_id, self.binding = store, intake_id, dict(binding)
        self.secret, self.key, self.transport = app_secret, digest_key, transport
        self.session, self.image_authority, self.clock = session_coordinator, image_authority, clock

    def snapshot(self):
        value, b = self.store.snapshot(self.intake_id), self.binding
        if (not value or value.get('self_review_approved') is not True
                or (value.get('intake_id'), value.get('clinic_id'), value.get('calendar_id'),
                    value.get('patient_sender'), value.get('professional_sender'), value.get('phone_id'))
                != (self.intake_id, b['clinic_id'], b['calendar_id'], b['sender'], b['sender'], b['phone_id'])):
            raise SessionHalted('FRESH_INTAKE_BINDING_UNAVAILABLE')
        return value

    def _normal_ready(self, snapshot):
        current = self.session.store.snapshot(self.intake_id)
        if current is None:
            return False
        confirmed = instant(snapshot['state']['confirmed_at']) if snapshot['state']['confirmed_at'] else None
        immutable = (dict(session_id=self.intake_id, binding=snapshot['binding'],
            answers=snapshot['state']['answers'], audio_enabled=False,
            confirmed_at=confirmed.isoformat(), expires_at=(confirmed + timedelta(hours=24)).isoformat(),
            self_review_approved=True) if confirmed is not None else None)
        if (snapshot['state']['stage'] != 'COMPLETE'
                or immutable is None or current['binding_hash'] != _hash(immutable)
                or any(current[k] != v for k, v in immutable.items())):
            raise SessionHalted('FRESH_INTAKE_PROMOTION_MISMATCH')
        return True

    def _input(self, row):
        snapshot = self.snapshot()
        state, label = apply_input(snapshot, row,
            self.store.list_messages(self.intake_id, with_presentation=True),
            app_secret=self.secret, digest_key=self.key, now=self.clock())
        result = self.store.commit_state(self.intake_id, expected_revision=snapshot['revision'],
            state=state, event_ref='input:' + row['event_digest'], event_kind=label,
            inbox_event_digest=row['event_digest'])
        if result.get('status') not in ('COMMITTED', 'ALREADY_COMMITTED'):
            raise SessionHalted('FRESH_INTAKE_COMMIT_NOT_ACKNOWLEDGED')
        return result['intake']

    def _send(self, snapshot):
        now = self.clock()
        last = snapshot['state']['last_user_at']
        if (last is None or now >= instant(last) + timedelta(hours=24)
                or now >= instant(snapshot['expires_at'])):
            return 'WAIT_USER_MESSAGE'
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
        if recorded.get('status') != 'RECORDED' or outcome.state != 'ACCEPTED':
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
                for row in self.store.pending_inputs(self.intake_id, limit=50):
                    snapshot = self._input(row)
                if snapshot['state']['stage'] == 'COMPLETE':
                    result = self.store.promote_once(self.intake_id,
                        verify=lambda current, evidence: verify_intake_evidence(current, evidence,
                            app_secret=self.secret, digest_key=self.key, now=self.clock()))
                    if result.get('status') not in ('PROMOTED', 'ALREADY_PROMOTED'):
                        raise SessionHalted('FRESH_INTAKE_PROMOTION_NOT_ACKNOWLEDGED')
                    ready = self._normal_ready(self.snapshot())
                elif snapshot['state']['stage'] == 'WAIT_USER':
                    return 'INTAKE_WAIT_USER_MESSAGE'
                else:
                    self._send(snapshot)
                    return 'INTAKE_' + snapshot['state']['stage']
        return self.session.tick() if ready else 'INTAKE_WAIT_USER_MESSAGE'
