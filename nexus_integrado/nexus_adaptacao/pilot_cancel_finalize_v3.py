"""Default-off, cursor-only bounded change finalization on existing tables.
The first reschedule may subsequently be cancelled without rewriting CREATE.

Legacy cancellation entrypoint names are preserved; explicit target selects the
first reschedule. Both operations share the same claim, CAS and transaction path.

The authenticated host must verify patient confirmation, current policy and the
actual provider result. DTOs do not establish authority. Finalization requires a pre-existing
claimed v3 change; the separate claim stage below creates it. All writers must share the lock.
Caller rolls back the ENTIRE transaction on any exception and observes COMMIT
before releasing any response. No connection, commit, provider or outbox here.
"""
from dataclasses import dataclass
import re
from . import google_create_origin_release as origin_hook
from .calendar_write_candidate import WriteOutcome
from .pilot_occupancy_evidence_v3 import OccupancyV3, fingerprint, overlaps


class CancelFinalizationRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class StagedCancellation:
    operation_id: str
    booking_revision: int
    # Provisional, not durable, delivered or authorized.


def _cas(cur,table,key,identity,columns,observed,changes,returning,expected):
    cur.execute('UPDATE morpheus_changes_v1.'+table+' SET '+
        ','.join(k+'=%s' for k in changes)+' WHERE clinic=%s AND '+key+'=%s AND ROW('+
        ','.join(columns)+') IS NOT DISTINCT FROM ROW('+','.join('%s' for _ in observed)+
        ') RETURNING '+returning,(*changes.values(),*identity,*observed))
    origin_hook._same_values(cur.fetchone(),(expected,))


def _target_values(target):
    return (target.start,target.end,target.service,target.before,target.after,
            target.policy_revision,target.buffer_digest())


def _target_check(origin,target):
    if target is None:return
    if type(target) is not OccupancyV3:raise ValueError()
    # First slice: same resource/service/buffer policy, only interval changes.
    if (target.clinic,target.professional,target.calendar,target.unit,target.booking,
        target.service,target.policy_revision,target.before,target.after)!=(
        origin.clinic_id,origin.professional_id,origin.calendar_id,origin.unit_id,
        origin.booking_id,origin.service_id,origin.buffer_policy_revision,
        origin.buffer_before_seconds,origin.buffer_after_seconds):raise ValueError()
    source=OccupancyV3(target.clinic,target.professional,target.calendar,target.unit,
        target.service,target.booking,target.policy_revision,origin.starts_at,origin.ends_at,
        target.before,target.after)
    if overlaps(source,target):raise ValueError()


def stage_first_cancel_v3_in_transaction(cur,*,origin,operation_id,intent_fingerprint,
        expected_etag,confirmation_reference,confirmation_digest,outcome,enabled=False,target=None):
    """Stage operation, inactive booking, event and CREATE release atomically.

    The host is responsible for authenticating every supplied binding. A known
    DELETE acknowledgement or matching PATCH response is required. An uncertain
    response is never finalization evidence.
    On lost outer COMMIT ACK, reconcile persisted state, do not repeat DELETE.
    """
    try:
        if enabled is not True:raise ValueError()
        if type(origin) is not origin_hook.CreateOriginClaimReferenceV1 or origin.occupancy_version!=3 or type(origin.occupancy_version) is not int:raise ValueError()
        for value in (operation_id,confirmation_reference):
            if not origin_hook._label(value):raise ValueError()
        origin_hook._digest(intent_fingerprint);origin_hook._digest(confirmation_digest)
        if type(expected_etag) is not str or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',expected_etag) is None:raise ValueError()
        _target_check(origin,target)
        operation='cancel' if target is None else 'reschedule'
        if type(outcome) is not WriteOutcome or outcome.state!='applied' or outcome.event_id!=origin.event_id:raise ValueError()
        if target is None:
            if outcome.reason!='delete_acknowledged' or outcome.etag is not None:raise ValueError()
        elif (outcome.reason!='response_matched' or type(outcome.etag) is not str
              or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',outcome.etag) is None):raise ValueError()
        ev=OccupancyV3(origin.clinic_id,origin.professional_id,origin.calendar_id,origin.unit_id,
            origin.service_id,origin.booking_id,origin.buffer_policy_revision,origin.starts_at,
            origin.ends_at,origin.buffer_before_seconds,origin.buffer_after_seconds)
        if (ev.buffer_digest()!=origin.buffer_policy_digest or ev.occupancy_digest()!=origin.occupancy_digest):raise ValueError()
        fp=fingerprint(operation,ev,target,confirmation_digest)
        if cur.connection.autocommit is not False:raise ValueError()
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise ValueError()
        cur.execute(origin_hook.SHARED_OCCUPANCY_LOCK_SQL,
            (origin_hook.occupancy_lock_key(origin.clinic_id,origin.professional_id),))
        book,book_raw=origin_hook._read(cur,'SELECT '+','.join(origin_hook._BOOK_COLUMNS)+
            ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
            (origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS)
        op_columns=(*origin_hook._OP_COLUMNS,'fingerprint')
        op,op_raw=origin_hook._read(cur,'SELECT '+','.join(op_columns)+
            ' FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s FOR UPDATE',
            (origin.clinic_id,operation_id),op_columns)
        expected_book=dict(calendar=origin.calendar_id,professional=origin.professional_id,
            unit=origin.unit_id,event=origin.event_id,etag=expected_etag,active=True,
            pending=operation_id,revision=0,occupancy_version=3,
            occupancy_digest=ev.occupancy_digest(),origin_claim_reference=origin_hook._canonical(origin),
            **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                'buffer_policy_revision','buffer_policy_digest'),origin_hook._source_values(origin))))
        for k,v in expected_book.items():origin_hook._same_values((book[k],),(v,))
        expected_op=dict(booking=origin.booking_id,calendar=origin.calendar_id,
            professional=origin.professional_id,unit=origin.unit_id,operation=operation,
            occupancy_version=3,source_booking_revision=0,source_occupancy_digest=ev.occupancy_digest(),
            occupancy_fingerprint=fp,confirmation_reference=confirmation_reference,
            confirmation_digest=confirmation_digest,fingerprint=intent_fingerprint,
            starts=target.start if target else origin.starts_at,ends=target.end if target else origin.ends_at,
            target_occupancy_digest=target.occupancy_digest() if target else None,
            **dict(zip(origin_hook._SOURCE,origin_hook._source_values(origin))))
        if op['state'] not in ('claimed','unknown'):raise ValueError()
        for k,v in expected_op.items():origin_hook._same_values((op[k],),(v,))
        if target is None:
            if any(op[k] is not None for k in origin_hook._TARGET[2:]):raise ValueError()
        else:
            origin_hook._same_values(tuple(op[k] for k in origin_hook._TARGET),_target_values(target))
        _cas(cur,'operations','operation_id',(origin.clinic_id,operation_id),op_columns,op_raw,
             {'state':'applied'},'state','applied')
        changes={'active':target is not None,'pending':None,'revision':1}
        if target:
            changes.update(dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                'buffer_policy_revision','buffer_policy_digest'),_target_values(target))))
            changes.update(etag=outcome.etag,occupancy_digest=target.occupancy_digest())
        _cas(cur,'bookings','booking',(origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS,book_raw,
             changes,'revision',1)
        cur.execute('INSERT INTO morpheus_changes_v1.applied_events '
            '(clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,'
            'source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING revision',
            (origin.clinic_id,operation_id,origin.booking_id,1,origin.event_id,outcome.etag,0,ev.occupancy_digest(),target.occupancy_digest() if target else None,fp))
        origin_hook._same_values(cur.fetchone(),(1,))
        release=origin_hook.CreateOriginReleaseV1(operation_id,0,1,ev.occupancy_digest(),
            target.occupancy_digest() if target else None,fp,origin.event_id,outcome.etag,'rescheduled' if target else 'cancelled')
        release_hook=(origin_hook.release_first_rescheduled_origin_v3_in_transaction if target
                      else origin_hook.release_first_cancelled_origin_v3_in_transaction)
        result=release_hook(cur,origin=origin,release=release,enabled=True)
        if result.changed is not True:raise ValueError()
        return StagedCancellation(operation_id,1)
    except Exception:
        raise CancelFinalizationRejected('Cancellation finalization unavailable; roll back transaction') from None


@dataclass(frozen=True)
class StagedCancellationClaim:
    operation_id: str
    # Not durable and not permission to call the provider until caller COMMIT.


def stage_first_cancel_claim_v3_in_transaction(cur,*,origin,intent,
        confirmation_reference,confirmation_digest,enabled=False,target=None):
    """Persist a first cancellation claim on existing booking/operation tables.

    Only a trusted authenticated producer may call this. It must verify explicit
    patient confirmation and current policy independently of the supplied DTOs.
    Caller observes COMMIT before Google; a lost ACK requires recovery, not retry.
    No reservation is released and no message is queued by this function.
    """
    try:
        from dataclasses import replace
        from .calendar_write_candidate import WriteIntent
        from . import google_shared_occupancy_projection as projection
        if enabled is not True or type(intent) is not WriteIntent:raise ValueError()
        if type(origin) is not origin_hook.CreateOriginClaimReferenceV1 or type(origin.occupancy_version) is not int or origin.occupancy_version!=3:raise ValueError()
        origin_hook._validate_origin(replace(origin,occupancy_version=2))
        _target_check(origin,target)
        operation='reschedule' if target else 'cancel'
        if (intent.operation!=operation or intent.event_id!=origin.event_id
                or (intent.clinic_id,intent.booking_id,intent.calendar_id,intent.professional_id,
                    intent.unit_id,intent.start,intent.end)!=(origin.clinic_id,origin.booking_id,
                    origin.calendar_id,origin.professional_id,origin.unit_id,
                    target.start if target else origin.starts_at,target.end if target else origin.ends_at)):
            raise ValueError()
        if not origin_hook._label(intent.operation_id) or not origin_hook._label(confirmation_reference):raise ValueError()
        origin_hook._digest(confirmation_digest)
        if type(intent.expected_etag) is not str or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',intent.expected_etag) is None:raise ValueError()
        ev=OccupancyV3(origin.clinic_id,origin.professional_id,origin.calendar_id,origin.unit_id,
            origin.service_id,origin.booking_id,origin.buffer_policy_revision,origin.starts_at,
            origin.ends_at,origin.buffer_before_seconds,origin.buffer_after_seconds)
        if ev.buffer_digest()!=origin.buffer_policy_digest or ev.occupancy_digest()!=origin.occupancy_digest:raise ValueError()
        if cur.connection.autocommit is not False:raise ValueError()
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise ValueError()
        cur.execute(origin_hook.SHARED_OCCUPANCY_LOCK_SQL,
            (origin_hook.occupancy_lock_key(origin.clinic_id,origin.professional_id),))
        # Reject unsupported xid epochs BEFORE claiming or invoking provider.
        # Finalization independently rechecks; a boundary crossing fails closed.
        row,_=origin_hook._read(cur,'SELECT '+','.join(origin_hook._ORIGIN_COLUMNS)+
            ' FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s'
            " AND pg_current_xact_id() < '4294967296'::xid8 FOR UPDATE",
            (origin.clinic_id,origin.booking_id),origin_hook._ORIGIN_COLUMNS)
        origin_hook._same_values((row['occupancy_version'],row['state'],row['occupancy_state']), (3,'applied','held'))
        legacy=dict(row,booking_id=origin.booking_id,occupancy_version=2)
        data,sha=projection._create(legacy,origin.clinic_id)
        projection._matches_origin(legacy,data,sha,replace(origin,occupancy_version=2))
        book,raw=origin_hook._read(cur,'SELECT '+','.join(origin_hook._BOOK_COLUMNS)+
            ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
            (origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS)
        expected=dict(calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
            event=origin.event_id,etag=intent.expected_etag,active=True,pending=None,revision=0,
            occupancy_version=3,occupancy_digest=ev.occupancy_digest(),origin_claim_reference=origin_hook._canonical(origin),
            **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                'buffer_policy_revision','buffer_policy_digest'),origin_hook._source_values(origin))))
        for k,v in expected.items():origin_hook._same_values((book[k],),(v,))
        # Reject any pre-existing operation identity; never reopen/rewrite it.
        cur.execute('SELECT operation_id FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s',
            (origin.clinic_id,intent.operation_id))
        if cur.fetchone() is not None:raise ValueError()
        values=dict(clinic=origin.clinic_id,operation_id=intent.operation_id,booking=origin.booking_id,
            calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
            operation=operation,state='claimed',occupancy_version=3,source_booking_revision=0,
            source_occupancy_digest=ev.occupancy_digest(),occupancy_fingerprint=fingerprint(operation,ev,target,confirmation_digest),
            confirmation_reference=confirmation_reference,confirmation_digest=confirmation_digest,
            fingerprint=intent.fingerprint,starts=target.start if target else origin.starts_at,ends=target.end if target else origin.ends_at,
            target_occupancy_digest=target.occupancy_digest() if target else None,**dict(zip(origin_hook._SOURCE,origin_hook._source_values(origin))))
        values.update({k:None for k in origin_hook._TARGET[2:]})
        if target:
            from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,candidate_conflicts
            holds=read_occupancy_v3_in_transaction(cur,clinic_id=origin.clinic_id,professional_id=origin.professional_id,enabled=True)
            if candidate_conflicts(target,holds):raise ValueError()
            values.update(dict(zip(origin_hook._TARGET,_target_values(target))))
        cur.execute('INSERT INTO morpheus_changes_v1.operations ('+','.join(values)+') VALUES ('+
            ','.join('%s' for _ in values)+') RETURNING operation_id',tuple(values.values()))
        origin_hook._same_values(cur.fetchone(),(intent.operation_id,))
        _cas(cur,'bookings','booking',(origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS,
             raw,{'pending':intent.operation_id},'pending',intent.operation_id)
        return StagedCancellationClaim(intent.operation_id)
    except Exception:
        raise CancelFinalizationRejected('Cancellation claim unavailable; roll back transaction') from None


def _current_rescheduled(cur,origin,current,*,pending,revision=1,etag=None):
    """Verify immutable CREATE + complete first-PATCH lineage and current hold."""
    from dataclasses import replace
    from . import google_shared_occupancy_projection as projection
    from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
    if type(current)is not OccupancyV3 or type(origin)is not origin_hook.CreateOriginClaimReferenceV1 or type(origin.occupancy_version)is not int or origin.occupancy_version!=3:raise ValueError()
    origin_hook._validate_origin(replace(origin,occupancy_version=2))
    if (current.clinic,current.professional,current.calendar,current.unit,current.service,
        current.booking,current.policy_revision,current.before,current.after)!=(origin.clinic_id,
        origin.professional_id,origin.calendar_id,origin.unit_id,origin.service_id,origin.booking_id,
        origin.buffer_policy_revision,origin.buffer_before_seconds,origin.buffer_after_seconds):raise ValueError()
    if cur.connection.autocommit is not False:raise ValueError()
    cur.execute('SHOW transaction_isolation')
    if cur.fetchone()!=('read committed',):raise ValueError()
    cur.execute(origin_hook.SHARED_OCCUPANCY_LOCK_SQL,(origin_hook.occupancy_lock_key(origin.clinic_id,origin.professional_id),))
    row,_=origin_hook._read(cur,'SELECT '+','.join(origin_hook._ORIGIN_COLUMNS)+
        ' FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s FOR UPDATE',
        (origin.clinic_id,origin.booking_id),origin_hook._ORIGIN_COLUMNS)
    origin_hook._same_values((row['state'],row['occupancy_version'],row['occupancy_state'],row['occupancy_revision']),('applied',3,'superseded',2))
    legacy=dict(row,booking_id=origin.booking_id,occupancy_version=2)
    data,sha=projection._create(legacy,origin.clinic_id)
    projection._matches_origin(legacy,data,sha,replace(origin,occupancy_version=2))
    book,raw=origin_hook._read(cur,'SELECT '+','.join(origin_hook._BOOK_COLUMNS)+
        ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
        (origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS)
    expected=dict(calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
        event=origin.event_id,active=revision==1,pending=pending,revision=revision,occupancy_version=3,
        origin_claim_reference=origin_hook._canonical(origin),occupancy_digest=current.occupancy_digest(),
        **dict(zip(('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
                    'buffer_policy_revision','buffer_policy_digest'),_target_values(current))))
    if etag is not None:expected['etag']=etag
    for k,v in expected.items():origin_hook._same_values((book[k],),(v,))
    holds=read_occupancy_v3_in_transaction(cur,clinic_id=origin.clinic_id,professional_id=origin.professional_id,enabled=True)
    own=[h for h in holds if h.occupancy.booking==origin.booking_id]
    if revision==1:
        if len(own)!=1 or own[0].lane!='booking' or own[0].occupancy!=current:raise ValueError()
    elif own:raise ValueError()
    return book,raw


def stage_cancel_rescheduled_claim_v3_in_transaction(cur,*,origin,current,intent,
        confirmation_reference,confirmation_digest,enabled=False):
    """Only DELETE of verified first PATCH destination; never a second PATCH."""
    from .calendar_write_candidate import WriteIntent
    try:
        if enabled is not True or type(intent)is not WriteIntent or intent.operation!='cancel':raise ValueError()
        if (intent.clinic_id,intent.booking_id,intent.calendar_id,intent.professional_id,intent.unit_id,
            intent.start,intent.end,intent.event_id)!=(current.clinic,current.booking,current.calendar,
            current.professional,current.unit,current.start,current.end,origin.event_id):raise ValueError()
        if not origin_hook._label(intent.operation_id) or not origin_hook._label(confirmation_reference):raise ValueError()
        origin_hook._digest(confirmation_digest)
        if type(intent.expected_etag)is not str or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',intent.expected_etag)is None:raise ValueError()
        book,raw=_current_rescheduled(cur,origin,current,pending=None,etag=intent.expected_etag)
        cur.execute('SELECT operation_id FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s',(origin.clinic_id,intent.operation_id))
        if cur.fetchone()is not None:raise ValueError()
        values=dict(clinic=origin.clinic_id,operation_id=intent.operation_id,booking=origin.booking_id,
            calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
            operation='cancel',state='claimed',occupancy_version=3,source_booking_revision=1,
            source_occupancy_digest=current.occupancy_digest(),occupancy_fingerprint=fingerprint('cancel',current,None,confirmation_digest),
            confirmation_reference=confirmation_reference,confirmation_digest=confirmation_digest,
            fingerprint=intent.fingerprint,starts=current.start,ends=current.end,target_occupancy_digest=None,
            **dict(zip(origin_hook._SOURCE,_target_values(current))))
        values.update({k:None for k in origin_hook._TARGET[2:]})
        cur.execute('INSERT INTO morpheus_changes_v1.operations ('+','.join(values)+') VALUES ('+
            ','.join('%s'for _ in values)+') RETURNING operation_id',tuple(values.values()))
        origin_hook._same_values(cur.fetchone(),(intent.operation_id,))
        _cas(cur,'bookings','booking',(origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS,raw,
            {'pending':intent.operation_id},'pending',intent.operation_id)
        _current_rescheduled(cur,origin,current,pending=intent.operation_id,etag=intent.expected_etag)
        return StagedCancellationClaim(intent.operation_id)
    except Exception:
        raise CancelFinalizationRejected('Current cancellation claim unavailable; roll back transaction') from None


def stage_cancel_rescheduled_v3_in_transaction(cur,*,origin,current,operation_id,intent_fingerprint,
        expected_etag,confirmation_reference,confirmation_digest,outcome,enabled=False):
    """Atomically DELETE receipt1->2; NEVER rewrite original CREATE release."""
    try:
        if enabled is not True or type(outcome)is not WriteOutcome or (outcome.state,outcome.reason,outcome.event_id,outcome.etag)!=('applied','delete_acknowledged',origin.event_id,None):raise ValueError()
        for value in (operation_id,confirmation_reference):
            if not origin_hook._label(value):raise ValueError()
        origin_hook._digest(intent_fingerprint);origin_hook._digest(confirmation_digest)
        if type(expected_etag)is not str or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',expected_etag)is None:raise ValueError()
        book,raw=_current_rescheduled(cur,origin,current,pending=operation_id,etag=expected_etag)
        cols=(*origin_hook._OP_COLUMNS,'fingerprint')
        op,opraw=origin_hook._read(cur,'SELECT '+','.join(cols)+' FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s FOR UPDATE',(origin.clinic_id,operation_id),cols)
        fp=fingerprint('cancel',current,None,confirmation_digest)
        expected=dict(booking=origin.booking_id,calendar=origin.calendar_id,professional=origin.professional_id,
            unit=origin.unit_id,operation='cancel',occupancy_version=3,source_booking_revision=1,
            source_occupancy_digest=current.occupancy_digest(),occupancy_fingerprint=fp,
            confirmation_reference=confirmation_reference,confirmation_digest=confirmation_digest,
            fingerprint=intent_fingerprint,starts=current.start,ends=current.end,target_occupancy_digest=None,
            **dict(zip(origin_hook._SOURCE,_target_values(current))))
        if op['state']not in ('claimed','unknown'):raise ValueError()
        for k,v in expected.items():origin_hook._same_values((op[k],),(v,))
        if any(op[k]is not None for k in origin_hook._TARGET[2:]):raise ValueError()
        _cas(cur,'operations','operation_id',(origin.clinic_id,operation_id),cols,opraw,{'state':'applied'},'state','applied')
        _cas(cur,'bookings','booking',(origin.clinic_id,origin.booking_id),origin_hook._BOOK_COLUMNS,raw,
            {'active':False,'pending':None,'revision':2},'revision',2)
        cur.execute('INSERT INTO morpheus_changes_v1.applied_events '
            '(clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,'
            'source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) '
            'VALUES (%s,%s,%s,2,%s,NULL,1,%s,NULL,%s) RETURNING revision',
            (origin.clinic_id,operation_id,origin.booking_id,origin.event_id,current.occupancy_digest(),fp))
        origin_hook._same_values(cur.fetchone(),(2,))
        _current_rescheduled(cur,origin,current,pending=None,revision=2,etag=expected_etag)
        return StagedCancellation(operation_id,2)
    except Exception:
        raise CancelFinalizationRejected('Current cancellation finalization unavailable; roll back transaction') from None
