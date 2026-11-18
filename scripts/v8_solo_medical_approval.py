"""Operator-side medical approval in the isolated V8 run on the V7 pilot."""
from contextlib import closing
import hashlib
import hmac
import json


def is_v8_run(run_id):
    return run_id.startswith('nia-v6-v7-v8-')


def _binding(confirmed):
    offer = confirmed.offer
    if (not is_v8_run(offer.run_id) or confirmed.state != 'CONFIRMED'
            or not confirmed.selected_slot or not confirmed.confirmation_event_digest):
        raise PermissionError('Confirmed V8 patient request required')
    return (offer.run_id, offer.clinic_id, offer.sender_digest, offer.offer_ref,
            confirmed.selected_slot, confirmed.confirmation_event_digest)


def review_reference(confirmed):
    binding = json.dumps(_binding(confirmed), separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(binding).hexdigest()[:24]


def approval_recorded(connect, confirmed):
    with closing(connect()) as db, db.cursor() as cur:
        cur.execute('SELECT 1 FROM nexus_v7_test.medical_approvals '
                    'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s '
                    'AND selected_slot=%s AND confirmation_event_digest=%s', _binding(confirmed))
        return cur.fetchone() == (1,)


def record_approval(connect_owner, confirmed, reference):
    """Record an explicit review of this exact selection through the private host."""
    if not isinstance(reference, str) or not reference.isascii():
        return False
    if not hmac.compare_digest(reference, review_reference(confirmed)):
        return False
    with closing(connect_owner()) as db, db, db.cursor() as cur:
        cur.execute("""
            INSERT INTO nexus_v7_test.medical_approvals
                (run_id, clinic_id, sender_digest, offer_ref, selected_slot, confirmation_event_digest)
            SELECT o.run_id, o.clinic_id, o.sender_digest, o.offer_ref,
                   o.selected_slot, o.confirmation_event_digest
              FROM nexus_v6_test.offers AS o
              JOIN nexus_v6_test.runs AS r ON r.run_id=o.run_id AND r.clinic_id=o.clinic_id
             WHERE o.run_id=%s AND o.clinic_id=%s AND o.sender_digest=%s AND o.offer_ref=%s
               AND o.selected_slot=%s AND o.confirmation_event_digest=%s AND o.state='CONFIRMED'
               AND o.expires_at > clock_timestamp()
               AND r.fence_state='RUNNING' AND r.relay_enabled AND r.consent_current
               AND r.calendar_exclusive AND r.opens_at <= clock_timestamp()
               AND r.closes_at > clock_timestamp() AND r.authority_until > clock_timestamp()
            ON CONFLICT DO NOTHING
            RETURNING 1
        """, _binding(confirmed))
        return cur.fetchone() == (1,)
