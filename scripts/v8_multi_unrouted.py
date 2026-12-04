"""Worker side of the multi-patient 'first message' mailbox (owner role only).

The public receiver can only append a sender's first signed message to
v8_multi_unrouted_inbox. This drain, running in the private worker, re-verifies each message, opens the
attendance (owner role) and routes the message through the normal ingress. Rules:
  * messages are handled per sender in the order of the Meta timestamp, then arrival;
  * a message older than OPEN_WINDOW cannot open an attendance (the intake store allows 10 minutes);
    it is recorded as EXPIRED, never retried;
  * at most `daily_cap` new attendances per rolling 24 h (CAPPED beyond that);
  * every message gets exactly one row in v8_multi_unrouted_done, so replays are harmless.
Only fixed outcome codes are logged: never numbers, text or exception messages.
"""
import re
from datetime import timedelta

from .v8_multi_ingress import verified_sender
from .v8_session_store import SessionStoreUnavailable
from .v8_session_protocol import inspect_incoming

OPEN_WINDOW = timedelta(minutes=9)
DEFAULT_DAILY_CAP = 50
PER_SENDER = 5   # rows per sender per cycle


def _log(code):
    try:
        print(code, flush=True)
    except Exception:
        pass


class UnroutedDrain:
    def __init__(self, *, store, ingress, clinic_id, phone_id, app_secret, digest_key, clock,
                 daily_cap=DEFAULT_DAILY_CAP, batch=100):
        if getattr(ingress, 'open_new', False) is not True:
            raise PermissionError('Owner ingress required')
        self.store, self.ingress, self.clinic_id, self.phone_id = store, ingress, clinic_id, phone_id
        self.secret, self.key, self.clock = app_secret, digest_key, clock
        self.cap, self.batch = daily_cap, batch

    def _pending(self):
        with self.store.owner_transaction() as cur:
            # round-robin across senders: take each sender's oldest rows first (rank), so one sender with many
            # pending (or held) rows cannot fill the batch; then restore per-sender order for processing
            cur.execute('SELECT event_digest,raw_body,signature,message_at,sender_digest,rn FROM ('
                'SELECT u.event_digest,u.raw_body,u.signature,u.message_at,u.sender_digest,u.created_at,'
                'row_number() OVER (PARTITION BY u.sender_digest ORDER BY u.message_at,u.created_at,u.event_digest) rn '
                'FROM nexus_v7_test.v8_multi_unrouted_inbox u '
                'WHERE u.clinic_id=%s AND u.phone_id=%s AND NOT EXISTS(SELECT 1 FROM '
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

    def _mark(self, digest, outcome, intake_id=None):
        with self.store.owner_transaction() as cur:
            cur.execute('INSERT INTO nexus_v7_test.v8_multi_unrouted_done (event_digest,outcome,intake_id) '
                        'VALUES(%s,%s,%s) ON CONFLICT DO NOTHING', (digest, outcome, intake_id))

    def drain(self):
        """Process the pending batch; returns the number of rows closed."""
        closed, held = 0, set()   # held: senders whose earlier message is still pending (order is kept per sender)
        for digest, raw, signature, message_at, _sender, _rank in self._pending():
            try:
                sender = verified_sender(raw, signature, app_secret=self.secret,
                                         clinic_id=self.clinic_id, phone_id=self.phone_id)
                event = inspect_incoming(raw, signature, app_secret=self.secret, digest_key=self.key,
                    clinic_id=self.clinic_id, phone_id=self.phone_id, sender=sender, now=self.clock())
                if event['event_digest'] != digest or event['kind'] == 'STATUS':
                    raise PermissionError()
            except Exception:
                self._mark(digest, 'DENIED'); closed += 1; _log('V8_UNROUTED_DENIED'); continue
            if event['sender_digest'] in held:
                continue                              # keep this sender's order; other senders go on
            routed = self.ingress.has_route(event['sender_digest'])
            if not routed:
                if self.clock() - event['timestamp'] > OPEN_WINDOW:
                    self._mark(digest, 'EXPIRED'); closed += 1; _log('V8_UNROUTED_EXPIRED'); continue
                if self._opened_last_day() >= self.cap:
                    self._mark(digest, 'CAPPED'); closed += 1; _log('V8_UNROUTED_CAPPED'); continue
            try:
                result = self.ingress.receive(raw, signature)
            except SessionStoreUnavailable:
                _log('V8_UNROUTED_DB_UNAVAILABLE')    # affects the whole queue: stop the batch, rows stay pending
                break
            except Exception as error:
                from .v8_session_store import error_code
                held.add(event['sender_digest']); _log('V8_UNROUTED_RETRY_LATER_' + error_code(error)); continue
            if result in ('ENQUEUED', 'ALREADY_ENQUEUED'):
                intake = self.ingress.intake.latest_for_sender(**self.ingress._scope(event['sender_digest']))
                self._mark(digest, 'ROUTED' if routed else 'OPENED', intake)
                closed += 1; _log('V8_UNROUTED_' + ('ROUTED' if routed else 'OPENED'))
            elif result == 'DENIED':
                self._mark(digest, 'DENIED'); closed += 1; _log('V8_UNROUTED_DENIED')
            else:
                # a refusal specific to this sender (for example an unreconciled earlier effect): hold only this
                # sender's messages and keep serving the others in the same cycle
                held.add(event['sender_digest']); _log('V8_UNROUTED_RETRY_LATER_' + re.sub(r'[^A-Za-z0-9_]', '', str(result))[:24])
        return closed
