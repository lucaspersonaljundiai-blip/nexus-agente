"""Default-off bounded-change worker, preserving the cancellation API name.
Current destination evidence selects DELETE after the first PATCH only.
An explicit OccupancyV3 target selects reschedule through the same pipeline.

Trusted host injects non-autocommit connection contexts, shared authority, the
reviewed Calendar candidate factory and an outbox staging callback. No credentials,
configuration or public endpoint are created here. Inputs never authenticate the
patient. Authority MUST verify confirmation and current policy after the lock.
Existing/uncertain operations are not attempted again by this worker.
"""
from contextlib import closing
from dataclasses import dataclass
from .calendar_write_candidate import CalendarWriteCandidate, WriteIntent, WriteOutcome
from . import google_create_origin_release as origin_hook
from .pilot_cancel_finalize_v3 import (stage_first_cancel_claim_v3_in_transaction, stage_first_cancel_v3_in_transaction,
    stage_cancel_rescheduled_claim_v3_in_transaction,stage_cancel_rescheduled_v3_in_transaction)


@dataclass(frozen=True)
class CancelCommand:
    origin: origin_hook.CreateOriginClaimReferenceV1
    intent: WriteIntent
    confirmation_reference: str
    confirmation_digest: str
    target: object = None  # OccupancyV3 only for explicitly mounted first reschedule.
    current: object = None  # Verified first-PATCH destination, DELETE only (revision1).


@dataclass(frozen=True)
class CancelProgress:
    state: str
    persisted: bool
    confirmation_queued: bool = False


class PilotCancelWorkerV3:
    def __init__(self,*,connect,authority,candidate_factory,stage_notice,enabled=False,stage_claim_notice=None):
        if not all(callable(x) for x in (connect,authority,candidate_factory,stage_notice)):
            raise ValueError('Trusted cancellation dependencies required')
        self.connect,self.authority,self.candidate_factory,self.stage_notice=connect,authority,candidate_factory,stage_notice
        if stage_claim_notice is not None and not callable(stage_claim_notice):raise ValueError()
        self.stage_claim_notice=stage_claim_notice
        self.enabled=enabled is True

    @staticmethod
    def _authorize(cur,command,check,phase):
        if cur.connection.autocommit is not False:raise ValueError()
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise ValueError()
        i=command.intent
        cur.execute(origin_hook.SHARED_OCCUPANCY_LOCK_SQL,
                    (origin_hook.occupancy_lock_key(i.clinic_id,i.professional_id),))
        if check(cur,command,phase) is not True:raise PermissionError()

    def run_once(self,command):
        if not self.enabled:return CancelProgress('disabled',False)
        if type(command) is not CancelCommand or type(command.intent) is not WriteIntent:
            raise ValueError('Typed cancellation command required')
        i=command.intent
        if command.current is not None:
            from .pilot_occupancy_evidence_v3 import OccupancyV3
            if type(command.current)is not OccupancyV3 or command.target is not None or i.operation!='cancel':raise ValueError('Only current cancellation supported')
        if i.operation!=('reschedule' if command.target else 'cancel'):raise ValueError('Change target mismatch')
        try:
            with self.authority(command) as check:
                with self.connect() as conn, closing(conn.cursor()) as cur:
                    self._authorize(cur,command,check,'prepare')
                    cur.execute('SELECT operation_id FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s',
                                (i.clinic_id,i.operation_id))
                    if cur.fetchone() is not None:
                        return CancelProgress('reconciliation_required',False)
                    claim=(stage_cancel_rescheduled_claim_v3_in_transaction if command.current is not None else stage_first_cancel_claim_v3_in_transaction)
                    claim(cur,origin=command.origin,intent=i,
                        confirmation_reference=command.confirmation_reference,
                        confirmation_digest=command.confirmation_digest,enabled=True,**({'current':command.current} if command.current is not None else {'target':command.target} if command.target else {}))
                    if self.stage_claim_notice is not None:self.stage_claim_notice(cur,command)
                # The connection context MUST have acknowledged the claim COMMIT.
                def guard(intent):
                    if intent!=i:return False
                    with self.connect() as conn, closing(conn.cursor()) as cur:
                        self._authorize(cur,command,check,'prewrite')
                        cur.execute('SELECT state,fingerprint,confirmation_reference,confirmation_digest '
                            'FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s FOR UPDATE',
                            (i.clinic_id,i.operation_id))
                        if cur.fetchone()!=('claimed',i.fingerprint,command.confirmation_reference,command.confirmation_digest):
                            return False
                        # The authority must additionally verify the full locked
                        # booking/source snapshot and current worker permission.
                    return True
                candidate=self.candidate_factory(command,guard)
                if type(candidate) is not CalendarWriteCandidate or candidate.prewrite_check is not guard:
                    raise ValueError()
                outcome=candidate.attempt(i)
                if (type(outcome) is not WriteOutcome or outcome.state!='applied'
                        or outcome.reason!=('response_matched' if command.target else 'delete_acknowledged') or outcome.event_id!=i.event_id
                        or (outcome.etag is None if command.target else outcome.etag is not None)):
                    return CancelProgress('reconciliation_required',False)
                with self.connect() as conn, closing(conn.cursor()) as cur:
                    self._authorize(cur,command,check,'finalize')
                    finalize=(stage_cancel_rescheduled_v3_in_transaction if command.current is not None else stage_first_cancel_v3_in_transaction)
                    finalize(cur,origin=command.origin,
                        operation_id=i.operation_id,intent_fingerprint=i.fingerprint,
                        expected_etag=i.expected_etag,confirmation_reference=command.confirmation_reference,
                        confirmation_digest=command.confirmation_digest,outcome=outcome,enabled=True,**({'current':command.current} if command.current is not None else {'target':command.target} if command.target else {}))
                    # Host callback stages the existing outbox on this SAME cursor,
                    # never sends. It must reject duplicates and bind recipient/consent.
                    if self.stage_notice(cur,command) is not True:raise ValueError()
                return CancelProgress('applied',True,True)
        except Exception:
            # Includes lost ACK after either COMMIT and exceptions after a provider mutation.
            # Do not assert rollback, failure-to-delete or permission to retry.
            return CancelProgress('reconciliation_required',False)
