"""Owner-written native V8 briefing queue and authenticated receipt journal.

No migration, message, callback, or Calendar operation runs at import. The
default OFF store is a no-op, including reads. The ingress may use a separately
enabled read-only instance for accepted-provider routing; PostgreSQL grants it
only SELECT on jobs and no access to receipt writes. Every owner callback must
match an immutable raw V8 inbox record before it can mark delivery.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
import json
import re

from .v8_booking_origin import BookingOrigin
from .v8_session_briefing import (
    BriefingDelivery, BriefingJob, BookingPosition, KINDS, _HEX, _PROVIDER,
    at, aware, canonical, job_key, payload_context, utcnow, valid_position,
)
from .v8_session_image import validate_presentation


_SESSION = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z')
_COLUMNS = ('job_key,session_id,origin_sha256,booking_revision,position_json,kind,state,'
            'not_before,deadline,payload_digest,presentation_json,presentation_hmac,'
            'provider_digest,recipient_digest,phone_id,clinic_id,booking_id,position_sha256')


class BriefingUnavailable(PermissionError):
    pass


class PgSessionBriefingStore:
    def __init__(self, connect=None, *, clinic_id=None, professional_sender=None, phone_id=None,
                 digest_key=None, origin_loader=None, position_loader=None,
                 current_authority=None, enabled=False, clock=utcnow,
                 excluded_sessions=('v8s-solo-20261119-a',)):
        if type(enabled) is not bool or not callable(clock):
            raise ValueError('Explicit briefing enablement required')
        if enabled and (not all(callable(x) for x in
                (connect, origin_loader, position_loader, current_authority))
                or any(type(x) is not str or not x for x in (clinic_id, professional_sender, phone_id))
                or type(digest_key) is not bytes or len(digest_key) < 32):
            raise ValueError('Private native briefing scope required')
        self.connect, self.clinic_id, self.recipient, self.phone_id = connect, clinic_id, professional_sender, phone_id
        self.key, self.origin_loader, self.position_loader = digest_key, origin_loader, position_loader
        self.authority, self.enabled, self.clock = current_authority, enabled, clock
        self.excluded = frozenset(excluded_sessions)

    def _allowed(self):
        try:
            return self.enabled and self.authority() is True
        except Exception:
            return False

    def _digest(self, domain, value):
        return hmac.new(self.key, canonical([domain, self.clinic_id, self.phone_id, value]).encode(),
                        hashlib.sha256).hexdigest()

    def _recipient_digest(self):
        return self._digest('nexus-v8-briefing-recipient-v1', self.recipient)

    def _provider_digest(self, provider):
        return self._digest('nexus-v8-briefing-provider-v1', [self._recipient_digest(), provider])

    def _content_digest(self, origin, position, kind):
        return self._digest('nexus-v8-briefing-content-seal-v1', payload_context(origin, position, kind))

    def _presentation_digest(self, key, descriptor):
        return self._digest('nexus-v8-briefing-presentation-v1', [key, descriptor])

    @contextmanager
    def _read(self):
        if not self._allowed():
            raise BriefingUnavailable('DISABLED')
        with closing(self.connect()) as db:
            if getattr(db, 'autocommit', None) is not False:
                raise BriefingUnavailable('TRANSACTION_REQUIRED')
            with db, db.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                yield cur

    @contextmanager
    def _tx(self):
        if not self._allowed():
            raise BriefingUnavailable('DISABLED')
        with closing(self.connect()) as db:
            if getattr(db, 'autocommit', None) is not False:
                raise BriefingUnavailable('TRANSACTION_REQUIRED')
            with db, db.cursor() as cur:
                cur.execute("SELECT current_user=pg_get_userbyid(c.relowner) FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid=c.relnamespace "
                            "WHERE n.nspname='nexus_v7_test' AND c.relname='v8_session_briefings'")
                if cur.fetchone() != (True,):
                    raise BriefingUnavailable('OWNER_REQUIRED')
                yield cur
                if not self._allowed():
                    raise BriefingUnavailable('AUTHORITY_CHANGED')

    @contextmanager
    def _booking_lock(self, booking_id):
        if not self._allowed():
            yield False
            return
        with closing(self.connect()) as db:
            if getattr(db, 'autocommit', None) is not False:
                raise BriefingUnavailable('TRANSACTION_REQUIRED')
            with db.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))',
                            ('v8-booking:' + booking_id,))
                acquired = cur.fetchone() == (True,)
                db.commit()
                try:
                    yield acquired
                finally:
                    if acquired:
                        cur.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',
                                    ('v8-booking:' + booking_id,))
                        db.commit()

    def delivery_lock(self, job):
        return self._booking_lock(job.origin.booking_id)

    def _origin(self, session_id):
        if type(session_id) is not str or not _SESSION.fullmatch(session_id):
            return None
        origin = self.origin_loader(session_id)
        if (type(origin) is not BookingOrigin or origin.session_id != session_id
                or (origin.clinic_id, origin.professional_sender, origin.phone_id)
                   != (self.clinic_id, self.recipient, self.phone_id)):
            return None
        return origin

    def _position(self, origin):
        value = self.position_loader(origin)
        return value if valid_position(origin, value) else None

    def _anchor(self, cur, origin):
        cur.execute('SELECT s.phase,s.clinic_id,b.status,b.run_id,b.operation_ref,b.event_id '
                    'FROM nexus_v7_test.v8_session_sessions s '
                    'JOIN nexus_v7_test.v8_session_booking_claims b USING(session_id) '
                    'WHERE s.session_id=%s', (origin.session_id,))
        return cur.fetchone() == ('BOOKED', origin.clinic_id, 'CONFIRMED', origin.run_id,
                                   origin.operation_ref, origin.event_id)

    def eligible_sessions(self, *, limit=20, after_session_id=None):
        if not self._allowed():
            return []
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Bounded scan required')
        if after_session_id is not None and (type(after_session_id) is not str
                or _SESSION.fullmatch(after_session_id) is None):
            raise ValueError('Bound pagination cursor required')
        with self._read() as cur:
            cur.execute("SELECT s.session_id FROM nexus_v7_test.v8_session_sessions s "
                        "JOIN nexus_v7_test.v8_session_booking_claims b USING(session_id) "
                        "WHERE s.clinic_id=%s AND s.phase='BOOKED' AND b.status='CONFIRMED' "
                        "AND NOT (s.session_id=ANY(%s)) AND (%s::text IS NULL OR s.session_id>%s) "
                        "ORDER BY s.session_id LIMIT %s",
                        (self.clinic_id, list(self.excluded), after_session_id, after_session_id, limit))
            return [row[0] for row in cur.fetchall()]

    def enqueue_scheduled(self, *, dispatcher_until=None, limit=20):
        if not self._allowed():
            return []
        # LIMIT bounds each read, not the clinic. Repeatedly reading its first
        # page would permanently starve bookings after the oldest entries.
        results, cursor = [], None
        while self._allowed():
            sessions = self.eligible_sessions(limit=limit, after_session_id=cursor)
            if not sessions:
                break
            results.extend(self.enqueue_once(session_id, kind='SCHEDULED', dispatcher_until=dispatcher_until)
                           for session_id in sessions)
            if len(sessions) < limit:
                break
            if cursor is not None and sessions[-1] <= cursor:
                raise BriefingUnavailable('SCAN_DID_NOT_ADVANCE')
            cursor = sessions[-1]
        return results

    def enqueue_once(self, session_id, *, kind='SCHEDULED', dispatcher_until=None):
        if not self._allowed():
            return 'DISABLED'
        if kind not in KINDS or dispatcher_until is not None and not aware(dispatcher_until):
            return 'DENIED'
        if session_id in self.excluded:
            return 'PROTECTED_SESSION'
        try:
            origin = self._origin(session_id)
            if origin is None:
                return 'BOOKING_NOT_VERIFIED'
            with self._booking_lock(origin.booking_id) as acquired:
                if not acquired:
                    return 'OTHER_OPERATION_ACTIVE'
                position = self._position(origin)
                if position is None or not position.active or position.pending_change:
                    return 'BOOKING_CHANGED'
                now = self.clock()
                if not aware(now):
                    return 'DENIED'
                if kind == 'PREVIEW' and now >= position.starts_at:
                    return 'EXPIRED'
                due = now if kind == 'PREVIEW' else position.starts_at - timedelta(minutes=10)
                deadline = min(position.starts_at, now + timedelta(minutes=5)) if kind == 'PREVIEW' else position.starts_at
                state = ('PENDING' if kind == 'PREVIEW' or dispatcher_until is not None
                         and dispatcher_until >= deadline else 'NOT_SCHEDULED')
                if now >= deadline:
                    state = 'EXPIRED'
                key = job_key(origin, position, kind)
                digest = self._content_digest(origin, position, kind)
                with self._tx() as cur:
                    if not self._anchor(cur, origin):
                        return 'BOOKING_NOT_VERIFIED'
                    cur.execute('INSERT INTO nexus_v7_test.v8_session_briefings '
                        '(job_key,session_id,clinic_id,phone_id,recipient_digest,booking_id,origin_sha256,'
                        'booking_revision,position_sha256,position_json,kind,not_before,deadline,payload_digest,state) '
                        'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                        (key, origin.session_id, self.clinic_id, self.phone_id, self._recipient_digest(),
                         origin.booking_id, origin.origin_sha256, position.booking_revision, position.state_sha256,
                         canonical(position.as_dict()), kind, due, deadline, digest, state))
                    cur.execute('SELECT state,origin_sha256,position_sha256,payload_digest '
                        'FROM nexus_v7_test.v8_session_briefings WHERE job_key=%s', (key,))
                    row = cur.fetchone()
                    if row is None or row[1:] != (origin.origin_sha256, position.state_sha256, digest):
                        return 'CONFLICT'
                    return row[0]
        except Exception:
            return 'QUEUE_UNAVAILABLE'

    def list_ready(self, *, now, limit=8):
        if not self._allowed():
            return []
        if not aware(now) or type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError('Bounded scan required')
        with self._read() as cur:
            cur.execute("SELECT job_key FROM nexus_v7_test.v8_session_briefings "
                        "WHERE clinic_id=%s AND phone_id=%s AND recipient_digest=%s "
                        "AND state='PENDING' AND not_before<=%s AND NOT (session_id=ANY(%s)) "
                        "ORDER BY deadline,job_key LIMIT %s",
                        (self.clinic_id, self.phone_id, self._recipient_digest(), now, list(self.excluded), limit))
            return [row[0] for row in cur.fetchall()]

    def load(self, key):
        if not self._allowed():
            return None
        if type(key) is not str or _HEX.fullmatch(key) is None:
            return None
        with self._read() as cur:
            cur.execute('SELECT ' + _COLUMNS + ' FROM nexus_v7_test.v8_session_briefings '
                        'WHERE job_key=%s AND clinic_id=%s AND phone_id=%s AND recipient_digest=%s',
                        (key, self.clinic_id, self.phone_id, self._recipient_digest()))
            row = cur.fetchone()
        if row is None:
            return None
        origin = self._origin(row[1])
        position = BookingPosition.from_dict(row[4])
        if (not valid_position(origin, position) or row[2] != origin.origin_sha256
                or row[3] != position.booking_revision or row[16] != origin.booking_id
                or row[17] != position.state_sha256 or key != job_key(origin, position, row[5])
                or not hmac.compare_digest(row[9], self._content_digest(origin, position, row[5]))):
            raise BriefingUnavailable('JOB_ORIGIN_CHANGED')
        presentation = row[10]
        if presentation is not None:
            presentation = validate_presentation(presentation)
            if (presentation != row[10] or type(row[11]) is not str
                    or not hmac.compare_digest(row[11], self._presentation_digest(key, presentation))):
                raise BriefingUnavailable('PRESENTATION_CHANGED')
        return BriefingJob(key, origin, position, row[5], row[6], at(row[7]), at(row[8]), row[9], presentation)

    def current_status(self, job):
        if not self._allowed() or job.origin.session_id in self.excluded:
            return 'DISABLED'
        position = self._position(job.origin)
        if position is None or not position.active or position.booking_revision != job.position.booking_revision:
            return 'CHANGED'
        if position.pending_change:
            return 'PENDING_CHANGE'
        return 'CURRENT' if position == job.position else 'CHANGED'

    def current_matches(self, job):
        return self.current_status(job) == 'CURRENT'

    def activate_schedule_once(self, key, *, dispatcher_until):
        if not self._allowed():
            return 'DISABLED'
        job = self.load(key)
        if (job is None or job.kind != 'SCHEDULED' or not aware(dispatcher_until)
                or dispatcher_until < job.deadline or not self.current_matches(job)):
            return 'NO_DISPATCH_WINDOW'
        with self._tx() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_session_briefings SET state='PENDING' "
                        "WHERE job_key=%s AND state='NOT_SCHEDULED' AND clock_timestamp()<deadline "
                        'RETURNING state', (key,))
            row = cur.fetchone()
            return row[0] if row else 'NOT_ACTIVATED'

    def pin_presentation(self, job, presentation):
        if not self._allowed() or not self.current_matches(job):
            return None
        descriptor = validate_presentation(presentation)
        if descriptor != presentation or self.clock() >= at(descriptor['expires_at']):
            return None
        with self._tx() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_session_briefings SET presentation_json=%s::jsonb,presentation_hmac=%s "
                        "WHERE job_key=%s AND state='PENDING' AND presentation_json IS NULL "
                        'AND payload_digest=%s',
                        (canonical(descriptor), self._presentation_digest(job.job_key, descriptor),
                         job.job_key, job.payload_digest))
            cur.execute('SELECT state,presentation_json,presentation_hmac FROM nexus_v7_test.v8_session_briefings '
                        'WHERE job_key=%s', (job.job_key,))
            row = cur.fetchone()
            if row != ('PENDING', descriptor, self._presentation_digest(job.job_key, descriptor)):
                return None
        return replace(job, presentation=descriptor)

    def claim_once(self, job):
        if not self._allowed() or not self.current_matches(job) or job.presentation is None:
            return False
        # A fresh historical loader proves that the complete source chain still
        # exists. The shared booking advisory lock serializes changes outside
        # this short transaction; no transaction spans the provider request.
        if self._origin(job.origin.session_id) != job.origin:
            return False
        with self._tx() as cur:
            if not self._anchor(cur, job.origin):
                return False
            cur.execute("UPDATE nexus_v7_test.v8_session_briefings "
                        "SET state='ATTEMPTED',attempted_at=clock_timestamp() "
                        "WHERE job_key=%s AND state='PENDING' AND payload_digest=%s "
                        'AND presentation_hmac=%s AND not_before<=clock_timestamp() '
                        'AND clock_timestamp()<deadline RETURNING job_key',
                        (job.job_key, job.payload_digest,
                         self._presentation_digest(job.job_key, job.presentation)))
            return cur.fetchone() == (job.job_key,)

    def before_post(self, job):
        if not self._allowed() or not self.current_matches(job):
            return False
        with self._read() as cur:
            cur.execute('SELECT state,payload_digest,presentation_hmac FROM nexus_v7_test.v8_session_briefings '
                        'WHERE job_key=%s AND not_before<=clock_timestamp() AND clock_timestamp()<deadline',
                        (job.job_key,))
            return cur.fetchone() == ('ATTEMPTED', job.payload_digest,
                                      self._presentation_digest(job.job_key, job.presentation))

    def expire_once(self, job):
        if not self._allowed():
            return 'DISABLED'
        with self._tx() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_session_briefings SET state='EXPIRED' "
                        "WHERE job_key=%s AND state IN ('NOT_SCHEDULED','PENDING') "
                        'AND deadline<=clock_timestamp()', (job.job_key,))
        return 'EXPIRED'

    def cancel_unattempted(self, job):
        if not self._allowed():
            return 'DISABLED'
        with self._tx() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_session_briefings SET state='CANCELLED' "
                        "WHERE job_key=%s AND state IN ('NOT_SCHEDULED','PENDING')", (job.job_key,))
        return 'CANCELLED'

    def _provider_lock(self, cur, digest):
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                    ('v8-briefing-receipt:' + digest,))

    def _reconcile(self, cur, *, provider_digest):
        cur.execute("SELECT CASE WHEN bool_or(state='DELIVERED') THEN 'DELIVERED' ELSE 'FAILED' END,"
                    'max(observed_at),source_session_id FROM nexus_v7_test.v8_session_briefing_deliveries '
                    'WHERE clinic_id=%s AND phone_id=%s AND recipient_digest=%s AND provider_digest=%s '
                    'GROUP BY source_session_id',
                    (self.clinic_id, self.phone_id, self._recipient_digest(), provider_digest))
        rows = cur.fetchall()
        result = None
        for state, observed, session_id in rows:
            cur.execute('UPDATE nexus_v7_test.v8_session_briefings SET state=%s,delivery_observed_at=%s '
                        "WHERE session_id=%s AND provider_digest=%s AND state IN ('ACCEPTED','FAILED') "
                        'RETURNING state', (state, observed, session_id, provider_digest))
            row = cur.fetchone()
            if row is not None:
                result = row[0]
        if result is None:
            cur.execute('SELECT state FROM nexus_v7_test.v8_session_briefings WHERE provider_digest=%s',
                        (provider_digest,))
            row = cur.fetchone()
            result = row[0] if row else 'STATUS_RECORDED_PENDING_MATCH'
        return result

    def finish_once(self, job, *, outcome, provider_id):
        if not self._allowed():
            return 'DISABLED'
        state = ('ACCEPTED' if outcome == 'ACCEPTED' and type(provider_id) is str
                 and _PROVIDER.fullmatch(provider_id) else 'FAILED' if outcome == 'REJECTED'
                 else 'CANCELLED' if outcome == 'CANCELLED' else 'UNKNOWN')
        provider = self._provider_digest(provider_id) if state == 'ACCEPTED' else None
        with self._tx() as cur:
            if provider is not None:
                self._provider_lock(cur, provider)
            cur.execute('UPDATE nexus_v7_test.v8_session_briefings SET state=%s,provider_digest=%s,'
                        'completed_at=clock_timestamp() WHERE job_key=%s AND payload_digest=%s '
                        "AND state='ATTEMPTED' RETURNING state",
                        (state, provider, job.job_key, job.payload_digest))
            row = cur.fetchone()
            if row is None:
                return 'OUTCOME_UNCERTAIN_NO_RETRY'
            return self._reconcile(cur, provider_digest=provider) if provider is not None else state

    def receipt_route(self, provider_id, *, clinic_id, recipient, phone_id):
        if not self._allowed():
            return None
        if ((clinic_id, recipient, phone_id) != (self.clinic_id, self.recipient, self.phone_id)
                or type(provider_id) is not str or _PROVIDER.fullmatch(provider_id) is None):
            return None
        with self._read() as cur:
            cur.execute('SELECT session_id FROM nexus_v7_test.v8_session_briefings '
                        'WHERE clinic_id=%s AND phone_id=%s AND recipient_digest=%s AND provider_digest=%s '
                        "AND state IN ('ACCEPTED','DELIVERED','FAILED')",
                        (self.clinic_id, self.phone_id, self._recipient_digest(), self._provider_digest(provider_id)))
            rows = cur.fetchall()
            return rows[0][0] if len(rows) == 1 else None

    def process_receipt(self, raw, signature, *, source_session_id, verify_status):
        if not self._allowed():
            return 'DISABLED'
        if not callable(verify_status) or type(raw) is not bytes or not 0 < len(raw) <= 32768:
            return 'DENIED'
        try:
            event = verify_status(raw, signature)
            if (type(event) is not BriefingDelivery
                    or (event.clinic_id, event.recipient, event.phone_id)
                       != (self.clinic_id, self.recipient, self.phone_id)
                    or event.state not in ('delivered', 'read', 'failed')
                    or type(event.provider_id) is not str or _PROVIDER.fullmatch(event.provider_id) is None
                    or type(event.event_digest) is not str or _HEX.fullmatch(event.event_digest) is None
                    or not aware(event.occurred_at) or event.occurred_at > self.clock() + timedelta(seconds=5)
                    or type(source_session_id) is not str or _SESSION.fullmatch(source_session_id) is None):
                return 'DENIED'
            state = 'FAILED' if event.state == 'failed' else 'DELIVERED'
            provider = self._provider_digest(event.provider_id)
            with self._tx() as cur:
                cur.execute('SELECT raw,signature FROM nexus_v7_test.v8_session_inbox '
                            'WHERE session_id=%s AND event_digest=%s', (source_session_id, event.event_digest))
                row = cur.fetchone()
                if row is None or bytes(row[0]) != raw or row[1] != signature:
                    return 'ORIGINAL_INBOX_REQUIRED'
                self._provider_lock(cur, provider)
                cur.execute('INSERT INTO nexus_v7_test.v8_session_briefing_deliveries '
                    '(source_session_id,clinic_id,phone_id,recipient_digest,provider_digest,event_digest,state,occurred_at) '
                    'VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (source_session_id, self.clinic_id, self.phone_id, self._recipient_digest(), provider,
                     event.event_digest, state, event.occurred_at))
                cur.execute('SELECT source_session_id,state,occurred_at FROM nexus_v7_test.v8_session_briefing_deliveries '
                    'WHERE clinic_id=%s AND phone_id=%s AND recipient_digest=%s AND provider_digest=%s AND event_digest=%s',
                    (self.clinic_id, self.phone_id, self._recipient_digest(), provider, event.event_digest))
                if cur.fetchone() != (source_session_id, state, event.occurred_at):
                    raise BriefingUnavailable('RECEIPT_IDENTITY_CHANGED')
                return self._reconcile(cur, provider_digest=provider)
        except Exception:
            return 'DENIED'
