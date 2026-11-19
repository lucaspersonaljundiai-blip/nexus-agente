"""Durable, explicit briefing work for the existing SOLO V8 test.

This module never starts a worker, creates a Calendar event, or constructs a
provider client.  A scheduled row is NOT_SCHEDULED unless an existing private
dispatcher is known to cover its delivery window.  Immediate PREVIEW and the
real SCHEDULED briefing have separate identities and cannot satisfy each other.

Notification authority and fresh Calendar READ are injected separately from
the finite booking/CREATE authority.  An attempt is committed before SEND;
uncertain attempts are never retried.  ACCEPTED is not delivery confirmation.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
from zoneinfo import ZoneInfo

from .v7_conversation import from_dict


_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_RUN = re.compile(r'nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_PROVIDER = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
KINDS = ('PREVIEW', 'SCHEDULED')
_LABELS = {
    'motive': {'avaliacao_ficticia': 'Avaliação', 'limpeza_ficticia': 'Limpeza',
               'revisao_ficticia': 'Revisão'},
    'visit': {'primeira_consulta': 'Primeira consulta', 'retorno': 'Retorno'},
    'exams': {'sim': 'Sim', 'nao': 'Não', 'nao_sei': 'Não sei'},
    'exam_kind': {'radiografia_ficticia': 'Radiografia',
                  'tomografia_ficticia': 'Tomografia', 'outro_exame_ficticio': 'Outro'},
}


def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class BookingEvidence:
    """A database-backed, exact reservation, not merely the patient's click."""
    run_id: str
    clinic_id: str
    sender_digest: str
    offer_ref: str
    operation_ref: str
    slot_id: str
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    starts_at: datetime
    answers: tuple = field(repr=False)


@dataclass(frozen=True)
class BriefingJob:
    evidence: BookingEvidence
    kind: str
    state: str
    not_before: datetime
    deadline: datetime
    payload_digest: str


@dataclass(frozen=True)
class CalendarReadback:
    """Returned only by the trusted READ adapter after checking event ownership."""
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    operation_ref: str
    starts_at: datetime
    observed_at: datetime
    confirmed: bool


@dataclass(frozen=True)
class VerifiedDelivery:
    """Output of an injected signature/phone/recipient verifier, never raw input."""
    provider_id: str = field(repr=False)
    sender_digest: str
    state: str


def briefing_text(evidence, kind):
    """Exactly three clinical fields; no patient name, phone, or free-text echo."""
    if type(evidence) is not BookingEvidence or kind not in KINDS or not _aware(evidence.starts_at):
        raise ValueError('Bound briefing required')
    answers = dict(evidence.answers)
    if (len(answers) != len(evidence.answers)
            or set(answers) not in ({'motive', 'visit', 'exams'},
                                    {'motive', 'visit', 'exams', 'exam_kind'})
            or ('exam_kind' in answers) != (answers.get('exams') == 'sim')
            or any(value not in _LABELS[key] for key, value in answers.items())):
        raise ValueError('Complete reviewed questionnaire required')
    exams = _LABELS['exams'][answers['exams']]
    if 'exam_kind' in answers:
        exams += ' — ' + _LABELS['exam_kind'][answers['exam_kind']]
    when = evidence.starts_at.astimezone(ZoneInfo('America/Sao_Paulo'))
    title = ('Prévia do briefing ao profissional — teste solo' if kind == 'PREVIEW'
             else 'Briefing ao profissional — teste solo')
    text = (f'{title}\nConsulta: {when:%d/%m/%Y às %H:%M} (horário de Brasília).\n'
            f"Motivo: {_LABELS['motive'][answers['motive']]}\n"
            f"Tipo: {_LABELS['visit'][answers['visit']]}\nExames: {exams}")
    if kind == 'PREVIEW':
        text += '\nEsta prévia é separada do briefing agendado para 10 minutos antes.'
    return text


def active_runtime_readback(runtime, evidence):
    """GET-only adapter for a notification inside the existing active pilot.

    The underlying V6 transport intentionally checks its current WRITE-scoped
    grant even for GET. This adapter never calls attempt/tick/CREATE and never
    extends that grant. After STOP, use a separately authorized READ adapter;
    this function fails closed rather than restoring CREATE to get a read.
    """
    from .v6_private_pilot_runtime import V6PrivateSoloRuntime
    from .v6_independent_booking import Request
    from nexus_integrado.nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate
    try:
        if (type(runtime) is not V6PrivateSoloRuntime or type(evidence) is not BookingEvidence
                or (runtime.config.run_id, runtime.binding['clinic_id'], runtime.sender_digest,
                    runtime.config.offer_ref, runtime.binding['calendar_id'])
                != (evidence.run_id, evidence.clinic_id, evidence.sender_digest,
                    evidence.offer_ref, evidence.calendar_id)
                or runtime.authority.current() is not True
                or not runtime.clock() < runtime.config.closes_at):
            return None
        request = Request(evidence.run_id,evidence.clinic_id,evidence.operation_ref,evidence.slot_id)
        intent = runtime.executor._resolve(request)
        candidate = runtime.executor._candidate
        if (type(candidate) is not CalendarWriteCandidate
                or (intent.calendar_id,intent.event_id,intent.operation_id,intent.start)
                != (evidence.calendar_id,evidence.event_id,evidence.operation_ref,evidence.starts_at)):
            return None
        outcome = candidate.reconcile(intent)
        observed = runtime.clock()
        if (runtime.authority.current() is not True or not observed < runtime.config.closes_at):
            return None
        return CalendarReadback(evidence.calendar_id,evidence.event_id,evidence.operation_ref,
            evidence.starts_at,observed,outcome.state == 'applied' and outcome.event_id == evidence.event_id)
    except Exception:
        return None


def dispatch_once(store, *, kind, notification_authority, readback, send,
                  clock=lambda: datetime.now(timezone.utc)):
    """One READ + at most one SEND, with no Calendar CREATE capability.

    `notification_authority(job)` must be a local, current permission for this
    exact solo recipient/phase.  It must not extend or reuse CREATE permission.
    `readback(evidence)` checks the existing event without writing it.
    `send(body)` is bound privately to that same authorized solo recipient.
    """
    if kind not in KINDS or not all(callable(x) for x in (notification_authority, readback, send, clock)):
        return 'DENIED'
    try:
        job = store.load(kind)
    except Exception:
        return 'EVIDENCE_UNAVAILABLE'
    if job is None:
        return 'NOT_REGISTERED'
    if job.state != 'PENDING':
        return 'ACCEPTED_NOT_DELIVERED' if job.state == 'ACCEPTED' else job.state
    now = clock()
    if not _aware(now):
        return 'DENIED'
    if now < job.not_before:
        return 'NOT_DUE'
    if now >= job.deadline:
        store.expire_once(job)
        return 'EXPIRED'
    if notification_authority(job) is not True:
        return 'NO_NOTIFICATION_AUTHORITY'
    try:
        proof = readback(job.evidence)
    except Exception:
        return 'READBACK_UNAVAILABLE'
    now = clock()
    expected = job.evidence
    if (type(proof) is not CalendarReadback or proof.confirmed is not True
            or (proof.calendar_id, proof.event_id, proof.operation_ref, proof.starts_at)
            != (expected.calendar_id, expected.event_id, expected.operation_ref, expected.starts_at)
            or not _aware(proof.observed_at) or not _aware(now)
            or not timedelta(0) <= now - proof.observed_at <= timedelta(seconds=5)):
        return 'READBACK_UNVERIFIED'
    if not job.not_before <= now < job.deadline or notification_authority(job) is not True:
        return 'NO_CURRENT_NOTIFICATION_AUTHORITY'
    # This commits ATTEMPTED and rechecks the exact database evidence. A lost
    # commit response cannot lead to a blind SEND or another attempt.
    try:
        claimed = store.claim_once(job)
    except Exception:
        return 'CLAIM_UNCERTAIN_NO_SEND'
    if claimed is not True:
        return 'HELD_OR_ALREADY_CLAIMED'
    try:
        now = clock()
        if (notification_authority(job) is not True or not _aware(now)
                or not job.not_before <= now < job.deadline
                or not timedelta(0) <= now - proof.observed_at <= timedelta(seconds=5)):
            store.finish_once(job, 'cancelled', None)
            return 'CANCELLED_NO_SEND'
        outcome, reference = send(briefing_text(job.evidence, job.kind))
    except Exception:
        outcome, reference = 'unknown', None
    try:
        result = store.finish_once(job, outcome, reference)
    except Exception:
        return 'OUTCOME_UNCERTAIN_NO_RETRY'
    return 'ACCEPTED_NOT_DELIVERED' if result == 'ACCEPTED' else result


class PgSoloBriefing:
    """Shared PostgreSQL queue; no phone, credential, or briefing body stored."""
    def __init__(self, connect, *, run_id, clinic_id, sender_digest, offer_ref, digest_key):
        if (not callable(connect) or type(run_id) is not str or not _RUN.fullmatch(run_id)
                or not run_id.startswith('nia-v6-v7-v8-')
                or any(type(x) is not str or not _REF.fullmatch(x) for x in (clinic_id, offer_ref))
                or type(sender_digest) is not str or not _DIGEST.fullmatch(sender_digest)
                or type(digest_key) is not bytes or len(digest_key) < 32):
            raise ValueError('Private solo binding required')
        self.connect, self.binding = connect, (run_id, clinic_id, sender_digest, offer_ref)
        self.key = digest_key

    @contextmanager
    def _tx(self):
        db = self.connect()
        with closing(db):
            if getattr(db, 'autocommit', None) is not False:
                raise ValueError('Transactional database required')
            with db, db.cursor() as cur:
                yield cur

    def _digest(self, value):
        return hmac.new(self.key, value.encode('utf-8'), hashlib.sha256).hexdigest()

    def _delivery_lock(self, cur, provider_digest):
        # Both finalization and webhook recording take this transaction lock.
        # Otherwise a callback can commit between a missing-receipt SELECT and
        # publication of the provider digest, leaving a real delivery unseen.
        lock_name = 'v8-solo-briefing:' + ':'.join((*self.binding, provider_digest))
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (lock_name,))

    def _evidence(self, cur):
        run, clinic, sender, offer = self.binding
        # The security-definer helper locks the run without granting the
        # notification process UPDATE access or any CREATE authority.
        cur.execute('SELECT fence_state,consent_current FROM nexus_v6_test.locked_run_state(%s) '
                    'WHERE clinic_id=%s', (run, clinic))
        guard = cur.fetchone()
        if guard not in (('RUNNING', True), ('CLOSED', True)):
            return None
        cur.execute("""SELECT b.operation_ref,b.slot_id,b.calendar_id,b.event_id,
                    o.options_json,c.state_json
                FROM nexus_v6_test.offers o
                JOIN nexus_v6_test.runs r ON r.run_id=o.run_id AND r.clinic_id=o.clinic_id
                JOIN nexus_v7_test.conversations c
                  ON (c.run_id,c.clinic_id,c.sender_digest)=(o.run_id,o.clinic_id,o.sender_digest)
                JOIN nexus_v7_test.medical_approvals a
                  ON (a.run_id,a.clinic_id,a.sender_digest,a.offer_ref,a.selected_slot,a.confirmation_event_digest)
                    =(o.run_id,o.clinic_id,o.sender_digest,o.offer_ref,o.selected_slot,o.confirmation_event_digest)
                JOIN nexus_v6_test.bookings b
                  ON b.run_id=o.run_id AND b.clinic_id=o.clinic_id AND b.slot_id=o.selected_slot
                     AND b.calendar_id=r.calendar_id AND b.state='CONFIRMED' AND b.event_id IS NOT NULL
                WHERE o.run_id=%s AND o.clinic_id=%s AND o.sender_digest=%s AND o.offer_ref=%s
                  AND o.state='CONFIRMED' AND o.selection_event_digest<>o.confirmation_event_digest
                  AND EXISTS (SELECT 1 FROM nexus_v6_test.outbound_attempts t
                     WHERE (t.run_id,t.clinic_id,t.sender_digest,t.offer_ref)
                         =(o.run_id,o.clinic_id,o.sender_digest,o.offer_ref)
                       AND t.menu_kind='RECEIPT' AND t.state='ACCEPTED')""", self.binding)
        row = cur.fetchone()
        if row is None:
            return None
        operation, slot, calendar, event, options, state = row
        expected_operation = 'v6-' + hashlib.sha256('\0'.join((*self.binding, slot)).encode()).hexdigest()
        if operation != expected_operation or type(event) is not str or not event:
            return None
        options = json.loads(options) if type(options) is str else options
        state = json.loads(state) if type(state) is str else state
        matching = [stamp for key, stamp in options if key == slot]
        if len(matching) != 1:
            return None
        starts = datetime.fromisoformat(matching[0])
        conversation = from_dict(state)
        if not _aware(starts) or not conversation.ready:
            return None
        evidence = BookingEvidence(*self.binding, operation, slot, calendar, event,
                                   starts, tuple(conversation.answers))
        briefing_text(evidence, 'SCHEDULED')
        return evidence

    def _payload_digest(self, evidence, kind):
        return self._digest(json.dumps((evidence.operation_ref, evidence.event_id,
            evidence.starts_at.isoformat(), briefing_text(evidence, kind)), ensure_ascii=False))

    def enqueue_once(self, *, kind='SCHEDULED', dispatcher_until=None):
        """Record the obligation; no scheduler or send is implied by this call.

        Supply dispatcher_until only for a real private process scheduled to
        cover [slot-10min, slot). PREVIEW is an explicit separate request.
        """
        if kind not in KINDS or dispatcher_until is not None and not _aware(dispatcher_until):
            return 'DENIED'
        with self._tx() as cur:
            evidence = self._evidence(cur)
            if evidence is None:
                return 'BOOKING_NOT_VERIFIED'
            cur.execute('SELECT clock_timestamp()')
            now = cur.fetchone()[0]
            due = now if kind == 'PREVIEW' else evidence.starts_at - timedelta(minutes=10)
            status = ('PENDING' if kind == 'PREVIEW' or (
                dispatcher_until is not None and dispatcher_until >= evidence.starts_at)
                else 'NOT_SCHEDULED')
            if now >= evidence.starts_at:
                status = 'EXPIRED'
            cur.execute("""INSERT INTO nexus_v7_test.solo_briefings
                (run_id,clinic_id,sender_digest,offer_ref,kind,operation_ref,slot_id,
                 not_before,deadline,payload_digest,state)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING""", (*self.binding, kind, evidence.operation_ref,
                    evidence.slot_id, due, evidence.starts_at, self._payload_digest(evidence, kind), status))
            cur.execute('SELECT state FROM nexus_v7_test.solo_briefings '
                        'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND kind=%s',
                        (*self.binding, kind))
            return cur.fetchone()[0]

    def load(self, kind):
        if kind not in KINDS:
            return None
        with self._tx() as cur:
            cur.execute('SELECT state,not_before,deadline,payload_digest FROM nexus_v7_test.solo_briefings '
                        'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND kind=%s',
                        (*self.binding, kind))
            row = cur.fetchone()
            if row is None:
                return None
            evidence = self._evidence(cur)
            if evidence is None or not hmac.compare_digest(row[3], self._payload_digest(evidence, kind)):
                raise ValueError('Briefing evidence unavailable')
            return BriefingJob(evidence, kind, *row)

    def activate_schedule_once(self, *, dispatcher_until):
        """Explicitly enable a stored obligation when an executor really exists."""
        if not _aware(dispatcher_until):
            return 'DENIED'
        with self._tx() as cur:
            evidence = self._evidence(cur)
            if evidence is None or dispatcher_until < evidence.starts_at:
                return 'NO_DISPATCH_WINDOW'
            cur.execute("""UPDATE nexus_v7_test.solo_briefings SET state='PENDING'
                WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s
                  AND kind='SCHEDULED' AND state='NOT_SCHEDULED'
                  AND payload_digest=%s AND clock_timestamp()<deadline RETURNING state""",
                (*self.binding, self._payload_digest(evidence, 'SCHEDULED')))
            row = cur.fetchone()
            return row[0] if row else 'NOT_ACTIVATED'

    def claim_once(self, job):
        with self._tx() as cur:
            evidence = self._evidence(cur)
            if evidence != job.evidence or not hmac.compare_digest(
                    job.payload_digest, self._payload_digest(evidence, job.kind)):
                return False
            cur.execute("""UPDATE nexus_v7_test.solo_briefings
                SET state='ATTEMPTED',attempted_at=clock_timestamp()
                WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND kind=%s
                  AND state='PENDING' AND payload_digest=%s
                  AND not_before<=clock_timestamp() AND clock_timestamp()<deadline
                RETURNING kind""", (*self.binding, job.kind, job.payload_digest))
            return cur.fetchone() == (job.kind,)

    def expire_once(self, job):
        with self._tx() as cur:
            cur.execute("""UPDATE nexus_v7_test.solo_briefings SET state='EXPIRED'
                WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND kind=%s
                  AND state='PENDING' AND deadline<=clock_timestamp()""", (*self.binding, job.kind))

    def finish_once(self, job, outcome, reference):
        valid_reference = type(reference) is str and _PROVIDER.fullmatch(reference)
        status = ('ACCEPTED' if outcome == 'accepted' and valid_reference else
                  'FAILED' if outcome == 'rejected' else
                  'CANCELLED' if outcome == 'cancelled' else 'UNKNOWN')
        digest = self._digest(reference) if status == 'ACCEPTED' else None
        with self._tx() as cur:
            if digest is not None:
                self._delivery_lock(cur, digest)
            cur.execute("""UPDATE nexus_v7_test.solo_briefings
                SET state=%s,provider_digest=%s,completed_at=clock_timestamp()
                WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND kind=%s
                  AND state='ATTEMPTED' AND payload_digest=%s RETURNING state""",
                (status, digest, *self.binding, job.kind, job.payload_digest))
            row = cur.fetchone()
            if row is None:
                return 'OUTCOME_UNCERTAIN_NO_RETRY'
            if status == 'ACCEPTED':
                cur.execute("""UPDATE nexus_v7_test.solo_briefings AS b
                    SET state=d.state,delivery_observed_at=d.observed_at
                    FROM nexus_v7_test.solo_briefing_deliveries AS d
                    WHERE (b.run_id,b.clinic_id,b.sender_digest,b.offer_ref,b.provider_digest)
                        =(d.run_id,d.clinic_id,d.sender_digest,d.offer_ref,d.provider_digest)
                      AND b.run_id=%s AND b.clinic_id=%s AND b.sender_digest=%s
                      AND b.offer_ref=%s AND b.kind=%s AND b.state='ACCEPTED'
                    RETURNING b.state""", (*self.binding, job.kind))
                delivered = cur.fetchone()
                if delivered is not None:
                    return delivered[0]
            return row[0]

    def record_delivery(self, *, raw, signature, verify_status):
        """Only a real signed, phone/recipient-bound status can mark DELIVERED."""
        if not callable(verify_status):
            return 'DENIED'
        try:
            event = verify_status(raw, signature)
            if (type(event) is not VerifiedDelivery or event.sender_digest != self.binding[2]
                    or event.state not in ('delivered', 'read', 'failed')
                    or type(event.provider_id) is not str or not _PROVIDER.fullmatch(event.provider_id)):
                return 'DENIED'
            status = 'FAILED' if event.state == 'failed' else 'DELIVERED'
            with self._tx() as cur:
                digest = self._digest(event.provider_id)
                self._delivery_lock(cur, digest)
                cur.execute("""INSERT INTO nexus_v7_test.solo_briefing_deliveries
                    (run_id,clinic_id,sender_digest,offer_ref,provider_digest,state)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (run_id,clinic_id,sender_digest,offer_ref,provider_digest)
                    DO UPDATE SET state=CASE
                        WHEN solo_briefing_deliveries.state='DELIVERED' OR EXCLUDED.state='DELIVERED'
                        THEN 'DELIVERED' ELSE 'FAILED' END,observed_at=clock_timestamp()
                    RETURNING state""", (*self.binding,digest,status))
                recorded = cur.fetchone()[0]
                cur.execute("""UPDATE nexus_v7_test.solo_briefings
                    SET state=%s,delivery_observed_at=clock_timestamp()
                    WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s
                      AND provider_digest=%s AND state IN ('ACCEPTED','FAILED') RETURNING state""",
                    (recorded, *self.binding, digest))
                row = cur.fetchone()
                if row is not None:
                    return row[0]
                cur.execute('SELECT state FROM nexus_v7_test.solo_briefings '
                            'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s '
                            'AND provider_digest=%s AND state=\'DELIVERED\'', (*self.binding,digest))
                already = cur.fetchone()
                return already[0] if already else 'STATUS_RECORDED_PENDING_MATCH'
        except Exception:
            return 'DENIED'
