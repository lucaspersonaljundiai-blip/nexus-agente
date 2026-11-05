"""Unwired, default-off family CREATE owner on the EXISTING shared reservation.

No connections, credentials, sessions, grants, commits or provider calls. The
protected configuration repository authenticates the live operator + READ/WRITE
policy; persisted family confirmation is independent patient provenance. The
session digest identifies the producer; scope revision is its pinned policy
fence, NOT a newly issued session or a lease over provider I/O. All writers must
use this common lock/projection. SQL migration and real PG concurrency remain
external gates. Terminal CREATEs stay held; no change/release is implemented.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
import re

from .operator_pilot_scope_pg import OperatorApprovedConfigurationRepository
from .family_calendar_write_pg import _validate, _encode, _SELECT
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
        i = binding.intent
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
            WHERE b.clinic_id=%s AND b.slot_id=%s AND b.contact_digest=%s FOR UPDATE OF b,e''',
            (self.clinic, binding.slot_id, self.digest))
        row = cur.fetchone()
        if (not row or row[0] != binding.source_event_digest or type(row[1]) is not str
                or hashlib.sha256(row[1].encode()).hexdigest() != binding.offer_sha256): _reject()
        # Terminal recognition is provenance only, NEVER another CREATE grant.
        if not terminal and tuple(row[2:]) != ('none', '', None): _reject()
        from .google_oauth_pg_storage import _unique_object
        offer = json.loads(row[1], object_pairs_hook=_unique_object)
        template = replace(binding, source_event_digest='0'*64, offer_sha256='0'*64)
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
        record = self._record(cur, binding)
        others = self._others(cur, c, binding, record)
        if any(overlaps(self._evidence(c, binding), h.occupancy) for h in others): _reject()
        if record is not None:
            if record['state'] != 'confirmed': _reject()
            return
        expected = self._expected(cur, c, binding)
        expected.update(state='confirmed', event_id=None)
        # Finalization/release fields start at their schema NULL defaults.
        # The producer has no INSERT privilege on these independently owned fields.
        initial_columns = tuple(k for k in _ORIGIN_COLUMNS
                                if k not in ('event_id', 'occupancy_release_json'))
        columns = ('clinic_id','booking_id',*initial_columns)
        values = (self.clinic, binding.intent.booking_id, *(expected[k] for k in initial_columns))
        cur.execute('INSERT INTO trinity_test_booking_claim ('+','.join(columns)+') VALUES ('+
                    ','.join('%s' for _ in columns)+')', values)
        if cur.rowcount != 1: _reject()
        created = self._record(cur, binding)
        if (created is None or created['event_id'] is not None
                or created['occupancy_release_json'] is not None): _reject()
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
