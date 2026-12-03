"""Owner-only repeat intake routing for the isolated, explicitly opted-in V8 pilot.

The original ingress remains append-only. The worker forwards a signed packet
to a deterministic fresh identity, then acknowledges the original inbox row.
A crash between those steps is replay-safe: the target inbox deduplicates the
same digest, and the original reservation is never reset or re-authorized.
"""
from datetime import timedelta
import hashlib
import hmac
import json
import re
import unicodedata

from .v8_session_protocol import inspect_incoming
from .v8_session_flow import instant
from .v8_session_store import _hash


def new_request_text(text):
    """Conservative NEW intake routing only; no semantic or mutation authority."""
    if not isinstance(text, str) or not text.strip():
        return False
    flat = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                   if not unicodedata.combining(c))
    words = set(re.findall(r'[a-z0-9]+', flat))
    if words & {'nao', 'nunca', 'cancelar', 'desmarcar', 'remarcar', 'reagendar',
                'cancelamento', 'remarcacao', 'desistir'}:
        return False
    return (bool(words & {'consulta', 'horario', 'atendimento', 'avaliacao'})
            and bool(words & {'marcar', 'agendar', 'reservar', 'agendamento', 'marcacao'}))


def request_prefix(anchor, binding):
    return 'repeat:' + _hash([anchor, binding]) + ':'


def repeat_identity(anchor, binding, event_digest):
    reference = request_prefix(anchor, binding) + event_digest
    return 'v8s-repeat-' + hashlib.sha256(reference.encode('ascii')).hexdigest()[:40], reference


def verified_event(row, binding, *, app_secret, digest_key, now):
    event = inspect_incoming(bytes(row['raw']), row['signature'],
        app_secret=app_secret, digest_key=digest_key, clinic_id=binding['clinic_id'],
        phone_id=binding['phone_id'], sender=binding['patient_sender'], now=now)
    if not hmac.compare_digest(event['event_digest'], row['event_digest']):
        raise PermissionError('Repeat ingress identity mismatch')
    return event


def explicit_new(row, event):
    if event['kind'] in ('STATUS', 'ACTION'):
        return False
    item = json.loads(row['raw'])['entry'][0]['changes'][0]['value']['messages'][0]
    return item.get('type') == 'text' and new_request_text(item.get('text', {}).get('body'))


class RepeatRouter:
    """Routing alone never grants a Calendar write or a new role decision."""
    def __init__(self, *, anchor, binding, store, intake_store, app_secret,
                 digest_key, clock, authority):
        self.anchor, self.binding = anchor, dict(binding)
        self.store, self.intake_store = store, intake_store
        self.secret, self.key, self.clock, self.authority = app_secret, digest_key, clock, authority

    def latest(self):
        if self.authority() is not True:
            return None
        return self.intake_store.latest_repeat(self.anchor, binding=self.binding)

    def forward(self, snapshot, row):
        if (self.authority() is not True or snapshot['session_id'] != self.anchor
                or snapshot['phase'] not in ('BOOKED', 'EXPIRED')):
            return None
        try:
            event = verified_event(row, self.binding, app_secret=self.secret,
                                   digest_key=self.key, now=self.clock())
        except PermissionError:
            return None
        # Provider callbacks are already routed by exact accepted provider id.
        if event['kind'] == 'STATUS':
            return None
        latest = self.latest()
        current = None if latest is None else self.store.snapshot(latest['intake_id'])
        if event.get('context_id') is not None:
            route = self.intake_store.receipt_route(event['context_id'],
                clinic_id=self.binding['clinic_id'], sender_digest=event['sender_digest'],
                phone_id=self.binding['phone_id'])
            if route is not None and (latest is None or route['id'] != latest['intake_id']):
                # An older prompt cannot become a choice in a different intake.
                return None
        # Opening a second appointment is deliberately distinct from status,
        # cancellation, change, and any old interactive approval.
        requested = explicit_new(row, event)
        terminal = (latest is None or (current is not None
                    and current['phase'] in ('BOOKED', 'EXPIRED')) or
                    (current is None and self.clock() >= instant(latest['expires_at'])))
        if requested and terminal:
            prepared = self.intake_store.prepare_repeat_once(self.anchor, row,
                binding=self.binding, app_secret=self.secret, digest_key=self.key,
                now=self.clock())
            if prepared.get('status') not in ('PREPARED','ALREADY_PREPARED'):
                return None
            latest = prepared['intake']
            current = self.store.snapshot(latest['intake_id'])
        if latest is None:
            return None
        # A repeated request while the new intake is already active belongs to
        # that intake; it must not allocate another independent consultation.
        target = self.store if current is not None else self.intake_store
        result = target.enqueue_raw(latest['intake_id'], raw=bytes(row['raw']),
            signature=row['signature'], event_digest=event['event_digest'])
        if result.get('status') not in ('ENQUEUED','ALREADY_ENQUEUED'):
            raise RuntimeError('REPEAT_ROUTE_NOT_COMMITTED')
        return latest['intake_id']


class RepeatSupervisor:
    """The anchored receiver is drained first; the latest owner intake runs next."""
    def __init__(self, anchor_worker, router, make_worker):
        self.anchor_worker, self.router, self.make_worker = anchor_worker, router, make_worker

    def tick(self):
        original = self.anchor_worker.tick()
        latest = self.router.latest()
        if latest is None:
            return original
        return self.make_worker(latest).tick()
