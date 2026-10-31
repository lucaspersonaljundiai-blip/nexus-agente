"""Unwired cursor-only CREATE origin handoff, not a producer or authorization API.

Requires a caller-owned non-autocommit READ COMMITTED transaction in the SAME
PostgreSQL authority as ChangeStore. Caller authenticates current authority and
rolls back on ANY raised error. This hook never connects/commits/rolls back/closes,
retries, calls a provider, or claims durability. Missing future Morpheus columns
fail closed. Existing CREATE owner/projection are NOT rewired by this module.

Digests are strict opaque integrity links, NOT consent/authentication. Only the
existing canonical confirmation SHA256 is recomputed. Shared occupancy digest
producer/canonical golden vectors remain pending: compare all protected raw
source/target fields instead of inventing a shared digest or equating CREATE and
booking digests. Terminal receipts bind the immutable FIRST applied event; they
are not a claim about current booking occupancy after later changes.
"""
from dataclasses import dataclass,asdict,replace
from datetime import datetime,timezone
import hashlib
import json
import re
from zoneinfo import ZoneInfo
from .google_confirmed_create_owner_pg import _instant,_label
from .google_oauth_pg_storage import _unique_object
from .google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL


class OriginReleaseRejected(RuntimeError):pass


@dataclass(frozen=True,repr=False)
class CreateOriginClaimReferenceV1:
    clinic_id:str
    booking_id:str
    confirmation_ref:str
    confirmation_sha256:str
    execution_id:str
    execution_fence:int
    occupancy_revision:int
    calendar_id:str
    professional_id:str
    unit_id:str
    service_id:str
    event_id:str
    starts_at:datetime
    ends_at:datetime
    buffer_before_seconds:int
    buffer_after_seconds:int
    buffer_policy_revision:str
    buffer_policy_digest:str
    occupancy_digest:str
    reference_version:int=1
    occupancy_version:int=2


@dataclass(frozen=True,repr=False)
class CreateOriginReleaseV1:
    operation_id:str
    source_booking_revision:int
    result_booking_revision:int
    source_occupancy_digest:str
    result_occupancy_digest:str|None
    occupancy_fingerprint:str
    event_id:str
    resulting_etag:str|None
    outcome:str


@dataclass(frozen=True)
class OriginReleaseResult:
    changed:bool
    occupancy_revision:int
    # No durable/authorized boolean: only the caller can observe COMMIT ACK.


def _digest(value):
    if type(value) is not str or re.fullmatch('[0-9a-f]{64}',value) is None:raise ValueError()


def _number(value,low=0,high=9223372036854775807):
    if type(value) is not int or not low<=value<=high:raise ValueError()


def _interval(start,end):
    _instant(start);_instant(end)
    if not 0<(end.astimezone(timezone.utc)-start.astimezone(timezone.utc)).total_seconds()<=86400:raise ValueError()


def _canonical(value):
    data=asdict(value)
    return json.dumps({k:_instant(v) if type(v) is datetime else v for k,v in data.items()},
        sort_keys=True,separators=(',',':'),ensure_ascii=True)


def canonical_origin_reference(origin):
    """Exact local link serialization, not shared occupancy hash or authority."""
    _validate_origin(origin)
    return _canonical(origin)


def _validate_origin(origin):
    if type(origin) is not CreateOriginClaimReferenceV1:raise ValueError()
    for key in ('clinic_id','booking_id','confirmation_ref','execution_id','calendar_id',
                'professional_id','unit_id','service_id','event_id','buffer_policy_revision'):
        if not _label(getattr(origin,key)):raise ValueError()
    for value in (origin.confirmation_sha256,origin.buffer_policy_digest,origin.occupancy_digest):_digest(value)
    _number(origin.reference_version,1,1);_number(origin.occupancy_version,2,2)
    _number(origin.execution_fence,1);_number(origin.occupancy_revision,1,9223372036854775806)
    _interval(origin.starts_at,origin.ends_at)
    _number(origin.buffer_before_seconds,0,86400);_number(origin.buffer_after_seconds,0,86400)


def _validate_release(origin,release):
    if type(release) is not CreateOriginReleaseV1 or not _label(release.operation_id):raise ValueError()
    _number(release.source_booking_revision);_number(release.result_booking_revision,1)
    if release.result_booking_revision!=release.source_booking_revision+1 or release.event_id!=origin.event_id:raise ValueError()
    _digest(release.source_occupancy_digest);_digest(release.occupancy_fingerprint)
    if release.outcome=='cancelled':
        if release.result_occupancy_digest is not None or release.resulting_etag is not None:raise ValueError()
    elif release.outcome=='rescheduled':
        _digest(release.result_occupancy_digest)
        if type(release.resulting_etag) is not str or re.fullmatch(r'"[\x21\x23-\x7e]{1,200}"',release.resulting_etag) is None:raise ValueError()
    else:raise ValueError()


_ORIGIN_COLUMNS=('schema_version','confirmation_json','confirmation_ref','professional_id',
    'starts_at','ends_at','buffer_before_seconds','buffer_after_seconds','execution_id',
    'execution_fence','policy_version','execution_expires_at','state','event_id','slot_key',
    'occupancy_version','occupancy_revision','occupancy_state','buffer_policy_revision',
    'buffer_policy_digest','occupancy_digest','occupancy_release_json')
_SOURCE=('source_starts','source_ends','source_service_id','source_buffer_before_seconds',
    'source_buffer_after_seconds','source_buffer_policy_revision','source_buffer_policy_digest')
_TARGET=('starts','ends','target_service_id','target_buffer_before_seconds','target_buffer_after_seconds',
    'target_buffer_policy_revision','target_buffer_policy_digest')
_OP_COLUMNS=('booking','calendar','professional','unit','operation','state','occupancy_version',
    'source_booking_revision','source_occupancy_digest','occupancy_fingerprint',
    'confirmation_reference','confirmation_digest',*_SOURCE,*_TARGET,'target_occupancy_digest')
_EVENT_COLUMNS=('booking','revision','event','resulting_etag','source_booking_revision',
    'source_occupancy_digest','result_occupancy_digest','occupancy_fingerprint')
_BOOK_COLUMNS=('calendar','professional','unit','event','starts','ends','etag','active','pending',
    'revision','occupancy_version','service_id','buffer_before_seconds','buffer_after_seconds',
    'buffer_policy_revision','buffer_policy_digest','occupancy_digest','origin_claim_reference')


def _read(cursor,sql,params,columns):
    cursor.execute(sql,params);row=cursor.fetchone()
    if type(row) not in (tuple,list) or len(row)!=len(columns):raise ValueError()
    return dict(zip(columns,row)),tuple(row)


def _source_values(origin):
    return (origin.starts_at,origin.ends_at,origin.service_id,origin.buffer_before_seconds,
        origin.buffer_after_seconds,origin.buffer_policy_revision,origin.buffer_policy_digest)


def _same_values(actual,expected):
    # bool is not an integer-second buffer/revision, even though Python equates them.
    for a,b in zip(actual,expected,strict=True):
        if type(a) is not type(b) or a!=b:raise ValueError()


def release_create_origin_hold_in_transaction(cursor,*,origin,release):
    return _release_origin(cursor,origin=origin,release=release,version=2)


def release_first_cancelled_origin_v3_in_transaction(cursor,*,origin,release,enabled=False):
    """Default-off first-cancellation hook; caller owns auth, transaction and ACK.

    Does not cancel Google or establish permission. Call only after the same
    transaction staged the applied operation, inactive booking and linked event.
    Any error requires full rollback. No commit/retry/outbox is performed here.
    """
    if enabled is not True or release.outcome!='cancelled':
        raise OriginReleaseRejected('CREATE origin release unavailable; roll back transaction')
    return _release_origin(cursor,origin=origin,release=release,version=3)


def release_first_rescheduled_origin_v3_in_transaction(cursor,*,origin,release,enabled=False):
    """Default-off first reschedule release, same transaction and lineage checks."""
    if enabled is not True or release.outcome!='rescheduled':
        raise OriginReleaseRejected('CREATE origin release unavailable; roll back transaction')
    return _release_origin(cursor,origin=origin,release=release,version=3)


def _release_origin(cursor,*,origin,release,version):
    """Raise on mismatch; caller MUST roll back all finalization work on error.

    Caller MUST acquire the same resource advisory lock BEFORE any booking or
    operation row locks/CAS. Call after its booking CAS + applied-event insert,
    before COMMIT. This hook reacquires that lock defensively/reentrantly; it
    cannot repair an inverted row-lock/resource-lock order (deadlock risk).
    Exact replay returns changed=False after historical evidence verification;
    it deliberately does not read today's booking. No automatic release for an
    unknown provider result. Lost final COMMIT ACK requires correlated read-only
    reconciliation, not an assumption that the source physically stayed held.
    """
    try:
        evidence=None
        if version==3:
            if type(origin) is not CreateOriginClaimReferenceV1 or type(origin.occupancy_version) is not int or origin.occupancy_version!=3:raise ValueError()
            # Reuse v2 structural validation only, never rewrite stored versions.
            _validate_origin(replace(origin,occupancy_version=2))
            from .pilot_occupancy_evidence_v3 import OccupancyV3,fingerprint
            evidence=OccupancyV3(origin.clinic_id,origin.professional_id,origin.calendar_id,
                origin.unit_id,origin.service_id,origin.booking_id,origin.buffer_policy_revision,
                origin.starts_at,origin.ends_at,origin.buffer_before_seconds,origin.buffer_after_seconds)
            if (origin.buffer_policy_digest!=evidence.buffer_digest()
                    or origin.occupancy_digest!=evidence.occupancy_digest()):raise ValueError()
        else:
            _validate_origin(origin)
        _validate_release(origin,release)
        if version==3:
            _same_values((release.source_booking_revision,release.result_booking_revision,
                release.source_occupancy_digest),(0,1,evidence.occupancy_digest()))
        if cursor.connection.autocommit is not False:raise ValueError()
        cursor.execute('SHOW transaction_isolation')
        if cursor.fetchone()!=('read committed',):raise ValueError()
        cursor.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(origin.clinic_id,origin.professional_id),))
        # Separate post-lock statements are essential under READ COMMITTED.
        row,raw=_read(cursor,'SELECT '+','.join(_ORIGIN_COLUMNS)+
            ' FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s FOR UPDATE',
            (origin.clinic_id,origin.booking_id),_ORIGIN_COLUMNS)
        if type(row['schema_version']) is not int or row['schema_version']!=2:raise ValueError()
        if row['state']!='applied' or not _label(row['policy_version']):raise ValueError()
        _instant(row['execution_expires_at']) # historical expiry is NOT renewed authority
        for key in ('confirmation_ref','professional_id','starts_at','ends_at','buffer_before_seconds',
                    'buffer_after_seconds','execution_id','execution_fence','event_id',
                    'occupancy_version','buffer_policy_revision','buffer_policy_digest','occupancy_digest'):
            _same_values((row[key],),(getattr(origin,key),))
        canonical=row['confirmation_json']
        if type(canonical) is not str or not 1<=len(canonical.encode())<=16384:raise ValueError()
        if hashlib.sha256(canonical.encode()).hexdigest()!=origin.confirmation_sha256:raise ValueError()
        command=json.loads(canonical,object_pairs_hook=_unique_object)
        labels=('operator_id','patient_ref','google_account','service_id','slot_id','time_zone',
            'schedule_version','confirmation_ref','idempotency_key','clinic_id','calendar_id',
            'professional_id','unit_id','booking_id','operation_id','operation')
        if (type(command) is not dict or set(command)!=set(labels)|{'start','end','expected_etag','schema_version'}
                or any(not _label(command[k]) for k in labels)
                or type(command['schema_version']) is not int or command['schema_version']!=2
                or command['operation']!='create' or command['expected_etag'] is not None
                or json.dumps(command,sort_keys=True,separators=(',',':'),ensure_ascii=True)!=canonical):raise ValueError()
        ZoneInfo(command['time_zone'])
        for key in ('clinic_id','booking_id','calendar_id','professional_id','unit_id','service_id','confirmation_ref'):
            if command[key]!=getattr(origin,key):raise ValueError()
        if (command['start']!=_instant(origin.starts_at) or command['end']!=_instant(origin.ends_at)
                or row['slot_key']!=command['idempotency_key']):raise ValueError()
        op,_=_read(cursor,'SELECT '+','.join(_OP_COLUMNS)+
            ' FROM morpheus_changes_v1.operations WHERE clinic=%s AND operation_id=%s FOR UPDATE',
            (origin.clinic_id,release.operation_id),_OP_COLUMNS)
        expected=(origin.booking_id,origin.calendar_id,origin.professional_id,origin.unit_id,
            'cancel' if release.outcome=='cancelled' else 'reschedule','applied',version,
            release.source_booking_revision,release.source_occupancy_digest,release.occupancy_fingerprint)
        _same_values(tuple(op[k] for k in _OP_COLUMNS[:10]),expected)
        if not _label(op['confirmation_reference']):raise ValueError()
        _digest(op['confirmation_digest'])
        if version==3:
            target=None
            if release.outcome=='rescheduled':
                target=OccupancyV3(origin.clinic_id,origin.professional_id,origin.calendar_id,origin.unit_id,
                    op['target_service_id'],origin.booking_id,op['target_buffer_policy_revision'],
                    op['starts'],op['ends'],op['target_buffer_before_seconds'],op['target_buffer_after_seconds'])
                if target.buffer_digest()!=op['target_buffer_policy_digest'] or target.occupancy_digest()!=release.result_occupancy_digest:raise ValueError()
            if fingerprint('reschedule' if target else 'cancel',evidence,target,op['confirmation_digest'])!=release.occupancy_fingerprint:raise ValueError()
        _same_values(tuple(op[k] for k in _SOURCE),_source_values(origin))
        if op['target_occupancy_digest']!=release.result_occupancy_digest:raise ValueError()
        if release.outcome=='cancelled':
            if any(op[k] is not None for k in _TARGET[2:]):raise ValueError()
            _same_values((op['starts'],op['ends']),(origin.starts_at,origin.ends_at))
        else:
            _interval(op['starts'],op['ends'])
            for key in ('target_service_id','target_buffer_policy_revision'):
                if not _label(op[key]):raise ValueError()
            for key in ('target_buffer_before_seconds','target_buffer_after_seconds'):_number(op[key],0,86400)
            _digest(op['target_buffer_policy_digest'])
        # First v3 finalization inserts this receipt on this SAME transaction,
        # immediately before this hook. Its uncommitted tuple cannot be changed
        # by another session. Prove that in PostgreSQL instead of requesting
        # UPDATE privilege on immutable receipt evidence just to take FOR SHARE.
        # A receipt from an earlier transaction (including a different subxid)
        # fails closed. Raw xmin can survive freezing, so deny epoch>0 rather
        # than mistaking a wrapped old 32-bit xid for this transaction. This
        # intentionally does not support clusters past their first xid wrap.
        # Historical replay and v2 keep their original row lock.
        receipt_guard=(" AND pg_current_xact_id() < '4294967296'::xid8"
                       ' AND xmin=pg_current_xact_id()::xid'
                       if version==3 and row['occupancy_state']=='held' else ' FOR SHARE')
        event,_=_read(cursor,'SELECT '+','.join(_EVENT_COLUMNS)+
            ' FROM morpheus_changes_v1.applied_events WHERE clinic=%s AND operation_id=%s'+receipt_guard,
            (origin.clinic_id,release.operation_id),_EVENT_COLUMNS)
        _same_values(tuple(event.values()),(origin.booking_id,release.result_booking_revision,origin.event_id,
            release.resulting_etag,release.source_booking_revision,release.source_occupancy_digest,
            release.result_occupancy_digest,release.occupancy_fingerprint))
        receipt=_canonical(release);terminal='cancelled' if release.outcome=='cancelled' else 'superseded'
        if row['occupancy_state'] in ('superseded','cancelled'):
            _same_values((row['occupancy_state'],row['occupancy_revision'],row['occupancy_release_json']),
                (terminal,origin.occupancy_revision+1,receipt))
            return OriginReleaseResult(False,origin.occupancy_revision+1)
        _same_values((row['occupancy_state'],row['occupancy_revision'],row['occupancy_release_json']),
            ('held',origin.occupancy_revision,None))
        booking,_=_read(cursor,'SELECT '+','.join(_BOOK_COLUMNS)+
            ' FROM morpheus_changes_v1.bookings WHERE clinic=%s AND booking=%s FOR UPDATE',
            (origin.clinic_id,origin.booking_id),_BOOK_COLUMNS)
        for key,value in dict(calendar=origin.calendar_id,professional=origin.professional_id,unit=origin.unit_id,
                event=origin.event_id,active=release.outcome=='rescheduled',pending=None,
                revision=release.result_booking_revision,occupancy_version=version,
                origin_claim_reference=_canonical(origin)).items():
            _same_values((booking[key],),(value,))
        fields=('starts','ends','service_id','buffer_before_seconds','buffer_after_seconds',
            'buffer_policy_revision','buffer_policy_digest')
        expected=_source_values(origin) if release.outcome=='cancelled' else tuple(op[k] for k in _TARGET)
        _same_values(tuple(booking[k] for k in fields),expected)
        if release.outcome=='rescheduled':
            _same_values((booking['etag'],booking['occupancy_digest']),
                (release.resulting_etag,release.result_occupancy_digest))
        elif booking['occupancy_digest']!=release.source_occupancy_digest:raise ValueError()
        # Exact complete observed-row CAS. No mutation of original CREATE audit.
        cursor.execute('UPDATE trinity_test_booking_claim SET occupancy_state=%s,'
            'occupancy_revision=occupancy_revision+1,occupancy_release_json=%s,updated_at=CLOCK_TIMESTAMP() '
            'WHERE clinic_id=%s AND booking_id=%s AND ROW('+','.join(_ORIGIN_COLUMNS)+') '
            'IS NOT DISTINCT FROM ROW('+','.join(['%s']*len(raw))+') RETURNING occupancy_revision',
            (terminal,receipt,origin.clinic_id,origin.booking_id,*raw))
        if cursor.fetchone()!=(origin.occupancy_revision+1,):raise ValueError()
        return OriginReleaseResult(True,origin.occupancy_revision+1)
    except Exception:
        raise OriginReleaseRejected('CREATE origin release unavailable; roll back transaction') from None
