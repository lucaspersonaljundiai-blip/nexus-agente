"""Read existing CREATE/ChangeStore rows under their common PostgreSQL lock.

Unwired, default off. This initial projection supports held CREATEs and their
initial active ChangeStore booking with pending/uncertain change. Terminal
handoffs/applied change history fail closed until their v3 receipt chain is
implemented. It never grants authority, writes, commits, or calls a provider.
"""
from dataclasses import dataclass,replace
from . import google_shared_occupancy_projection as old
from . import google_create_origin_release as origin
from .google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
from .pilot_occupancy_evidence_v3 import OccupancyV3,overlaps,fingerprint

@dataclass(frozen=True,repr=False)
class HoldV3:
    lane:str
    evidence_id:str
    occupancy:OccupancyV3
    @property
    def occupied_start(self):
        from datetime import timedelta
        return self.occupancy.start-timedelta(seconds=self.occupancy.before)
    @property
    def occupied_end(self):
        from datetime import timedelta
        return self.occupancy.end+timedelta(seconds=self.occupancy.after)

class ProjectionV3Rejected(RuntimeError):pass

def _evidence(clinic,professional,calendar,unit,booking,shape,expected):
    start,end,service,before,after,revision,buffer_hash=shape
    value=OccupancyV3(clinic,professional,calendar,unit,service,booking,revision,start,end,before,after)
    if value.buffer_digest()!=buffer_hash or value.occupancy_digest()!=expected:raise ValueError()
    return value

def _v3(row):
    if type(row.get('occupancy_version')) is not int or row['occupancy_version']!=3:raise ValueError()

def read_occupancy_v3_in_transaction(cur,*,clinic_id,professional_id,enabled=False,max_rows=1000):
    """Bounded complete source reads after common lock; no commit or network.

    Applied/terminal change history is not supported: reject rather than erase
    a hold. All writers must use this lock and v3 before deployment.
    """
    try:
        if enabled is not True or cur.connection.autocommit is not False:raise ValueError()
        origin._number(max_rows,1,10000)
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone()!=('read committed',):raise ValueError()
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(clinic_id,professional_id),))
        creates=old._unique(old._rows(cur,'SELECT '+','.join(old._CREATE)+' FROM trinity_test_booking_claim '
            'WHERE clinic_id=%s AND (professional_id=%s OR professional_id IS NULL '
            'OR schema_version IS DISTINCT FROM 2)',(clinic_id,professional_id),old._CREATE,max_rows),'booking_id')
        books=old._unique(old._rows(cur,'SELECT '+','.join(old._BOOK)+' FROM morpheus_changes_v1.bookings '
            'WHERE clinic=%s AND professional=%s',(clinic_id,professional_id),old._BOOK,max_rows),'booking')
        ops=old._unique(old._rows(cur,'SELECT '+','.join(old._OP)+' FROM morpheus_changes_v1.operations '
            'WHERE clinic=%s AND professional=%s',(clinic_id,professional_id),old._OP,max_rows),'operation_id')
        events=old._rows(cur,'SELECT '+','.join('e.'+k for k in old._EVENT)+
            ' FROM morpheus_changes_v1.applied_events e WHERE e.clinic=%s AND '
            '(EXISTS (SELECT 1 FROM morpheus_changes_v1.bookings b WHERE b.clinic=e.clinic '
            'AND b.booking=e.booking AND b.professional=%s) OR EXISTS '
            '(SELECT 1 FROM morpheus_changes_v1.operations o WHERE o.clinic=e.clinic '
            'AND o.operation_id=e.operation_id AND o.professional=%s) OR NOT EXISTS '
            '(SELECT 1 FROM morpheus_changes_v1.bookings b WHERE b.clinic=e.clinic AND b.booking=e.booking))',
            (clinic_id,professional_id,professional_id),old._EVENT,max_rows)
        if events:raise ValueError()  # terminal lineage needs the v3 release adapter
        holds=[];create_values={}
        for bid,row in creates.items():
            _v3(row)
            # Reuse canonical CREATE validation; v3 digest and row version are
            # independently checked below, never persisted or converted to v2.
            legacy=dict(row,occupancy_version=2)
            data,sha=old._create(legacy,clinic_id)
            if row['professional_id']!=professional_id or row['occupancy_state']!='held':raise ValueError()
            shape=(row['starts_at'],row['ends_at'],data['service_id'],row['buffer_before_seconds'],
                   row['buffer_after_seconds'],row['buffer_policy_revision'],row['buffer_policy_digest'])
            ev=_evidence(clinic_id,professional_id,data['calendar_id'],data['unit_id'],bid,shape,row['occupancy_digest'])
            create_values[bid]=(row,data,sha,ev)
            holds.append(HoldV3('create',str(row['occupancy_revision']),ev))
        for bid,book in books.items():
            _v3(book)
            if bid not in create_values:raise ValueError()
            row,data,sha,ev=create_values[bid]
            ref=old._decode(origin.CreateOriginClaimReferenceV1,book['origin_claim_reference'])
            if type(ref.occupancy_version) is not int or ref.occupancy_version!=3:raise ValueError()
            old._matches_origin(dict(row,occupancy_version=2),data,sha,replace(ref,occupancy_version=2))
            origin._number(book['revision'],0,0)
            if (row['state']!='applied' or book['active'] is not True or book['revision']!=0
                    or (book['calendar'],book['professional'],book['unit'],book['event'])
                       !=(ev.calendar,ev.professional,ev.unit,row['event_id'])):raise ValueError()
            be=_evidence(clinic_id,professional_id,book['calendar'],book['unit'],bid,
                         old._booking_values(book),book['occupancy_digest'])
            if be!=ev:raise ValueError()
            related={k:o for k,o in ops.items() if o['booking']==bid}
            pending=[k for k,o in related.items() if o['state'] in ('claimed','unknown')]
            if len(pending)>1 or book['pending']!=(pending[0] if pending else None):raise ValueError()
            for opid,op in related.items():
                _v3(op)
                if op['state'] not in ('claimed','unknown','conflict','rejected'):raise ValueError()
                source,target=old._operation(dict(op,occupancy_version=2),book)
                se=_evidence(clinic_id,professional_id,book['calendar'],book['unit'],bid,source,op['source_occupancy_digest'])
                if se!=be or op['source_booking_revision']!=0:raise ValueError()
                te=None if target is None else _evidence(clinic_id,professional_id,book['calendar'],book['unit'],bid,target,op['target_occupancy_digest'])
                if fingerprint(op['operation'],se,te,op['confirmation_digest'])!=op['occupancy_fingerprint']:raise ValueError()
                if te is not None:holds.append(HoldV3('change-destination',opid,te))
        if any(o['booking'] not in books for o in ops.values()):raise ValueError()
        return tuple(sorted(holds,key=lambda h:(h.occupancy.start,h.occupancy.end,h.lane,h.evidence_id)))
    except Exception:
        raise ProjectionV3Rejected('Shared v3 occupancy unavailable') from None

def candidate_conflicts(candidate,holds):
    if type(candidate) is not OccupancyV3 or type(holds) is not tuple or any(type(h) is not HoldV3 for h in holds):
        raise ProjectionV3Rejected('Shared v3 occupancy unavailable')
    return any(overlaps(candidate,h.occupancy) for h in holds)

def conflicting_pairs(holds):
    """Return overlapping source pairs; never deduplicate across sources."""
    if type(holds) is not tuple or any(type(h) is not HoldV3 for h in holds):
        raise ProjectionV3Rejected('Shared v3 occupancy unavailable')
    return tuple((a,b) for i,a in enumerate(holds) for b in holds[i+1:]
                 if overlaps(a.occupancy,b.occupancy))
