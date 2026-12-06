"""Multi-patient V8 worker: one isolated coordinator per open attendance.

Only built when NEXUS_V8_MULTI_PATIENT=YES. Every attendance gets its own Meta transport
whose only allowed recipient is that patient, and its own coordinator bound to that
patient's snapshot. A failure in one attendance halts only that attendance; the others
keep running. Native cancel (and reschedule) workflows are attached when their own flags and
schema are ready; briefings stay off in multi-patient mode.
"""
from datetime import timedelta
from contextlib import nullcontext

from .v8_session_store import SessionStoreUnavailable

# Phases that still need ticks. BOOKED/EXPIRED sessions are listed only when they have unread input.
_ACTIVE = ('NEEDS_OFFER', 'OFFERED', 'SELECTED', 'AWAITING_PROFESSIONAL', 'APPROVED',
           'NEEDS_REOFFER', 'BOOKING')


_BOOKED_WITH_CHANGE = ("(s.phase='BOOKED' AND EXISTS(SELECT 1 FROM nexus_v7_test.v8_change_operations o "
    "WHERE o.session_id=s.session_id AND (o.phase IN ('CANCEL_REVIEW','OFFERED','PATIENT_REVIEW','PROFESSIONAL_REVIEW','READY') "
    "OR (o.kind='RESCHEDULE' AND o.phase IN ('ATTEMPTED','UNKNOWN') AND NOT EXISTS(SELECT 1 "
    "FROM nexus_v7_test.v8_change_events e WHERE e.change_id=o.change_id AND e.event_kind='READBACK_ATTEMPT' "
    "AND e.created_at>clock_timestamp()-interval '60 seconds')) "
    "OR (o.phase='APPLIED' AND (o.state_json->>'patient_last_user_at')::timestamptz>clock_timestamp()-interval '24 hours' "
    "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_change_operations newer WHERE newer.session_id=o.session_id "
    "AND (newer.created_at,newer.change_id)>(o.created_at,o.change_id)) "
    "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_change_outbox m WHERE m.change_id=o.change_id "
    "AND m.kind='applied' AND (m.state<>'PLANNED' OR m.expires_at<=clock_timestamp()))))))")


def _database_unavailable(error):
    if isinstance(error, SessionStoreUnavailable):
        return True
    try:
        from psycopg import OperationalError, InterfaceError
        return isinstance(error, (OperationalError, InterfaceError))
    except ImportError:
        return False


def list_attendances(store, *, limit=200, with_changes=False, scope=None, exclude_review=False):
    """Read-only: [{'kind': 'INTAKE'|'SESSION', 'id': ...}] needing a tick, oldest first."""
    # Production supplies all three immutable scope fields; legacy disposable
    # fixtures may omit the scope to inspect their entire isolated database.
    scoped = scope is not None
    if scoped and (set(scope) != {'clinic_id','calendar_id','phone_id'}
                   or any(type(v) is not str or not v for v in scope.values())):
        raise PermissionError('Exact worker scope required')
    params = tuple(scope[k] for k in ('clinic_id','calendar_id','phone_id')) if scoped else ()
    session_scope = ("s.clinic_id=%s AND s.calendar_id=%s AND s.binding_json->>'phone_id'=%s AND " if scoped else "")
    intake_scope = ("t.clinic_id=%s AND t.calendar_id=%s AND t.binding_json->>'phone_id'=%s AND " if scoped else "")
    if exclude_review and not scoped:
        raise PermissionError('Review exclusion requires exact scope')
    session_scope += ("NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_attendance_review r "
                      "WHERE r.attendance_id=s.session_id AND (r.clinic_id,r.calendar_id,r.phone_id)="
                      "(s.clinic_id,s.calendar_id,s.binding_json->>'phone_id')) AND " if exclude_review else "")
    intake_scope += ("NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_attendance_review r "
                     "WHERE r.attendance_id=t.intake_id AND (r.clinic_id,r.calendar_id,r.phone_id)="
                     "(t.clinic_id,t.calendar_id,t.binding_json->>'phone_id')) AND " if exclude_review else "")
    with store.owner_transaction() as cur:
        cur.execute(
            "SELECT 'SESSION',s.session_id,s.created_at FROM nexus_v7_test.v8_session_sessions s "
            "WHERE " + session_scope + "(s.phase=ANY(%s) OR (s.phase='HOLD' AND EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_epochs e "
            "WHERE e.session_id=s.session_id AND e.purpose='BOOKING' AND e.phase='HOLD' "
            "AND e.config_json ? 'google_event_id') AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events e "
            "WHERE e.session_id=s.session_id AND e.event_kind IN ('BOOKING_READBACK','BOOKING_READBACK_ATTEMPT') "
            "AND e.created_at>clock_timestamp()-interval '60 seconds')) " + (" OR " + _BOOKED_WITH_CHANGE if with_changes else "") +
            " OR (s.phase='HOLD' AND EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_epochs e "
            "WHERE e.session_id=s.session_id AND e.purpose='BOOKING' AND e.phase IN ('EXECUTE_ATTEMPTED','STOP_ATTEMPTED')) "
            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events e "
            "WHERE e.session_id=s.session_id AND e.event_kind='BOOKING_CLEANUP_ATTEMPT' "
            "AND e.created_at>clock_timestamp()-interval '60 seconds')) "
            " OR (s.phase='BOOKED' AND EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_epochs e "
            "WHERE e.session_id=s.session_id AND e.purpose='BOOKING' AND e.phase='STOP_ATTEMPTED')) "
            " OR (s.phase='BOOKED' AND s.expires_at>clock_timestamp() AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_outbox o "
            "WHERE o.session_id=s.session_id AND o.message_key LIKE 'confirmed:%%' AND o.state<>'PLANNED')) "
            " OR EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_inbox i "
            "WHERE i.session_id=s.session_id AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_events e "
            "WHERE e.session_id=i.session_id AND e.inbox_event_digest=i.event_digest))) "
            "UNION ALL SELECT 'INTAKE',t.intake_id,t.created_at FROM nexus_v7_test.v8_intake_states t "
            "WHERE " + intake_scope + "t.expires_at>clock_timestamp() AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions s "
            "WHERE s.fresh_intake_id=t.intake_id) "
            "ORDER BY 3,2 LIMIT %s", (*params, list(_ACTIVE), *params, limit))
        return [dict(kind=r[0], id=r[1]) for r in cur.fetchall()]


class MultiWorker:
    def __init__(self, *, lister, factory, clock, unrouted=None, stop_requested=lambda: False, review=None):
        self.lister, self.factory, self.clock = lister, factory, clock
        self.unrouted = unrouted          # callable: opens attendances for senders queued by the receiver
        self.workers, self.halted = {}, set()
        self.stop_requested = stop_requested
        self.review = review
        self.pending_reviews = {}

    def tick(self):
        if self.stop_requested():
            return 'STOP_REQUESTED'
        # Flush review-only work before listing or waitlist dispatch. A
        # failed attendance may already have disappeared from the lister.
        for key,error in list(self.pending_reviews.items()):
            if self.stop_requested():
                return 'STOP_REQUESTED'
            item=dict(kind=key[0],id=key[1])
            try:
                with self.review.serialized(item) as acquired:
                    if not acquired:
                        return 'WAIT_PRIVATE_REVIEW_JOURNAL'
                    self.review.record(item,error)
                    self.pending_reviews.pop(key,None)
            except Exception as failure:
                if _database_unavailable(failure):
                    return 'WAIT_DATABASE_RECONNECT'
                raise
        if self.review is not None:
            try:
                self.review.recover_orphans()
            except Exception as failure:
                if _database_unavailable(failure):
                    return 'WAIT_DATABASE_RECONNECT'
                raise
        if self.unrouted is not None:
            try:
                self.unrouted()
            except SessionStoreUnavailable:
                return 'WAIT_DATABASE_RECONNECT'
            except Exception as error:
                if _database_unavailable(error):
                    return 'WAIT_DATABASE_RECONNECT'
                # the queue is retried on the next tick and attendances keep running, but never silently:
                # a missing table or grant must be visible (class + SQLSTATE only, never the text)
                from .v8_session_store import error_code
                print('V8_MULTI_WORKER_UNROUTED_FAILED_' + error_code(error), flush=True)
        if self.stop_requested():
            return 'STOP_REQUESTED'
        try:
            items = self.lister()
        except Exception as error:
            if _database_unavailable(error):
                return 'WAIT_DATABASE_RECONNECT'
            raise
        results = []
        for item in items:
            if self.stop_requested():
                return 'STOP_REQUESTED'
            key = (item['kind'], item['id'])
            review=self.review
            try:
                with (review.serialized(item) if review is not None else nullcontext(True)) as acquired:
                    if not acquired:
                        continue
                    if key in self.halted or (review is not None and review.blocked(item)):
                        continue
                    attempt=review.begin(item) if review is not None else None
                    if review is not None and attempt is None:
                        continue
                    try:
                        worker = self.workers.get(key) or self.workers.setdefault(key, self.factory(item))
                        result=worker.tick()
                        # Existing effect-specific journals remain authoritative.
                        # Unacknowledged execution must not retire this attempt.
                        if review is not None and (not isinstance(result,str) or
                                'UNKNOWN' in result or 'DATABASE' in result):
                            self.workers.pop(key,None)
                            return 'WAIT_PRIVATE_REVIEW_JOURNAL'
                    # Finish only outside the coordinator exception handler: an
                    # uncertain finish must never be mistaken for a safe tick.
                    except Exception as error:
                        if _database_unavailable(error):
                            return 'WAIT_DATABASE_RECONNECT'
                        self.halted.add(key)
                        self.workers.pop(key,None)
                        if review is not None:
                            # Record before releasing the outer guard. If
                            # storage fails, this live worker never replays
                            # the failed attendance; retry only the journal.
                            self.pending_reviews[key]=error
                            review.record(item,error)
                            self.pending_reviews.pop(key,None)
                        from .v8_session_store import error_code
                        print('V8_MULTI_ATTENDANCE_REVIEW_'+error_code(error),flush=True)
                        results.append('HOLD_PRIVATE_REVIEW')
                    else:
                        results.append(result)
                    if review is not None:
                        review.finish(item,attempt)
            except Exception as error:
                if _database_unavailable(error):
                    return 'WAIT_DATABASE_RECONNECT'
                raise
        if not results:
            return 'WAIT_NO_ATTENDANCE'
        for r in results:
            if r == 'HOLD_PRIVATE_REVIEW':
                return r
        return results[-1]


class RecipientRouter:
    """Routes each change notice to a transport that may only reach that one patient."""
    def __init__(self, make):
        self.make, self.by_recipient = make, {}

    def send_change_once(self, message, **kwargs):
        transport = self.by_recipient.get(message.recipient)
        if transport is None:
            transport = self.by_recipient.setdefault(message.recipient, self.make(message.recipient))
        return transport.send_change_once(message, **kwargs)

    def send_briefing_once(self, *args, **kwargs):
        raise PermissionError('Briefings are off in multi-patient mode')


def env_clinic(provider):
    return provider.binding['clinic_id']


def build_multi_worker(env, *, stop_requested=lambda: False):
    from .v6_private_pilot_runtime import WORKER, owner_connection
    from .v6_private_credential_preflight import configuration
    from .v6_exclusive_meta_line import V6ExclusiveMetaLine
    from .v6_meta_test_transport import V6MetaTestTransport
    from .v8_session_calendar import OriginalCalendarProvider, SessionCalendarAdapter
    from .v8_session_image import SessionImageAuthority
    from .v8_session_store import V8SessionStore
    from .v8_session_worker import SessionCoordinator, authorize_booking, utcnow
    from .v8_intake_store import V8IntakeStore
    from .v8_intake_worker import FreshIntakeCoordinator
    import base64
    if (env.get('NEXUS_V8_MULTI_PATIENT') != 'YES' or env.get('RENDER_SERVICE_ID') != WORKER
            or env.get('NEXUS_V8_SESSION_WORKER_ENABLED') != 'YES'
            or env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') != 'YES'
            or env.get('NEXUS_V8_FRESH_INTAKE_ENABLED') != 'YES'):
        raise PermissionError('Explicit multi-patient opt-in required')
    configured, _ = configuration(env)
    phone = env['NEXUS_V8_PHONE_ID']
    pro = env['NEXUS_V8_PROFESSIONAL_SENDER']
    key = base64.b64decode(env['NEXUS_V6_INGRESS_DIGEST_KEY_B64'], validate=True)
    secret = env['NEXUS_V6_META_APP_SECRET'].encode('ascii')
    if len(key) != 32 or len(secret) < 32:
        raise PermissionError('Private session authentication required')
    authority = lambda: (env.get('NEXUS_V8_SESSION_WORKER_ENABLED') == 'YES'
                         and env.get('NEXUS_V8_SESSION_SELF_REVIEW_APPROVED') == 'YES')
    store = V8SessionStore(lambda: owner_connection(env), current_authority=authority, enabled=True)
    intake_store = V8IntakeStore(lambda: owner_connection(env), current_authority=authority, enabled=True)
    provider = OriginalCalendarProvider(env, service_id='v8-solo-test-30min')
    def admission(expected, request):
        return authority() and authorize_booking(store, expected, request,
                                                 app_secret=secret, digest_key=key, now=utcnow())
    from .v8_native_calendar_transport import NativeCalendarLock
    # CREATE must serialize by external calendar even when optional native changes are disabled.
    resource_lock = NativeCalendarLock(lambda: owner_connection(env), enabled=True, authority=authority)
    calendar = SessionCalendarAdapter(provider=provider, store=store, session_authority=admission,
                                      enabled=True, resource_lock=resource_lock)
    token = env['NEXUS_V6_META_ACCESS_TOKEN']
    image_authority = SessionImageAuthority(lambda: owner_connection(env), access_token=token,
                                            phone_id=phone, enabled=True)
    line = V6ExclusiveMetaLine(access_token=token, graph_version='v27.0', enabled=True)

    def make_transport(patient):
        return V6MetaTestTransport(access_token=token, graph_version='v27.0', test_phone_number_id=phone,
            allowed_recipient=patient, exclusive_line_authority=line, enabled=True,
            session_image_authority=image_authority)
    from .v8_native_runtime import build_native_workflows
    base = dict(session_id='v8s-multi-base', clinic_id=env_clinic(provider), calendar_id=provider.binding['calendar_id'],
                sender=pro, professional_sender=pro, phone_id=phone)
    native = build_native_workflows(env, binding=base, store=store, provider=provider, calendar=calendar,
        image_authority=image_authority, transport=RecipientRouter(make_transport), app_secret=secret,
        digest_key=key, connect=lambda: owner_connection(env), base_authority=authority)

    def factory(item):
        snap = (store if item['kind'] == 'SESSION' else intake_store).snapshot(item['id'])
        if (snap is None or not provider.matches(snap)
                or snap.get('phone_id') != phone or snap.get('professional_sender') != pro
                or snap.get('self_review_approved') is not True):
            raise PermissionError('Attendance outside worker scope')
        patient = snap['patient_sender']
        binding = dict(session_id=item['id'], clinic_id=snap['clinic_id'], calendar_id=snap['calendar_id'],
                       sender=patient, professional_sender=snap['professional_sender'], phone_id=phone)
        transport = V6MetaTestTransport(access_token=token, graph_version='v27.0', test_phone_number_id=phone,
            allowed_recipient=patient, exclusive_line_authority=line, enabled=True,
            session_image_authority=image_authority)
        coordinator = SessionCoordinator(store=store, session_id=item['id'], binding=binding, app_secret=secret,
            digest_key=key, transport=transport, calendar=calendar, image_authority=image_authority)
        coordinator.native = native
        if item['kind'] == 'SESSION':
            return coordinator
        return FreshIntakeCoordinator(store=intake_store, intake_id=item['id'], binding=binding,
            app_secret=secret, digest_key=key, transport=transport, session_coordinator=coordinator,
            image_authority=image_authority, v1_context=env.get('NEXUS_V8_NIA_V1_CONTEXT_ENABLED') == 'YES')
    from .v8_multi_ingress import V8MultiIngress
    from .v8_multi_unrouted import UnroutedDrain, DEFAULT_DAILY_CAP
    owner_ingress = V8MultiIngress(store=store, intake_store=intake_store, app_secret=secret, digest_key=key,
        base_binding=dict(clinic_id=env_clinic(provider), calendar_id=provider.binding['calendar_id'],
                          professional_sender=pro, phone_id=phone), open_new=True)
    cap = int(env.get('NEXUS_V8_MULTI_DAILY_NEW_CAP') or DEFAULT_DAILY_CAP)
    drain = UnroutedDrain(store=store, ingress=owner_ingress, clinic_id=env_clinic(provider), phone_id=phone,
                          app_secret=secret, digest_key=key, clock=utcnow, daily_cap=cap, stop_requested=stop_requested,
                          notify=lambda recipient, reason, deadline, guard: make_transport(recipient).send_recovery_notice_once(
                              reason, not_after=deadline, before_post=lambda: authority() and guard()))
    scope = dict(clinic_id=env_clinic(provider),calendar_id=provider.binding['calendar_id'],phone_id=phone)
    from .v8_message_review import MessageReview
    review=MessageReview(store,scope)
    waitlist = None
    if native is not None and env.get('NEXUS_V8_BOOKING_CHANGES_ENABLED')=='YES':
        from .v8_slot_waitlist import SlotWaitlist
        waitlist = SlotWaitlist(store=store,calendar=calendar,binding=provider.binding,phone_id=phone,
            professional_sender=pro,resource_lock=calendar.resource_lock,clock=utcnow,
            authority=native.flags.readable,stop_requested=stop_requested)
        calendar.slot_waitlist = waitlist
        waitlist.review = review
        from .v8_priority_command import apply_priority
        drain.priority_handler=lambda raw,signature:apply_priority(waitlist,raw,signature,
            app_secret=secret,digest_key=key,clock=utcnow,
            authority=lambda:authority() and native.flags.changes())
    def drain_and_offer():
        review.audit_expired_intakes()
        drain.drain()
        if waitlist is not None and not stop_requested() and native.flags.changes():
            waitlist.tick()
    return MultiWorker(lister=lambda: list_attendances(store, with_changes=native is not None, scope=scope, exclude_review=True),
                       factory=factory, clock=utcnow, unrouted=drain_and_offer, stop_requested=stop_requested, review=review)
