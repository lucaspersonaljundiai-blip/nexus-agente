"""Multi-patient V8 receiver: route each signed WhatsApp message to its sender's attendance.

Only active when NEXUS_V8_MULTI_PATIENT=YES. The Meta signature is verified before any
state is read; the sender is read only from the verified payload and then every existing
check (inspect_incoming) runs for exactly that sender. A sender with no open attendance
gets a new fresh intake automatically; a past booking never swallows a new message.
"""
import re
import hmac
import json
from datetime import datetime, timedelta, timezone

from nexus_integrado.nexus_adaptacao.integration_envelope import inspect_signed_webhook

from .v8_session_protocol import booked_start, inspect_incoming, sender_digest

_PAST_AFTER = timedelta(minutes=30)


def _why(code):
    """Fixed diagnostic codes only: never request content, numbers or secrets."""
    try:
        print(code, flush=True)
    except Exception:
        pass
_INTAKE_TTL = timedelta(hours=23)


class IntakeCommitUnknown(RuntimeError):
    """A committed intake may already exist; never blindly repeat its creation."""


def verified_sender(raw, signature, *, app_secret, clinic_id, phone_id):
    """Sender of the single message/status in a correctly signed envelope; else PermissionError."""
    try:
        inspect_signed_webhook(raw, signature, app_secret=app_secret, clinic_phone_ids={clinic_id: phone_id})
        value = json.loads(raw)['entry'][0]['changes'][0]['value']
        messages, statuses = value.get('messages', []), value.get('statuses', [])
        if len(messages) + len(statuses) != 1:
            raise ValueError()
        sender = messages[0].get('from') if messages else statuses[0].get('recipient_id')
        if type(sender) is not str:
            raise ValueError()
        return sender
    except Exception:
        raise PermissionError('Authenticated single Meta event required') from None


class V8MultiIngress:
    def __init__(self, *, store, intake_store, base_binding, app_secret, digest_key,
                 clock=lambda: datetime.now(timezone.utc), open_new=False):
        for obj, names in ((store, ('snapshot', 'enqueue_raw', 'latest_for_sender')),
                           (intake_store, ('snapshot', 'enqueue_raw', 'latest_for_sender',
                                           'prepare_once', 'receipt_route'))):
            if any(not callable(getattr(obj, n, None)) for n in names):
                raise PermissionError('Private multi-patient ingress dependencies required')
        need = {'clinic_id', 'calendar_id', 'professional_sender', 'phone_id'}
        # professional_id/unit_id are optional here: the public receiver has no Google enrollment, so
        # they are then read from the clinic's existing pilot session (same values the worker uses).
        if not need <= set(base_binding) <= need | {'professional_id', 'unit_id'}:
            raise PermissionError('Exact clinic binding required')
        self.store, self.intake, self.base = store, intake_store, dict(base_binding)
        self.secret, self.key, self.clock = app_secret, digest_key, clock
        # The public receiver (open_new=False) can never create an attendance: a sender with no open
        # attendance is only appended, signed and untouched, to the unrouted mailbox. The private worker
        # (open_new=True, owner role) opens the attendance and routes the message.
        self.open_new = open_new is True
        if not self.open_new and not callable(getattr(intake_store, 'enqueue_unrouted', None)):
            raise PermissionError('Private multi-patient ingress dependencies required')

    def _ids(self):
        if 'professional_id' in self.base and 'unit_id' in self.base:
            return self.base['professional_id'], self.base['unit_id']
        found = self.store.pilot_identifiers(clinic_id=self.base['clinic_id'], calendar_id=self.base['calendar_id'])
        if found is None:
            raise PermissionError('Clinic professional and unit not found')
        self.base['professional_id'], self.base['unit_id'] = found
        return found

    def _scope(self, digest):
        return dict(clinic_id=self.base['clinic_id'], sender_digest=digest, calendar_id=self.base['calendar_id'])

    def _active_session(self, digest):
        sid = self.store.latest_for_sender(**self._scope(digest))
        if sid is None:
            return None
        snap = self.store.snapshot(sid)
        if snap is None or snap['phase'] == 'EXPIRED':
            return None
        if snap['phase'] == 'BOOKED':
            try:
                if booked_start(snap) + _PAST_AFTER <= self.clock():
                    return None            # past consultation: a new message opens a new attendance
            except Exception:
                return sid
        return sid

    def has_route(self, digest):
        """True when the sender already has an open intake or an active session."""
        return (self.intake.latest_for_sender(**self._scope(digest)) is not None
                or self._active_session(digest) is not None)

    def _open_intake(self, sender, digest, opened_at):
        now = self.clock()
        intake_id = 'v8s-%s-%s' % (now.strftime('%Y%m%d%H%M%S'), digest[:12])
        professional_id, unit_id = self._ids()
        binding = dict(clinic_id=self.base['clinic_id'], calendar_id=self.base['calendar_id'],
                       professional_id=professional_id, unit_id=unit_id,
                       patient_sender=sender, professional_sender=self.base['professional_sender'],
                       phone_id=self.base['phone_id'], sender_digest=digest)
        try:
            r = self.intake.prepare_once(intake_id, binding=binding, request_ref='auto-' + intake_id,
                expires_at=(min(now + _INTAKE_TTL, opened_at + timedelta(hours=24))).isoformat(timespec='microseconds').replace('+00:00', 'Z'),
                self_review_approved=True,
                opened_by_message_at=opened_at.isoformat(timespec='microseconds').replace('+00:00', 'Z'))
        except Exception as error:
            # Never log exception text: database errors can quote values. Only the exception class,
            # the five-character SQLSTATE and, for our own fixed refusals, the fixed reason code.
            code = getattr(error, 'sqlstate', None)
            code = code if isinstance(code, str) and re.fullmatch(r'[0-9A-Z]{5}', code) else 'NONE'
            reason = ''
            if type(error).__name__ == '_Denied':
                text = str(error)
                reason = '_' + text if re.fullmatch(r'[a-z0-9_]{1,60}', text) else ''
            _why('V8_MULTI_OPEN_RAISED_' + type(error).__name__ + '_' + code + reason)
            raise
        if r.get('status') not in ('PREPARED', 'ALREADY_PREPARED'):
            cause = str(r.get('cause') or r.get('reason') or '')
            _why('V8_MULTI_OPEN_STATUS_' + str(r.get('status'))[:24] + ('_' + cause[:60] if re.fullmatch(r'[A-Za-z0-9_]{1,60}', cause) else ''))
            if r.get('status') == 'COMMIT_UNKNOWN_NO_RETRY':
                raise IntakeCommitUnknown('INTAKE_COMMIT_UNKNOWN')
            if cause.startswith(('OperationalError_', 'InterfaceError_', 'AdminShutdown_', 'ConnectionFailure_', 'CannotConnectNow_')):
                from .v8_session_store import SessionStoreUnavailable
                raise SessionStoreUnavailable('intake_database_unavailable')
            return None
        return intake_id

    def history_scope(self,digest):
        return dict(self._scope(digest),phone_id=self.base['phone_id'])

    def historical_receipt(self,event,raw,signature):
        return self.store.routed_receipt(raw=raw,signature=signature,event_digest=event['event_digest'],
                                         **self.history_scope(event['sender_digest']))

    def receive(self, raw, signature):
        b = self.base
        sender = verified_sender(raw, signature, app_secret=self.secret,
                                 clinic_id=b['clinic_id'], phone_id=b['phone_id'])
        event = inspect_incoming(raw, signature, app_secret=self.secret, digest_key=self.key,
            clinic_id=b['clinic_id'], phone_id=b['phone_id'], sender=sender, now=self.clock())
        digest = event['sender_digest']
        if digest != sender_digest(digest_key=self.key, clinic_id=b['clinic_id'], sender=sender):
            return 'DENIED'
        previous=self.historical_receipt(event,raw,signature)
        if previous['status']!='NOT_FOUND':
            return previous['status']
        if event['kind'] == 'STATUS':
            route = self.intake.receipt_route(event['provider_event_id'], clinic_id=b['clinic_id'],
                                              sender_digest=digest, phone_id=b['phone_id'])
            if route is None:
                _why('V8_MULTI_STATUS_NO_OWNER')
                return 'NOT_COMMITTED'
            if route['kind'] not in ('INTAKE', 'SESSION'):
                return 'DENIED'
            store = self.intake if route['kind'] == 'INTAKE' else self.store
            status_scope={'historical_status':True} if store is self.intake else {}
            return store.enqueue_raw(route['id'], raw=raw, signature=signature,
                                     event_digest=event['event_digest'],history_scope=self.history_scope(digest),
                                     **status_scope)['status']
        if self.open_new:
            # Check before opening an attendance. The insertion transaction
            # checks again under the global event lock.
            mailbox=self.store.mailbox_replay_status(raw=raw,event_digest=event['event_digest'],
                                                     **self.history_scope(digest))
            if mailbox=='CONFLICT':
                return 'CONFLICT'
        from .v8_priority_command import parse_priority
        priority,parsed=parse_priority(raw)
        if priority:
            if sender!=b['professional_sender'] or parsed is None or self.open_new:
                return 'DENIED'
            return self.intake.enqueue_unrouted(clinic_id=b['clinic_id'],sender_digest=digest,
                phone_id=b['phone_id'],raw=raw,signature=signature,event_digest=event['event_digest'],
                message_at=event['timestamp'],calendar_id=b['calendar_id'])['status']
        iid = self.intake.latest_for_sender(**self._scope(digest))
        if iid is not None:
            store, identity = self.intake, iid
        else:
            sid = self._active_session(digest)
            if sid is not None:
                store, identity = self.store, sid
            elif not self.open_new:
                result = self.intake.enqueue_unrouted(clinic_id=b['clinic_id'], sender_digest=digest,
                    phone_id=b['phone_id'], raw=raw, signature=signature,
                    event_digest=event['event_digest'], message_at=event['timestamp'],calendar_id=b['calendar_id'])
                cause = result.get('cause') or result.get('reason') or ''
                result = result['status']
                _why('V8_MULTI_UNROUTED_' + str(result)[:24] + ('_' + str(cause)[:60] if re.fullmatch(r'[A-Za-z0-9_]{1,60}', str(cause)) else ''))
                return result
            else:
                try:
                    identity = self._open_intake(sender, digest, event['timestamp'])
                except IntakeCommitUnknown:
                    return 'COMMIT_UNKNOWN_NO_RETRY'
                if identity is None:
                    return 'NOT_COMMITTED'
                store = self.intake
        snap = store.snapshot(identity)
        field = 'intake_id' if store is self.intake else 'session_id'
        if (snap is None or snap.get('self_review_approved') is not True
                or (snap.get(field), snap.get('clinic_id'), snap.get('calendar_id'),
                    snap.get('patient_sender'), snap.get('phone_id'))
                != (identity, b['clinic_id'], b['calendar_id'], sender, b['phone_id'])
                or not hmac.compare_digest(snap['sender_digest'], digest)):
            return 'DENIED'
        return store.enqueue_raw(identity, raw=raw, signature=signature,
                                 event_digest=event['event_digest'],history_scope=self.history_scope(digest),mailbox_guard=not self.open_new)['status']
