"""Native V8 professional briefing: separate notification authority, no CREATE.

Import and the default disabled coordinator perform no I/O. The trusted ports
provide historical booking proof, a verified current booking projection, an
independent professional notification permit, and an ownership-checked fresh
Calendar GET. A committed send attempt is never repeated, even after timeout.
The transport must invoke ``before_post`` after its line/media reads and check
``not_after`` again immediately before the single POST.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from .v8_booking_origin import BookingOrigin
from .v8_session_image import validate_presentation


KINDS = ('PREVIEW', 'SCHEDULED')
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_PROVIDER = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
_LABELS = {
    'motive': {'avaliacao_ficticia': 'Avaliação', 'limpeza_ficticia': 'Limpeza',
               'revisao_ficticia': 'Revisão'},
    'visit': {'primeira_consulta': 'Primeira consulta', 'retorno': 'Retorno'},
    'exams': {'sim': 'Sim', 'nao': 'Não', 'nao_sei': 'Não sei'},
    'exam_kind': {'radiografia_ficticia': 'Radiografia',
                  'tomografia_ficticia': 'Tomografia', 'outro_exame_ficticio': 'Outro'},
}


def utcnow():
    return datetime.now(timezone.utc)


def aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


def at(value):
    value = datetime.fromisoformat(value.replace('Z', '+00:00')) if type(value) is str else value
    if not aware(value):
        raise ValueError('Aware timestamp required')
    return value.astimezone(timezone.utc)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


@dataclass(frozen=True)
class BookingPosition:
    """Output of the trusted current-projection reader, not historical proof."""
    origin_sha256: str
    booking_revision: int
    starts_at: datetime
    ends_at: datetime
    active: bool
    pending_change: bool
    state_sha256: str
    etag: str | None = field(default=None, repr=False)
    provider_intent_sha256: str | None = field(default=None, repr=False)

    def as_dict(self):
        return dict(origin_sha256=self.origin_sha256, booking_revision=self.booking_revision,
                    starts_at=at(self.starts_at).isoformat(), ends_at=at(self.ends_at).isoformat(),
                    active=self.active, pending_change=self.pending_change,
                    state_sha256=self.state_sha256, etag=self.etag,
                    provider_intent_sha256=self.provider_intent_sha256)

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != {
                'origin_sha256', 'booking_revision', 'starts_at', 'ends_at',
                'active', 'pending_change', 'state_sha256', 'etag', 'provider_intent_sha256'}:
            raise ValueError('Exact current booking position required')
        return cls(**dict(value, starts_at=at(value['starts_at']), ends_at=at(value['ends_at'])))


def valid_position(origin, position):
    return (type(origin) is BookingOrigin and type(position) is BookingPosition
            and position.origin_sha256 == origin.origin_sha256
            and type(position.booking_revision) is int and position.booking_revision >= 0
            and type(position.active) is bool and type(position.pending_change) is bool
            and type(position.state_sha256) is str and _HEX.fullmatch(position.state_sha256) is not None
            and aware(position.starts_at) and aware(position.ends_at)
            and position.ends_at - position.starts_at == origin.ends_at - origin.starts_at
            and (position.etag is None or type(position.etag) is str and 1 <= len(position.etag) <= 256)
            and (position.provider_intent_sha256 is None or type(position.provider_intent_sha256) is str
                 and _HEX.fullmatch(position.provider_intent_sha256) is not None)
            and (position.booking_revision == 0 or position.provider_intent_sha256 is not None)
            and (position.booking_revision != 0 or
                 (position.starts_at, position.ends_at) == (origin.starts_at, origin.ends_at)))


@dataclass(frozen=True)
class BriefingJob:
    job_key: str
    origin: BookingOrigin = field(repr=False)
    position: BookingPosition
    kind: str
    state: str
    not_before: datetime
    deadline: datetime
    payload_digest: str
    presentation: dict | None = field(default=None, repr=False)


@dataclass(frozen=True)
class NotificationPermit:
    """Explicit notification scope; never a Calendar mutation permission.

    The first native integration uses the separately signed professional
    APPROVE as the professional's own inbound window. A patient's later message
    cannot extend it. A future new-window proof needs its own verified adapter.
    """
    origin_sha256: str
    booking_revision: int
    recipient: str = field(repr=False)
    phone_id: str = field(repr=False)
    professional_last_user_at: datetime
    professional_event_digest: str
    expires_at: datetime


def original_professional_permit(job, *, authority_until, now):
    """Use only after the caller checks its current explicit notification flag."""
    if type(job) is not BriefingJob or not aware(now) or not aware(authority_until):
        return None
    origin = job.origin
    if type(origin) is not BookingOrigin or not aware(origin.professional_event_at):
        return None
    expiry = min(authority_until, origin.professional_event_at + timedelta(hours=24), job.deadline)
    if not origin.professional_event_at <= now < expiry:
        return None
    return NotificationPermit(origin.origin_sha256, job.position.booking_revision,
        origin.professional_sender, origin.phone_id, origin.professional_event_at,
        origin.professional_event_digest, expiry)


def permit_valid(job, permit, now):
    if type(job) is not BriefingJob or type(permit) is not NotificationPermit or not aware(now):
        return False
    origin = job.origin
    return (type(origin) is BookingOrigin and valid_position(origin, job.position)
            and type(permit.booking_revision) is int
            and (permit.origin_sha256, permit.booking_revision, permit.recipient, permit.phone_id,
                 permit.professional_last_user_at, permit.professional_event_digest)
            == (origin.origin_sha256, job.position.booking_revision, origin.professional_sender,
                origin.phone_id, origin.professional_event_at, origin.professional_event_digest)
            and aware(permit.expires_at)
            and permit.professional_last_user_at <= now < permit.expires_at
            <= min(permit.professional_last_user_at + timedelta(hours=24), job.deadline))


@dataclass(frozen=True)
class BriefingReadback:
    """Ownership/interval/status-checked GET from the dedicated read adapter."""
    origin_sha256: str
    booking_revision: int
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    booking_id: str
    starts_at: datetime
    ends_at: datetime
    observed_at: datetime
    confirmed: bool
    etag: str | None = field(default=None, repr=False)


def readback_valid(job, proof, now):
    if type(proof) is not BriefingReadback or type(job) is not BriefingJob or not aware(now):
        return False
    origin, position = job.origin, job.position
    return (valid_position(origin, position) and type(proof.booking_revision) is int
            and proof.confirmed is True and aware(proof.observed_at)
            and aware(proof.starts_at) and aware(proof.ends_at)
            and timedelta(0) <= now - proof.observed_at < timedelta(seconds=5)
            and (proof.origin_sha256, proof.booking_revision, proof.calendar_id, proof.event_id,
                 proof.booking_id, proof.starts_at, proof.ends_at)
            == (origin.origin_sha256, position.booking_revision, origin.calendar_id, origin.event_id,
                origin.booking_id, position.starts_at, position.ends_at)
            and (position.etag is None or proof.etag == position.etag))


def briefing_text(origin, kind, position):
    """Three clinical fields, controlled vocabulary; no names or free text."""
    if not valid_position(origin, position) or kind not in KINDS:
        raise ValueError('Verified booking and briefing kind required')
    answers = dict(origin.answers)
    if (len(answers) != len(origin.answers)
            or set(answers) not in ({'motive', 'visit', 'exams'}, {'motive', 'visit', 'exams', 'exam_kind'})
            or ('exam_kind' in answers) != (answers.get('exams') == 'sim')
            or any(value not in _LABELS[key] for key, value in answers.items())):
        raise ValueError('Complete reviewed questionnaire required')
    exams = _LABELS['exams'][answers['exams']]
    if 'exam_kind' in answers:
        exams += ' — ' + _LABELS['exam_kind'][answers['exam_kind']]
    when = position.starts_at.astimezone(ZoneInfo('America/Sao_Paulo'))
    title = ('Prévia do resumo para o profissional' if kind == 'PREVIEW'
             else 'Resumo para o profissional')
    value = (f'{title}\nClínica fictícia Lucas — Odontologia 🦷\n'
             f'Consulta: {when:%d/%m/%Y às %H:%M} (horário de Brasília).\n'
             f"Motivo: {_LABELS['motive'][answers['motive']]}\n"
             f"Tipo: {_LABELS['visit'][answers['visit']]}\nExames: {exams}")
    if kind == 'PREVIEW':
        value += '\nEsta prévia é separada do resumo agendado para 10 minutos antes.'
    if len(value) > 1024:
        raise ValueError('Image caption exceeds the supported limit')
    return value


def job_key(origin, position, kind):
    if not valid_position(origin, position) or kind not in KINDS:
        raise ValueError('Exact briefing identity required')
    return hashlib.sha256(canonical(['nexus-v8-native-briefing-v1', origin.session_id,
        origin.origin_sha256, position.booking_revision, kind]).encode()).hexdigest()


def payload_context(origin, position, kind):
    return canonical(dict(domain='nexus-v8-native-briefing-content-v1',
        origin_sha256=origin.origin_sha256, position=position.as_dict(), kind=kind,
        text=briefing_text(origin, kind, position)))


@dataclass(frozen=True)
class BriefingMessage:
    job: BriefingJob = field(repr=False)
    presentation: dict = field(repr=False)
    payload: dict = field(repr=False)


def build_briefing_message(job):
    if (type(job) is not BriefingJob or job.state != 'ATTEMPTED'
            or job.job_key != job_key(job.origin, job.position, job.kind)
            or not job.position.active or job.position.pending_change
            or not aware(job.not_before) or not aware(job.deadline)
            or not job.not_before < job.deadline <= job.position.starts_at
            or job.kind == 'SCHEDULED' and job.not_before != job.position.starts_at - timedelta(minutes=10)
            or type(job.payload_digest) is not str or _HEX.fullmatch(job.payload_digest) is None):
        raise ValueError('Bound attempted briefing required')
    presentation = validate_presentation(job.presentation)
    if presentation != job.presentation:
        raise ValueError('Canonical NIA presentation required')
    payload = dict(messaging_product='whatsapp', recipient_type='individual',
        to=job.origin.professional_sender, type='image',
        image=dict(id=presentation['media_id'], caption=briefing_text(job.origin, job.kind, job.position)))
    return BriefingMessage(job, presentation, payload)


def validate_briefing_message(message, *, recipient, phone_id):
    """Rebuild the whole image/caption payload, not merely its claimed hash."""
    if (type(message) is not BriefingMessage
            or (message.job.origin.professional_sender, message.job.origin.phone_id) != (recipient, phone_id)):
        raise ValueError('Private professional binding required')
    expected = build_briefing_message(message.job)
    if message.presentation != expected.presentation or message.payload != expected.payload:
        raise ValueError('Canonical briefing message required')
    return json.loads(canonical(expected.payload))


@dataclass(frozen=True)
class BriefingDelivery:
    """Only returned by an injected verifier of the original signed envelope."""
    clinic_id: str
    recipient: str = field(repr=False)
    phone_id: str = field(repr=False)
    provider_id: str = field(repr=False)
    event_digest: str
    state: str
    occurred_at: datetime


class SessionBriefingCoordinator:
    def __init__(self, store=None, *, notification_authority=None, readback=None,
                 image_authority=None, send=None, clock=utcnow, enabled=False):
        if type(enabled) is not bool or not callable(clock):
            raise ValueError('Explicit briefing enablement required')
        if enabled and (store is None or not all(callable(x) for x in
                (notification_authority, readback, send)) or not callable(getattr(image_authority, 'resolve', None))):
            raise ValueError('Explicit native briefing ports required')
        self.store, self.authority, self.readback = store, notification_authority, readback
        self.image, self.send, self.clock, self.enabled = image_authority, send, clock, enabled

    def run_once(self, *, limit=8):
        if not self.enabled:
            return {'status': 'DISABLED', 'results': []}
        if type(limit) is not int or not 1 <= limit <= 20:
            return {'status': 'DENIED', 'results': []}
        try:
            keys = self.store.list_ready(now=self.clock(), limit=limit)
            return {'status': 'CHECKED', 'results': [self.dispatch(key) for key in keys]}
        except Exception:
            return {'status': 'QUEUE_UNAVAILABLE', 'results': []}

    def dispatch(self, key):
        if not self.enabled:
            return 'DISABLED'
        try:
            job = self.store.load(key)
            if job is None:
                return 'NOT_REGISTERED'
            if job.state != 'PENDING':
                return 'ACCEPTED_NOT_DELIVERED' if job.state == 'ACCEPTED' else job.state
            with self.store.delivery_lock(job) as acquired:
                if acquired is not True:
                    return 'OTHER_OPERATION_ACTIVE'
                return self._dispatch_locked(job)
        except Exception:
            return 'EVIDENCE_UNAVAILABLE'

    def _dispatch_locked(self, job):
        now = self.clock()
        if not aware(now):
            return 'DENIED'
        if now < job.not_before:
            return 'NOT_DUE'
        if now >= job.deadline:
            self.store.expire_once(job)
            return 'EXPIRED'
        if self.store.current_status(job) == 'PENDING_CHANGE':
            return 'BOOKING_CHANGE_PENDING'
        if self.store.current_matches(job) is not True:
            self.store.cancel_unattempted(job)
            return 'BOOKING_CHANGED'
        permit = self.authority(job, now)
        if not permit_valid(job, permit, now):
            return 'NO_PROFESSIONAL_WINDOW'
        try:
            presentation = job.presentation or self.image.resolve()
            job = self.store.pin_presentation(job, presentation)
            if type(job) is not BriefingJob:
                return 'PRESENTATION_UNAVAILABLE'
            proof = self.readback(job.origin, job.position)
        except Exception:
            return 'READBACK_OR_IMAGE_UNAVAILABLE'
        now = self.clock()
        if not readback_valid(job, proof, now):
            return 'READBACK_UNVERIFIED'
        permit = self.authority(job, now)
        if (not job.not_before <= now < job.deadline or not permit_valid(job, permit, now)
                or self.store.current_matches(job) is not True):
            return 'NO_CURRENT_NOTIFICATION_AUTHORITY'
        not_after = min(job.deadline, permit.expires_at, proof.observed_at + timedelta(seconds=5),
                        at(job.presentation['expires_at']))
        if self.clock() >= not_after:
            return 'NOTIFICATION_WINDOW_ENDED'
        try:
            if self.store.claim_once(job) is not True:
                return 'HELD_OR_ALREADY_CLAIMED'
        except Exception:
            return 'CLAIM_UNCERTAIN_NO_SEND'

        def before_post():
            try:
                fresh = self.clock()
                decision = self.authority(job, fresh)
                return (self.enabled and job.not_before <= fresh < not_after
                        and readback_valid(job, proof, fresh) and permit_valid(job, decision, fresh)
                        and decision.expires_at >= not_after
                        and self.store.before_post(job) is True and self.clock() < not_after)
            except Exception:
                return False

        try:
            if not before_post():
                self.store.finish_once(job, outcome='CANCELLED', provider_id=None)
                return 'CANCELLED_NO_SEND'
            message = build_briefing_message(replace(job, state='ATTEMPTED'))
            result = self.send(message, not_after=not_after, before_post=before_post)
            outcome, provider = getattr(result, 'state', None), getattr(result, 'provider_id', None)
            if type(result) is dict:
                outcome, provider = result.get('state'), result.get('provider_id')
        except Exception:
            outcome, provider = 'UNKNOWN', None
        try:
            state = self.store.finish_once(job, outcome=outcome, provider_id=provider)
            return 'ACCEPTED_NOT_DELIVERED' if state == 'ACCEPTED' else state
        except Exception:
            return 'OUTCOME_UNCERTAIN_NO_RETRY'
