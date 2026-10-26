"""Default-off, cursor-only CREATE occupancy projection; no authority or ledger.

Four existing sources, same PostgreSQL authority, READ COMMITTED and the common
clinic/professional lock. ALL writers must participate before any row locks or
occupancy mutation; this unwired reader cannot make a partial rollout safe.
No connection/commit/rollback/provider, release hook, digest minting or exclusion
by booking ID. Missing/legacy/corrupt evidence or bounded-read overflow rejects
all results. Conflicted/rejected destinations remain conservatively occupied:
state alone does not prove there was no earlier ambiguous provider mutation.

Terminal CREATE rows are omitted ONLY after validating their immutable first
handoff receipt and a contiguous raw-field/digest chain to the current booking.
Only initial booking revision zero is supported (the existing ChangeStore
initial revision). Imported/nonzero baselines have no persisted anchor contract
here and fail closed; a receipt alone cannot invent missing initial history.
Cancelled chains cannot reactivate. No TTL releases. Shared digest canonical
producers/golden vectors and real PostgreSQL concurrency remain external gates.
"""
from dataclasses import dataclass,fields
from datetime import datetime,timedelta,timezone
import hashlib
import json
from zoneinfo import ZoneInfo
from . import google_create_origin_release as v
from .google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL


class OccupancyProjectionRejected(RuntimeError):pass


@dataclass(frozen=True,repr=False)
class OccupancyHold:
    lane:str
    clinic_id:str
    professional_id:str
    booking_id:str
    evidence_id:str
    starts_at:datetime
    ends_at:datetime
    buffer_before_seconds:int
    buffer_after_seconds:int
    @property
    def occupied_start(self):return self.starts_at-timedelta(seconds=self.buffer_before_seconds)
    @property
    def occupied_end(self):return self.ends_at+timedelta(seconds=self.buffer_after_seconds)


_CREATE=('booking_id',*v._ORIGIN_COLUMNS)
_BOOK=('booking',*v._BOOK_COLUMNS)
_OP=('operation_id',*v._OP_COLUMNS)
_EVENT=('operation_id',*v._EVENT_COLUMNS)


def _rows(cursor,sql,params,columns,limit):
    cursor.execute(sql+' LIMIT %s',(*params,limit+1))
    values=cursor.fetchmany(limit+1)
    if type(values) not in (list,tuple) or len(values)>limit:raise ValueError()
    result=[]
    for row in values:
        if type(row) not in (list,tuple) or len(row)!=len(columns):raise ValueError()
        result.append(dict(zip(columns,row)))
    return result


def _unique(rows,key):
    result={}
    for row in rows:
        value=row[key]
        if not v._label(value) or value in result:raise ValueError()
        result[value]=row
    return result


def _decode(cls,raw):
    if type(raw) is not str or not 1<=len(raw.encode())<=16384:raise ValueError()
    data=json.loads(raw,object_pairs_hook=v._unique_object)
    if type(data) is not dict or set(data)!={f.name for f in fields(cls)}:raise ValueError()
    if cls is v.CreateOriginClaimReferenceV1:
        for key in ('starts_at','ends_at'):data[key]=datetime.fromisoformat(data[key])
    value=cls(**data)
    if v._canonical(value)!=raw:raise ValueError()
    return value


def _create(row,clinic):
    """Validate immutable canonical origin even while held; never issue consent."""
    if type(row['schema_version']) is not int or row['schema_version']!=2:raise ValueError()
    if row['state'] not in ('confirmed','claimed','applied','unknown','conflict','rejected'):raise ValueError()
    if row['occupancy_state'] not in ('held','superseded','cancelled'):raise ValueError()
    canonical=row['confirmation_json']
    if type(canonical) is not str or not 1<=len(canonical.encode())<=16384:raise ValueError()
    data=json.loads(canonical,object_pairs_hook=v._unique_object)
    labels=('operator_id','patient_ref','google_account','service_id','slot_id','time_zone',
        'schedule_version','confirmation_ref','idempotency_key','clinic_id','calendar_id',
        'professional_id','unit_id','booking_id','operation_id','operation')
    if (type(data) is not dict or set(data)!=set(labels)|{'start','end','expected_etag','schema_version'}
            or any(not v._label(data[k]) for k in labels)
            or type(data['schema_version']) is not int or data['schema_version']!=2
            or data['operation']!='create' or data['expected_etag'] is not None
            or json.dumps(data,sort_keys=True,separators=(',',':'),ensure_ascii=True)!=canonical):raise ValueError()
    ZoneInfo(data['time_zone'])
    for key in ('booking_id','professional_id','confirmation_ref'):
        if data[key]!=row[key]:raise ValueError()
    if (data['clinic_id']!=clinic or data['idempotency_key']!=row['slot_key']
            or data['start']!=v._instant(row['starts_at']) or data['end']!=v._instant(row['ends_at'])):raise ValueError()
    v._interval(row['starts_at'],row['ends_at'])
    for key in ('buffer_before_seconds','buffer_after_seconds'):v._number(row[key],0,86400)
    for key in ('buffer_policy_revision','execution_id','policy_version'):
        if not v._label(row[key]):raise ValueError()
    for key in ('buffer_policy_digest','occupancy_digest'):v._digest(row[key])
    v._number(row['execution_fence'],1);v._number(row['occupancy_revision'],1)
    v._number(row['occupancy_version'],2,2);v._instant(row['execution_expires_at'])
    if row['state']=='applied':
        if not v._label(row['event_id']):raise ValueError()
    elif row['event_id'] is not None:raise ValueError()
    if row['occupancy_state']=='held':
        if row['occupancy_release_json'] is not None:raise ValueError()
    elif row['state']!='applied':raise ValueError()
    return data,hashlib.sha256(canonical.encode()).hexdigest()


def _matches_origin(row,data,sha,origin):
    v._validate_origin(origin)
    expected=dict(clinic_id=data['clinic_id'],booking_id=row['booking_id'],confirmation_sha256=sha,
        calendar_id=data['calendar_id'],unit_id=data['unit_id'],service_id=data['service_id'])
    for key in ('confirmation_ref','professional_id','starts_at','ends_at','buffer_before_seconds',
                'buffer_after_seconds','execution_id','execution_fence','event_id',
                'occupancy_version','buffer_policy_revision','buffer_policy_digest','occupancy_digest'):
        expected[key]=row[key]
    for key,value in expected.items():v._same_values((getattr(origin,key),),(value,))
    expected_revision=origin.occupancy_revision+(row['occupancy_state']!='held')
    v._same_values((row['occupancy_revision'],),(expected_revision,))


def _shape(values):
    start,end,service,before,after,revision,digest=values
    v._interval(start,end);v._number(before,0,86400);v._number(after,0,86400)
    if not v._label(service) or not v._label(revision):raise ValueError()
    v._digest(digest)
    # Reject arithmetic overflow before any projection can escape.
    start.astimezone(timezone.utc)-timedelta(seconds=before)
    end.astimezone(timezone.utc)+timedelta(seconds=after)
    return values


def _booking_values(row):
    return _shape(tuple(row[k] for k in ('starts','ends','service_id','buffer_before_seconds',
        'buffer_after_seconds','buffer_policy_revision','buffer_policy_digest')))


def _operation(op,book):
    for key in ('calendar','professional','unit'):
        v._same_values((op[key],),(book[key],))
    if op['state'] not in ('claimed','unknown','applied','conflict','rejected'):raise ValueError()
    if op['operation'] not in ('reschedule','cancel'):raise ValueError()
    v._number(op['occupancy_version'],2,2);v._number(op['source_booking_revision'],0,9223372036854775806)
    for key in ('source_occupancy_digest','occupancy_fingerprint','confirmation_digest'):v._digest(op[key])
    if not v._label(op['confirmation_reference']):raise ValueError()
    source=_shape(tuple(op[k] for k in v._SOURCE))
    if op['operation']=='cancel':
        if any(op[k] is not None for k in (*v._TARGET[2:],'target_occupancy_digest')):raise ValueError()
        v._same_values((op['starts'],op['ends']),source[:2]);target=None
    else:
        target=_shape(tuple(op[k] for k in v._TARGET));v._digest(op['target_occupancy_digest'])
    return source,target


def read_create_occupancy_in_transaction(cursor,*,clinic_id,professional_id,enabled=False,max_rows=1000):
    """Complete resource projection, valid only inside the caller's lock/tx.

    No same-booking exclusion. Duplicate source holds are deliberately retained.
    max_rows bounds EACH source; an overflow rejects, never truncates evidence.
    Clinic-wide applied-event reads conservatively reject orphan event evidence.
    Caller retains the resource lock through its eventual claim COMMIT.
    """
    try:
        if enabled is not True or type(enabled) is not bool:raise ValueError()
        v._number(max_rows,1,10000)
        key=occupancy_lock_key(clinic_id,professional_id)
        if cursor.connection.autocommit is not False:raise ValueError()
        cursor.execute('SHOW transaction_isolation')
        if cursor.fetchone()!=('read committed',):raise ValueError()
        cursor.execute(SHARED_OCCUPANCY_LOCK_SQL,(key,))
        creates=_rows(cursor,'SELECT '+','.join(_CREATE)+' FROM trinity_test_booking_claim '
            'WHERE clinic_id=%s AND (professional_id=%s OR professional_id IS NULL '
            'OR schema_version IS DISTINCT FROM 2)',(clinic_id,professional_id),_CREATE,max_rows)
        books=_rows(cursor,'SELECT '+','.join(_BOOK)+' FROM morpheus_changes_v1.bookings '
            'WHERE clinic=%s AND professional=%s',(clinic_id,professional_id),_BOOK,max_rows)
        ops=_rows(cursor,'SELECT '+','.join(_OP)+' FROM morpheus_changes_v1.operations '
            'WHERE clinic=%s AND professional=%s',(clinic_id,professional_id),_OP,max_rows)
        # Include events through relevant operations OR bookings, not an inner join
        # that could silently hide a broken matching operation/booking link.
        events=_rows(cursor,'SELECT '+','.join('e.'+k for k in _EVENT)+
            ' FROM morpheus_changes_v1.applied_events e WHERE e.clinic=%s AND '
            '(EXISTS (SELECT 1 FROM morpheus_changes_v1.bookings b WHERE b.clinic=e.clinic '
            'AND b.booking=e.booking AND b.professional=%s) OR EXISTS '
            '(SELECT 1 FROM morpheus_changes_v1.operations o WHERE o.clinic=e.clinic '
            'AND o.operation_id=e.operation_id AND o.professional=%s) OR NOT EXISTS '
            '(SELECT 1 FROM morpheus_changes_v1.bookings b WHERE b.clinic=e.clinic AND b.booking=e.booking))',
            (clinic_id,professional_id,professional_id),_EVENT,max_rows)
        creates=_unique(creates,'booking_id');books=_unique(books,'booking')
        ops=_unique(ops,'operation_id');events=_unique(events,'operation_id')
        holds=[];origins={};history={};shapes={}
        def hold(lane,booking,evidence,values):
            values=_shape(values)
            holds.append(OccupancyHold(lane,clinic_id,professional_id,booking,evidence,
                values[0].astimezone(timezone.utc),values[1].astimezone(timezone.utc),values[3],values[4]))
        for booking,row in creates.items():
            data,sha=_create(row,clinic_id)
            if row['professional_id']!=professional_id:raise ValueError()
            origins[booking]=(row,data,sha)
            if row['occupancy_state']=='held':
                hold('create',booking,str(row['occupancy_revision']),
                    (row['starts_at'],row['ends_at'],data['service_id'],row['buffer_before_seconds'],
                     row['buffer_after_seconds'],row['buffer_policy_revision'],row['buffer_policy_digest']))
        for booking,book in books.items():
            if booking not in origins or book['professional']!=professional_id:raise ValueError()
            row,data,sha=origins[booking];origin=_decode(v.CreateOriginClaimReferenceV1,book['origin_claim_reference'])
            _matches_origin(row,data,sha,origin)
            if row['state']!='applied':raise ValueError()
            for field,expected in (('calendar',origin.calendar_id),('unit',origin.unit_id),('event',origin.event_id)):
                v._same_values((book[field],),(expected,))
            v._number(book['occupancy_version'],2,2);v._number(book['revision'])
            if type(book['active']) is not bool:raise ValueError()
            if book['pending'] is not None and not v._label(book['pending']):raise ValueError()
            _booking_values(book);v._digest(book['occupancy_digest'])
            relevant={k:op for k,op in ops.items() if op['booking']==booking}
            for opid,op in relevant.items():shapes[opid]=_operation(op,book)
            applied=[]
            for opid,op in relevant.items():
                if op['state']=='applied':
                    if opid not in events:raise ValueError()
                    event=events[opid]
                    release=v.CreateOriginReleaseV1(opid,op['source_booking_revision'],event['revision'],
                        op['source_occupancy_digest'],op['target_occupancy_digest'],op['occupancy_fingerprint'],
                        origin.event_id,event['resulting_etag'],'cancelled' if op['operation']=='cancel' else 'rescheduled')
                    v._validate_release(origin,release)
                    v._same_values(tuple(event[k] for k in v._EVENT_COLUMNS),
                        (booking,release.result_booking_revision,origin.event_id,release.resulting_etag,
                         release.source_booking_revision,release.source_occupancy_digest,
                         release.result_occupancy_digest,release.occupancy_fingerprint))
                    applied.append((release,op))
                elif opid in events:raise ValueError()
            applied.sort(key=lambda pair:pair[0].result_booking_revision)
            if row['occupancy_state']=='held':
                if applied or book['revision']!=0 or book['active'] is not True:raise ValueError()
                values=v._source_values(origin);digest=book['occupancy_digest'];revision=0;active=True
            else:
                receipt=_decode(v.CreateOriginReleaseV1,row['occupancy_release_json']);v._validate_release(origin,receipt)
                if receipt.source_booking_revision!=0 or not applied or applied[0][0]!=receipt:raise ValueError()
                if row['occupancy_state']!=('cancelled' if receipt.outcome=='cancelled' else 'superseded'):raise ValueError()
                values=v._source_values(origin);digest=receipt.source_occupancy_digest
                revision=receipt.source_booking_revision;active=True
            history[booking]={revision:(values,digest,active)}
            for release,op in applied:
                if not active or release.source_booking_revision!=revision or release.source_occupancy_digest!=digest:raise ValueError()
                source,target=shapes[release.operation_id];v._same_values(source,values)
                revision=release.result_booking_revision
                if target is None:active=False
                else:values=target;digest=release.result_occupancy_digest
                history[booking][revision]=(values,digest,active)
            v._same_values((book['revision'],book['active'],book['occupancy_digest']),(revision,active,digest))
            v._same_values(_booking_values(book),values)
            if applied and active and book['etag']!=applied[-1][0].resulting_etag:raise ValueError()
            if active:hold('booking',booking,str(revision),values)
            pending=[key for key,op in relevant.items() if op['state'] in ('claimed','unknown')]
            if len(pending)>1 or book['pending']!=(pending[0] if pending else None):raise ValueError()
            for opid,op in relevant.items():
                if op['state']=='applied':continue
                snapshot=history[booking].get(op['source_booking_revision'])
                if snapshot is None or snapshot[2] is not True or op['source_occupancy_digest']!=snapshot[1]:raise ValueError()
                source,target=shapes[opid];v._same_values(source,snapshot[0])
                if op['state'] in ('claimed','unknown'):
                    if not active or op['source_booking_revision']!=revision:raise ValueError()
                    hold('change-source',booking,opid,source)
                if target is not None:hold('change-destination',booking,opid,target)
        # Missing counterpart must not silently remove an occupied terminal row.
        if any(row['occupancy_state']!='held' and key not in books for key,row in creates.items()):raise ValueError()
        if any(op['booking'] not in books for op in ops.values()):raise ValueError()
        if any(key not in ops or events[key]['booking']!=ops[key]['booking'] for key in events):raise ValueError()
        return tuple(holds)
    except Exception:
        raise OccupancyProjectionRejected('Shared occupancy unavailable; retain transaction safety boundary') from None
