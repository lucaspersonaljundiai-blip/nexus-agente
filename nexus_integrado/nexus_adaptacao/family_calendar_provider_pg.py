"""Default-off host adapter for persisted Google evidence, never an owner.

Host injects authenticated configuration and the SAME occupation authority used
by every scheduling lane. Python objects/True flags are not authentication.
No credential discovery, schema changes, scheduler or network during ingest.
Only refresh() reads Google, with both SQL transactions closed around that read.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

from .calendar_write_candidate import WriteIntent
from .family_calendar_write_pg import BookingBinding, _encode, _decode
from .google_readonly import GoogleBusySnapshot
from .rules import Slot, ServiceProfile, Practitioner, OfferRequest, Appointment, evaluate_slot


class ProviderUnavailable(ValueError):
    """Fail closed; sanitized reason, not a provider response or credential."""


class SelectionRefreshPending(ProviderUnavailable):
    """Selection has not yet been followed by a fresh occupancy read."""


class OfferRefreshRequired(ProviderUnavailable):
    """Abort ingest before COMMIT; supervised READ must precede the offer."""


@dataclass(frozen=True)
class ApprovedConfiguration:
    clinic_id: str
    calendar_id: str
    revision: str
    source_id: str
    service: ServiceProfile
    practitioner: Practitioner
    unit_id: str
    slots: tuple[Slot, ...]
    max_age_seconds: int  # Explicit host policy; not an offer/hold TTL.


def _json(value):
    def default(v):
        if isinstance(v, datetime):
            return _aware(v).isoformat()
        if isinstance(v, (set, frozenset)): return sorted(v)
        raise ProviderUnavailable('Unsupported persisted field')
    return json.dumps(value, default=default, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _sha(text): return hashlib.sha256(text.encode()).hexdigest()


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ProviderUnavailable('Aware timestamp required')
    return value.astimezone(timezone.utc)


def _now(cur):
    cur.execute('SELECT CLOCK_TIMESTAMP()')
    return _aware(cur.fetchone()[0])


def _configuration(config, clinic):
    if type(config) is not ApprovedConfiguration or config.clinic_id != clinic:
        raise ProviderUnavailable('Authenticated host configuration required')
    for value in (clinic,config.revision,config.source_id,config.unit_id,config.practitioner.professional_id):
        if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',value):
            raise ProviderUnavailable('Invalid configuration identity')
    if (type(config.service) is not ServiceProfile or type(config.practitioner) is not Practitioner
            or type(config.calendar_id) is not str or not config.calendar_id.strip()
            or config.calendar_id.lower() in ('primary','personal','principal','default')
            or type(config.max_age_seconds) is not int or not 1 <= config.max_age_seconds <= 300
            or type(config.slots) is not tuple or not 1 <= len(config.slots) <= 5
            or len({s.slot_id for s in config.slots}) != len(config.slots)):
        raise ProviderUnavailable('Incomplete approved configuration')
    for slot in config.slots:
        if (type(slot) is not Slot or slot.professional_id != config.practitioner.professional_id
                or slot.unit_id != config.unit_id or slot.service_id != config.service.service_id
                or slot.source_version != config.revision):
            raise ProviderUnavailable('Configured slot binding differs')
    return _json(asdict(config))


def _reader(config, grant, start, end, now):
    # Existing implementation, imported only for an explicitly enabled refresh.
    from .google_clinic_reader import read_scoped_google_busy
    from .google_gate import CalendarScope
    return read_scoped_google_busy(grant=grant,clinic_id=config.clinic_id,
        scope=CalendarScope(config.calendar_id,config.practitioner.professional_id,config.unit_id),
        period_start=start,period_end=end,now=now)


def _snapshot(raw):
    v=json.loads(raw)
    for name in ('period_start','period_end','fetched_at'): v[name]=datetime.fromisoformat(v[name])
    blockers=[]
    for b in v['blockers']:
        for name in ('start','end'): b[name]=datetime.fromisoformat(b[name])
        b['resource_ids']=frozenset(b['resource_ids'])
        blockers.append(Appointment(**b))
    v['blockers']=tuple(blockers)
    return GoogleBusySnapshot(**v)


def _validate_snapshot(snap, config, now):
    if type(snap) is not GoogleBusySnapshot or (snap.calendar_id,snap.professional_id,snap.unit_id) != (
            config.calendar_id,config.practitioner.professional_id,config.unit_id):
        raise ProviderUnavailable('Evidence scope differs')
    for t in (snap.period_start,snap.period_end,snap.fetched_at): _aware(t)
    if snap.period_start >= snap.period_end: raise ProviderUnavailable('Invalid evidence period')
    snap.require_fresh(now=now,max_age=timedelta(seconds=config.max_age_seconds))
    if type(snap.blockers) is not tuple: raise ProviderUnavailable('Incomplete blockers')
    for b in snap.blockers:
        if (type(b) is not Appointment or (b.professional_id,b.unit_id)!=(snap.professional_id,snap.unit_id)
                or not re.fullmatch(r'google:[0-9a-f]{28}',b.appointment_id)
                or b.patient_token!='bloqueio-google:'+b.appointment_id[7:]
                or b.resource_ids or b.buffer_before_minutes or b.buffer_after_minutes
                or b.status!='confirmed'):
            raise ProviderUnavailable('Invalid Google blocker')
    ordered=tuple(sorted(snap.blockers,key=lambda b:(b.start,b.appointment_id)))
    if (len({b.appointment_id for b in ordered})!=len(ordered)
            or snap.fingerprint!=_sha('|'.join(f'{b.appointment_id}:{b.start.isoformat()}:{b.end.isoformat()}' for b in ordered))):
        raise ProviderUnavailable('Busy evidence fingerprint differs')
    for slot in config.slots:
        start=slot.start-timedelta(minutes=config.service.buffer_before_minutes)
        end=slot.start+timedelta(minutes=config.service.duration_minutes+config.service.buffer_after_minutes)
        if not snap.covers(start,end): raise ProviderUnavailable('Evidence does not cover buffers')


class FamilyCalendarProviderPG:
    def __init__(self, connect, load_configuration, authenticate_configuration, authority=None,
                 *, reader=None, enabled=False, episodes_enabled=False):
        self.connect=connect
        self.load_configuration=load_configuration
        self.authenticate_configuration=authenticate_configuration
        self.authority=authority
        self.reader=reader or _reader
        self.enabled=enabled
        if type(episodes_enabled) is not bool: raise ValueError("Invalid episode mode")
        self.episodes_enabled=episodes_enabled

    def _config(self,cur,clinic):
        if self.enabled is not True or not all(callable(x) for x in (
                self.connect,self.load_configuration,self.authenticate_configuration,self.authority)):
            raise ProviderUnavailable('Host configuration and common authority required')
        config=self.load_configuration(cur,clinic)
        encoded=_configuration(config,clinic)
        if self.authenticate_configuration(cur,config) is not True:
            raise ProviderUnavailable('Configuration provenance not authenticated')
        return config,encoded,_sha(encoded)

    def refresh(self,clinic,grant,period_start,period_end,*,still_active=None):
        """One bounded external read; no connection held during reader().

        Injectable reader is a trusted test/host capability, not accepted through
        HTTP. Production uses read_scoped_google_busy. No credential persisted.
        """
        if still_active is not None and not callable(still_active):raise ProviderUnavailable('Invalid supervisor guard')
        def check_active():
            if still_active is not None and still_active() is not True:
                raise ProviderUnavailable('Supervisor unavailable')
        check_active();_aware(period_start); _aware(period_end)
        if period_start>=period_end: raise ProviderUnavailable('Invalid read window')
        with self.connect() as conn, closing(conn.cursor()) as cur:
            config,encoded,config_sha=self._config(cur,clinic)
            started=_now(cur)
        check_active();snap=self.reader(config,grant,period_start,period_end,started)
        check_active()
        with self.connect() as conn, closing(conn.cursor()) as cur:
            current,current_raw,current_sha=self._config(cur,clinic)
            observed=_now(cur)
            if current_raw!=encoded or current_sha!=config_sha:
                raise ProviderUnavailable('Configuration changed during read')
            _validate_snapshot(snap,current,observed)
            if (snap.fetched_at!=started or observed<started
                    or snap.period_start!=period_start or snap.period_end!=period_end):
                raise ProviderUnavailable('Read timestamps or window differ')
            check_active()
            raw=_json(asdict(snap))
            evidence_id=_sha(_json([clinic,config_sha,started,observed,raw]))
            cur.execute('''INSERT INTO nexus_family_calendar_configurations
                (clinic_id,revision,configuration_sha,configuration_json)
                VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(clinic,config.revision,config_sha,encoded))
            cur.execute('''SELECT configuration_sha,configuration_json FROM nexus_family_calendar_configurations
                WHERE clinic_id=%s AND revision=%s''',(clinic,config.revision))
            if cur.fetchone()!=(config_sha,encoded): raise ProviderUnavailable('Immutable configuration conflict')
            cur.execute('''INSERT INTO nexus_family_calendar_evidence
                (clinic_id,evidence_id,configuration_sha,query_started_at,observed_at,snapshot_json)
                VALUES(%s,%s,%s,%s,%s,%s)''',
                (clinic,evidence_id,config_sha,started.isoformat(),observed.isoformat(),raw))
            check_active()
        return evidence_id  # Only after persistence commit acknowledged.

    @contextmanager
    def __call__(self,clinic,digest):
        if self.enabled is not True or not callable(self.authority):
            raise ProviderUnavailable('Common occupancy authority missing')
        # Host must hold lock/fencing through caller commit, covering ALL lanes.
        # Its appointments() includes uncertain holds; check() validates current
        # ownership/consent, including this request's durable booking provenance.
        with self.authority(clinic,digest) as owner:
            if not all(callable(getattr(owner,n,None)) for n in ('begin','appointments','check','prepare','claim','finalize')):
                raise ProviderUnavailable('Incomplete common authority')
            yield _Scope(self,owner,clinic,digest)

    @contextmanager
    def write_authority(self,binding):
        """Same host authority for FamilyCalendarWritePG, with persisted proof."""
        with self(binding.intent.clinic_id,binding.contact_digest) as scope:
            yield scope


class _Scope:
    def __init__(self,provider,owner,clinic,digest):
        self.provider,self.owner,self.clinic,self.digest=provider,owner,clinic,digest

    def __call__(self,cur,binding):
        return self.check(cur,binding)

    def begin(self,cur):
        # Host acquires the EXISTING common lock on this cursor, before any
        # row lock. It revalidates its protected clinic/professional pins.
        # This is not a session lock held across provider I/O.
        self.owner.begin(cur)

    @property
    def episodes_enabled(self):
        return self.provider.episodes_enabled

    def require_released_predecessors(self,cur):
        if not self.episodes_enabled: raise ProviderUnavailable('Episodes disabled')
        return self.owner.require_released_predecessors(cur)

    def admit_episode(self,cur,binding):
        if not self.episodes_enabled: raise ProviderUnavailable('Episodes disabled')
        return self.owner.admit_episode(cur,binding)

    def prepare(self,cur,binding):
        return self.owner.prepare(cur,binding)

    def claim(self,cur,binding,*,recovery=False):
        return self.owner.claim(cur,binding,recovery=recovery)

    def finalize(self,cur,binding,outcome):
        return self.owner.finalize(cur,binding,outcome)

    def _load(self,cur,*,for_offer=False):
        c,raw,sha=self.provider._config(cur,self.clinic)
        cur.execute('''SELECT configuration_json FROM nexus_family_calendar_configurations
            WHERE clinic_id=%s AND configuration_sha=%s''',(self.clinic,sha))
        stored=cur.fetchone()
        if stored is None and for_offer:raise OfferRefreshRequired('Offer evidence missing')
        if stored!=(raw,): raise ProviderUnavailable('Persisted configuration missing')
        cur.execute('''SELECT evidence_id,query_started_at,observed_at,snapshot_json
            FROM nexus_family_calendar_evidence WHERE clinic_id=%s AND configuration_sha=%s
            ORDER BY query_started_at DESC,evidence_id DESC LIMIT 1''',(self.clinic,sha))
        row=cur.fetchone()
        if not row:
            if for_offer:raise OfferRefreshRequired('Offer evidence missing')
            raise ProviderUnavailable('Persisted Google evidence missing')
        started=_aware(datetime.fromisoformat(str(row[1])))
        observed=_aware(datetime.fromisoformat(str(row[2])))
        now=_now(cur); snap=_snapshot(row[3])
        if (row[0]!=_sha(_json([self.clinic,sha,started,observed,row[3]]))
                or snap.fetched_at!=started or observed<started or observed>now):
            raise ProviderUnavailable('Evidence integrity differs')
        # Validate scope, coverage and fingerprint before treating age as the
        # only recoverable problem. Temporal integrity above still rejects future.
        _validate_snapshot(snap,c,started)
        if for_offer and now-started>timedelta(seconds=c.max_age_seconds):
            raise OfferRefreshRequired('Offer evidence expired')
        _validate_snapshot(snap,c,now)
        return c,sha,row[0],started,snap,now

    def _template(self,c,slot,evidence):
        identity=_sha(_json([self.clinic,self.digest,c.revision,slot.slot_id]))
        intent=WriteIntent(self.clinic,c.calendar_id,c.practitioner.professional_id,c.unit_id,
            identity,identity,'create',slot.start,slot.start+timedelta(minutes=c.service.duration_minutes))
        return BookingBinding(intent,slot.slot_id,self.digest,'0'*64,'0'*64,c.revision,evidence)

    def _eligible(self,cur,c,slot,binding,snap,now):
        held=tuple(self.owner.appointments(cur,c,binding))
        if any(type(a) is not Appointment for a in held): raise ProviderUnavailable('Invalid shared holds')
        req=OfferRequest(c.service.service_id,self.digest,True,
            allowed_professional_ids=frozenset([c.practitioner.professional_id]),allowed_unit_ids=frozenset([c.unit_id]))
        return (self.owner.check(cur,binding) is True and evaluate_slot(req,c.service,c.practitioner,
                slot,(*snap.blockers,*held),now=now).permitted)

    def options(self,cur):
        c,sha,evidence,started,snap,now=self._load(cur,for_offer=True)
        cur.execute('''SELECT offer_snapshot FROM nexus_family_pilot_sessions
            WHERE clinic_id=%s AND contact_digest=%s''',(self.clinic,self.digest))
        row=cur.fetchone(); prior={}
        if row and row[0]:
            offer=json.loads(row[0])
            if (offer.get('clinic')==self.clinic and offer.get('contact')==self.digest
                    and _aware(datetime.fromisoformat(offer['expires']))>now):
                prior=offer.get('calendar_bindings',{})
        out=[]
        for slot in c.slots:
            reference=evidence
            if slot.slot_id in prior:
                old=_decode(prior[slot.slot_id])
                expected=self._template(c,slot,old.availability_ref)
                if old!=expected: raise ProviderUnavailable('Offered configuration changed')
                reference=old.availability_ref
            template=self._template(c,slot,reference)
            if self._eligible(cur,c,slot,template,snap,now):
                out.append((slot.start.isoformat(),template))
        return tuple(out)

    def _bound(self,cur,binding):
        c,sha,evidence,started,snap,now=self._load(cur)
        slot=next((s for s in c.slots if s.slot_id==binding.slot_id),None)
        if slot is None: return None
        expected=self._template(c,slot,binding.availability_ref)
        from .family_calendar_write_pg import _episode_template
        if binding.episode_id is not None and not self.episodes_enabled:
            raise ProviderUnavailable('Episodes disabled')
        if (_episode_template(binding).intent!=expected.intent or binding.contact_digest!=self.digest
                or binding.mapping_revision!=c.revision): return None
        cur.execute('''SELECT configuration_sha FROM nexus_family_calendar_evidence
            WHERE clinic_id=%s AND evidence_id=%s''',(self.clinic,binding.availability_ref))
        if cur.fetchone()!=(sha,): return None
        if binding.source_event_digest!='0'*64:
            cur.execute('''SELECT selected_at,binding_fingerprint FROM nexus_family_calendar_revalidations
                WHERE clinic_id=%s AND source_event_digest=%s AND contact_digest=%s''',
                (self.clinic,binding.source_event_digest,self.digest))
            proof=cur.fetchone()
            if (not proof or proof[1]!=binding.intent.fingerprint
                    or not _aware(datetime.fromisoformat(str(proof[0])))<started): return None
        return c,slot,snap,now

    def check(self,cur,binding):
        bound=self._bound(cur,binding)
        if bound is None: return False
        c,slot,snap,now=bound
        return self._eligible(cur,c,slot,binding,snap,now)

    def reconcile(self,cur,binding):
        """Ownership/provenance only; NEVER permission for another CREATE.

        Retains authenticated config, exact mapping, persisted Google evidence,
        post-selection proof and host consent/owned hold. Busy entries, including
        foreign entries, remain untouched and still block every CREATE check.
        Only the durable adapter's attempted/unknown GET-only path and result
        finalization may use this method. Candidate independently verifies exact
        event/operation/fingerprint; this method cannot establish applied.
        """
        return (binding.source_event_digest!='0'*64 and self._bound(cur,binding) is not None
                and self.owner.check(cur,binding) is True)

    def record_selection(self,cur,offer,slot,event_digest,selected_at):
        selected_at=_aware(selected_at)
        cur.execute('''INSERT INTO nexus_family_calendar_selections
            (clinic_id,contact_digest,offer_id,slot_id,selection_event_digest,selected_at)
            VALUES(%s,%s,%s,%s,%s,%s)''',
            (self.clinic,self.digest,offer['id'],slot,event_digest,selected_at.isoformat()))

    def revalidate_selection(self,cur,binding,offer):
        selected=_aware(datetime.fromisoformat(offer['selected_at']))
        cur.execute('''SELECT slot_id,selected_at FROM nexus_family_calendar_selections
            WHERE clinic_id=%s AND contact_digest=%s AND offer_id=%s''',(self.clinic,self.digest,offer['id']))
        row=cur.fetchone()
        if not row or row[0]!=binding.slot_id or _aware(datetime.fromisoformat(str(row[1])))!=selected:
            raise ProviderUnavailable('Persisted explicit selection required')
        c,sha,evidence,started,snap,now=self._load(cur)
        if not selected<started<=now:
            raise SelectionRefreshPending('New Google read after selection required')
        cur.execute('''INSERT INTO nexus_family_calendar_revalidations
            (clinic_id,source_event_digest,contact_digest,offer_id,evidence_id,selected_at,binding_fingerprint)
            VALUES(%s,%s,%s,%s,%s,%s,%s)''',(self.clinic,binding.source_event_digest,self.digest,
                offer['id'],evidence,selected.isoformat(),binding.intent.fingerprint))
        if self.check(cur,binding) is not True:
            raise ProviderUnavailable('Selection authority rejected')
        return True

