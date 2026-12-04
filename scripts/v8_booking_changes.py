"""Native V8 change episodes. Existing booking evidence never authorizes a change.

The ports are trusted application capabilities, not caller-supplied web input.
Only a fresh signed request opens an episode. It cannot itself PATCH or DELETE.
Import and disabled coordinators perform no I/O. Existing sessions/claims remain
immutable: successful changes update a separately versioned projection only.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re


PROTECTED_SESSION = 'v8s-solo-20261119-a'
TERMINAL = frozenset(('APPLIED', 'REJECTED', 'CONFLICT', 'EXPIRED', 'ABORTED'))
PHASES = TERMINAL | frozenset(('CANCEL_REVIEW', 'OFFERED', 'PATIENT_REVIEW',
    'PROFESSIONAL_REVIEW', 'READY', 'ATTEMPTED', 'UNKNOWN'))
_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z')
_HASH = re.compile(r'[0-9a-f]{64}\Z')


def instant(value):
    if type(value) is str:
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Aware time required')
    return value.astimezone(timezone.utc)


def iso(value):
    return instant(value).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
        allow_nan=False, default=lambda v: iso(v)).encode('ascii')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def origin_document(origin):
    from .v8_booking_origin import BookingOrigin
    if type(origin) is not BookingOrigin:
        raise ValueError('Verified native booking origin required')
    return json.loads(canonical(asdict(origin)))


@dataclass(frozen=True)
class ChangePolicy:
    """Explicit new-episode policy. It does not turn the old CREATE grant on."""
    allowed_session_ids: frozenset
    self_review_approved: bool = False
    episode_ttl: timedelta = timedelta(minutes=5)
    any_session: bool = False   # multi-patient mode: every non-protected v8s- session, never the protected one

    def permits(self, origin):
        try:
            origin_document(origin)
            return (type(self.allowed_session_ids) is frozenset
                and (origin.session_id in self.allowed_session_ids
                     or self.any_session is True and origin.session_id.startswith('v8s-'))
                and origin.session_id != PROTECTED_SESSION
                and type(self.self_review_approved) is bool
                and (origin.patient_sender != origin.professional_sender or self.self_review_approved)
                and timedelta(seconds=30) <= self.episode_ttl <= timedelta(hours=1))
        except Exception:
            return False


@dataclass(frozen=True)
class CalendarObservation:
    origin_sha256: str
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    etag: str = field(repr=False)
    starts_at: datetime
    ends_at: datetime
    observed_at: datetime
    confirmed: bool = True
    provider_fingerprint: str | None = None


@dataclass(frozen=True)
class CurrentBooking:
    origin_sha256: str
    session_id: str
    booking_id: str
    revision: int
    calendar_id: str = field(repr=False)
    event_id: str = field(repr=False)
    etag: str = field(repr=False)
    starts_at: datetime
    ends_at: datetime
    active: bool
    pending_change: bool
    current_sha256: str
    source_change_id: str | None = None
    provider_intent_sha256: str | None = None


@dataclass(frozen=True)
class ChangeIntent:
    change_id: str
    kind: str
    session_id: str
    origin_sha256: str
    booking_id: str
    booking_revision: int
    clinic_id: str
    calendar_id: str = field(repr=False)
    professional_id: str
    unit_id: str
    event_id: str = field(repr=False)
    expected_etag: str = field(repr=False)
    old_starts_at: datetime
    old_ends_at: datetime
    target_starts_at: datetime | None
    target_ends_at: datetime | None
    expires_at: datetime
    intent_sha256: str
    expected_provider_fingerprint: str | None = None


@dataclass(frozen=True)
class ChangeOutcome:
    state: str
    event_id: str | None = field(default=None, repr=False)
    etag: str | None = field(default=None, repr=False)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    operation_sha256: str | None = None
    observed_at: datetime | None = None
    provider_fingerprint: str | None = None


def observed(origin, current, proof, *, now):
    """The trusted Calendar adapter already checked event owner/private props."""
    try:
        now = instant(now)
        starts, ends = (origin.starts_at, origin.ends_at) if current is None else (
            current.starts_at, current.ends_at)
        return (type(proof) is CalendarObservation and proof.confirmed is True
            and (proof.origin_sha256, proof.calendar_id, proof.event_id)
                == (origin.origin_sha256, origin.calendar_id, origin.event_id)
            and type(proof.etag) is str and 1 <= len(proof.etag) <= 512
            and type(proof.provider_fingerprint) is str and bool(_HASH.fullmatch(proof.provider_fingerprint))
            and not any(c in proof.etag for c in '\r\n\0')
            and (instant(proof.starts_at), instant(proof.ends_at)) == (instant(starts), instant(ends))
            and timedelta(0) <= now-instant(proof.observed_at) <= timedelta(seconds=5)
            and (current is None or (type(current) is CurrentBooking
                and (current.origin_sha256,current.session_id,current.booking_id,current.calendar_id,current.event_id)
                    == (origin.origin_sha256,origin.session_id,origin.booking_id,origin.calendar_id,origin.event_id)
                and type(current.revision) is int and current.revision>=0 and current.active is True
                and current.pending_change is False and current.etag == proof.etag
                and (current.provider_intent_sha256 is None
                    or current.provider_intent_sha256 == proof.provider_fingerprint))))
    except Exception:
        return False


def _slots(options, *, now, duration):
    if type(options) not in (tuple, list) or not 1 <= len(options) <= 3:
        raise ValueError('One to three complete slots required')
    rows = []
    for value in options:
        if type(value) is not dict or set(value) != {'slot_id', 'start', 'end'}:
            raise ValueError('Complete slot required')
        if not _REF.fullmatch(value['slot_id']):
            raise ValueError('Slot identity required')
        start, end = instant(value['start']), instant(value['end'])
        if not now+timedelta(minutes=5) < start < end <= now+timedelta(days=2) or end-start != duration:
            raise ValueError('Future same-duration slot required')
        rows.append(dict(slot_id=value['slot_id'], start=iso(start), end=iso(end)))
    if (len({x['slot_id'] for x in rows}) != len(rows) or len({x['start'] for x in rows}) != len(rows)
            or rows != sorted(rows, key=lambda x: x['start'])):
        raise ValueError('Distinct chronological options required')
    return rows


def new_operation(origin, current, proof, event, *, change_id, policy, options=(), now):
    """Pure draft, not authority. Store must persist the signed request atomically."""
    now = instant(now)
    if (not policy.permits(origin) or not observed(origin, current, proof, now=now)
            or not _REF.fullmatch(change_id) or event.get('kind') not in ('REQUEST_CANCEL','REQUEST_RESCHEDULE')
            or event.get('sender_digest') != origin.sender_digest
            or not _HASH.fullmatch(event.get('event_digest', ''))
            or not instant(origin.verified_at) < instant(event['timestamp']) <= now+timedelta(seconds=30)
            or now-instant(event['timestamp']) >= timedelta(hours=24)
            or event['event_digest'] in (origin.selection_event_digest, origin.confirmation_event_digest,
                                       origin.professional_event_digest)):
        raise PermissionError('New signed change request required')
    kind = 'CANCEL' if event['kind'] == 'REQUEST_CANCEL' else 'RESCHEDULE'
    starts, ends = instant(proof.starts_at), instant(proof.ends_at)
    expires = min(now+policy.episode_ttl, instant(event['timestamp'])+timedelta(hours=24), starts)
    if expires <= now or starts <= now:
        raise PermissionError('Future booking and current request required')
    choices = [] if kind == 'CANCEL' else _slots(options, now=now, duration=ends-starts)
    revision = 0 if current is None else current.revision
    # A new authenticated packet opens only its actual recipient's 24h window.
    # In the explicitly approved solo test both roles are that same phone; this
    # does not supply the independent professional APPROVE action.
    professional_window = event['timestamp'] if origin.professional_sender==origin.patient_sender else origin.professional_event_at
    intent = dict(change_id=change_id, kind=kind, session_id=origin.session_id,
        clinic_id=origin.clinic_id, origin_sha256=origin.origin_sha256, booking_id=origin.booking_id,
        booking_revision=revision, calendar_id=origin.calendar_id, professional_id=origin.professional_id,
        unit_id=origin.unit_id, event_id=origin.event_id, expected_etag=proof.etag,
        old_starts_at=iso(starts), old_ends_at=iso(ends), opened_at=iso(now), expires_at=iso(expires),
        expected_provider_fingerprint=proof.provider_fingerprint,
        request_event_digest=event['event_digest'], request_provider_id=event['provider_event_id'],
        request_at=iso(event['timestamp']), original_proof_digests=[origin.selection_event_digest,
            origin.confirmation_event_digest, origin.professional_event_digest],
        original_verified_at=iso(origin.verified_at), professional_window_at=iso(professional_window),
        patient_sender=origin.patient_sender, professional_sender=origin.professional_sender,
        phone_id=origin.phone_id, self_review_approved=policy.self_review_approved, options=choices)
    intent['request_sha256'] = digest(intent)
    state = dict(selected_slot=None, selection_event_digest=None, confirmation_event_digest=None,
        professional_event_digest=None, patient_last_user_at=iso(event['timestamp']),
        professional_last_user_at=iso(professional_window))
    return dict(intent=intent, state=state, phase='CANCEL_REVIEW' if kind=='CANCEL' else 'OFFERED', revision=0)


def transition(operation, event, *, now):
    """Apply one already authenticated and canonical-prompt-bound action."""
    now = instant(now)
    intent, state = operation['intent'], deepcopy(operation['state'])
    if now >= instant(intent['expires_at']):
        return dict(phase='EXPIRED', state=state)
    if operation['phase'] in TERMINAL or operation['phase'] in ('READY','ATTEMPTED','UNKNOWN'):
        raise PermissionError('Episode cannot accept another choice')
    if (event['event_digest'] in [intent['request_event_digest'], *intent['original_proof_digests'],
            state['selection_event_digest'], state['confirmation_event_digest'], state['professional_event_digest']]
            or not instant(intent['request_at']) <= instant(event['timestamp']) <= now+timedelta(seconds=30)):
        raise PermissionError('Distinct new action required')
    stage = operation['phase']
    role, action = event['role'], event['action']
    if ((role,action)==('PATIENT','ABORT') and stage in ('CANCEL_REVIEW','PATIENT_REVIEW')
            or (role,action)==('PROFESSIONAL_TEST','REJECT') and stage=='PROFESSIONAL_REVIEW'):
        return dict(phase='ABORTED' if role=='PATIENT' else 'REJECTED', state=state)
    if stage=='CANCEL_REVIEW' and intent['kind']=='CANCEL' and (role,action)==('PATIENT','CONFIRM'):
        state['confirmation_event_digest'] = event['event_digest']; phase='READY'
    elif stage=='OFFERED' and intent['kind']=='RESCHEDULE' and (role,action)==('PATIENT','SELECT'):
        if event['choice'] not in {slot['slot_id'] for slot in intent['options']}:
            raise PermissionError('Current option required')
        state.update(selected_slot=event['choice'], selection_event_digest=event['event_digest']); phase='PATIENT_REVIEW'
    elif stage=='PATIENT_REVIEW' and (role,action)==('PATIENT','CONFIRM'):
        if event['choice'] != state['selected_slot']:
            raise PermissionError('Current selection required')
        state['confirmation_event_digest'] = event['event_digest']; phase='PROFESSIONAL_REVIEW'
    elif stage=='PROFESSIONAL_REVIEW' and (role,action)==('PROFESSIONAL_TEST','APPROVE'):
        if event['choice'] != state['selected_slot']:
            raise PermissionError('Current selection required')
        state['professional_event_digest'] = event['event_digest']; phase='READY'
    else:
        raise PermissionError('Action not allowed in current phase')
    state['professional_last_user_at' if role=='PROFESSIONAL_TEST' else 'patient_last_user_at'] = iso(event['timestamp'])
    if intent['professional_sender']==intent['patient_sender']:
        state.update(patient_last_user_at=iso(event['timestamp']),professional_last_user_at=iso(event['timestamp']))
    return dict(phase=phase, state=state)


def write_intent(operation):
    if operation['phase'] not in ('READY','ATTEMPTED','UNKNOWN','APPLIED'):
        raise PermissionError('Explicit confirmations required')
    source, state = operation['intent'], operation['state']
    needed = ['confirmation_event_digest'] + (['selection_event_digest','professional_event_digest']
        if source['kind']=='RESCHEDULE' else [])
    proofs = [state[x] for x in needed]
    if (any(type(v) is not str or not _HASH.fullmatch(v) for v in proofs)
            or len(set(proofs)) != len(proofs)
            or any(v in source['original_proof_digests'] or v==source['request_event_digest'] for v in proofs)):
        raise PermissionError('Independent change proofs required')
    selected = None if source['kind']=='CANCEL' else next((x for x in source['options']
        if x['slot_id']==state['selected_slot']), None)
    if source['kind']=='RESCHEDULE' and selected is None:
        raise PermissionError('Bound selected target required')
    names=('change_id','kind','session_id','origin_sha256','booking_id','booking_revision','clinic_id',
        'calendar_id','professional_id','unit_id','event_id','expected_etag','expected_provider_fingerprint')
    values={name:source[name] for name in names}
    values.update(old_starts_at=instant(source['old_starts_at']),old_ends_at=instant(source['old_ends_at']),
        target_starts_at=instant(selected['start']) if selected else None,
        target_ends_at=instant(selected['end']) if selected else None,expires_at=instant(source['expires_at']))
    decision=digest(dict(domain='nexus-v8-change-decision-v1', request_sha256=source['request_sha256'],
        selection=selected, proofs={name:state[name] for name in needed}, **values))
    return ChangeIntent(**values,intent_sha256=decision)


def valid_outcome(intent, outcome, *, now, reconciliation=False):
    """DELETE after unknown + 404 is deliberately insufficient evidence."""
    if type(intent) is not ChangeIntent or type(outcome) is not ChangeOutcome:
        return False
    if outcome.state in ('REJECTED','CONFLICT'):
        return not reconciliation
    if outcome.state=='UNKNOWN':
        return True
    if outcome.state!='APPLIED' or (reconciliation and intent.kind=='CANCEL'):
        return False
    try:
        if (outcome.event_id!=intent.event_id or outcome.operation_sha256!=intent.intent_sha256
                or not timedelta(0)<=instant(now)-instant(outcome.observed_at)<=timedelta(seconds=5)):
            return False
        if intent.kind=='CANCEL':
            return outcome.starts_at is None and outcome.ends_at is None
        return (type(outcome.etag) is str and 0<len(outcome.etag)<=512
            and type(outcome.provider_fingerprint) is str and bool(_HASH.fullmatch(outcome.provider_fingerprint))
            and not any(c in outcome.etag for c in '\r\n\0')
            and (instant(outcome.starts_at),instant(outcome.ends_at))
                ==(intent.target_starts_at,intent.target_ends_at))
    except Exception:
        return False


class ChangeCoordinator:
    """Owner integration boundary; no automatic retry after a provider attempt.

    Calendar.execute_change must also hold the shared calendar/resource lock
    used by CREATE, independently check its own current change grant, and call
    admission immediately before PATCH/DELETE. The booking lock here is shared
    with briefing's final READ+SEND and is held outside any DB transaction.
    """
    def __init__(self, *, store, origin_loader, policy, calendar, app_secret, digest_key,
                 current_authority, enabled=False, clock=lambda:datetime.now(timezone.utc),
                 image_authority=None, sender=None):
        self.store,self.origin_loader,self.policy,self.calendar=store,origin_loader,policy,calendar
        self.app_secret,self.digest_key=app_secret,digest_key
        self.current_authority,self.enabled,self.clock=current_authority,enabled,clock
        self.image_authority,self.sender=image_authority,sender

    def _enabled(self):
        return self.enabled is True and self.current_authority() is True

    def open_request(self, session_id, raw, signature, *, change_id):
        if self.enabled is not True: return {'status':'DISABLED'}
        try:
            if not self._enabled(): return {'status':'DISABLED'}
            origin=self.origin_loader(session_id)
            if not self.policy.permits(origin): return {'status':'ORIGIN_OR_POLICY_DENIED'}
            from .v8_booking_change_protocol import inspect_incoming
            event=inspect_incoming(raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,
                clinic_id=origin.clinic_id,phone_id=origin.phone_id,sender=origin.patient_sender,now=self.clock())
            if event['kind'] not in ('REQUEST_CANCEL','REQUEST_RESCHEDULE'): return {'status':'IGNORED'}
            with self.store.booking_lock(origin.booking_id) as acquired:
                if not acquired:return {'status':'OTHER_WORKER_ACTIVE'}
                current=self.store.current_verified(origin)
                if current is not None and (not current.active or current.pending_change):
                    return {'status':'BOOKING_NOT_CHANGEABLE'}
                proof=self.calendar.read_current(origin,current)
                if not observed(origin,current,proof,now=self.clock()):return {'status':'CURRENT_EVENT_UNVERIFIED'}
                options=self.calendar.availability(origin,current) if event['kind']=='REQUEST_RESCHEDULE' else ()
                # Availability may take time: old observation cannot authorize even the opening draft.
                if not observed(origin,current,proof,now=self.clock()):return {'status':'READBACK_STALE'}
                operation=new_operation(origin,current,proof,event,change_id=change_id,policy=self.policy,
                    options=options,now=self.clock())
                if not self._enabled():return {'status':'DISABLED'}
                return self.store.open_once(origin,proof,operation,raw=raw,signature=signature)
        except Exception:return {'status':'CHANGE_REQUEST_UNAVAILABLE'}

    def apply_input(self,change_id,raw,signature):
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            operation=self.store.snapshot(change_id)
            if operation is None:return {'status':'NOT_FOUND'}
            from .v8_booking_change_protocol import verify_reply
            def verify(current,messages):
                event=verify_reply(current,messages,raw,signature,app_secret=self.app_secret,
                    digest_key=self.digest_key,now=self.clock())
                return event,transition(current,event,now=self.clock())
            return self.store.apply_once(operation,raw=raw,signature=signature,verify=verify)
        except Exception:return {'status':'CHANGE_INPUT_UNAVAILABLE'}

    def execute_ready(self,change_id):
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            operation=self.store.snapshot(change_id)
            if operation is None:return {'status':'NOT_FOUND'}
            if operation['phase']!='READY':return {'status':operation['phase']}
            origin=self.origin_loader(operation['intent']['session_id'])
            if not self.policy.permits(origin) or origin.origin_sha256!=operation['intent']['origin_sha256']:
                return {'status':'ORIGIN_OR_POLICY_DENIED'}
            from .v8_booking_change_protocol import verify_change_evidence
            with self.store.booking_lock(origin.booking_id) as acquired:
                if not acquired:return {'status':'OTHER_WORKER_ACTIVE'}
                if not verify_change_evidence(self.store,operation,app_secret=self.app_secret,
                        digest_key=self.digest_key,now=self.clock()):return {'status':'CHANGE_EVIDENCE_UNVERIFIED'}
                intent=write_intent(operation)
                if self.clock()>=intent.expires_at:return {'status':'EXPIRED'}
                claimed=self.store.claim_once(operation,intent)
                if claimed.get('status')!='CLAIMED':return claimed
                def admission(candidate):
                    return (candidate==intent and self._enabled() and self.clock()<intent.expires_at
                        and self.store.admit_claim(intent)
                        and verify_change_evidence(self.store,self.store.snapshot(change_id),
                            app_secret=self.app_secret,digest_key=self.digest_key,now=self.clock()))
                try:
                    outcome=self.calendar.execute_change(origin,intent,admission=admission)
                except Exception:outcome=ChangeOutcome('UNKNOWN')
                if not valid_outcome(intent,outcome,now=self.clock()):outcome=ChangeOutcome('UNKNOWN')
                return self.store.finish_once(intent,outcome)
        except Exception:return {'status':'CHANGE_RESULT_UNVERIFIED_NO_RETRY'}

    def reconcile(self,change_id,*,scheduled=False):
        """Only a READ for uncertain PATCH. Never repeat a write or settle unknown DELETE."""
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            operation=self.store.snapshot(change_id)
            if operation is None:return {'status':'NOT_FOUND'}
            if operation['phase'] not in ('ATTEMPTED','UNKNOWN'):return {'status':operation['phase']}
            intent=write_intent(operation)
            if intent.kind=='CANCEL':return {'status':'UNKNOWN_REQUIRES_REVIEW'}
            origin=self.origin_loader(intent.session_id)
            if (not self.policy.permits(origin) or origin.origin_sha256!=intent.origin_sha256
                    or origin.booking_id!=intent.booking_id):return {'status':'ORIGIN_OR_POLICY_DENIED'}
            with self.store.booking_lock(origin.booking_id) as acquired:
                if not acquired:return {'status':'OTHER_WORKER_ACTIVE'}
                if scheduled:
                    claim=self.store.claim_reconciliation_read(intent)
                    if claim.get('status')!='CLAIMED':return claim
                outcome=self.calendar.reconcile_change(origin,intent)
                if not valid_outcome(intent,outcome,now=self.clock(),reconciliation=True) or outcome.state!='APPLIED':
                    return {'status':'UNKNOWN_REQUIRES_REVIEW'}
                return self.store.finish_once(intent,outcome,reconciliation=True)
        except Exception:return {'status':'UNKNOWN_REQUIRES_REVIEW'}

    def dispatch_prompt(self,change_id):
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            operation=self.store.snapshot(change_id)
            if operation is None:return {'status':'NOT_FOUND'}
            # New requests and mutations use this same book lock. Keep it
            # across the final state check, media/line reads, POST and receipt
            # so an old APPLIED notice cannot race a superseding request.
            with self.store.booking_lock(operation['intent']['booking_id']) as acquired:
                if not acquired:return {'status':'OTHER_WORKER_ACTIVE'}
                operation=self.store.snapshot(change_id)
                if operation is None:return {'status':'NOT_FOUND'}
                return self._dispatch_locked(operation)
        except Exception:return {'status':'MESSAGE_RESULT_UNVERIFIED_NO_RETRY'}

    def _dispatch_locked(self,operation):
        change_id=operation['intent']['change_id']
        kinds={'CANCEL_REVIEW':'cancel_review','OFFERED':'offer','PATIENT_REVIEW':'patient_review',
            'PROFESSIONAL_REVIEW':'professional_review','APPLIED':'applied'}
        kind=kinds.get(operation['phase'],'status')
        if self.image_authority is None or not callable(self.sender):return {'status':'MEDIA_OR_TRANSPORT_UNAVAILABLE'}
        from .v8_booking_change_protocol import build_message
        existing=[m for m in self.store.messages(change_id) if m['phase']==operation['phase'] and m['kind']==kind]
        if len(existing)>1:return {'status':'MESSAGE_HISTORY_UNVERIFIED'}
        if existing and existing[0]['state']!='PLANNED':return {'status':existing[0]['state']}
        descriptor=existing[0]['presentation'] if existing else self.image_authority.resolve()
        recipient=operation['intent']['professional_sender' if kind=='professional_review' else 'patient_sender']
        message=build_message(operation,kind,self.digest_key,recipient,presentation=descriptor)
        if self.clock()>=message.expires_at:return {'status':'MESSAGE_WINDOW_CLOSED'}
        planned=self.store.plan_once(message)
        if planned['status']!='PLANNED':return planned
        claimed=self.store.claim_message(message)
        if claimed['status']!='CLAIMED':return claimed
        def before_post():
            return self._enabled() and self.clock()<message.expires_at and self.store.admit_message(message)
        try:
            if not before_post():return self.store.finish_message(message,'REJECTED')
            result=self.sender(message,not_after=message.expires_at,before_post=before_post)
            state=result.get('state') if type(result) is dict else getattr(result,'state',None)
            provider=result.get('provider_id') if type(result) is dict else getattr(result,'provider_id',None)
            if state not in ('ACCEPTED','REJECTED'):state,provider='UNKNOWN',None
        except Exception:state,provider='UNKNOWN',None
        return self.store.finish_message(message,state,provider)

    def receive(self,session_id,raw,signature,*,change_id=None):
        """Called after the ordinary V8 ingress committed the signed raw packet."""
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            origin=self.origin_loader(session_id)
            if not self.policy.permits(origin):return {'status':'ORIGIN_OR_POLICY_DENIED'}
            from .v8_booking_change_protocol import inspect_incoming
            event=None
            for sender in dict.fromkeys((origin.patient_sender,origin.professional_sender)):
                try:
                    event=inspect_incoming(raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,
                        clinic_id=origin.clinic_id,phone_id=origin.phone_id,sender=sender,now=self.clock())
                    break
                except PermissionError:continue
            if event is None:return {'status':'CHANGE_INPUT_UNAVAILABLE'}
            if event['kind'] in ('REQUEST_CANCEL','REQUEST_RESCHEDULE'):
                identity=change_id or 'v8change-'+digest([session_id,event['event_digest']])[:48]
                return self.open_request(session_id,raw,signature,change_id=identity)
            if event['kind']=='ACTION':
                current=self.store.current_verified(origin)
                if current is None or not current.pending_change:return {'status':'STALE_CHANGE_ACTION'}
                pending=self.store.pending_for_session(session_id)
                return self.apply_input(pending['intent']['change_id'],raw,signature) if pending else {'status':'STALE_CHANGE_ACTION'}
            if event['kind']=='STATUS':return self.store.record_receipt(origin,raw,signature)
            return {'status':'IGNORED'}
        except Exception:return {'status':'CHANGE_INPUT_UNAVAILABLE'}

    def tick(self,change_id):
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._enabled():return {'status':'DISABLED'}
            operation=self.store.snapshot(change_id)
            if operation is None:return {'status':'NOT_FOUND'}
            if operation['phase']=='READY':return self.execute_ready(change_id)
            if operation['phase'] in ('ATTEMPTED','UNKNOWN'):
                return (self.reconcile(change_id,scheduled=True) if operation['intent']['kind']=='RESCHEDULE'
                        else {'status':'UNKNOWN_REQUIRES_REVIEW'})
            if operation['phase'] not in TERMINAL and self.clock()>=instant(operation['intent']['expires_at']):
                return self.store.expire_once(operation)
            return self.dispatch_prompt(change_id)
        except Exception:return {'status':'CHANGE_UNAVAILABLE'}
