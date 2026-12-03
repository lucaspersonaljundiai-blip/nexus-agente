"""Private, restart-safe supervisor for the explicitly authorized solo V8 session.

Business state survives for 24 hours; Google grants retain their original short
windows. The receiver only queues signed envelopes. This owner worker verifies
them again, commits every intent before effects, and never replays uncertainty.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import os
import re
import signal
import threading

from .v8_session_flow import (action_transition, booking_authority, instant,
                              offer_transition, time_transition)
from .v8_session_protocol import build_message, inspect_incoming, verify_action
from .v8_session_presentation import resolve_presentation
from .v8_session_store import V8SessionStore, SessionStoreUnavailable, _hash
from .v8_session_wsgi import session_binding, PATIENT, PHONE


def utcnow():
    return datetime.now(timezone.utc)


def _ref(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True).encode()).hexdigest()


class SessionHalted(RuntimeError):
    """A categorical result only; no provider details or automatic retry."""


def authorize_booking(store, expected, request, *, app_secret, digest_key, now):
    """Fresh locked business request, real global claim and signed role evidence."""
    from .v8_session_evidence import verify_booking_evidence
    try:
        with store.owner_transaction() as cur:
            current = store._session(cur, expected['session_id'], locked=True)
            claim = store._booking(cur, expected['session_id'])
            if not current or not claim or claim['status'] != 'CLAIMED':
                return False
            state = deepcopy(current['state'])
            recorded = {k: claim[k] for k in ('status', 'run_id', 'operation_ref', 'event_id', 'verified_at')}
            state['booking'] = None
            proof = _hash(dict(binding_hash=current['binding_hash'], generation=current['generation'], state=state))
            return (recorded == current['state'].get('booking')
                and claim['generation'] == current['generation']
                and hmac.compare_digest(proof, claim['approval_sha256'])
                and booking_authority(current, expected, request, now=now)
                and verify_booking_evidence(store, current, app_secret=app_secret, digest_key=digest_key, now=now))
    except Exception:
        return False


def test_candidates(now):
    """Three future half-hour intervals in the explicitly isolated test calendar."""
    first = instant(now) + timedelta(minutes=60)
    first = first.replace(second=0, microsecond=0)
    first += timedelta(minutes=(-first.minute) % 30)
    return [dict(slot_id='v8test-' + (first + timedelta(minutes=30*i)).strftime('%Y%m%d%H%M'),
        start=(first + timedelta(minutes=30*i)).isoformat(),
        end=(first + timedelta(minutes=30*(i+1))).isoformat()) for i in range(3)]


class SessionCoordinator:
    def __init__(self, *, store, session_id, binding, app_secret, digest_key,
                 transport, calendar, clock=utcnow, image_authority=None, media=None):
        self.store, self.session_id, self.binding = store, session_id, dict(binding)
        self.secret, self.key, self.transport, self.calendar, self.clock = (
            app_secret, digest_key, transport, calendar, clock)
        self.image_authority = image_authority
        self.media = media
        self.native = None
        self.repeat_router = None

    def snapshot(self):
        value = self.store.snapshot(self.session_id)
        b = self.binding
        if (not value or value.get('self_review_approved') is not True
                or (value.get('session_id'), value.get('clinic_id'), value.get('calendar_id'),
                    value.get('patient_sender'), value.get('professional_sender'), value.get('phone_id'))
                != (self.session_id, b['clinic_id'], b['calendar_id'], b['sender'], b['sender'], b['phone_id'])):
            raise SessionHalted('SESSION_BINDING_UNAVAILABLE')
        return value

    def _commit(self, snapshot, transition, *, event_ref, event_kind='TRANSITION', inbox=None):
        result = self.store.commit_transition(self.session_id, expected_revision=snapshot['revision'],
            **transition, event_ref=event_ref, event_kind=event_kind, inbox_event_digest=inbox)
        if result.get('status') not in ('COMMITTED', 'ALREADY_COMMITTED'):
            raise SessionHalted('STATE_COMMIT_NOT_ACKNOWLEDGED')
        return result['session']

    def _same(self, snapshot, state):
        return dict(phase=snapshot['phase'], generation=snapshot['generation'], state=state)

    def _hold(self, snapshot, reason):
        state = deepcopy(snapshot['state'])
        state['reason'] = reason
        # A verified Calendar receipt remains a fact even if STOP needs review.
        phase = 'BOOKED' if snapshot['phase'] == 'BOOKED' else 'HOLD'
        if (snapshot['phase'], snapshot['state']) != (phase, state):
            self._commit(snapshot, dict(phase=phase, generation=snapshot['generation'], state=state),
                event_ref=_ref('hold', reason, snapshot['revision']), event_kind='HOLD')
        return 'HOLD'

    def _inspect(self, row, now):
        b = self.binding
        event = inspect_incoming(row['raw'], row['signature'], app_secret=self.secret, digest_key=self.key,
            clinic_id=b['clinic_id'], phone_id=b['phone_id'], sender=b['sender'], now=now)
        if not hmac.compare_digest(row['event_digest'], event['event_digest']):
            raise PermissionError('Envelope identity mismatch')
        return event

    def _current_action(self, snapshot, event, now):
        matches = []
        for message in self.store.list_messages(self.session_id, with_presentation=True):
            if message['state'] != 'ACCEPTED':
                continue
            for action in message['actions']:
                if action.get('token') == event.get('token'):
                    matches.append((message, action))
        if len(matches) != 1:
            raise PermissionError('One accepted current prompt required')
        message, action = matches[0]
        kind = message['message_key'].split(':', 1)[0]
        presentation = resolve_presentation(message, session_id=self.session_id, digest_key=self.key)
        expected = build_message(snapshot, kind, self.key, self.binding['sender'], presentation=presentation)
        if (expected['message_key'] != message['message_key']
                or expected['payload'] != message['payload']
                or expected['actions'] != message['actions']):
            raise PermissionError('Prompt no longer matches current request')
        return verify_action(event, action, digest_key=self.key, now=now,
            prompt_id=message['provider_id'], prompt_sent_at=message['attempted_at'],
            self_review_approved=snapshot['self_review_approved'])

    def _input(self, row, *, report_intent=False):
        snapshot, now = self.snapshot(), self.clock()
        if self.native is not None:
            handled = self.native.intercept(snapshot, row)
            if handled is not None:
                native_request = (handled.get('event') or {}).get('kind') in ('REQUEST_CANCEL','REQUEST_RESCHEDULE')
                if (handled.get('event') is None or handled.get('status') in (
                        'ORIGINAL_INBOX_REQUIRED','NATIVE_INPUT_UNAVAILABLE','NATIVE_RECEIPT_ROUTE_CONFLICT')
                        or (self.session_id == 'v8s-solo-20261119-a' and (not native_request
                            or handled.get('status') in ('OPENED','ALREADY_OPEN')))):
                    raise SessionHalted('NATIVE_INPUT_EVIDENCE_UNAVAILABLE')
                state = deepcopy(snapshot['state'])
                event = handled.get('event')
                if event is not None and event.get('kind') != 'STATUS':
                    previous = state.get('last_user_at')
                    state['last_user_at'] = max(event['timestamp'],
                        instant(previous) if previous else event['timestamp']).isoformat()
                transition = self._same(snapshot, state)
                if (event.get('kind') in ('REQUEST_CANCEL','REQUEST_RESCHEDULE')
                        and snapshot['phase'] in ('NEEDS_OFFER','OFFERED','SELECTED',
                            'AWAITING_PROFESSIONAL','APPROVED','NEEDS_REOFFER')
                        and state.get('booking') is None):
                    # A fresh withdrawal/change contradicts earlier CREATE
                    # authority. Persist the stop across ticks and restarts;
                    # resuming requires a new offer and all three new actions.
                    state['reason'] = ('PATIENT_CANCELLED_REQUEST' if event['kind']=='REQUEST_CANCEL'
                                       else 'PATIENT_CHANGED_REQUEST')
                    state['native_request_event_digest'] = event['event_digest']
                    transition = dict(phase='NEEDS_REOFFER', generation=snapshot['generation'], state=state)
                label = 'NATIVE_INPUT'
                if (native_request and snapshot['phase'] == 'BOOKED'
                        and handled.get('status') not in ('OPENED','ALREADY_OPEN')):
                    state['status_event_digest'] = event['event_digest']
                    state['status_reply_kind'] = ('CANCEL_UNAVAILABLE' if event['kind'] == 'REQUEST_CANCEL'
                                                  else 'CHANGE_UNAVAILABLE')
                    transition = self._same(snapshot, state)
                    label = 'CLARIFY_REQUEST'
                committed = self._commit(snapshot, transition,
                    event_ref='input:' + row['event_digest'], event_kind=label, inbox=row['event_digest'])
                return (committed, label) if report_intent else committed
        state = deepcopy(snapshot['state'])
        transition, label = self._same(snapshot, state), 'INPUT_IGNORED'
        try:
            event = self._inspect(row, now)
        except PermissionError:
            # Append-only receiver data is independently authenticated here.
            # Invalid or >24h-old input can never become an authorization.
            event = None
            label = 'INPUT_REJECTED'
        if event is not None:
            if event['kind'] != 'STATUS':
                previous = state.get('last_user_at')
                state['last_user_at'] = max(event['timestamp'],
                    instant(previous) if previous else event['timestamp']).isoformat()
            if event['kind'] == 'STATUS':
                label = 'DELIVERY_STATUS'
            elif event['kind'] == 'CLARIFY' or (event['kind'] == 'RENEW' and snapshot['phase'] in ('BOOKED', 'EXPIRED', 'HOLD')):
                label = 'CLARIFY_REQUEST'
                state['status_event_digest'] = event['event_digest']
                state['status_reply_kind'] = 'CLARIFY'
                if event['kind'] == 'CLARIFY' and snapshot['phase'] == 'BOOKED':
                    # Only use the already authenticated bytes. No write authority.
                    from .v8_booking_change_protocol import classify_text
                    item = json.loads(row['raw'])['entry'][0]['changes'][0]['value']['messages'][0]
                    intent = classify_text(item.get('text', {}).get('body'))
                    if intent in ('REQUEST_CANCEL','REQUEST_RESCHEDULE'):
                        state['status_reply_kind'] = ('CANCEL_UNAVAILABLE' if intent == 'REQUEST_CANCEL'
                                                      else 'CHANGE_UNAVAILABLE')
                if (snapshot['phase'] == 'NEEDS_OFFER' and snapshot['generation'] == 0
                        and snapshot['state'].get('last_user_at') is None):
                    state['initial_query_only'] = True
            elif event['kind'] == 'QUERY':
                label = 'STATUS_QUERY'
                state['status_event_digest'] = event['event_digest']
                state.pop('status_reply_kind', None)
                # A genuine user query proves a messaging window, but must not
                # grant the first continuation merely by setting last_user_at.
                # Existing in-progress work and accepted roles are untouched.
                if (snapshot['phase'] == 'NEEDS_OFFER' and snapshot['generation'] == 0
                        and snapshot['state'].get('last_user_at') is None):
                    state['initial_query_only'] = True
            elif event['kind'] == 'ACTION':
                try:
                    verified = self._current_action(snapshot, event, now)
                    transition = action_transition(snapshot, role=verified['role'], action=verified['action'],
                        choice=verified['choice'], event_digest=event['event_digest'],
                        occurred_at=event['timestamp'], now=now)
                    label = 'ACTION_' + verified['action']
                except (PermissionError, ValueError, KeyError, TypeError):
                    state['status_event_digest'] = event['event_digest']
                    label = 'STALE_ACTION'
            elif event['kind'] == 'RENEW':
                label = 'USER_CONTINUATION'
                state.pop('initial_query_only', None)
                if snapshot['phase'] == 'NEEDS_REOFFER' and now < instant(snapshot['expires_at']):
                    transition = action_transition(snapshot, role='PATIENT', action='RENEW',
                        event_digest=event['event_digest'], occurred_at=event['timestamp'], now=now)
                elif (snapshot['phase'] != 'NEEDS_OFFER'
                        or state.get('access_status') or state.get('next_calendar_check_at')):
                    state['status_event_digest'] = event['event_digest']
        committed = self._commit(snapshot, transition, event_ref='input:' + row['event_digest'],
                                 event_kind=label, inbox=row['event_digest'])
        return (committed, label) if report_intent else committed

    def _send(self, snapshot, kind):
        now = self.clock()
        last = snapshot['state'].get('last_user_at')
        if not last or not now < instant(last) + timedelta(hours=24):
            return 'WAIT_USER_MESSAGE'
        semantic = build_message(snapshot, kind, self.key, self.binding['sender'])
        existing = [message for message in self.store.list_messages(self.session_id, with_presentation=True)
                    if message['message_key'] == semantic['message_key']]
        if len(existing) > 1:
            raise SessionHalted('MESSAGE_IDENTITY_AMBIGUOUS')
        if existing:
            message = existing[0]
            presentation = resolve_presentation(message, session_id=self.session_id, digest_key=self.key)
            plan = build_message(snapshot, kind, self.key, self.binding['sender'], presentation=presentation)
        else:
            presentation = self.image_authority.resolve() if self.image_authority is not None else None
            plan = build_message(snapshot, kind, self.key, self.binding['sender'], presentation=presentation)
            result = self.store.plan_message(self.session_id, **plan, expected_revision=snapshot['revision'])
            if result.get('status') not in ('PLANNED', 'ALREADY_PLANNED'):
                raise SessionHalted('MESSAGE_PLAN_NOT_ACKNOWLEDGED')
            message = result['message']
        recorded_presentation = resolve_presentation(message, session_id=self.session_id, digest_key=self.key)
        if (recorded_presentation != presentation or message['message_key'] != plan['message_key']
                or message['payload'] != plan['payload'] or message['actions'] != plan['actions']
                or (message['expires_at'] is None) != (plan['expires_at'] is None)
                or plan['expires_at'] is not None and instant(message['expires_at']) != instant(plan['expires_at'])):
            raise SessionHalted('MESSAGE_PLAN_MISMATCH')
        if message['state'] == 'ACCEPTED':
            return 'ALREADY_SENT'
        if message['state'] != 'PLANNED':
            raise SessionHalted('MESSAGE_ATTEMPT_REQUIRES_REVIEW')
        if snapshot.get('audio_enabled') is True and kind != 'professional_review':
            if self.media is None:
                return 'AUDIO_CONFIGURATION_REQUIRED'
            blocked = self.media.session_blocked(snapshot)
            if blocked:
                return blocked
            audio_status = self.media.before_session(snapshot, kind)
            if audio_status != 'READY':
                return audio_status
        claimed = self.store.claim_message(self.session_id, plan['message_key'])
        if claimed.get('status') != 'CLAIMED':
            raise SessionHalted('MESSAGE_CLAIM_NOT_ACKNOWLEDGED')
        # This check occurs after ATTEMPTED: a crash or changed context consumes
        # the attempt and stops. It cannot silently send a different message.
        current = self.snapshot()
        checked = self.clock()
        if (build_message(current, kind, self.key, self.binding['sender'], presentation=presentation) != plan
                or not current['state'].get('last_user_at')
                or checked >= instant(current['state']['last_user_at']) + timedelta(hours=24)
                or plan['expires_at'] is not None and checked >= instant(plan['expires_at'])):
            raise SessionHalted('MESSAGE_CONTEXT_CHANGED')
        send_args = dict(session=current, kind=kind, digest_key=self.key)
        if presentation is not None:
            send_args['presentation'] = presentation
        outcome = self.transport.send_session_once(plan['payload'], **send_args)
        recorded = self.store.record_send(self.session_id, plan['message_key'],
            outcome=outcome.state, provider_id=outcome.provider_id)
        if recorded.get('status') != 'RECORDED' or outcome.state != 'ACCEPTED':
            raise SessionHalted('MESSAGE_RESULT_REQUIRES_REVIEW')
        return 'SENT'

    def _calendar_wait(self, snapshot, result):
        status, now = result.get('status', 'UNAVAILABLE'), self.clock()
        if status in ('TOKEN_UNAVAILABLE', 'WINDOW_TOO_SHORT'):
            result = self.calendar.refresh_if_eligible(self.session_id)
            status = result.get('status', 'REFRESH_UNAVAILABLE')
        if status == 'HOLD':
            return self._hold(self.snapshot(), 'CALENDAR_EPOCH_REQUIRES_REVIEW')
        state = deepcopy(snapshot['state'])
        state['access_status'] = status
        not_before = result.get('not_before')
        state['next_calendar_check_at'] = (now if status == 'REFRESHED' else
            max(now + timedelta(seconds=60), instant(not_before)) if not_before
            else now + timedelta(seconds=60)).isoformat()
        self._commit(snapshot, self._same(snapshot, state),
            event_ref=_ref('calendar_wait', snapshot['revision'], status), event_kind='CALENDAR_WAIT')
        return status

    def tick(self):
        # Session-level lock remains held across network calls. Individual
        # transactions are short; no SQL transaction spans provider I/O.
        with self.store.leader_lock(self.session_id) as acquired:
            if not acquired:
                return 'OTHER_WORKER_ACTIVE'
            current = self.snapshot()
            if current.get('audio_enabled') is True:
                if self.media is None:
                    return 'AUDIO_CONFIGURATION_REQUIRED'
                blocked = self.media.session_blocked(current)
                if blocked:
                    # An uncertain audio attempt belongs to the whole session,
                    # even after its original revision. Do not consume newer
                    # patient actions or begin Calendar work around that hold.
                    return blocked
            result = self._tick_locked()
            self._reply_status()
            return result

    def _reply_status(self):
        current = self.snapshot()
        requested = current['state'].get('status_event_digest')
        if not requested:
            return
        if (self.native is not None and current['phase'] == 'BOOKED'
                and current['state'].get('status_reply_kind') is None):
            origin = self.native.origin_loader(self.session_id)
            if origin is None:
                raise SessionHalted('CURRENT_BOOKING_ORIGIN_UNAVAILABLE')
            notice = self.native.status_notice(origin)
            if notice is None:
                raise SessionHalted('CURRENT_BOOKING_STATUS_UNAVAILABLE')
            if current['state'].get('native_booking_notice') != notice:
                state = deepcopy(current['state'])
                state['native_booking_notice'] = notice
                current = self._commit(current, self._same(current, state),
                    event_ref=_ref('native_status', requested, current['revision']), event_kind='NATIVE_STATUS')
        sent = self._send(current, 'status')
        if sent in ('SENT', 'ALREADY_SENT'):
            self._clear_accepted_status(current, self.store.list_messages(self.session_id, with_presentation=True))

    def _clear_accepted_status(self, snapshot, messages):
        """Acknowledge this exact answered query without advancing any role.

        A crash can leave an ACCEPTED status and its pending query together.
        Resolve that pair before the phase or intake generation can change,
        otherwise a fresh rendering could send the same query's reply again.
        The request digest participates in the canonical message identity.
        This only removes its notification flag through the ordinary CAS; it
        cannot supply a patient confirmation or professional approval proof.
        """
        requested = snapshot['state'].get('status_event_digest')
        if not requested:
            return snapshot
        semantic = build_message(snapshot, 'status', self.key, self.binding['sender'])
        matches = [message for message in messages
            if message.get('state') == 'ACCEPTED'
            and message.get('message_key') == semantic['message_key']
            and type(message.get('provider_id')) is str
            and re.fullmatch(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}', message['provider_id'])]
        if len(matches) != 1:
            return snapshot
        receipt = matches[0]
        presentation = resolve_presentation(receipt, session_id=self.session_id, digest_key=self.key)
        plan = build_message(snapshot, 'status', self.key, self.binding['sender'], presentation=presentation)
        if receipt.get('payload') != plan['payload'] or receipt.get('actions') != plan['actions'] or plan['actions'] != []:
            raise SessionHalted('STATUS_PRESENTATION_MISMATCH')
        state = deepcopy(snapshot['state'])
        state.pop('status_event_digest')
        state.pop('status_reply_kind', None)
        return self._commit(snapshot, self._same(snapshot, state),
            event_ref=_ref('status_answered', requested, snapshot['revision']), event_kind='STATUS_ANSWERED')

    def _tick_locked(self):
        snapshot = self.snapshot()
        messages = self.store.list_messages(self.session_id, with_presentation=True)
        snapshot = self._clear_accepted_status(snapshot, messages)
        blocked = False
        if any(x['state'] in ('ATTEMPTED', 'UNKNOWN', 'REJECTED') for x in messages):
            self._hold(snapshot, 'MESSAGE_ATTEMPT_REQUIRES_REVIEW')
            snapshot, blocked = self.snapshot(), True
        elif any(x['phase'] != 'CLOSED' for x in self.store.list_epochs(self.session_id)):
            self._hold(snapshot, 'CALENDAR_EPOCH_REQUIRES_REVIEW')
            snapshot, blocked = self.snapshot(), True
        timed = time_transition(snapshot, now=self.clock())
        if timed:
            snapshot = self._commit(snapshot, timed, event_ref=_ref('deadline', snapshot['revision']),
                                    event_kind='DEADLINE')
        # A persisted clarification must be answered before consuming more inputs.
        # Keep its durable event identity across a restart and do not overwrite it.
        if snapshot['state'].get('status_reply_kind') is not None:
            return snapshot['phase']
        query_seen, progression_seen, native_seen = False, False, False
        for row in self.store.pending_inputs(self.session_id, limit=50):
            if self.repeat_router is not None:
                target = self.repeat_router.forward(snapshot, row)
                if target is not None:
                    snapshot = self._commit(snapshot, self._same(snapshot, deepcopy(snapshot['state'])),
                        event_ref='input:' + row['event_digest'],
                        event_kind='REPEAT_ROUTE:' + target, inbox=row['event_digest'])
                    continue
            snapshot, intent = self._input(row, report_intent=True)
            query_seen = query_seen or intent == 'STATUS_QUERY'
            progression_seen = progression_seen or intent == 'USER_CONTINUATION' or intent.startswith('ACTION_')
            native_seen = native_seen or intent == 'NATIVE_INPUT'
            if intent == 'CLARIFY_REQUEST':
                return snapshot['phase']
        snapshot = self.snapshot()
        phase, state, now = snapshot['phase'], snapshot['state'], self.clock()
        if not state.get('last_user_at'):
            return 'WAIT_USER_MESSAGE'
        if blocked:
            return 'HOLD'
        if phase in ('HOLD', 'EXPIRED'):
            return phase
        if phase == 'NEEDS_OFFER' and snapshot['generation'] == 0 and state.get('initial_query_only') is True:
            return 'WAIT_USER_CONTINUATION'
        # The common status path answers this cycle without starting provider
        # work. Prior approvals remain available for a later normal cycle; a
        # genuine continuation/action in the same batch retains its authority.
        if query_seen and not progression_seen:
            return phase
        if native_seen and not progression_seen and phase != 'BOOKED':
            return phase
        if phase == 'NEEDS_OFFER':
            if snapshot['generation'] == 0:
                sent = self._send(snapshot, 'resume')
                if sent not in ('SENT', 'ALREADY_SENT'):
                    return sent
            if state.get('next_calendar_check_at') and now < instant(state['next_calendar_check_at']):
                return state.get('access_status', 'WAIT_CALENDAR')
            started = self.clock()
            available = self.calendar.availability(test_candidates(started))
            if available.get('status') != 'AVAILABLE':
                return self._calendar_wait(snapshot, available)
            if not available.get('slots'):
                return self._calendar_wait(snapshot, dict(status='NO_FREE_TEST_SLOTS'))
            transition = offer_transition(snapshot, available['slots'][:3],
                checked_at=available.get('checked_at', started), now=self.clock())
            transition['state'].pop('next_calendar_check_at', None)
            transition['state'].pop('access_status', None)
            snapshot = self._commit(snapshot, transition,
                event_ref=_ref('offer', snapshot['revision'], transition['generation']), event_kind='FRESH_OFFER')
            self._send(snapshot, 'offer')
        elif phase == 'OFFERED':
            self._send(snapshot, 'offer')
        elif phase == 'SELECTED':
            self._send(snapshot, 'patient_review')
        elif phase == 'AWAITING_PROFESSIONAL':
            sent = self._send(snapshot, 'patient_pending')
            if sent not in ('SENT', 'ALREADY_SENT'):
                return sent
            self._send(snapshot, 'professional_review')
        elif phase == 'NEEDS_REOFFER':
            self._send(snapshot, 'renew')
        elif phase == 'APPROVED':
            if state.get('next_calendar_check_at') and now < instant(state['next_calendar_check_at']):
                return state.get('access_status', 'WAIT_CALENDAR')
            booked = self.calendar.book(snapshot)
            if booked.get('status') == 'CONFLICT':
                state = deepcopy(state)
                state['reason'] = 'SLOT_NO_LONGER_AVAILABLE'
                # Version only a new conflict. Previously accepted renewal
                # prompts retain their exact payload, key and button token.
                state['reason_message_version'] = 1
                snapshot = self._commit(snapshot, dict(phase='NEEDS_REOFFER', generation=snapshot['generation'], state=state),
                    event_ref=_ref('conflict', snapshot['revision']), event_kind='SLOT_CONFLICT')
                self._send(snapshot, 'renew')
            elif booked.get('status') == 'CONFIRMED':
                self._send(self.snapshot(), 'confirmed')
            else:
                current = self.snapshot()
                if current['state'].get('booking') or booked.get('status') in ('HOLD', 'DENIED', 'DISABLED'):
                    return self._hold(current, 'BOOKING_REQUIRES_REVIEW')
                return self._calendar_wait(current, booked)
        elif phase == 'BOOKED':
            self._send(snapshot, 'confirmed')
            if self.native is not None:
                self.native.tick_booking(self.session_id)
        elif phase == 'BOOKING':
            return self._hold(snapshot, 'BOOKING_REQUIRES_REVIEW')
        return self.snapshot()['phase']


def build_worker(env):
    from .v6_private_pilot_runtime import WORKER, owner_connection
    from .v6_exclusive_meta_line import V6ExclusiveMetaLine
    from .v6_meta_test_transport import V6MetaTestTransport
    from .v8_session_calendar import OriginalCalendarProvider, SessionCalendarAdapter
    from .v8_session_image import SessionImageAuthority
    if (env.get('RENDER_SERVICE_ID') != WORKER
            or env.get('NEXUS_V8_SESSION_WORKER_ENABLED') != 'YES'
            or env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') != 'YES'):
        raise PermissionError('Explicit private solo-session opt-in required')
    b = session_binding(env)
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    secret = env['NEXUS_V6_META_APP_SECRET'].encode('ascii')
    if len(key) != 32 or len(secret) < 32:
        raise PermissionError('Private session authentication required')
    authority = lambda: (env.get('NEXUS_V8_SESSION_WORKER_ENABLED') == 'YES'
        and env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') == 'YES')
    store = V8SessionStore(lambda: owner_connection(env), current_authority=authority, enabled=True)
    provider = OriginalCalendarProvider(env, service_id='v8-solo-test-30min')
    if (b['clinic_id'], b['calendar_id']) != (provider.binding['clinic_id'], provider.binding['calendar_id']):
        raise PermissionError('Calendar session binding mismatch')
    def admission(expected, request):
        return (authority() and authorize_booking(store, expected, request,
            app_secret=secret, digest_key=key, now=utcnow()))
    calendar = SessionCalendarAdapter(provider=provider, store=store, session_authority=admission, enabled=True)
    token = env['NEXUS_V6_META_ACCESS_TOKEN']
    image_authority = (SessionImageAuthority(lambda: owner_connection(env), access_token=token,
        phone_id=PHONE, enabled=True) if env.get('NEXUS_V8_SESSION_IMAGE_ENABLED') == 'YES' else None)
    line = V6ExclusiveMetaLine(access_token=token, graph_version='v27.0', enabled=True)
    transport_args = dict(access_token=token, graph_version='v27.0', test_phone_number_id=PHONE,
        allowed_recipient=PATIENT, exclusive_line_authority=line, enabled=True)
    audio_authority, model_path = None, None
    if env.get('NEXUS_V8_INTAKE_MODE_ENABLED') == 'YES':
        from pathlib import Path
        from .v8_intake_audio import IntakeAudioAuthority, readiness
        root = Path(__file__).resolve().parents[1]
        if readiness(root).get('ready') is not True:
            raise PermissionError('Approved complete voice release required')
        from .v8_live_voice import prepare_recognizer
        model_path = prepare_recognizer()
        audio_authority = IntakeAudioAuthority(lambda: owner_connection(env),
            access_token=token, phone_id=PHONE, root=root, enabled=True)
        transport_args['session_audio_authority'] = audio_authority
    if image_authority is not None:
        transport_args['session_image_authority'] = image_authority
    transport = V6MetaTestTransport(**transport_args)
    coordinator = SessionCoordinator(store=store, session_id=b['session_id'], binding=b,
        app_secret=secret, digest_key=key, transport=transport, calendar=calendar, image_authority=image_authority)
    from .v8_native_runtime import build_native_workflows, NativeSupervisor
    native = build_native_workflows(env, binding=b, store=store, provider=provider, calendar=calendar,
        image_authority=image_authority, transport=transport, app_secret=secret, digest_key=key,
        connect=lambda: owner_connection(env), base_authority=authority)
    coordinator.native = native
    fresh = env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') == 'YES'
    repeat = env.get('NEXUS_V8_REPEAT_INTAKE_ENABLED') == 'YES'
    if fresh or repeat:
        from .v8_intake_store import V8IntakeStore
        from .v8_intake_worker import FreshIntakeCoordinator
        intake_store = V8IntakeStore(lambda: owner_connection(env),
            current_authority=lambda: authority() and (
                env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') == 'YES'
                or env.get('NEXUS_V8_REPEAT_INTAKE_ENABLED') == 'YES'), enabled=True)
        def make_intake(identity, session_worker, binding):
            media = None
            if audio_authority is not None:
                from .v8_intake_media import IntakeMediaCoordinator, MediaJournal
                media = IntakeMediaCoordinator(journal=MediaJournal(intake_store),
                    audio_authority=audio_authority, transport=transport, binding=binding,
                    app_secret=secret, digest_key=key, model_path=model_path, voice_token=token)
                session_worker.media = media
            return FreshIntakeCoordinator(store=intake_store, intake_id=identity, binding=binding,
                app_secret=secret, digest_key=key, transport=transport,
                session_coordinator=session_worker, image_authority=image_authority, media=media)
        anchor_intake = intake_store.snapshot(b['session_id']) if repeat else None
        if fresh and (not repeat or anchor_intake is not None):
            worker = make_intake(b['session_id'], coordinator, b)
        else:
            worker = coordinator
        if repeat:
            from .v8_repeat_intake import RepeatRouter, RepeatSupervisor
            if audio_authority is None or image_authority is None:
                raise PermissionError('Repeat intake requires approved voice and image configuration')
            anchor = store.snapshot(b['session_id']) or anchor_intake
            if anchor is None:
                raise PermissionError('Verified repeat anchor required')
            router = RepeatRouter(anchor=b['session_id'], binding=anchor['binding'],
                store=store, intake_store=intake_store, app_secret=secret, digest_key=key,
                clock=utcnow, authority=lambda: authority() and
                    env.get('NEXUS_V8_REPEAT_INTAKE_ENABLED') == 'YES')
            coordinator.repeat_router = router
            def make_repeat_worker(intake):
                identity = intake['intake_id']
                binding = dict(b, session_id=identity)
                session_worker = SessionCoordinator(store=store, session_id=identity,
                    binding=binding, app_secret=secret, digest_key=key, transport=transport,
                    calendar=calendar, image_authority=image_authority)
                repeat_native = native
                if (env.get('NEXUS_V8_NATIVE_REPEAT_SCOPE_APPROVED') == 'YES'
                        and env.get('NEXUS_V8_NATIVE_SCHEMA_READY') == 'YES'):
                    # The separate owner opt-in extends scope ONLY to the
                    # verified repeat identity, never the protected anchor.
                    scoped_env = dict(env)
                    scoped = json.loads(env.get('NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON', '[]'))
                    if type(scoped) is not list:
                        raise PermissionError('Exact native repeat scope required')
                    scoped = list(dict.fromkeys(scoped + [identity]))
                    if len(scoped) > 20:
                        raise PermissionError('Native repeat scope requires owner review')
                    scoped_env['NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON'] = json.dumps(scoped)
                    repeat_native = build_native_workflows(scoped_env, binding=binding, store=store,
                        provider=provider, calendar=calendar, image_authority=image_authority,
                        transport=transport, app_secret=secret, digest_key=key,
                        connect=lambda: owner_connection(env), base_authority=authority)
                session_worker.native = repeat_native
                repeat_worker = make_intake(identity, session_worker, binding)
                return NativeSupervisor(repeat_worker, repeat_native) if repeat_native is not None else repeat_worker
            worker = RepeatSupervisor(worker, router, make_repeat_worker)
    else:
        worker = coordinator
    return NativeSupervisor(worker, native) if native is not None else worker


def main():
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    try:
        worker = build_worker(dict(os.environ))
        from psycopg import OperationalError, InterfaceError
    except Exception:
        print('V8_SESSION_CONFIGURATION_UNAVAILABLE', flush=True)
        return 2
    previous, last_log, halted = None, utcnow(), False
    while not stop.is_set():
        if not halted:
            try:
                result = worker.tick()
            except (SessionStoreUnavailable, OperationalError, InterfaceError):
                # Reconnect only after a database read/connection failure. The
                # next tick first checks durable journals, so a recorded or
                # uncertain effect is never repeated by this recovery path.
                result = 'WAIT_DATABASE_RECONNECT'
            except Exception:
                # A new process also checks persisted uncertain journals before
                # any effect. Never replay a tick after an unclassified failure.
                result, halted = 'HOLD_PRIVATE_REVIEW', True
        if result != previous or utcnow() - last_log >= timedelta(seconds=60):
            print('V8_SESSION_' + result, flush=True)
            previous, last_log = result, utcnow()
        stop.wait(10 if result == 'WAIT_DATABASE_RECONNECT' else 2)
    print('V8_SESSION_SUPERVISOR_STOPPED', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
