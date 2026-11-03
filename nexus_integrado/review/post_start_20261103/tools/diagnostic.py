"""Operator-only snapshot proposal. Existing schema, SELECT only, no I/O owner.

Caller must supply an authorized read-only transaction and verified clinic.
No patient identity, operation ID, credential or message text is returned.
Counts describe durable records, not a new Google/device verification.
"""
_SQL = '''SELECT
 COUNT(*),
 COALESCE(SUM(CASE WHEN e.event_digest IS NULL THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN e.delivery_state='queued' THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN e.delivery_state IN ('attempted','unknown') THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN e.delivery_state='accepted' THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN EXISTS (
   SELECT 1 FROM nexus_family_reply_refs r JOIN nexus_family_reply_receipts s
   ON s.clinic_id=r.clinic_id AND s.provider_ref=r.provider_ref
   WHERE e.event_digest IS NOT NULL
     AND r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
     AND s.provider_state IN ('delivered','read')) THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN EXISTS (
   SELECT 1 FROM nexus_family_reply_refs r JOIN nexus_family_reply_receipts s
   ON s.clinic_id=r.clinic_id AND s.provider_ref=r.provider_ref
   WHERE e.event_digest IS NOT NULL
     AND r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
     AND s.provider_state='failed') THEN 1 ELSE 0 END),0),
 COALESCE(SUM(CASE WHEN e.event_digest IS NOT NULL
   AND e.delivery_state NOT IN ('queued','attempted','unknown','accepted') THEN 1 ELSE 0 END),0)
 FROM nexus_family_calendar_writes j LEFT JOIN nexus_family_pilot_events e
 ON e.clinic_id=j.clinic_id AND e.event_digest=j.source_event_digest
   AND e.sender_digest=j.contact_digest
 WHERE j.clinic_id=%s AND j.state='applied' '''
_KEYS=('applied_recorded','missing_matching_reply','reply_queued','reply_attempt_uncertain',
       'meta_accepted_recorded','delivery_receipt_recorded','failure_receipt_recorded','unexpected_reply_state')

def inspect_applied_replies(cur, *, clinic_id):
    if type(clinic_id) is not str or not 0<len(clinic_id)<=200:raise ValueError('Verified clinic required')
    cur.execute(_SQL,(clinic_id,))
    row=cur.fetchone()
    if row is None or len(row)!=len(_KEYS) or any(type(v) is not int or v<0 for v in row):
        raise ValueError('Diagnostic unavailable')
    counts=dict(zip(_KEYS,row))
    return {'counts':counts,'snapshot_only':True,'external_verification_performed':False,
            'send_performed':False,'create_performed':False,'retry_authorized':False}
