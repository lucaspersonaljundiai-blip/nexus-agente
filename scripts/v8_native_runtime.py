"""Private opt-in assembly for native V8 changes and professional briefings.

The schema/read switch is independent of mutation switches: turning writes
off cannot hide a cancellation already recorded. All switches default OFF.
Credentials from the original vault are only a wire credential; an exact new
native permission and the fresh signed operation are separately mandatory.
"""
from datetime import datetime, timedelta, timezone
import json

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import TestCalendarGrant
from .v8_booking_calendar import NativeReadCapability, NativeMutationCapability
from .v8_booking_changes import PROTECTED_SESSION


def utcnow():
    return datetime.now(timezone.utc)


def _at(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError('Explicit native authority deadline required')
    return stamp.astimezone(timezone.utc)


class NativeAuthority:
    """Trusted operator flags + fixed expiry, never inferred from READ access."""
    def __init__(self, env, *, binding, provider, clock=utcnow, base_authority=lambda: False):
        self.env, self.binding, self.provider, self.clock = env, dict(binding), provider, clock
        self.base_authority = base_authority
        self.multi = env.get('NEXUS_V8_MULTI_PATIENT') == 'YES'
        values = json.loads(env.get('NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON',
                                    json.dumps([] if self.multi else [binding['session_id']])))
        if (type(values) is not list or not (0 if self.multi else 1) <= len(values) <= 20
                or any(type(x) is not str or not x.startswith('v8s-') for x in values)
                or len(values) != len(set(values)) or PROTECTED_SESSION in values):
            raise ValueError('Explicit native session scope required')
        self.sessions = frozenset(values)

    def readable(self):
        return (self.env.get('NEXUS_V8_NATIVE_SCHEMA_READY') == 'YES'
                and self.base_authority() is True)

    def deadline(self):
        try:
            raw = self.env['NEXUS_V8_NATIVE_AUTHORITY_UNTIL']
            if raw == 'SEM_PRAZO':  # owner-set open mode: scope/flags/credential still gate every call
                return self.clock()+timedelta(hours=24)
            value = _at(raw)
            return value if self.clock() < value <= self.clock()+timedelta(hours=24) else None
        except Exception:
            return None

    def changes(self):
        return (self.readable() and self.deadline() is not None
                and self.env.get('NEXUS_V8_BOOKING_CHANGES_ENABLED') == 'YES')

    def briefings(self):
        return (self.readable() and self.deadline() is not None
                and self.env.get('NEXUS_V8_BRIEFING_ENABLED') == 'YES')

    def scoped(self, origin):
        try:
            if self.multi:
                # Any patient of this clinic, calendar and phone, with the configured professional
                # number; the protected session never. Provider binding must still match exactly.
                return (origin.session_id.startswith('v8s-') and origin.session_id != PROTECTED_SESSION
                    and (origin.clinic_id, origin.calendar_id, origin.professional_sender, origin.phone_id) ==
                        (self.binding['clinic_id'], self.binding['calendar_id'],
                         self.binding['professional_sender'], self.binding['phone_id'])
                    and origin.patient_sender != origin.professional_sender
                    and all(getattr(origin, field) == self.provider.binding[field]
                            for field in ('clinic_id','calendar_id','professional_id','unit_id')))
            return (origin.session_id in self.sessions and origin.session_id != PROTECTED_SESSION
                and (origin.clinic_id, origin.calendar_id, origin.patient_sender,
                     origin.professional_sender, origin.phone_id) ==
                    (self.binding['clinic_id'], self.binding['calendar_id'], self.binding['sender'],
                     self.binding['sender'], self.binding['phone_id'])
                and all(getattr(origin, field) == self.provider.binding[field]
                        for field in ('clinic_id','calendar_id','professional_id','unit_id')))
        except Exception:
            return False

    def read_access(self, origin):
        if not self.readable() or not self.scoped(origin):
            return None
        try:
            original = self.provider._read_access()
            policy, credential = original
            grant = TestCalendarGrant(origin.clinic_id, origin.calendar_id, origin.professional_id,
                origin.unit_id, min(policy.valid_until, credential.expires_at), credential.access_token,
                tuple(credential.granted_scopes), True)
            def current():
                try:
                    if not self.readable() or not self.scoped(origin):
                        return False
                    fresh = self.provider._read_access()
                    return fresh == original and fresh[1].access_token == credential.access_token
                except Exception:
                    return False
            return NativeReadCapability(grant, current)
        except Exception:
            return None

    def mutation_access(self, origin, intent):
        def approved():
            return (self.changes() and self.scoped(origin)
                and intent.session_id == origin.session_id and intent.origin_sha256 == origin.origin_sha256
                and intent.kind in ('CANCEL','RESCHEDULE')
                and self.env.get('NEXUS_V8_NATIVE_' + intent.kind + '_APPROVED') == 'YES'
                and self.clock() < intent.expires_at)
        if not approved():
            return None
        access = self.read_access(origin)
        if type(access) is not NativeReadCapability:
            return None
        until = self.deadline()
        if until is None:
            return None
        return NativeMutationCapability(origin.origin_sha256, intent.intent_sha256, intent.kind,
            access.grant, min(until, intent.expires_at), lambda: approved() and access.current())

    def dispatch_until(self):
        try:
            stamp = _at(self.env['NEXUS_V8_BRIEFING_DISPATCH_UNTIL'])
            deadline = self.deadline()
            return stamp if self.briefings() and deadline and self.clock() < stamp <= deadline else None
        except Exception:
            return None


def build_native_workflows(env, *, binding, store, provider, calendar, image_authority,
                           transport, app_secret, digest_key, connect, base_authority,
                           clock=utcnow):
    """No effects on construction. None means the optional schema is unused."""
    if env.get('NEXUS_V8_NATIVE_SCHEMA_READY') != 'YES':
        return None
    from .v8_booking_origin import load_booking_origin
    from .v8_booking_calendar import NativeBookingCalendar
    from .v8_booking_changes import ChangeCoordinator, ChangePolicy
    from .v8_booking_change_store import PgBookingChangeStore
    from .v8_native_calendar_transport import NativeCalendarLock
    from .v8_native_workflows import NativeWorkflows
    from .v8_session_briefing import SessionBriefingCoordinator, original_professional_permit
    from .v8_session_briefing_store import PgSessionBriefingStore
    from .v8_session_worker import test_candidates
    flags = NativeAuthority(env, binding=binding, provider=provider, clock=clock,
                            base_authority=base_authority)
    lock = NativeCalendarLock(connect, enabled=True, authority=flags.readable)
    calendar.resource_lock = lock
    def origin_loader(session_id):
        if not flags.readable() or not (flags.multi and session_id.startswith('v8s-') or session_id in flags.sessions):
            return None
        value = load_booking_origin(store, session_id, app_secret=app_secret,
                                    digest_key=digest_key, now=clock(), enabled=True)
        return value if value is not None and flags.scoped(value) else None
    def available(origin, current, target):
        if not flags.readable() or not flags.scoped(origin):
            return False if target else ()
        candidates = (test_candidates(clock()) if target is None else [dict(slot_id='v8native-target',
            start=target[0].isoformat(), end=target[1].isoformat())])
        result = calendar.availability(candidates)
        if result.get('status') != 'AVAILABLE':
            return False if target else ()
        return len(result['slots']) == 1 if target else tuple(result['slots'])
    changes_store = PgBookingChangeStore(connect, current_authority=flags.changes, enabled=True,
        read_authority=flags.readable, app_secret=app_secret, digest_key=digest_key)
    native_calendar = NativeBookingCalendar(read_access=flags.read_access,
        mutation_access=flags.mutation_access, availability=available, resource_lock=lock,
        clock=clock, enabled=True)
    changes = ChangeCoordinator(store=changes_store, origin_loader=origin_loader,
        policy=ChangePolicy(flags.sessions, self_review_approved=True, any_session=flags.multi), calendar=native_calendar,
        app_secret=app_secret, digest_key=digest_key, current_authority=flags.changes,
        clock=clock, enabled=True, image_authority=image_authority,
        sender=lambda message, **kwargs: transport.send_change_once(message, digest_key=digest_key, **kwargs))
    native = NativeWorkflows(origin_loader=origin_loader, change_coordinator=changes,
        change_store=changes_store, auth=flags.changes, read_auth=flags.readable,
        app_secret=app_secret, digest_key=digest_key, clock=clock, enabled=True)
    briefing_store = PgSessionBriefingStore(connect, clinic_id=binding['clinic_id'],
        professional_sender=binding['sender'], phone_id=binding['phone_id'], digest_key=digest_key,
        origin_loader=origin_loader, position_loader=native.position, current_authority=flags.readable,
        enabled=True, clock=clock)
    native.briefing_store = briefing_store
    def notify_authority(job, now):
        until = flags.deadline()
        return (original_professional_permit(job, authority_until=until, now=now)
                if until and flags.briefings() and flags.scoped(job.origin) else None)
    native.briefing = SessionBriefingCoordinator(briefing_store,
        notification_authority=notify_authority, readback=native_calendar.briefing_readback,
        image_authority=image_authority, send=transport.send_briefing_once, enabled=True, clock=clock)
    native.flags = flags
    native.session_store = store
    return native


class NativeSupervisor:
    def __init__(self, worker, native):
        self.worker, self.native = worker, native

    def tick(self):
        # Booking ingress stays on its original session leader. Notifications
        # scan all separately authorized bookings, including after intake moves.
        result = self.worker.tick()
        self._drain_receipts()
        if self.native.flags.briefings():
            self.native.briefing_store.enqueue_scheduled(
                dispatcher_until=self.native.flags.dispatch_until())
            self.native.briefing.run_once()
        return result

    def _drain_receipts(self):
        """Older authorized bookings retain their own delayed signed receipts."""
        if not self.native.flags.readable():
            return
        store = self.native.session_store
        from .v8_booking_change_protocol import inspect_incoming
        for session_id in sorted(self.native.flags.sessions):
            if session_id == PROTECTED_SESSION:
                continue
            with store.leader_lock(session_id) as acquired:
                if acquired is not True:
                    continue
                snapshot = store.snapshot(session_id)
                if snapshot is None or snapshot['phase'] != 'BOOKED':
                    continue
                for row in store.pending_inputs(session_id, limit=50):
                    try:
                        event = inspect_incoming(row['raw'], row['signature'],
                            app_secret=self.native.app_secret, digest_key=self.native.digest_key,
                            clinic_id=snapshot['clinic_id'], phone_id=snapshot['phone_id'],
                            sender=snapshot['patient_sender'], now=self.native.clock())
                        if event['kind'] != 'STATUS':
                            continue
                        handled = self.native.intercept(snapshot, row)
                        if handled is None or handled.get('status') not in (
                                'RECORDED','ALREADY_RECORDED','DELIVERED','FAILED',
                                'PROVIDER_ACCEPTED','ACCEPTED'):
                            continue
                        acknowledged = store.commit_transition(session_id,
                            expected_revision=snapshot['revision'], phase=snapshot['phase'],
                            generation=snapshot['generation'], state=snapshot['state'],
                            event_ref='input:' + row['event_digest'], event_kind='NATIVE_RECEIPT',
                            inbox_event_digest=row['event_digest'])
                        if acknowledged.get('status') not in ('COMMITTED','ALREADY_COMMITTED'):
                            break
                        snapshot = acknowledged['session']
                    except Exception:
                        # Keep the exact callback pending when its durable
                        # outcome is not acknowledged. No provider call here.
                        continue
