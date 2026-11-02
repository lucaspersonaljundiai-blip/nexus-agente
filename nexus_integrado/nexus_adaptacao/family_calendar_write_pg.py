"""Default-off CREATE journal adapter; no connections, schema or jobs at import.

Host supplies a trusted DB-API connection factory (context commits on exit),
approved slot->WriteIntent mapping, and occupancy_authority(binding). The latter
MUST hold the existing shared scheduling authority across commits/provider I/O
and yield check(cursor, binding): True only with current mapping, availability,
consent and worker authority. This module creates NO competing occupancy store.
These injected trusted capabilities are not authentication from request fields.

The opt-in ingest gate must first persist a NEW confirmed source with empty reply,
NULL reply_payload and delivery_state='none'. Legacy queued/sent fictional
confirmations cannot be promoted. Host mapping/occupancy integration remains required.
Only applied+outbox commit releases the existing sender. No message is sent.
Unknown/recovered attempted work uses GET reconciliation only, even on 404.
"""
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import hashlib
import json
import re

from .calendar_write_candidate import CalendarWriteCandidate, WriteIntent, WriteOutcome

_HEX = re.compile(r'[0-9a-f]{64}\Z')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_CONFIRMATION = 'Agendamento de teste confirmado na agenda. Nenhuma consulta clinica real.'
_SELECT = '''SELECT binding_json,state,revision,event_id,etag
 FROM nexus_family_calendar_writes WHERE clinic_id=%s AND operation_id=%s'''


class CalendarJournalRejected(ValueError):
    """Sanitized rejection; does not imply rollback of an uncertain commit."""


@dataclass(frozen=True)
class BookingBinding:
    intent: WriteIntent
    slot_id: str
    contact_digest: str
    source_event_digest: str
    offer_sha256: str
    mapping_revision: str
    availability_ref: str
    episode_id: str | None = None


@dataclass(frozen=True)
class JournalProgress:
    state: str
    persisted: bool
    confirmation_queued: bool = False
    # No token, provider exception, source text or outbound recipient returned.


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _validate(binding):
    if type(binding) is not BookingBinding or type(binding.intent) is not WriteIntent:
        raise CalendarJournalRejected('Trusted CREATE binding required')
    i = binding.intent
    if i.operation != 'create' or i.expected_etag is not None:
        raise CalendarJournalRejected('Only CREATE is supported')
    for value in (i.clinic_id, i.professional_id, i.unit_id, i.booking_id,
                  i.operation_id, binding.slot_id, binding.mapping_revision,
                  binding.availability_ref):
        if type(value) is not str or not _ID.fullmatch(value):
            raise CalendarJournalRejected('Invalid binding identifier')
    for value in (binding.contact_digest, binding.source_event_digest, binding.offer_sha256):
        if type(value) is not str or not _HEX.fullmatch(value):
            raise CalendarJournalRejected('Invalid source binding')
    if binding.episode_id is not None:
        _episode_template(binding)  # validates final identity, never grants consent
    if (type(i.calendar_id) is not str or not i.calendar_id
            or any(not isinstance(t, datetime) or t.tzinfo is None or t.utcoffset() is None
                   for t in (i.start, i.end)) or i.start >= i.end):
        raise CalendarJournalRejected('Explicit mapped interval required')


def _encode(binding):
    _validate(binding)
    value = asdict(binding)
    # Historical v1 bytes/fingerprints are never rewritten by a new default.
    if binding.episode_id is None:
        del value['episode_id']
    value['intent']['start'] = binding.intent.start.isoformat()
    value['intent']['end'] = binding.intent.end.isoformat()
    return _canonical(value)


def _decode(raw):
    value = json.loads(raw)
    value['intent']['start'] = datetime.fromisoformat(value['intent']['start'])
    value['intent']['end'] = datetime.fromisoformat(value['intent']['end'])
    value['intent'] = WriteIntent(**value['intent'])
    binding = BookingBinding(**value)
    if _encode(binding) != raw:
        raise CalendarJournalRejected('Stored binding is not canonical')
    return binding


def _episode_digest(binding):
    return hashlib.sha256(_canonical(['nexus-reservation-episode-v2',
        binding.intent.clinic_id,binding.contact_digest,binding.source_event_digest,
        binding.offer_sha256]).encode()).hexdigest()


def _episode_template(binding):
    """Return the unchanged persisted proposal; not a booking authority."""
    if binding.episode_id is None:
        return replace(binding,source_event_digest='0'*64,offer_sha256='0'*64)
    digest=_episode_digest(binding)
    if (binding.source_event_digest=='0'*64 or binding.offer_sha256=='0'*64
            or binding.episode_id!='ep2:'+digest
            or binding.intent.booking_id!=binding.episode_id
            or binding.intent.operation_id!='create2:'+digest):
        raise CalendarJournalRejected('Episode binding differs')
    legacy=hashlib.sha256(_canonical([binding.intent.clinic_id,binding.contact_digest,
        binding.mapping_revision,binding.slot_id]).encode()).hexdigest()
    return replace(binding,intent=replace(binding.intent,booking_id=legacy,operation_id=legacy),
        source_event_digest='0'*64,offer_sha256='0'*64,episode_id=None)


def finalize_episode(template, *, event_digest, offer_sha256):
    """Deterministic ID only: ingest still must persist and authorize the source."""
    _validate(template)
    if (template.episode_id is not None or template.source_event_digest!='0'*64
            or template.offer_sha256!='0'*64):
        raise CalendarJournalRejected('Preconfirmation proposal required')
    bound=replace(template,source_event_digest=event_digest,offer_sha256=offer_sha256)
    digest=_episode_digest(bound)
    bound=replace(bound,episode_id='ep2:'+digest,
        intent=replace(bound.intent,booking_id='ep2:'+digest,operation_id='create2:'+digest))
    _validate(bound)
    if _episode_template(bound)!=template:
        raise CalendarJournalRejected('Canonical proposal mapping required')
    return bound


class FamilyCalendarWritePG:
    def __init__(self, connection_factory, occupancy_authority, candidate_factory, *, enabled=False):
        if not all(callable(x) for x in (connection_factory, occupancy_authority, candidate_factory)):
            raise CalendarJournalRejected('Trusted dependencies required')
        self._connect = connection_factory
        self._authority = occupancy_authority
        self._candidate = candidate_factory
        self._enabled = enabled
        self._stage_initial_booking = None

    def _enabled_check(self):
        if self._enabled is not True:
            raise CalendarJournalRejected('Calendar journal disabled')

    def _read(self, cur, clinic, operation, *, lock=False):
        cur.execute(_SELECT + (' FOR UPDATE' if lock else ''), (clinic, operation))
        return cur.fetchone()

    @staticmethod
    def _begin(cur,check):
        scope=getattr(check,'__self__',check)
        begin=getattr(scope,'begin',None)
        if not callable(begin):
            raise CalendarJournalRejected('Cursor common-lock authority required')
        begin(cur)

    @staticmethod
    def _owner(check,name,*args,**kwargs):
        scope=getattr(check,'__self__',check)
        method=getattr(scope,name,None)
        if not callable(method):raise CalendarJournalRejected('Existing CREATE owner integration required')
        return method(*args,**kwargs)

    def _source(self, cur, binding, check, *, recovery=False):
        # Recovery/finalization proves ownership and immutable provenance, not
        # vacancy: a successful CREATE may itself appear in the busy snapshot.
        # No fallback to a weaker boolean when the host lacks this contract.
        validation = getattr(check, 'reconcile', None) if recovery else check
        if not callable(validation):
            raise CalendarJournalRejected('Explicit recovery authority required')
        i = binding.intent
        cur.execute('''SELECT b.confirmation_event_digest,b.confirmation_offer_snapshot,
          e.delivery_state,e.reply_text,e.reply_payload
          FROM nexus_family_pilot_bookings b JOIN nexus_family_pilot_events e
          ON e.clinic_id=b.clinic_id AND e.event_digest=b.confirmation_event_digest
          AND e.sender_digest=b.contact_digest
          WHERE b.clinic_id=%s AND b.slot_id=%s AND b.contact_digest=%s
          AND b.confirmation_event_digest=%s
          FOR UPDATE OF b,e''', (i.clinic_id, binding.slot_id, binding.contact_digest, binding.source_event_digest))
        row = cur.fetchone()
        if (not row or row[0] != binding.source_event_digest
                or row[2:] != ('none', '', None) or type(row[1]) is not str):
            raise CalendarJournalRejected('Fresh held confirmation source required')
        offer = json.loads(row[1])
        if (hashlib.sha256(row[1].encode()).hexdigest() != binding.offer_sha256
                or offer.get('clinic') != i.clinic_id
                or offer.get('contact') != binding.contact_digest
                or type(offer.get('options')) is not list
                or not any(type(x) is list and len(x) == 2 and x[0] == binding.slot_id
                           for x in offer['options']) or validation(cur, binding) is not True):
            raise CalendarJournalRejected('Source or scheduling authority rejected')

    @staticmethod
    def _progress(row):
        return JournalProgress(row[1], True, row[1] == 'applied')

    def prepare(self, binding):
        """Persist immutable mapped intent; never rewrite legacy confirmation.

        A commit exception returns uncertainty, not permission to call Calendar.
        Same binding is idempotent; source/booking uniqueness rejects a new ID.
        """
        self._enabled_check()
        _validate(binding)
        try:
            with self._authority(binding) as check:
                with self._connect() as conn, closing(conn.cursor()) as cur:
                    result = self.prepare_in_transaction(cur, binding, check)
                return JournalProgress(result.state, True, result.confirmation_queued)
        except CalendarJournalRejected:
            raise
        except Exception:
            return JournalProgress('unknown', False)

    def prepare_in_transaction(self, cur, binding, check):
        """Stage using the ingest cursor, without commit or provider calls.

        Trusted host must hold its shared occupancy authority until the caller's
        transaction commits. Exceptions MUST propagate to roll back ingest.
        persisted=False because this method cannot acknowledge the outer commit.
        """
        self._enabled_check()
        raw = _encode(binding)
        i = binding.intent
        self._begin(cur,check)
        old = self._read(cur, i.clinic_id, i.operation_id, lock=True)
        if old:
            if old[0] != raw:
                raise CalendarJournalRejected('Immutable intent conflict')
            return JournalProgress(old[1], False, old[1] == 'applied')
        self._owner(check,'prepare',cur,binding)
        self._source(cur, binding, check)
        cur.execute('''INSERT INTO nexus_family_calendar_writes
          (clinic_id,operation_id,booking_id,slot_id,contact_digest,
           source_event_digest,binding_json,fingerprint,state,revision)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'staged',0)''',
          (i.clinic_id,i.operation_id,i.booking_id,binding.slot_id,
           binding.contact_digest,binding.source_event_digest,raw,i.fingerprint))
        return JournalProgress('staged', False)

    def process(self, clinic_id, operation_id):
        """One claimed attempt, or GET-only recovery; no scheduler or auto-retry."""
        self._enabled_check()
        for value in (clinic_id, operation_id):
            if type(value) is not str or not _ID.fullmatch(value):
                raise CalendarJournalRejected('Invalid journal identity')
        try:
            with self._connect() as conn, closing(conn.cursor()) as cur:
                initial = self._read(cur, clinic_id, operation_id)
                if not initial:
                    raise CalendarJournalRejected('Prepared intent required')
                binding = _decode(initial[0])
                if (binding.intent.clinic_id, binding.intent.operation_id) != (clinic_id, operation_id):
                    raise CalendarJournalRejected('Stored identity mismatch')
            with self._authority(binding) as check:
                with self._connect() as conn, closing(conn.cursor()) as cur:
                    self._begin(cur,check)
                    row = self._read(cur, clinic_id, operation_id, lock=True)
                    if row[0] != initial[0]:
                        raise CalendarJournalRejected('Stored intent changed')
                    if row[1] in ('applied', 'conflict', 'rejected'):
                        result = self._progress(row)
                        action = None
                    else:
                        if row[1] not in ('staged', 'attempted', 'unknown'):
                            raise CalendarJournalRejected('Invalid journal state')
                        action = 'attempt' if row[1] == 'staged' else 'reconcile'
                        self._source(cur, binding, check, recovery=action == 'reconcile')
                        self._owner(check,'claim',cur,binding,recovery=action=='reconcile')
                        revision = row[2] + 1
                        cur.execute('''UPDATE nexus_family_calendar_writes
                          SET state=%s,revision=%s,attempted_at=COALESCE(attempted_at,CURRENT_TIMESTAMP),
                              updated_at=CURRENT_TIMESTAMP
                          WHERE clinic_id=%s AND operation_id=%s AND revision=%s''',
                          ('attempted' if action == 'attempt' else 'unknown', revision,
                           clinic_id,operation_id,row[2]))
                        if cur.rowcount != 1:
                            raise CalendarJournalRejected('Claim changed')
                if action is None:
                    return result
                # If the preceding commit fails or has an uncertain ACK, control
                # jumps to the exception handler: never construct/call candidate.
                def prewrite(intent):
                    if intent != binding.intent:
                        return False
                    with self._connect() as conn, closing(conn.cursor()) as cur:
                        self._begin(cur,check)
                        current = self._read(cur, clinic_id, operation_id, lock=True)
                        if not current or current[1:3] != ('attempted', revision):
                            return False
                        self._source(cur, binding, check)
                    return True
                candidate = self._candidate(binding, prewrite)
                if (type(candidate) is not CalendarWriteCandidate
                        or candidate.prewrite_check is not prewrite):
                    raise CalendarJournalRejected('Reviewed candidate and guard required')
                try:
                    outcome = getattr(candidate, action)(binding.intent)
                except Exception:
                    outcome = WriteOutcome('unknown', 'candidate_unavailable', binding.intent.event_id)
                if (type(outcome) is not WriteOutcome or outcome.event_id != binding.intent.event_id
                        or outcome.state not in ('applied', 'unknown', 'conflict', 'rejected')
                        or (outcome.state == 'applied' and not outcome.etag)):
                    outcome = WriteOutcome('unknown', 'invalid_outcome', binding.intent.event_id)
                with self._connect() as conn, closing(conn.cursor()) as cur:
                    self._begin(cur,check)
                    current = self._read(cur, clinic_id, operation_id, lock=True)
                    if not current or current[2] != revision or current[1] not in ('attempted', 'unknown'):
                        raise CalendarJournalRejected('Finalization claim changed')
                    self._source(cur, binding, check, recovery=True)
                    self._owner(check,'finalize',cur,binding,outcome)
                    if self._stage_initial_booking is not None:
                        self._stage_initial_booking(cur,binding,outcome)
                    cur.execute('''UPDATE nexus_family_calendar_writes
                      SET state=%s,event_id=%s,etag=%s,updated_at=CURRENT_TIMESTAMP
                      WHERE clinic_id=%s AND operation_id=%s AND revision=%s''',
                      (outcome.state,binding.intent.event_id,outcome.etag,
                       clinic_id,operation_id,revision))
                    if cur.rowcount != 1:
                        raise CalendarJournalRejected('Finalization changed')
                    if outcome.state == 'applied':
                        cur.execute('''UPDATE nexus_family_pilot_events
                          SET reply_text=%s,delivery_state='queued'
                          WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s
                          AND delivery_state='none' AND reply_text='' AND reply_payload IS NULL''',
                          (_CONFIRMATION,clinic_id,binding.source_event_digest,binding.contact_digest))
                        if cur.rowcount != 1:
                            raise CalendarJournalRejected('Confirmation no longer held')
                return JournalProgress(outcome.state, True, outcome.state == 'applied')
        except CalendarJournalRejected:
            # Could be AFTER an external attempt. Never claim provider rejection
            # or release occupation based on a local validation/commit failure.
            return JournalProgress('unknown', False)
        except Exception:
            return JournalProgress('unknown', False)

