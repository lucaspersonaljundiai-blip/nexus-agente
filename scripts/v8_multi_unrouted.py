"""Worker side of the multi-patient 'first message' mailbox (owner role only).

The public receiver can only append a sender's first signed message to
v8_multi_unrouted_inbox. This drain, running in the private worker, re-verifies each message, opens the
attendance (owner role) and routes the message through the normal ingress. Rules:
  * messages are handled per sender in the order of the Meta timestamp, then arrival;
  * a message older than OPEN_WINDOW cannot open an attendance (the intake store allows 60 minutes);
    it is recorded as EXPIRED in the durable dead-letter queue, never auto-opened;
  * at most `daily_cap` new attendances per rolling 24 h (durable WAIT_CAPACITY beyond that);
  * every message gets exactly one row in v8_multi_unrouted_done, so replays are harmless.
Only fixed outcome codes are logged: never numbers, text or exception messages.
"""
import re
import hashlib
from datetime import timedelta

from .v8_multi_ingress import verified_sender
from .v8_session_store import SessionStoreUnavailable
from .v8_db_retry import rollback_safe
from .v8_session_protocol import inspect_incoming

OPEN_WINDOW = timedelta(minutes=60)
DEFAULT_DAILY_CAP = 50
PER_SENDER = 5   # rows per sender per cycle


def _log(code):
    try:
        print(code, flush=True)
    except Exception:
        pass


class UnroutedDrain:
    def __init__(self, *, store, ingress, clinic_id, phone_id, app_secret, digest_key, clock,
                 daily_cap=DEFAULT_DAILY_CAP, batch=100, notify=None, stop_requested=lambda: False, priority_handler=None):
        if getattr(ingress, 'open_new', False) is not True:
            raise PermissionError('Owner ingress required')
        self.store, self.ingress, self.clinic_id, self.phone_id = store, ingress, clinic_id, phone_id
        self.secret, self.key, self.clock = app_secret, digest_key, clock
        self.cap, self.batch = daily_cap, batch
        self.notify = notify
        self.priority_handler=priority_handler
        self.stop_requested = stop_requested
        self.next_archive = None
        self.reconcile_cursor = None
        self.lock_id = 'unrouted-' + hashlib.sha256((clinic_id+'\\0'+phone_id).encode()).hexdigest()

    def _pending(self):
        with self.store.owner_transaction() as cur:
            # round-robin across senders: take each sender's oldest rows first (rank), so one sender with many
            # pending (or held) rows cannot fill the batch; then restore per-sender order for processing
            cur.execute('SELECT event_digest,raw_body,signature,message_at,sender_digest,rn FROM ('
                'SELECT u.event_digest,u.raw_body,u.signature,u.message_at,u.sender_digest,u.created_at,'
                'row_number() OVER (PARTITION BY u.sender_digest ORDER BY u.message_at,u.created_at,u.event_digest) rn '
                'FROM nexus_v7_test.v8_multi_unrouted_inbox u '
                'WHERE u.clinic_id=%s AND u.phone_id=%s AND NOT EXISTS(SELECT 1 FROM '
                'nexus_v7_test.v8_multi_unrouted_recovery r JOIN nexus_v7_test.v8_multi_unrouted_inbox w USING(event_digest) '
                "WHERE w.clinic_id=u.clinic_id AND w.phone_id=u.phone_id AND w.sender_digest=u.sender_digest "
                "AND r.state IN ('WAIT_CAPACITY','WAIT_RETRY') AND r.retry_at>clock_timestamp()) AND NOT EXISTS(SELECT 1 FROM "
                'nexus_v7_test.v8_multi_unrouted_done d WHERE d.event_digest=u.event_digest)) q '
                'WHERE rn<=%s ORDER BY rn,message_at,created_at,event_digest LIMIT %s',
                (self.clinic_id, self.phone_id, PER_SENDER, self.batch))
            rows = cur.fetchall()
            rows.sort(key=lambda r: (r[4], r[5]))   # per-sender order; senders are independent
            return [(r[0], bytes(r[1]), r[2], r[3], r[4], r[5]) for r in rows]

    def _opened_last_day(self):
        # Derived from the durable intake records (auto-opened ones), not from the separately committed drain
        # outcome: a restart between "intake committed" and "outcome recorded" cannot undercount.
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT count(*) FROM nexus_v7_test.v8_intake_states "
                        "WHERE request_ref LIKE 'auto-v8s-%%' AND clinic_id=%s "
                        "AND created_at>clock_timestamp()-interval '24 hours'", (self.clinic_id,))
            return cur.fetchone()[0]

    @rollback_safe
    def _wait_capacity(self, digest):
        with self.store.owner_transaction() as cur:
            cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery "
                        "(event_digest,state,reason,retry_at) VALUES(%s,'WAIT_CAPACITY','CAPACITY',clock_timestamp()+interval '1 minute') "
                        "ON CONFLICT(event_digest) DO UPDATE SET state='WAIT_CAPACITY',reason='CAPACITY',retry_at=EXCLUDED.retry_at,updated_at=clock_timestamp() "
                        "WHERE v8_multi_unrouted_recovery.state IN ('WAIT_CAPACITY','WAIT_RETRY')", (digest,))

    @rollback_safe
    def _routing_failure(self,digest,*,uncertain=False):
        # Only the local DB routing step is retried. No Meta/Google write
        # is performed here. Unknown commit outcomes are held for review.
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT attempt_count FROM nexus_v7_test.v8_multi_unrouted_recovery WHERE event_digest=%s FOR UPDATE",(digest,))
            old=cur.fetchone()
            attempts=min(3,(old[0] if old else 0)+1)
            terminal=uncertain or attempts>=3
            reason='ROUTING_UNKNOWN' if uncertain else 'ROUTING_FAILED'
            state='DEAD_LETTER' if terminal else 'WAIT_RETRY'
            delay=None if terminal else 15*(2**(attempts-1))
            cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery "
                        "(event_digest,state,reason,retry_at,attempt_count) "
                        "VALUES(%s,%s,%s,CASE WHEN %s::integer IS NULL THEN NULL ELSE clock_timestamp()+make_interval(secs=>%s::integer) END,%s) "
                        "ON CONFLICT(event_digest) DO UPDATE SET state=EXCLUDED.state,reason=EXCLUDED.reason,"
                        "retry_at=EXCLUDED.retry_at,attempt_count=EXCLUDED.attempt_count,updated_at=clock_timestamp() "
                        "WHERE v8_multi_unrouted_recovery.state IN ('WAIT_CAPACITY','WAIT_RETRY')",
                        (digest,state,reason,delay,delay,attempts))
            if terminal:
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_done(event_digest,outcome) "
                            "VALUES(%s,'DENIED') ON CONFLICT DO NOTHING",(digest,))
            return terminal

    @rollback_safe
    def _mark(self, digest, outcome, intake_id=None):
        with self.store.owner_transaction() as cur:
            cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_done (event_digest,outcome,intake_id) '
                        'VALUES(%s,%s,%s) ON CONFLICT DO NOTHING', (digest, outcome, intake_id))
            if outcome in ('EXPIRED','DENIED'):
                cur.execute("INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery (event_digest,state,reason) "
                            "VALUES(%s,'DEAD_LETTER',%s) ON CONFLICT(event_digest) DO UPDATE "
                            "SET state='DEAD_LETTER',reason=EXCLUDED.reason,retry_at=NULL,updated_at=clock_timestamp() "
                            "WHERE v8_multi_unrouted_recovery.state IN ('WAIT_CAPACITY','WAIT_RETRY')", (digest,outcome))
            else:
                cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET state='RECOVERED',retry_at=NULL,"
                            "updated_at=clock_timestamp() WHERE event_digest=%s AND state IN ('WAIT_CAPACITY','WAIT_RETRY')", (digest,))

    def drain(self):
        """A single owner drain per clinic/phone serializes capacity checks and routing."""
        if self.stop_requested():
            return 0
        with self.store.leader_lock(self.lock_id) as acquired:
            if not acquired:
                return 0
            self.reconcile_dlq_receipts()
            closed = self._drain_locked()
            if self.notify is not None and not self.stop_requested():
                self._notify_recovery()
            if not self.stop_requested() and (self.next_archive is None or self.clock() >= self.next_archive):
                archived = self.archive_verified_copies()
                if archived < self.batch:
                    self.next_archive = self.clock() + timedelta(days=1)
                if archived:
                    _log('V8_UNROUTED_ARCHIVED_' + str(archived))
            return closed

    def reconcile_dlq_receipts(self):
        """Check bounded rotating batches; never replay external effects.

        An unresolved first batch must not starve later recoverable receipts.
        Cursor is local to this drain instance; after restart the scan starts
        from the beginning. No record is deleted or marked recovered on a miss.
        """
        with self.store.owner_transaction() as cur:
            sql=("SELECT r.event_digest,u.raw_body,u.signature,u.sender_digest,r.reason,r.updated_at "
                 "FROM nexus_v7_test.v8_multi_unrouted_recovery r "
                 "JOIN nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) "
                 "WHERE r.state='DEAD_LETTER' AND r.reason IN ('ROUTING_UNKNOWN','ROUTING_FAILED') "
                 "AND u.clinic_id=%s AND u.phone_id=%s AND u.archived_at IS NULL ")
            args=(self.clinic_id,self.phone_id)
            if self.reconcile_cursor is not None:
                sql+="AND (r.updated_at,r.event_digest)>(%s,%s) "
                args+=self.reconcile_cursor
            cur.execute(sql+"ORDER BY r.updated_at,r.event_digest LIMIT %s",(*args,self.batch))
            rows=cur.fetchall()
        if not rows:
            self.reconcile_cursor=None
            return 0
        from .v8_message_history import routed_receipt
        count=0
        for digest,raw,signature,sender_hash,reason,updated in rows:
            if self.stop_requested():
                break
            with self.store.owner_transaction() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-message:'+digest,))
                previous=routed_receipt(cur,event_digest=digest,raw=bytes(raw),signature=signature,
                                        **self.ingress.history_scope(sender_hash))
                if previous['status']=='ALREADY_ENQUEUED':
                    cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET state='RECOVERED',"
                                "retry_at=NULL,updated_at=clock_timestamp() WHERE event_digest=%s AND state='DEAD_LETTER' "
                                "AND reason IN ('ROUTING_UNKNOWN','ROUTING_FAILED')",(digest,))
                    count+=cur.rowcount
                    self.reconcile_cursor=(updated,digest)
                    continue
            if previous['status']=='NOT_FOUND' and reason=='ROUTING_FAILED':
                count+=self._recover_empty_intake(digest,bytes(raw),signature,sender_hash)
            self.reconcile_cursor=(updated,digest)
        if count:
            _log('V8_DLQ_RECEIPTS_RECONCILED_'+str(count))
        return count

    def _recover_empty_intake(self,digest,raw,signature,sender_hash):
        """Bounded automatic recovery only into an existing untouched intake.

        Never recreate a session, replay an interactive action, renew an
        expired authorization or retry an uncertain provider effect.
        The inbox insert and RECOVERED state commit together.
        """
        from .v8_intake_protocol import inspect_incoming as inspect_intake
        from .v8_message_history import routed_receipt
        try:
            sender=verified_sender(raw,signature,app_secret=self.secret,
                                   clinic_id=self.clinic_id,phone_id=self.phone_id)
            event=inspect_intake(raw,signature,app_secret=self.secret,digest_key=self.key,
                clinic_id=self.clinic_id,phone_id=self.phone_id,sender=sender,now=self.clock())
            if (event['kind']!='START' or event['event_digest']!=digest
                    or event['sender_digest']!=sender_hash
                    or not timedelta(0)<=self.clock()-event['timestamp']<=OPEN_WINDOW):
                return 0
        except PermissionError:
            return 0
        scope=self.ingress.history_scope(sender_hash)
        iid=self.ingress.intake.latest_for_sender(**self.ingress._scope(sender_hash))
        if iid is None:
            return 0
        with self.store.leader_lock(iid) as acquired:
            if not acquired or self.stop_requested():
                return 0
            with self.store.owner_transaction() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-message:'+digest,))
                cur.execute("SELECT 1 FROM nexus_v7_test.v8_multi_unrouted_recovery r "
                            "JOIN nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) "
                            "WHERE r.event_digest=%s AND r.state='DEAD_LETTER' AND r.reason='ROUTING_FAILED' "
                            "AND u.clinic_id=%s AND u.phone_id=%s AND u.sender_digest=%s "
                            "AND u.raw_body=%s AND u.signature=%s FOR UPDATE OF r",
                            (digest,self.clinic_id,self.phone_id,sender_hash,raw,signature))
                if cur.fetchone() is None:
                    return 0
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('v8-intake-handoff:'+iid,))
                snapshot=self.ingress.intake._intake(cur,iid,locked=True)
                if (snapshot is None or snapshot.get('self_review_approved') is not True
                        or any(snapshot[k]!=v for k,v in scope.items())
                        or snapshot.get('patient_sender')!=sender
                        or snapshot['state'].get('stage')!='WAIT_USER' or snapshot['revision']!=0):
                    return 0
                # Require a live untouched auto-intake, no other attendance,
                # no queued predecessor and no previous outbound attempt.
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_states t "
                            "WHERE t.intake_id=%s AND t.request_ref LIKE 'auto-v8s-%%' "
                            "AND t.expires_at>clock_timestamp() AND t.created_at=%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_inbox WHERE intake_id=%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_outbox WHERE intake_id=%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_audio_outbox WHERE intake_id=%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions "
                            "WHERE clinic_id=%s AND calendar_id=%s AND sender_digest=%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_states "
                            "WHERE clinic_id=%s AND calendar_id=%s AND sender_digest=%s AND intake_id<>%s) "
                            "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_multi_unrouted_inbox u "
                            "JOIN nexus_v7_test.v8_multi_unrouted_inbox target ON target.event_digest=%s "
                            "WHERE u.clinic_id=target.clinic_id AND u.phone_id=target.phone_id "
                            "AND u.sender_digest=target.sender_digest AND u.event_digest<>target.event_digest "
                            "AND (u.message_at,u.created_at,u.event_digest)<(target.message_at,target.created_at,target.event_digest))",
                            (iid,event['timestamp'],iid,iid,iid,self.clinic_id,scope['calendar_id'],sender_hash,
                             self.clinic_id,scope['calendar_id'],sender_hash,iid,digest))
                if cur.fetchone()!=(True,):
                    return 0
                previous=routed_receipt(cur,event_digest=digest,raw=raw,signature=signature,**scope)
                if previous['status']!='NOT_FOUND':
                    return 0
                cur.execute("INSERT INTO nexus_v7_test.v8_intake_inbox(intake_id,event_digest,raw,signature,raw_sha256) "
                            "VALUES(%s,%s,%s,%s,%s)",(iid,digest,raw,signature,hashlib.sha256(raw).hexdigest()))
                cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET state='RECOVERED',"
                            "updated_at=clock_timestamp() WHERE event_digest=%s AND state='DEAD_LETTER' "
                            "AND reason='ROUTING_FAILED'",(digest,))
                if cur.rowcount!=1:
                    raise RuntimeError('Recovery state changed')
        _log('V8_DLQ_SAFE_LOCAL_RECOVERY')
        return 1

    @rollback_safe
    def archive_verified_copies(self):
        """Prune redundant first-message bytes after 90 days, never the proof.
        Keep the original signed immutable intake envelope, event digest,
        content hash, durable receipt and terminal outcome. Pending, refused
        and DLQ messages are deliberately excluded.
        """
        with self.store.owner_transaction() as cur:
            cur.execute("WITH eligible AS (SELECT u.event_digest FROM nexus_v7_test.v8_multi_unrouted_inbox u "
                        "JOIN nexus_v7_test.v8_multi_unrouted_done d USING(event_digest) "
                        "JOIN nexus_v7_test.v8_intake_inbox i ON i.intake_id=d.intake_id AND i.event_digest=u.event_digest "
                        "JOIN nexus_v7_test.v8_intake_states t ON t.intake_id=i.intake_id "
                        "WHERE u.clinic_id=%s AND u.phone_id=%s AND u.archived_at IS NULL "
                        "AND d.outcome IN ('OPENED','ROUTED') AND d.done_at<clock_timestamp()-interval '90 days' "
                        "AND u.message_at<clock_timestamp()-interval '90 days' "
                        "AND u.created_at<clock_timestamp()-interval '90 days' "
                        "AND t.clinic_id=u.clinic_id AND t.sender_digest=u.sender_digest "
                        "AND t.binding_json->>'phone_id'=u.phone_id "
                        "AND i.raw=u.raw_body AND i.signature=u.signature "
                        "ORDER BY d.done_at,u.event_digest LIMIT %s FOR UPDATE OF u SKIP LOCKED) "
                        "UPDATE nexus_v7_test.v8_multi_unrouted_inbox u SET raw_body=NULL,signature=NULL,archived_at=clock_timestamp() "
                        "FROM eligible WHERE u.event_digest=eligible.event_digest",
                        (self.clinic_id,self.phone_id,self.batch))
            return cur.rowcount

    def _drain_locked(self):
        """Process the pending batch; returns the number of rows closed."""
        closed, held = 0, set()   # held: senders whose earlier message is still pending (order is kept per sender)
        for digest, raw, signature, message_at, _sender, _rank in self._pending():
            if self.stop_requested():
                break
            try:
                sender = verified_sender(raw, signature, app_secret=self.secret,
                                         clinic_id=self.clinic_id, phone_id=self.phone_id)
                event = inspect_incoming(raw, signature, app_secret=self.secret, digest_key=self.key,
                    clinic_id=self.clinic_id, phone_id=self.phone_id, sender=sender, now=self.clock())
                if event['event_digest'] != digest or event['sender_digest'] != _sender or event['kind'] == 'STATUS':
                    raise PermissionError()
            except Exception:
                self._mark(digest, 'DENIED'); closed += 1; _log('V8_UNROUTED_DENIED'); continue
            if event['sender_digest'] in held:
                continue                              # keep this sender's order; other senders go on
            from .v8_priority_command import parse_priority
            priority,parsed=parse_priority(raw)
            if priority:
                if (parsed is None or sender!=self.ingress.base['professional_sender']
                        or self.priority_handler is None):
                    self._mark(digest,'DENIED')
                    closed+=1
                    _log('V8_PRIORITY_COMMAND_DENIED')
                    continue
                result=self.priority_handler(raw,signature)
                if result in ('RECORDED','ALREADY_RECORDED'):
                    self._mark(digest,'ROUTED')
                    closed+=1
                    _log('V8_PRIORITY_COMMAND_RECORDED')
                elif result=='BUSY':
                    self._wait_capacity(digest)
                    held.add(event['sender_digest'])
                else:
                    self._mark(digest,'DENIED')
                    closed+=1
                    _log('V8_PRIORITY_COMMAND_DENIED')
                continue
            previous=self.ingress.historical_receipt(event,raw,signature)
            if previous['status']=='ALREADY_ENQUEUED':
                self._mark(digest,'ROUTED',previous['id'] if previous['kind']=='INTAKE' else None)
                closed+=1
                continue
            if previous['status']=='CONFLICT':
                self._mark(digest,'DENIED')
                closed+=1
                _log('V8_UNROUTED_HISTORY_CONFLICT')
                continue
            routed = self.ingress.has_route(event['sender_digest'])
            if not routed:
                if self.clock() - event['timestamp'] > OPEN_WINDOW:
                    self._mark(digest, 'EXPIRED'); closed += 1; _log('V8_UNROUTED_EXPIRED'); continue
                if self._opened_last_day() >= self.cap:
                    self._wait_capacity(digest); held.add(event['sender_digest']); _log('V8_UNROUTED_WAIT_CAPACITY'); continue
            try:
                result = self.ingress.receive(raw, signature)
            except SessionStoreUnavailable:
                _log('V8_UNROUTED_DB_UNAVAILABLE')    # affects the whole queue: stop the batch, rows stay pending
                break
            except Exception as error:
                from .v8_multi_worker import _database_unavailable
                if _database_unavailable(error):
                    raise
                from .v8_session_store import error_code
                if self._routing_failure(digest):
                    closed += 1
                held.add(event['sender_digest']); _log('V8_UNROUTED_RETRY_LATER_' + error_code(error)); continue
            if result in ('ENQUEUED', 'ALREADY_ENQUEUED'):
                previous=self.ingress.historical_receipt(event,raw,signature)
                if previous['status']!='ALREADY_ENQUEUED':
                    if self._routing_failure(digest,uncertain=True):
                        closed+=1
                    held.add(event['sender_digest'])
                    continue
                intake=previous['id'] if previous['kind']=='INTAKE' else None
                self._mark(digest, 'ROUTED' if routed else 'OPENED', intake)
                closed += 1; _log('V8_UNROUTED_' + ('ROUTED' if routed else 'OPENED'))
            elif result == 'DENIED':
                self._mark(digest, 'DENIED'); closed += 1; _log('V8_UNROUTED_DENIED')
            else:
                # a refusal specific to this sender (for example an unreconciled earlier effect): hold only this
                # sender's messages and keep serving the others in the same cycle
                if self._routing_failure(digest,uncertain=result=='COMMIT_UNKNOWN_NO_RETRY'):
                    closed += 1
                held.add(event['sender_digest']); _log('V8_UNROUTED_RETRY_LATER_' + re.sub(r'[^A-Za-z0-9_]', '', str(result))[:24])
        return closed

    def _notice_current(self, digest, reason):
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT state,reason,notice_state FROM nexus_v7_test.v8_multi_unrouted_recovery "
                        "WHERE event_digest=%s", (digest,))
            row = cur.fetchone()
            return row in (('WAIT_CAPACITY',reason,'ATTEMPTED'),('DEAD_LETTER',reason,'ATTEMPTED'))

    @rollback_safe
    def _notice_result(self, digest, state):
        if state not in ('ACCEPTED','REJECTED','UNKNOWN'):
            state = 'UNKNOWN'
        with self.store.owner_transaction() as cur:
            cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET notice_state=%s,updated_at=clock_timestamp() "
                        "WHERE event_digest=%s AND notice_state='ATTEMPTED'", (state,digest))

    def _notify_recovery(self):
        # No outbound effect without a committed attempt and a fresh signed
        # sender proof. A crash after ATTEMPTED must not produce a second POST.
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT r.event_digest,r.reason,u.raw_body,u.signature,u.sender_digest "
                        "FROM nexus_v7_test.v8_multi_unrouted_recovery r "
                        "JOIN nexus_v7_test.v8_multi_unrouted_inbox u USING(event_digest) "
                        "WHERE u.clinic_id=%s AND u.phone_id=%s AND r.notice_state='PENDING' "
                        "AND r.state IN ('WAIT_CAPACITY','DEAD_LETTER') ORDER BY r.created_at LIMIT %s",
                        (self.clinic_id,self.phone_id,self.batch))
            pending = cur.fetchall()
        for digest, reason, raw, signature, sender_hash in pending:
            if self.stop_requested():
                break
            try:
                raw = bytes(raw)
                sender = verified_sender(raw, signature, app_secret=self.secret,
                                         clinic_id=self.clinic_id,phone_id=self.phone_id)
                event = inspect_incoming(raw, signature, app_secret=self.secret,digest_key=self.key,
                    clinic_id=self.clinic_id,phone_id=self.phone_id,sender=sender,now=self.clock())
                if (event['event_digest'],event['sender_digest']) != (digest,sender_hash) or event['kind']=='STATUS':
                    raise PermissionError()
                deadline = event['timestamp']+timedelta(hours=24)
            except Exception:
                sender, deadline = None, None
            with self.store.owner_transaction() as cur:
                cur.execute("UPDATE nexus_v7_test.v8_multi_unrouted_recovery SET notice_state='ATTEMPTED',"
                            "updated_at=clock_timestamp() WHERE event_digest=%s AND reason=%s "
                            "AND state IN ('WAIT_CAPACITY','DEAD_LETTER') AND notice_state='PENDING' RETURNING event_digest",
                            (digest,reason))
                claimed = cur.fetchone() == (digest,)
            if not claimed:
                continue
            state = 'REJECTED'
            if sender is not None and self.clock() < deadline:
                try:
                    result = self.notify(sender, reason, deadline,
                                         lambda: self._notice_current(digest,reason))
                    state = getattr(result,'state','UNKNOWN')
                except Exception:
                    state = 'UNKNOWN'
            self._notice_result(digest,state)
