"""Read-only exact receipt verification across V8 intake/session boundaries.

Meta IDs are represented by the existing clinic-scoped HMAC event digest.
Text similarity/time buckets are deliberately not used: two different signed
Meta message IDs may contain identical text and both must be processed.
Only call after signature and sender validation.
"""
from hashlib import sha256
from hmac import compare_digest


def routed_receipt(cur, *, event_digest, raw, signature, clinic_id, calendar_id,
                   phone_id, sender_digest):
    cur.execute(
        "SELECT 'INTAKE',i.intake_id,t.clinic_id,t.calendar_id,t.sender_digest,"
        "t.binding_json->>'phone_id',i.raw_sha256,i.signature,i.raw "
        "FROM nexus_v7_test.v8_intake_inbox i JOIN nexus_v7_test.v8_intake_states t USING(intake_id) "
        "WHERE i.event_digest=%s UNION ALL "
        "SELECT 'SESSION',i.session_id,s.clinic_id,s.calendar_id,s.sender_digest,"
        "s.binding_json->>'phone_id',i.raw_sha256,i.signature,i.raw "
        "FROM nexus_v7_test.v8_session_inbox i JOIN nexus_v7_test.v8_session_sessions s USING(session_id) "
        "WHERE i.event_digest=%s LIMIT 3", (event_digest,event_digest))
    rows=cur.fetchall()
    if not rows:
        return {'status':'NOT_FOUND'}
    expected=sha256(raw).hexdigest()
    # Multiple historical destinations or any conflicting scope/content are
    # evidence for review, never permission to apply the event again.
    if len(rows)!=1:
        return {'status':'CONFLICT'}
    kind,identity,clinic,calendar,sender,phone,digest,sig,body=rows[0]
    if ((clinic,calendar,sender,phone)!=(clinic_id,calendar_id,sender_digest,phone_id)
            or not compare_digest(digest,expected) or not compare_digest(sig,signature)
            or bytes(body)!=raw):
        return {'status':'CONFLICT'}
    return {'status':'ALREADY_ENQUEUED','kind':kind,'id':identity}


def mailbox_receipt(cur,*,event_digest,raw,clinic_id,calendar_id,phone_id,sender_digest):
    cur.execute("SELECT nexus_v7_test.v8_mailbox_replay_status(%s,%s,%s,%s,%s)",
                (event_digest,sha256(raw).hexdigest(),clinic_id,sender_digest,phone_id))
    row=cur.fetchone()
    if row is None or row[0] not in ('MATCH','CONFLICT','NOT_FOUND'):
        raise RuntimeError('mailbox_receipt_unavailable')
    return row[0]
