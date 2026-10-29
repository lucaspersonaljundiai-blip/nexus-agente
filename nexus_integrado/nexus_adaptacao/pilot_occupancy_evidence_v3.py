"""Pilot occupancy evidence v3, offline and unwired. Never grants authority.

NOT compatible with unversioned/v2 opaque digests. Transactional owner must
hold the shared PG lock, authenticate source rows and re-read before a claim.
"""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json

VERSION = 3

def _label(x):
    if type(x) is not str or not 1 <= len(x) <= 250 or any(not 33 <= ord(c) <= 126 for c in x):
        raise ValueError('Invalid occupancy label')
    return x

def _time(x):
    if type(x) is not datetime or x.tzinfo is None or x.utcoffset() is None:
        raise ValueError('Timezone-aware instant required')
    return x.astimezone(timezone.utc)

def _hash(domain, data):
    raw=json.dumps([domain,VERSION,data],sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()

@dataclass(frozen=True)
class OccupancyV3:
    clinic: str
    professional: str
    calendar: str
    unit: str
    service: str
    booking: str
    policy_revision: str
    start: datetime
    end: datetime
    before: int
    after: int
    version: int = VERSION

    def __post_init__(self):
        if type(self.version) is not int or self.version != VERSION:raise ValueError('Unknown occupancy version')
        for k in ('clinic','professional','calendar','unit','service','booking','policy_revision'):_label(getattr(self,k))
        s,e=_time(self.start),_time(self.end)
        if not timedelta(0)<e-s<=timedelta(days=1):raise ValueError('Invalid duration')
        if any(type(x) is not int or not 0<=x<=86400 for x in (self.before,self.after)):
            raise ValueError('Invalid buffer')
        try:s-timedelta(seconds=self.before);e+timedelta(seconds=self.after)
        except OverflowError:raise ValueError('Occupancy outside time range') from None
        object.__setattr__(self,'start',s);object.__setattr__(self,'end',e)

    def data(self):
        v=asdict(self)
        v['start']=self.start.isoformat(timespec='microseconds')
        v['end']=self.end.isoformat(timespec='microseconds')
        return v

    def buffer_digest(self):
        return _hash('nexus-pilot-buffer-v3',{k:getattr(self,k) for k in
            ('clinic','professional','calendar','unit','service','policy_revision','before','after')})

    def occupancy_digest(self):
        return _hash('nexus-pilot-occupancy-v3',self.data())

def fingerprint(operation, source, target, confirmation_digest):
    if operation not in ('cancel','reschedule') or type(source) is not OccupancyV3:
        raise ValueError('Invalid change evidence')
    if ((operation=='cancel' and target is not None) or
        (operation=='reschedule' and type(target) is not OccupancyV3)):
        raise ValueError('Invalid target')
    if target and (source.clinic,source.professional,source.booking)!=(target.clinic,target.professional,target.booking):
        raise ValueError('Changed resource')
    if type(confirmation_digest) is not str or len(confirmation_digest)!=64 or any(c not in '0123456789abcdef' for c in confirmation_digest):
        raise ValueError('Invalid confirmation digest')
    return _hash('nexus-pilot-change-v3',{'operation':operation,'source':source.occupancy_digest(),
        'target':target.occupancy_digest() if target else None,'confirmation_digest':confirmation_digest})

def overlaps(a,b):
    if type(a) is not OccupancyV3 or type(b) is not OccupancyV3:raise ValueError('Unknown occupancy version')
    if (a.clinic,a.professional)!=(b.clinic,b.professional):return False
    return (a.start-timedelta(seconds=a.before)<b.end+timedelta(seconds=b.after)
            and b.start-timedelta(seconds=b.before)<a.end+timedelta(seconds=a.after))

def snapshot_digest(rows):
    """Deterministic set fingerprint; duplicate identity is rejected, never collapsed."""
    if type(rows) not in (list,tuple) or any(type(x) is not OccupancyV3 for x in rows):raise ValueError('Unknown occupancy version')
    digests=[x.occupancy_digest() for x in rows]
    if len(digests)!=len(set(digests)):raise ValueError('Duplicate source evidence')
    return _hash('nexus-pilot-occupancy-snapshot-v3',sorted(digests))
