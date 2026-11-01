"""Default-off staging in the EXISTING family-pilot reply queue, no new outbox.

Trusted host callback for PilotCancelWorkerV3, on its finalization cursor. Host
must authenticate the contact/source association and check current policy. This
checks persisted links and consent but cannot authenticate supplied identities.
No connection, DDL, commit, sender, phone number, credential or network call.
"""
import re
from .pilot_cancel_worker_v3 import CancelCommand
from .google_create_origin_release import CreateOriginReleaseV1, _canonical

_DIGEST=re.compile(r'[0-9a-f]{64}\Z')
_TEXT='Cancelamento de teste confirmado na agenda. Nenhuma consulta clinica real.'


class FamilyCancelNoticePG:
    def __init__(self,*,contact_digest,allowed_roles=('PAI',),enabled=False):
        if type(contact_digest) is not str or not _DIGEST.fullmatch(contact_digest):
            raise ValueError('Explicit contact binding required')
        if (type(allowed_roles) is not tuple or not allowed_roles or
                len(allowed_roles)!=len(set(allowed_roles)) or
                any(r not in ('PAI','ESPOSA','MAE','IRMA') for r in allowed_roles)):
            raise ValueError('Explicit pilot recipient roles required')
        self.contact_digest=contact_digest;self.roles=allowed_roles;self.enabled=enabled is True

    def __call__(self,cur,command):
        if not self.enabled or type(command) is not CancelCommand:
            raise ValueError('Cancellation notice unavailable')
        i=command.intent;source=command.confirmation_reference
        moving=command.target is not None
        if (i.operation!=('reschedule' if moving else 'cancel') or type(source) is not str or not _DIGEST.fullmatch(source)
                or cur.connection.autocommit is not False):
            raise ValueError('Persisted confirmation source required')
        # The caller already holds the common scheduling lock. Check the exact
        # applied lineage before touching the existing source event's queue state.
        cur.execute('''SELECT o.state,o.operation,o.occupancy_version,o.fingerprint,
            o.confirmation_reference,o.confirmation_digest,o.source_occupancy_digest,o.occupancy_fingerprint,
            b.active,b.pending,b.revision,b.event,
            e.revision,e.event,e.resulting_etag,e.source_booking_revision,
            e.source_occupancy_digest,e.result_occupancy_digest,e.occupancy_fingerprint,
            c.occupancy_version,c.occupancy_state,c.occupancy_release_json
            FROM morpheus_changes_v1.operations o
            JOIN morpheus_changes_v1.bookings b ON b.clinic=o.clinic AND b.booking=o.booking
            JOIN morpheus_changes_v1.applied_events e ON e.clinic=o.clinic AND e.operation_id=o.operation_id AND e.booking=o.booking
            JOIN trinity_test_booking_claim c ON c.clinic_id=o.clinic AND c.booking_id=o.booking
            WHERE o.clinic=%s AND o.operation_id=%s AND o.booking=%s
            FOR UPDATE OF o,b,c''',(i.clinic_id,i.operation_id,i.booking_id))
        row=cur.fetchone()
        if not row or len(row)!=22:raise ValueError('Applied cancellation evidence required')
        digest,fp=row[6:8]
        receipt=CreateOriginReleaseV1(i.operation_id,0,1,digest,command.target.occupancy_digest() if moving else None,fp,i.event_id,row[14] if moving else None,'rescheduled' if moving else 'cancelled')
        if moving:
            from .google_create_origin_release import _validate_release
            _validate_release(command.origin,receipt)
            if digest!=command.origin.occupancy_digest:raise ValueError('Source mismatch')
        if command.current is not None:
            if moving:raise ValueError('Second reschedule not supported')
            from .pilot_cancel_finalize_v3 import _current_rescheduled
            from .pilot_occupancy_evidence_v3 import fingerprint
            _current_rescheduled(cur,command.origin,command.current,pending=None,revision=2,etag=i.expected_etag)
            digest=command.current.occupancy_digest()
            fp=fingerprint('cancel',command.current,None,command.confirmation_digest)
            # The unchanged original PATCH receipt was fully verified above;
            # this DELETE has its own applied_event, not a rewritten CREATE receipt.
            expected=('applied','cancel',3,i.fingerprint,source,command.confirmation_digest,digest,fp,
                False,None,2,i.event_id,2,i.event_id,None,1,digest,None,fp,3,'superseded',row[21])
        else:
            expected=('applied','reschedule' if moving else 'cancel',3,i.fingerprint,source,command.confirmation_digest,digest,fp,
                  moving,None,1,i.event_id,1,i.event_id,receipt.resulting_etag,0,digest,receipt.result_occupancy_digest,fp,3,'superseded' if moving else 'cancelled',_canonical(receipt))
        if any(type(a) is not type(b) or a!=b for a,b in zip(row,expected,strict=True)):
            raise ValueError('Cancellation lineage mismatch')
        cur.execute('''SELECT e.reply_text,e.reply_payload,e.delivery_state,c.consent_confirmed,c.role
            FROM nexus_family_pilot_events e JOIN nexus_family_pilot_contacts c
            ON c.clinic_id=e.clinic_id AND c.contact_digest=e.sender_digest
            WHERE e.clinic_id=%s AND e.event_digest=%s AND e.sender_digest=%s
            FOR UPDATE OF e,c''',(i.clinic_id,source,self.contact_digest))
        source_row=cur.fetchone()
        if (not source_row or source_row[:4]!=('',None,'none',True)
                or source_row[3] is not True or source_row[4] not in self.roles):
            raise ValueError('Fresh consenting source required')
        cur.execute('''UPDATE nexus_family_pilot_events SET reply_text=%s,delivery_state='queued'
            WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s
            AND delivery_state='none' AND reply_text='' AND reply_payload IS NULL''',
            ('Remarcacao de teste confirmada na agenda. Nenhuma consulta clinica real.' if moving else _TEXT,i.clinic_id,source,self.contact_digest))
        if cur.rowcount!=1:raise ValueError('Source already consumed')
        return True
