"""Unwired, default-off family CREATE owner on the EXISTING shared reservation.

No connections, credentials, sessions, grants, commits or provider calls. The
protected configuration repository authenticates the live operator + READ/WRITE
policy; persisted family confirmation is independent patient provenance. The
session digest identifies the producer; scope revision is its pinned policy
fence, NOT a newly issued session or a lease over provider I/O. All writers must
use this common lock/projection. SQL migration and real PG concurrency remain
external gates. Successor admission recognizes only positively proved terminal
cancellations through the existing v3 projector; it never releases occupancy.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
import re

from .operator_pilot_scope_pg import OperatorApprovedConfigurationRepository
from .family_calendar_write_pg import _validate, _encode, _decode, _SELECT
from .family_calendar_provider_pg import _json, _sha
from .calendar_write_candidate import WriteIntent, WriteOutcome
from .google_create_booking import ConfirmedCreate
from .google_confirmed_create_owner_pg import _canonical
from .google_create_origin_release import _ORIGIN_COLUMNS
from .google_occupancy_identity import occupancy_lock_key, SHARED_OCCUPANCY_LOCK_SQL
from .pilot_occupancy_evidence_v3 import OccupancyV3, overlaps
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
from .rules import Appointment


class SharedCreateRejected(PermissionError):
    """Caller MUST roll back; never permission to retry an external CREATE."""


def _reject():
    raise SharedCreateRejected('Shared CREATE authority unavailable; roll back transaction')


def verify_waitlist_booking_source(cur, binding, offer, *, terminal=False):
    """Check immutable consent lineage, not current availability or CREATE authority.

    No metadata means an ordinary offer, never promotion of a waitlist envelope.
    A terminal journal may retain provenance after PARAR invalidates its handoff;
    fresh staging still requires accepted state. No TTL renewal or replay grant.
    """
    source = offer.get('waitlist_source')
    if source is None:
        if any(k in offer for k in ('handoff_version', 'purpose', 'slot_digest')):
            _reject()
        return
    keys = {'version', 'purpose', 'run', 'operation', 'selection_event',
            'acceptance_event', 'original_offer', 'original_offer_sha256',
            'acceptance_read_ref'}
    if (type(source) is not dict or set(source) != keys
            or type(source['version']) is not int or source['version'] != 2
            or source['purpose'] != 'booking_confirmation'
            or getattr(binding, 'episode_id', None) is None):
        _reject()
    original = source['original_offer']
    if (type(original) is not dict or type(original.get('handoff_version')) is not int
            or original['handoff_version'] != 2
            or original.get('purpose') != 'booking_confirmation'
            or original.get('v') != 1 or type(original.get('v')) is not int
            or original.get('clinic') != binding.intent.clinic_id
            or original.get('contact') != binding.contact_digest
            or original.get('slot') != binding.slot_id
            or original.get('run') != source['run']
            or original.get('operation') != source['operation']
            or source['acceptance_event'] != binding.source_event_digest
            or source['selection_event'] == source['acceptance_event']
            or source['acceptance_read_ref'] != binding.availability_ref
            or not all(type(source[k]) is str and re.fullmatch('[0-9a-f]{64}', source[k])
                       for k in ('selection_event', 'acceptance_event', 'original_offer_sha256'))):
        _reject()
    immutable_offer_fields = ('id', 'created', 'ttl_seconds', 'options', 'run',
        'operation', 'slot', 'slot_digest', 'purpose', 'handoff_version')
    if any(k not in original or k not in offer
           or type(offer[k]) is not type(original[k]) or offer[k] != original[k]
           for k in immutable_offer_fields):
        _reject()
    raw = json.dumps(original, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    if hashlib.sha256(raw.encode()).hexdigest() != source['original_offer_sha256']:
        _reject()
    # A new READ may change only the evidence reference, never the resource,
    # patient, approved mapping revision or proposed stable preconfirmation IDs.
    from .family_calendar_write_pg import _episode_template
    try:
        proposed = _decode(original['calendar_bindings'][binding.slot_id])
        final_template = _episode_template(binding)
        if replace(proposed, availability_ref=final_template.availability_ref) != final_template:
            _reject()
        expected_offer = dict(original, selected_at=offer.get('selected_at'),
            calendar_bindings={binding.slot_id:_encode(final_template)}, waitlist_source=source)
        if json.dumps(expected_offer, sort_keys=True, separators=(',', ':'), ensure_ascii=True) != json.dumps(offer, sort_keys=True, separators=(',', ':'), ensure_ascii=True):
            _reject()
    except (KeyError, TypeError, ValueError):
        _reject()
    cur.execute('''SELECT offer_id,offer_json,state,selection_event,selection_delivery_event,
        selected_at,acceptance_event,acceptance_delivery_event,accepted_at,
        acceptance_read_ref,expires_at
        FROM nexus_family_waitlist_handoffs
        WHERE clinic_id=%s AND run_id=%s AND operation_id=%s AND contact_digest=%s
          AND acceptance_event=%s''',
        (binding.intent.clinic_id, source['run'], source['operation'],
         binding.contact_digest, binding.source_event_digest))
    row = cur.fetchone()
    if row is None or cur.fetchone() is not None:
        _reject()
    oid, stored, state, selection, selected_delivery, selected_at, accepted, accepted_delivery, accepted_at, read_ref, expires = row
    if (oid != original.get('id') or stored != raw
            or state not in (('accepted', 'invalidated') if terminal else ('accepted',))
            or selection != source['selection_event'] or accepted != source['acceptance_event']
            or selected_delivery is None or accepted_delivery is None
            or selected_delivery == accepted_delivery
            or read_ref != source['acceptance_read_ref']
            or selected_at is None or accepted_at is None or expires is None
            or not selected_at <= accepted_at < expires
            or offer.get('selected_at') != selected_at.isoformat()
            or offer.get('expires') != original.get('expires')):
        _reject()


class PilotSharedCreateAuthorityPG:
    def __init__(self, *, configurations, enabled=False, max_rows=1000):
        if (enabled is not True or type(configurations) is not OperatorApprovedConfigurationRepository
                or type(max_rows) is not int or not 1 <= max_rows <= 10000):
            raise ValueError('Protected operator configuration repository required')
        self._configs, self._limit = configurations, max_rows

    def __repr__(self): return 'PilotSharedCreateAuthorityPG(<protected>)'

    @contextmanager
    def __call__(self, clinic, contact_digest):
        if (clinic != self._configs._scope._authority._binding[1]
                or type(contact_digest) is not str or not re.fullmatch('[0-9a-f]{64}', contact_digest)):
            _reject()
        yield _Scope(self, clinic, contact_digest)


class _Scope:
    def __init__(self, host, clinic, digest):
        self.host, self.clinic, self.digest = host, clinic, digest

    def begin(self, cur):
        # Pins are authenticated again AFTER the lock; no row locks precede it.
        authority = self.host._configs._scope._authority
        if cur.connection.autocommit is not False: _reject()
        cur.execute('SHOW transaction_isolation')
        if cur.fetchone() != ('read committed',): _reject()
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,
                    (occupancy_lock_key(self.clinic, authority._binding[4]),))
        self.host._configs.load_configuration(cur, self.clinic)

    def _configuration(self, cur, binding):
        self.begin(cur)
        _validate(binding)
        if (binding.source_event_digest == '0'*64) != (binding.offer_sha256 == '0'*64): _reject()
        c = self.host._configs.load_configuration(cur, self.clinic)
        from .family_calendar_write_pg import _episode_template
        i = _episode_template(binding).intent
        slot = next((s for s in c.slots if s.slot_id == binding.slot_id), None)
        identity = _sha(_json([self.clinic, self.digest, c.revision, binding.slot_id]))
        if slot is None: _reject()
        expected = WriteIntent(self.clinic, c.calendar_id, c.practitioner.professional_id,
            c.unit_id, identity, identity, 'create', slot.start,
            slot.start + timedelta(minutes=c.service.duration_minutes))
        if (i != expected or binding.contact_digest != self.digest
                or binding.mapping_revision != c.revision): _reject()
        cur.execute('''SELECT consent_confirmed,role FROM nexus_family_pilot_contacts
            WHERE clinic_id=%s AND contact_digest=%s''', (self.clinic, self.digest))
        row = cur.fetchone()
        if not row or row[0] is not True or row[1] not in ('PAI','ESPOSA','MAE','IRMA'): _reject()
        return c

    def admit_episode(self, cur, binding):
        """Admit on the ingest cursor; caller retains both locks through commit.

        This does not authenticate an incoming message: only signed ingest may
        call it after verifying the persisted offer and fresh selection. Replay
        is handled by ingest deduplication, never by creating another episode.
        Every other prior patient episode needs a complete positive cancellation
        lineage. Missing/unknown/conflicted/rejected CREATE is not a release.
        """
        c = self._configuration(cur, binding)  # shared occupancy lock FIRST
        if getattr(binding, 'episode_id', None) is None: _reject()
        holds=self._released_predecessors(cur,c,require_history=False,new_event=binding.source_event_digest)
        if any(overlaps(self._evidence(c,binding),h.occupancy) for h in holds): _reject()
        return True

    def require_released_predecessors(self, cur):
        """Permit explicit questionnaire restart only after proven cancellation."""
        self.begin(cur)
        c=self.host._configs.load_configuration(cur,self.clinic)
        self._released_predecessors(cur,c,require_history=True)
        return True

    def _released_predecessors(self, cur, c, *, require_history, new_event=None, exclude_verified=None):
        cur.execute('SELECT consent_confirmed,role FROM nexus_family_pilot_contacts '
            'WHERE clinic_id=%s AND contact_digest=%s FOR UPDATE', (self.clinic,self.digest))
        contact = cur.fetchone()
        if not contact or contact[0] is not True or contact[1] not in ('PAI','ESPOSA','MAE','IRMA'): _reject()
        # LEFT JOIN retains unjournaled/incomplete predecessors: absence blocks.
        # Contact lock serializes distinct events even when their slot aliases
        # differ; resource overlap is still checked by the common v3 projection.
        cur.execute('''SELECT b.episode_id,b.confirmation_event_digest,j.binding_json,
            j.state,j.booking_id,o.state,o.professional_id,o.confirmation_ref,
            o.occupancy_state,m.active,m.pending,m.revision
            FROM nexus_family_pilot_bookings b
            LEFT JOIN nexus_family_calendar_writes j ON j.clinic_id=b.clinic_id
              AND j.source_event_digest=b.confirmation_event_digest
              AND j.contact_digest=b.contact_digest AND j.slot_id=b.slot_id
            LEFT JOIN trinity_test_booking_claim o ON o.clinic_id=j.clinic_id AND o.booking_id=j.booking_id
            LEFT JOIN morpheus_changes_v1.bookings m ON m.clinic=j.clinic_id AND m.booking=j.booking_id
            WHERE b.clinic_id=%s AND b.contact_digest=%s
            ORDER BY b.confirmation_event_digest LIMIT %s''',
            (self.clinic,self.digest,self.host._limit+1))
        rows=cur.fetchall()
        if len(rows)>self.host._limit or (require_history and not rows): _reject()
        seen=set(); prior=[]; excluded=0
        for row in rows:
            if len(row)!=12: _reject()
            episode,event,raw,state,booking,origin_state,professional,confirmation,occupancy,active,pending,revision=row
            if event in seen or event==new_event: _reject()
            seen.add(event)
            if exclude_verified is not None and event==exclude_verified.source_event_digest:
                # Only prepare() supplies this after _source authenticated the
                # exact persisted offer/event/patient. Before staging, all LEFT
                # JOIN fields are NULL; a journal already present must be exact.
                if episode!=exclude_verified.episode_id: _reject()
                if raw is None:
                    if any(value is not None for value in row[3:]): _reject()
                elif raw!=_encode(exclude_verified) or booking!=exclude_verified.intent.booking_id:
                    _reject()
                excluded+=1
                continue
            if not isinstance(raw,str): _reject()
            old=_decode(raw)
            if (old.intent.clinic_id!=self.clinic or old.contact_digest!=self.digest
                    or old.source_event_digest!=event or old.intent.booking_id!=booking): _reject()
            expected_episode=getattr(old,'episode_id',None) or 'v1:'+event
            if episode!=expected_episode: _reject()
            # Cross-professional transfer requires globally ordered resource
            # locks; this bounded implementation deliberately rejects it.
            if (state!='applied' or origin_state!='applied' or professional!=c.practitioner.professional_id
                    or confirmation!=event or occupancy not in ('cancelled','superseded')
                    or active is not False or pending is not None
                    or type(revision) is not int or revision not in (1,2)): _reject()
            prior.append(booking)
        if exclude_verified is not None and excluded!=1: _reject()
        holds=self._holds(cur,c)  # validates exact receipts/operations, not flags
        if any(h.occupancy.booking in prior for h in holds): _reject()
        return holds

    def _evidence(self, c, binding):
        i = binding.intent
        return OccupancyV3(self.clinic, i.professional_id, i.calendar_id, i.unit_id,
            c.service.service_id, i.booking_id, c.revision, i.start, i.end,
            c.service.buffer_before_minutes * 60, c.service.buffer_after_minutes * 60)

    def _source(self, cur, binding, *, terminal=False):
        if binding.source_event_digest == '0'*64 or binding.offer_sha256 == '0'*64: _reject()
        cur.execute('''SELECT b.confirmation_event_digest,b.confirmation_offer_snapshot,
            e.delivery_state,e.reply_text,e.reply_payload
            FROM nexus_family_pilot_bookings b JOIN nexus_family_pilot_events e
            ON e.clinic_id=b.clinic_id AND e.event_digest=b.confirmation_event_digest
            AND e.sender_digest=b.contact_digest
            WHERE b.clinic_id=%s AND b.slot_id=%s AND b.contact_digest=%s
              AND b.confirmation_event_digest=%s FOR UPDATE OF b,e''',
            (self.clinic, binding.slot_id, self.digest, binding.source_event_digest))
        row = cur.fetchone()
        if (not row or row[0] != binding.source_event_digest or type(row[1]) is not str
                or hashlib.sha256(row[1].encode()).hexdigest() != binding.offer_sha256): _reject()
        # Terminal recognition is provenance only, NEVER another CREATE grant.
        if not terminal and tuple(row[2:]) != ('none', '', None): _reject()
        from .google_oauth_pg_storage import _unique_object
        offer = json.loads(row[1], object_pairs_hook=_unique_object)
        from .family_calendar_write_pg import _episode_template
        template = _episode_template(binding)
        verify_waitlist_booking_source(cur, binding, offer, terminal=terminal)
        if (offer.get('clinic') != self.clinic or offer.get('contact') != self.digest
                or offer.get('calendar_bindings', {}).get(binding.slot_id) != _encode(template)
                or not any(type(x) is list and len(x)==2 and x[0]==binding.slot_id
                           for x in offer.get('options', []))): _reject()
        cur.execute('''SELECT offer_id,binding_fingerprint FROM nexus_family_calendar_revalidations
            WHERE clinic_id=%s AND source_event_digest=%s AND contact_digest=%s''',
            (self.clinic, binding.source_event_digest, self.digest))
        if cur.fetchone() != (offer.get('id'), binding.intent.fingerprint): _reject()

    def _record(self, cur, binding):
        cur.execute('SELECT '+','.join(_ORIGIN_COLUMNS)+
            ' FROM trinity_test_booking_claim WHERE clinic_id=%s AND booking_id=%s FOR UPDATE',
            (self.clinic, binding.intent.booking_id))
        row = cur.fetchone()
        if row is None: return None
        if len(row) != len(_ORIGIN_COLUMNS): _reject()
        return dict(zip(_ORIGIN_COLUMNS, row))

    def _expected(self, cur, c, binding):
        scope = self.host._configs._scope.load_in_transaction(cur)
        authority = self.host._configs._scope._authority
        ev = self._evidence(c, binding)
        command = ConfirmedCreate(binding.intent, scope.operator_id, self.digest,
            scope.google_account, c.service.service_id, binding.slot_id, 'UTC', c.revision,
            binding.source_event_digest, binding.intent.operation_id)
        return dict(schema_version=2, confirmation_json=_canonical(command),
            confirmation_ref=binding.source_event_digest, professional_id=ev.professional,
            starts_at=ev.start, ends_at=ev.end, buffer_before_seconds=ev.before,
            buffer_after_seconds=ev.after, execution_id=authority._digest.hex(),
            execution_fence=scope.revision, policy_version='scope:'+str(scope.revision)+':'+scope.config_digest,
            execution_expires_at=min(scope.valid_until, authority._context.expires_at),
            slot_key=binding.intent.operation_id, occupancy_version=3, occupancy_revision=1,
            occupancy_state='held', buffer_policy_revision=ev.policy_revision,
            buffer_policy_digest=ev.buffer_digest(), occupancy_digest=ev.occupancy_digest(),
            occupancy_release_json=None)

    def _owned(self, cur, c, binding, record):
        if record is None: _reject()
        expected = self._expected(cur, c, binding)
        if any(type(record[k]) is not type(v) or record[k] != v for k,v in expected.items()): _reject()
        if record['state'] not in ('confirmed','claimed','unknown','applied','conflict','rejected'): _reject()
        if record['event_id'] != (binding.intent.event_id if record['state']=='applied' else None): _reject()

    def _holds(self, cur, c):
        return read_occupancy_v3_in_transaction(cur, clinic_id=self.clinic,
            professional_id=c.practitioner.professional_id, enabled=True, max_rows=self.host._limit)

    def _others(self, cur, c, binding, record):
        holds = self._holds(cur, c)
        if record is None: return holds
        self._owned(cur, c, binding, record)
        own = [h for h in holds if h.lane=='create' and h.evidence_id=='1'
               and h.occupancy==self._evidence(c, binding)]
        if len(own)!=1: _reject()
        return tuple(h for h in holds if h is not own[0])

    def appointments(self, cur, config, binding):
        c = self._configuration(cur, binding)
        if c != config: _reject()
        record = None if binding.source_event_digest == '0'*64 else self._record(cur, binding)
        if record is not None: self._source(cur, binding, terminal=record['state'] in ('applied','conflict','rejected'))
        # Expanded intervals preserve SECOND precision even for other lanes.
        return tuple(Appointment('shared:'+str(n), 'shared-hold', h.occupancy.professional,
            h.occupancy.unit, h.occupied_start, h.occupied_end)
            for n,h in enumerate(self._others(cur, c, binding, record)))

    def check(self, cur, binding):
        c = self._configuration(cur, binding)
        record = None if binding.source_event_digest == '0'*64 else self._record(cur, binding)
        if record is not None:
            self._source(cur, binding, terminal=record['state'] in ('applied','conflict','rejected'))
            self._owned(cur, c, binding, record)
        # Vacancy is evaluated separately by provider; recovery checks provenance.
        self._others(cur, c, binding, record)
        return True

    def prepare(self, cur, binding):
        c = self._configuration(cur, binding)
        self._source(cur, binding)
        if getattr(binding,'episode_id',None) is not None:
            # Defense in depth: staging cannot rely on a prior Python caller's
            # admission verdict. Recheck under the same contact/resource locks,
            # excluding only this exact source row verified immediately above.
            self._released_predecessors(cur,c,require_history=True,exclude_verified=binding)
        record = self._record(cur, binding)
        others = self._others(cur, c, binding, record)
        if any(overlaps(self._evidence(c, binding), h.occupancy) for h in others): _reject()
        if record is not None:
            if record['state'] != 'confirmed': _reject()
            return
        expected = self._expected(cur, c, binding)
        expected.update(state='confirmed', event_id=None)
        columns = ('clinic_id','booking_id',*_ORIGIN_COLUMNS)
        values = (self.clinic, binding.intent.booking_id, *(expected[k] for k in _ORIGIN_COLUMNS))
        cur.execute('INSERT INTO trinity_test_booking_claim ('+','.join(columns)+') VALUES ('+
                    ','.join('%s' for _ in columns)+')', values)
        if cur.rowcount != 1: _reject()
        # Caller inserts its journal on THIS cursor; any later error rolls both back.

    def _journal(self, cur, binding):
        cur.execute(_SELECT+' FOR UPDATE', (self.clinic, binding.intent.operation_id))
        row = cur.fetchone()
        if not row or row[0] != _encode(binding): _reject()
        return row

    def _cas(self, cur, binding, record, state, event):
        cur.execute('UPDATE trinity_test_booking_claim SET state=%s,event_id=%s,updated_at=CLOCK_TIMESTAMP() '
            'WHERE clinic_id=%s AND booking_id=%s AND ROW('+','.join(_ORIGIN_COLUMNS)+
            ') IS NOT DISTINCT FROM ROW('+','.join('%s' for _ in _ORIGIN_COLUMNS)+') RETURNING booking_id',
            (state,event,self.clinic,binding.intent.booking_id,*(record[k] for k in _ORIGIN_COLUMNS)))
        if cur.fetchone() != (binding.intent.booking_id,): _reject()

    def claim(self, cur, binding, *, recovery=False):
        if type(recovery) is not bool: _reject()
        c = self._configuration(cur, binding)
        self._source(cur, binding)
        record = self._record(cur, binding)
        if record is None: _reject()
        others = self._others(cur, c, binding, record)
        journal = self._journal(cur, binding)
        if recovery:
            if record['state'] not in ('claimed','unknown') or journal[1] not in ('attempted','unknown'): _reject()
        elif (record['state']!='confirmed' or journal[1:3]!=('staged',0)
                or any(overlaps(self._evidence(c,binding),h.occupancy) for h in others)): _reject()
        self._cas(cur,binding,record,'unknown' if recovery else 'claimed',None)

    def finalize(self, cur, binding, outcome):
        c = self._configuration(cur, binding)
        self._source(cur, binding)
        record = self._record(cur, binding)
        if record is None: _reject()
        self._others(cur,c,binding,record)
        journal = self._journal(cur,binding)
        if (record['state'] not in ('claimed','unknown') or journal[1] not in ('attempted','unknown')
                or type(outcome) is not WriteOutcome or outcome.event_id!=binding.intent.event_id
                or outcome.state not in ('applied','unknown','conflict','rejected')
                or (outcome.state=='applied' and not outcome.etag)): _reject()
        self._cas(cur,binding,record,outcome.state,binding.intent.event_id if outcome.state=='applied' else None)
