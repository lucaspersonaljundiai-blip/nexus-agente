"""Unwired synthetic adapter: current change event -> existing pilot sender.

The injected sender is mandatory; this module has no network client or default
transport. Booking/contact bindings and consent are supervised fixtures, not
inferred from a supplied phone number. Production use is not enabled.

connect must return a fresh, nonpooled PostgreSQL connection whose close()
actually disconnects. A session advisory lock spans projection commit and the
bounded one-shot sender call. All scheduling writers must use the same scope
lock. This serializes send attempts with this journal, not device deliveries,
external Calendar writers, or other callers of the pilot sender.
"""
import hashlib
import hmac
import re
from datetime import timezone


BINDING_SCHEMA_SQL = '''
CREATE TABLE morpheus_changes_v1.confirmation_contacts (
 clinic TEXT NOT NULL, booking TEXT NOT NULL, contact_digest TEXT NOT NULL,
 PRIMARY KEY(clinic,booking),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
'''


def _reply(intent):
    # Explicit offset avoids dependence on host timezone. A clinic-local
    # presentation adapter remains necessary before patient-facing deployment.
    if intent.operation == 'cancel':
        return 'Teste ficticio: cancelamento da consulta confirmado.'
    start = intent.start.astimezone(timezone.utc).isoformat()
    return 'Teste ficticio: consulta remarcada para ' + start + '.'


def dispatch_change_confirmation(intent, store, env, recipient, *, send_once, mode):
    """Return the existing sender's result; None means no eligible current reply.

    Never retry internally. Exceptions, including commit ACK loss, propagate;
    callers must inspect durable state, not assume that nothing happened.
    Meta acceptance alone is not proof of delivery.
    """
    if mode != 'synthetic-only' or not callable(send_once):
        raise ValueError('Explicit synthetic dependencies required')
    key = env.get('NEXUS_META_EVENT_DIGEST_KEY')
    if (type(key) is not str or len(key.encode()) < 32 or
            type(recipient) is not str or not re.fullmatch(r'[0-9]{10,15}', recipient)):
        raise ValueError('Valid synthetic contact configuration required')
    scope_key = store.scope_lock_key(intent)
    contact = hmac.new(key.encode(),
        ('family_contact\0' + store.clinic + '\0' + recipient).encode(), hashlib.sha256).hexdigest()
    db = store.connect()
    try:
        # Session ownership survives the queue commit; closing this dedicated
        # connection releases it even when the transaction has failed.
        db.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))', (scope_key,))
        event = store.applied_event(intent)
        if event is None:
            return None
        binding = db.execute('''SELECT 1 FROM morpheus_changes_v1.confirmation_contacts b
            JOIN nexus_family_pilot_contacts c
              ON (c.clinic_id,c.contact_digest)=(b.clinic,b.contact_digest)
            WHERE b.clinic=%s AND b.booking=%s AND b.contact_digest=%s
              AND c.consent_confirmed=TRUE AND c.role='PAI' ''',
            (store.clinic,intent.booking_id,contact)).fetchone()
        if not binding:
            return None
        reply = _reply(intent)
        db.execute('''INSERT INTO nexus_family_pilot_events
            (clinic_id,event_digest,sender_digest,reply_text,delivery_state)
            VALUES (%s,%s,%s,%s,'queued') ON CONFLICT DO NOTHING''',
            (store.clinic,event.event_key,contact,reply))
        row = db.execute('''SELECT sender_digest,reply_text,delivery_state
            FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s''',
            (store.clinic,event.event_key)).fetchone()
        if not row or row != (contact,reply,'queued'):
            return None
        db.commit()
        # The existing sender independently verifies consent and its explicit
        # activation gates, commits its single-use claim, then invokes HTTP.
        return send_once(env, clinic_id=store.clinic, sender=recipient,
                         event_digest=event.event_key)
    finally:
        db.close()
