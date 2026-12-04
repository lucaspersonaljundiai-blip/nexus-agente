"""Bounded Calendar execution for the separately persisted V8 business session.

The session is not a 24-hour V6 run. Each approved booking gets one short,
journalled execution epoch, using the original provision, START, ledger,
Calendar candidate, write gate and STOP. The legacy offer executor is never
invoked and no legacy offer or medical-approval row is manufactured.

The owner-only session store and ``session_authority(snapshot, request)`` are
trusted injected capabilities. That callback must check the actual signed
patient/professional inbox events and the global booking claim under its DB
lock. Digests supplied in a Python dictionary alone never authorize a write.
The worker must retain its global advisory leadership for this entire call.
No provider uncertainty or existing epoch is automatically replayed.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from types import SimpleNamespace

from .v6_calendar_candidate_adapter import V6CalendarCandidateAdapter
from .v6_independent_booking import Request, Outcome, execute
from .v6_private_pilot_config import SoloPilotConfig
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate, WriteIntent
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot
from nexus_integrado.nexus_adaptacao.rules import (
    Slot, ServiceProfile, Practitioner, OfferRequest, available_options,
)

_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
_BINDING = ("clinic_id", "calendar_id", "professional_id", "unit_id")
_CLOSED = "V7_RUN_CLOSED_CREATE_DISABLED"
_READY = "V7_PILOT_READY_COMMIT_ACK_NO_START"


def utcnow():
    return datetime.now(timezone.utc)


def _at(value):
    result = datetime.fromisoformat(value) if type(value) is str else value
    if type(result) is not datetime or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Aware time required")
    return result


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      default=lambda v: _at(v).isoformat())


def _hash(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


class CalendarUnavailable(PermissionError):
    """Only fixed local status codes; never retain a provider exception."""
    def __init__(self, status="UNAVAILABLE"):
        super().__init__(status)
        self.status = status


@dataclass(frozen=True)
class CalendarSlot:
    slot_id: str
    start: datetime
    end: datetime

    def __post_init__(self):
        if (type(self.slot_id) is not str or not _ID.fullmatch(self.slot_id)
                or _at(self.end) - _at(self.start) != timedelta(minutes=30)
                or self.start.second or self.start.microsecond):
            raise ValueError("Invalid configured test slot")

    @classmethod
    def parse(cls, value):
        if type(value) is cls:
            return value
        if type(value) is not dict or set(value) != {"slot_id", "start", "end"}:
            raise ValueError("Exact configured slot required")
        item = cls(value["slot_id"], _at(value["start"]), _at(value["end"]))
        return item

    def as_dict(self):
        return dict(slot_id=self.slot_id, start=self.start.isoformat(), end=self.end.isoformat())


def _slots(values):
    if type(values) not in (tuple, list) or not 1 <= len(values) <= 8:
        raise ValueError("Bounded configured candidates required")
    result = tuple(CalendarSlot.parse(value) for value in values)
    if len({s.slot_id for s in result}) != len(result) or len({s.start for s in result}) != len(result):
        raise ValueError("Distinct configured candidates required")
    return result


def _available(candidates, evidence, binding, service_id, now):
    if (type(evidence) is not GoogleBusySnapshot
            or (evidence.calendar_id, evidence.professional_id, evidence.unit_id)
            != tuple(binding[k] for k in ("calendar_id", "professional_id", "unit_id"))
            or not all(evidence.covers(s.start, s.end) for s in candidates)):
        raise CalendarUnavailable()
    evidence.require_fresh(now=now, max_age=timedelta(seconds=30))
    trusted = tuple(Slot(s.slot_id, service_id, binding["professional_id"], binding["unit_id"],
                         s.start, s.end, source_version="v8-configured-session") for s in candidates
                    if now + timedelta(minutes=5) < s.start < s.end <= now + timedelta(days=2))
    practitioner = Practitioner(binding["professional_id"], frozenset({"test"}), frozenset({service_id}))
    free = available_options(OfferRequest(service_id, "v6-solo-test", True),
        ServiceProfile(service_id, "test", 30, minimum_notice_minutes=5),
        {practitioner.professional_id: practitioner}, trusted, evidence.blockers, now=now)
    allowed = {s.slot_id for s in free}
    return tuple(s for s in candidates if s.slot_id in allowed)


def _booking_slot(snapshot, now, *, claimed=False):
    if (type(snapshot) is not dict or snapshot.get("phase") != ("BOOKING" if claimed else "APPROVED")
            or any(type(snapshot.get(k)) is not str or not snapshot[k] for k in
                   ("session_id", "patient_sender", "professional_sender", "phone_id", *_BINDING))
            or any(type(snapshot.get(k)) is not str or not _HEX.fullmatch(snapshot[k])
                   for k in ("binding_hash", "sender_digest"))
            or type(snapshot.get("generation")) is not int or snapshot["generation"] < 0
            or type(snapshot.get("revision")) is not int or snapshot["revision"] < 0
            or not _at(snapshot["confirmed_at"]) <= now < _at(snapshot["expires_at"])
            or type(snapshot.get("self_review_approved")) is not bool
            or snapshot["professional_sender"] == snapshot["patient_sender"]
               and snapshot["self_review_approved"] is not True):
        raise CalendarUnavailable("DENIED")
    state = snapshot["state"]
    proofs = tuple(state.get(k) for k in ("selection_event_digest", "confirmation_event_digest", "professional_event_digest"))
    if (any(type(x) is not str or not _HEX.fullmatch(x) for x in proofs)
            or len(set(proofs)) != 3 or not now < _at(state["professional_expires_at"])
            or not claimed and state.get("booking") is not None):
        raise CalendarUnavailable("DENIED")
    candidates = _slots(state["options"])
    selected = next((s for s in candidates if s.slot_id == state.get("selected_slot")), None)
    if selected is None or not now + timedelta(minutes=5) < selected.start < selected.end <= now + timedelta(days=2):
        raise CalendarUnavailable("CONFLICT")
    return selected


class OriginalCalendarProvider:
    """Actual original V6 dependencies; construction performs no provider I/O.

    Availability uses Events GET with the existing WRITE-vault grant, with
    current consent and exact TEST metadata. It does not claim that grant is
    read-only, enable CREATE, provision a run, or refresh access implicitly.
    """
    def __init__(self, env, *, clock=utcnow, service_id="solo-test"):
        from .v6_private_pilot_runtime import WORKER, owner_connection
        from .v6_private_credential_preflight import configuration
        from .v6_write_enrollment_policy_once import enrollment_payload
        from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
        from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
        from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
        from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
        if (env.get("NEXUS_V6_PRIVATE_PILOT_APPROVED") != "YES" or env.get("RENDER_SERVICE_ID") != WORKER
                or type(service_id) is not str or not _ID.fullmatch(service_id) or not callable(clock)):
            raise CalendarUnavailable("DISABLED")
        self.env, self.clock, self.service_id = dict(env), clock, service_id
        self.binding, (key, index) = configuration(env)
        self.connect = lambda: connect_v6_write(self.env["NEXUS_V6_PRIVATE_DATABASE_URL"])
        self.owner_connect = lambda: owner_connection(self.env)
        self.cipher = EnvelopeCipher(_KeyProvider(key))
        kw = dict(index_key=index, clock=clock, storage_profile="v6-isolated-v1")
        self.vault = PostgresWriteCredentialVault(self.connect, self.cipher, **kw)
        self.policies = PostgresWritePolicyRepository(self.connect, self.cipher, **kw)
        self.locator, _ = enrollment_payload(env)

    def matches(self, session):
        return all(session.get(k) == self.binding[k] for k in _BINDING)

    def _policy_expiry(self):
        # A narrow metadata SELECT lets an expired consent be reported separately
        # from an expired token; it is not sufficient authority for any GET/POST.
        with closing(self.connect()) as conn, conn.cursor() as cur:
            cur.execute("SELECT valid_until FROM nexus_v6_google_write_policy_v1.policies WHERE binding_hash=%s",
                        (self.locator,))
            row = cur.fetchone()
        if row is None:
            raise CalendarUnavailable("ACCESS_UNAVAILABLE")
        expiry = _at(row[0])
        if self.clock() >= expiry:
            raise CalendarUnavailable("ACCESS_RENEWAL_REQUIRED")
        return expiry

    def _read_access(self):
        from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
        from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import StoredWriteCredentialSnapshot
        from nexus_integrado.nexus_adaptacao.google_write_policy_pg import CurrentWritePolicy
        until = self._policy_expiry()
        before = self.clock()
        fields = {k: self.binding[k] for k in ("operator_id", "clinic_id", "calendar_id", "google_account")}
        scoped = fields | {k: self.binding[k] for k in ("professional_id", "unit_id")}
        deadline = min(until, before + timedelta(seconds=45))
        try:
            cancel = self.policies._load_binding(scoped, deadline, include_cancel=True)
            reschedule = self.policies._load_binding(scoped, deadline, include_reschedule=True)
            if (type(cancel) is not CurrentWritePolicy or type(reschedule) is not CurrentWritePolicy
                    or cancel.cancel_authorized is not False or reschedule.reschedule_authorized is not False):
                raise ValueError()
            policy = replace(cancel, cancel_authorized=False)
            if (policy != replace(reschedule, reschedule_authorized=False)
                    or any(getattr(policy, k) != v for k, v in scoped.items())
                    or policy.valid_until != until or policy.write_enrollment_authorized is not True
                    or policy.clinic_write_consented is not True or policy.paused is not False
                    or policy.revoked is not False or policy.refresh_authorized is not False
                    or type(policy.create_authorized) is not bool):
                raise ValueError()
        except Exception:
            raise CalendarUnavailable("ACCESS_UNAVAILABLE") from None
        try:
            credential = self.vault._load_access_binding(fields, deadline)
            if (type(credential) is not StoredWriteCredentialSnapshot
                    or any(getattr(credential, k) != v for k, v in fields.items())
                    or credential.granted_scopes != WRITE_SCOPES
                    or credential.credential_ref != policy.credential_ref
                    or credential.expires_at <= self.clock() + timedelta(minutes=2)
                    or not before <= self.clock() < deadline):
                raise ValueError()
        except Exception:
            raise CalendarUnavailable("TOKEN_UNAVAILABLE") from None
        return policy, credential

    def readback_create(self, intent):
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import TestCalendarGrant
        from .v8_native_calendar_transport import V8GoogleReadHTTPSClient
        if type(intent) is not WriteIntent or intent.operation!='create' or not self.matches(vars(intent)):
            raise CalendarUnavailable("DENIED")
        first = self._read_access()
        policy,credential = first
        grant = TestCalendarGrant(intent.clinic_id,intent.calendar_id,intent.professional_id,intent.unit_id,
            min(policy.valid_until,credential.expires_at),credential.access_token,tuple(credential.granted_scopes),True)
        def current():
            try:
                fresh=self._read_access()
                return fresh==first and fresh[1].access_token==credential.access_token
            except Exception:
                return False
        client=V8GoogleReadHTTPSClient(grant=grant,event_id=intent.event_id,current_authority=current,
                                     clock=self.clock,enabled=True)
        last=[0]
        def transport(request):
            result=client(request)
            last[0]=result.status
            return result
        candidate=CalendarWriteCandidate(grant,transport=transport,clock=self.clock,prewrite_check=lambda _:False)
        observed=candidate.reconcile(intent)
        if last[0] != 404:
            return observed,last[0],None
        # A missing event is not evidence of a missing booking unless the
        # very same credential still has access to the exact test calendar.
        # The metadata probe does not list any event contents.
        from .v7_private_provision import verify_calendar_metadata
        from urllib.error import HTTPError
        metadata=SimpleNamespace(start=intent.start,end=intent.end,calendar_summary="NEXUS — Testes")
        if not current():
            return observed,404,'SYNC_AUTH_ERROR'
        try:
            if verify_calendar_metadata(self.binding,metadata,credential) is not True:
                return observed,404,'SYNC_AUTH_ERROR'
        except HTTPError as error:
            status=error.code
            error.close()
            return observed,404,'SYNC_AUTH_ERROR' if status in (401,403,404) else 'UNAVAILABLE'
        except PermissionError:
            return observed,404,'SYNC_AUTH_ERROR'
        except Exception:
            return observed,404,'UNAVAILABLE'
        if not current():
            return observed,404,'SYNC_AUTH_ERROR'
        # Check again after validating calendar access. A late provider
        # create may already have become visible. Never issue another POST.
        last[0]=0
        observed=candidate.reconcile(intent)
        return observed,last[0],'ACCESS_VERIFIED' if current() else 'SYNC_AUTH_ERROR'

    def availability(self, candidates):
        from .v7_private_provision import verify_calendar_metadata
        from nexus_integrado.nexus_adaptacao.google_readonly import fetch_google_busy_snapshot
        candidates = _slots(candidates)
        first = self._read_access()
        start, end = min(s.start for s in candidates), max(s.end for s in candidates)
        if start <= self.clock() or end > self.clock() + timedelta(days=2):
            raise CalendarUnavailable("CANDIDATES_EXPIRED")
        metadata = SimpleNamespace(start=start, end=end, calendar_summary="NEXUS — Testes")
        if verify_calendar_metadata(self.binding, metadata, first[1]) is not True:
            raise CalendarUnavailable()
        evidence = fetch_google_busy_snapshot(calendar_id=self.binding["calendar_id"],
            professional_id=self.binding["professional_id"], unit_id=self.binding["unit_id"],
            period_start=start, period_end=end, bearer_token=first[1].access_token, fetched_at=self.clock())
        second = self._read_access()
        if second != first or second[1].access_token != first[1].access_token:
            raise CalendarUnavailable()
        slots = _available(candidates, evidence, self.binding, self.service_id, self.clock())
        return dict(status="AVAILABLE", slots=[s.as_dict() for s in slots],
                    checked_at=evidence.fetched_at.isoformat(), consent_until=first[0].valid_until.isoformat(),
                    credential_expires_at=first[1].expires_at.isoformat())

    def epoch_config(self, session, slot, *, run_id, offer_ref):
        if not self.matches(session):
            raise CalendarUnavailable("DENIED")
        policy, credential = self._read_access()
        now = self.clock()
        # Original constraints remain 5-20 min. This adapter deliberately uses
        # at most 10 min, and never extends consent or the business deadline.
        closes = min(now + timedelta(minutes=10), _at(session["expires_at"]) - timedelta(seconds=30),
                     policy.valid_until - timedelta(seconds=30), credential.expires_at - timedelta(minutes=3))
        if closes - now < timedelta(minutes=6):
            if policy.valid_until <= now + timedelta(minutes=6, seconds=30):
                raise CalendarUnavailable("ACCESS_RENEWAL_REQUIRED")
            raise CalendarUnavailable("WINDOW_TOO_SHORT")
        config = dict(run_id=run_id, offer_ref=offer_ref, recipient=session["patient_sender"],
            service_id=self.service_id, slot_id=slot.slot_id, start=slot.start.isoformat(), end=slot.end.isoformat(),
            opens_at=now.isoformat(), closes_at=closes.isoformat(), authority_until=(closes + timedelta(seconds=30)).isoformat(),
            calendar_summary="NEXUS — Testes")
        SoloPilotConfig.parse(_json(config), now=now)
        return config

    def _env(self, config, revision=None):
        result = self.env | {"NEXUS_V6_PILOT_CONFIG_JSON": _json(config)}
        if revision is not None:
            result["NEXUS_V6_PILOT_APPROVED_POLICY_REVISION"] = str(revision)
        return result

    def provision(self, config):
        from .v7_private_provision import provision_once
        receipt = {}
        result = provision_once(self._env(config), clock=self.clock, receipt=receipt)
        return result, receipt

    def runtime(self, config, revision):
        from .v6_private_pilot_runtime import V6PrivateSoloRuntime
        return V6PrivateSoloRuntime(self._env(config, revision), clock=self.clock)

    def stop(self, config, revision):
        from .v7_private_driver import stop_once
        parsed = SoloPilotConfig.parse(_json(config), now=_at(config["opens_at"]))
        return stop_once(self._env(config, revision), parsed, self.binding, policy_revision=revision)

    def _refresh_job(self):
        from .v6_private_write_refresh_once import V6PrivateWriteRefreshOnce
        fields = {k: self.binding[k] for k in ("operator_id", "clinic_id", "calendar_id", "google_account")}
        return V6PrivateWriteRefreshOnce(connect=self.owner_connect, vault=self.vault, cipher=self.cipher,
            fields=fields, policy_fields=fields | {k: self.binding[k] for k in ("professional_id", "unit_id")},
            locator=self.locator, client_id=self.env["NEXUS_GOOGLE_CLIENT_ID"], client_secret=self.env["NEXUS_GOOGLE_CLIENT_SECRET"])

    def refresh_eligibility(self):
        until = self._policy_expiry()
        if until <= self.clock() + timedelta(minutes=3):
            raise CalendarUnavailable("ACCESS_RENEWAL_REQUIRED")
        job = self._refresh_job()
        # These are the original closed-run, CREATE-off and idle-I/O gates.
        # This preflight does no mutation. execute() rechecks them itself.
        with job.tx() as cur:
            job.original = job.credential(cur)
            old, _, expiry = job.vault._decode_fields(job.fields, job.original)
            policy, now = job.policy(cur, refresh=False)
            if old.get("oauth_client_id") != job.client_id:
                raise CalendarUnavailable("ACCESS_UNAVAILABLE")
            if expiry > now - timedelta(minutes=2):
                return dict(status="WAIT_FOR_TOKEN_EXPIRY", not_before=(expiry + timedelta(minutes=2)).isoformat(),
                            consent_until=until.isoformat())
            # Fingerprint the stored encrypted version, never either token.
            version = hashlib.sha256(bytes(job.original[-2]) + bytes(job.original[-1])).hexdigest()
        return dict(status="ELIGIBLE", credential_version=version, credential_expires_at=expiry.isoformat(),
                    consent_until=policy[1].isoformat())

    def refresh_once(self, evidence):
        if self.env.get("NEXUS_V6_PRIVATE_REFRESH_APPROVED") != "YES":
            return "V6_REFRESH_DISABLED"
        current = self.refresh_eligibility()
        if current != evidence:
            return "V6_REFRESH_DENIED_BEFORE_CLAIM"
        return self._refresh_job().execute(approved=True)


class SessionAdmission:
    """Fresh session evidence + original run admission, with no provider I/O."""
    def __init__(self, *, store, snapshot, request, runtime, session_authority, clock):
        self.store, self.expected, self.request = store, _json(snapshot), request
        self.session_id, self.runtime = snapshot["session_id"], runtime
        self.session_authority, self.clock = session_authority, clock

    def session_current(self, req):
        try:
            if req != self.request:
                return False
            current = self.store.snapshot(self.session_id)
            if _json(current) != self.expected:
                return False
            slot = _booking_slot(current, self.clock(), claimed=True)
            claim = current["state"]["booking"]
            if (slot.slot_id != req.slot_id or type(claim) is not dict or claim.get("status") != "CLAIMED"
                    or (claim.get("run_id"), claim.get("operation_ref")) != (req.run_id, req.operation_ref)
                    or claim.get("event_id") is not None):
                return False
            return self.session_authority(current, req) is True
        except Exception:
            return False

    def authorize_under_lock(self, req):
        try:
            return (self.session_current(req) and self.runtime.authority.current() is True
                    and self.runtime.ledger.authorize_under_lock(req) is True
                    and self.session_current(req))
        except Exception:
            return False


class SessionCalendarAdapter:
    def __init__(self, *, provider, store, session_authority, clock=utcnow, enabled=False,
                 resource_lock=None):
        if type(enabled) is not bool or not callable(session_authority) or not callable(clock):
            raise ValueError("Private session capabilities required")
        self.provider, self.store, self.session_authority = provider, store, session_authority
        self.clock, self.enabled = clock, enabled
        if resource_lock is not None and not callable(resource_lock):
            raise ValueError('Private scheduling resource lock required')
        self.resource_lock = resource_lock
        self.slot_waitlist = None

    def availability(self, candidates, *, session=None):
        return self._availability(candidates,session=session)

    def availability_for_waitlist(self,candidates):
        """Read-only path for the ranked dispatcher, never a write admission."""
        return self._availability(candidates,dispatch_read=True)

    def _availability(self,candidates,*,session=None,dispatch_read=False):
        if not self.enabled:
            return {"status": "DISABLED", "slots": []}
        try:
            result = self.provider.availability(_slots(candidates))
            if self.slot_waitlist is not None and result.get('status')=='AVAILABLE':
                if dispatch_read:
                    result = dict(result, slots=[slot for slot in result['slots']
                        if self.slot_waitlist.permits(slot,session=session,_dispatch_read=True)])
                else:
                    result = dict(result, slots=[slot for slot in result['slots']
                        if self.slot_waitlist.permits(slot,session=session)])
            return result
        except CalendarUnavailable as exc:
            return {"status": exc.status, "slots": []}
        except Exception:
            return {"status": "UNAVAILABLE", "slots": []}

    def _record(self, session_id, epoch_id, phase, *, revision=None, outcome=None):
        result = self.store.record_epoch(session_id, epoch_id, phase=phase, policy_revision=revision, outcome=outcome)
        if type(result) is not dict or result.get("status") != "RECORDED":
            raise CalendarUnavailable("HOLD")

    def recover_interrupted_booking(self,snapshot):
        if not self.enabled or self.resource_lock is None:
            return 'NOT_ELIGIBLE'
        from .v8_calendar_reconcile import recover_interrupted_booking
        return recover_interrupted_booking(self.store,self.provider,snapshot,resource_lock=self.resource_lock)

    def recover_closed_epoch(self,snapshot):
        if not self.enabled or self.resource_lock is None:
            return 'HOLD'
        from .v8_calendar_reconcile import recover_closed_booking_epoch
        return recover_closed_booking_epoch(self.store,self.provider,snapshot,resource_lock=self.resource_lock)

    def reconcile_pending(self,snapshot):
        if not self.enabled or self.resource_lock is None:
            return 'HOLD'
        from .v8_calendar_reconcile import reconcile_booking
        return reconcile_booking(self.store,self.provider,snapshot,resource_lock=self.resource_lock,clock=self.clock)

    def book(self, snapshot):
        if not self.enabled:
            return {'status': 'DISABLED'}
        if self.resource_lock is None:
            return self._book_locked(snapshot)
        # Same external-calendar lock as native remapping, before any claim.
        # Contention is retryable only here, before any attempted effect.
        try:
            with self.resource_lock({name: snapshot[name] for name in _BINDING}) as acquired:
                if acquired is not True:
                    return {'status': 'WAIT_RESOURCE_LOCK'}
                return self._book_locked(snapshot)
        except Exception:
            return {'status': 'HOLD'}

    def _book_locked(self, snapshot):
        """One synchronous bounded epoch. Every repeated/uncertain claim holds.

        Returns CONFLICT only before either booking claim. A later conflict
        deliberately retains CLAIMED in the legacy journal and original STOP
        leaves HOLD. It is not represented as a completed or retryable booking.
        """
        if not self.enabled:
            return {"status": "DISABLED"}
        epoch_attempted = False
        try:
            snapshot = json.loads(_json(snapshot))
            selected = _booking_slot(snapshot, self.clock())
            if not self.provider.matches(snapshot) or _json(self.store.snapshot(snapshot["session_id"])) != _json(snapshot):
                return {"status": "DENIED"}
            # Ordinary stale availability is resolved before any global/V6 claim.
            if self.slot_waitlist is not None:
                if not self.slot_waitlist.permits(selected.as_dict(),session=snapshot):
                    return {'status':'CONFLICT'}
                available = self.availability([selected.as_dict()],session=snapshot)
            else:
                available = self.availability([selected.as_dict()])
            if available.get("status") != "AVAILABLE":
                return {"status": available.get("status", "UNAVAILABLE")}
            if selected not in tuple(CalendarSlot.parse(s) for s in available["slots"]):
                return {"status": "CONFLICT"}
            state = snapshot["state"]
            identity = _hash([snapshot["session_id"], snapshot["binding_hash"], snapshot["generation"], selected.as_dict(),
                state["selection_event_digest"], state["confirmation_event_digest"], state["professional_event_digest"]])
            epoch_id, run_id, operation = "v8epoch-" + identity[:32], "nia-v6-v7-epoch-" + identity[:24], "v8book-" + identity[:32]
            request = Request(run_id, snapshot["clinic_id"], operation, selected.slot_id)
            config = self.provider.epoch_config(snapshot, selected, run_id=run_id, offer_ref=epoch_id)
            intent = WriteIntent(snapshot["clinic_id"], snapshot["calendar_id"], snapshot["professional_id"],
                snapshot["unit_id"], run_id + ":" + operation, operation, "create", selected.start, selected.end)
            saved = dict(google_event_id=intent.event_id, run_id=run_id, operation_ref=operation, legacy_config=config,
                         session_binding_hash=snapshot["binding_hash"], selected_slot=selected.as_dict())
            epoch_attempted = True
            epoch = self.store.claim_epoch(snapshot["session_id"], epoch_id=epoch_id, purpose="BOOKING", config=saved)
            if type(epoch) is not dict or epoch.get("status") != "CLAIMED":
                return {"status": "HOLD", "epoch_id": epoch_id}
        except CalendarUnavailable as exc:
            return {"status": exc.status}
        except Exception:
            return {"status": "HOLD" if epoch_attempted else "DENIED"}

        session_id = snapshot["session_id"]
        result = dict(status="HOLD", run_id=run_id, epoch_id=epoch_id)
        prepared, revision, claimed, confirmed, finish_attempted = False, None, False, False, False
        try:
            claim = self.store.claim_booking_once(session_id, expected_revision=snapshot["revision"],
                booking_run_id=run_id, operation_ref=operation, event_ref=_hash([epoch_id, "booking_claim"]))
            if type(claim) is not dict or claim.get("status") != "CLAIMED":
                raise CalendarUnavailable("HOLD")
            claimed = True
            admitted = claim["session"]
            # Pre-provision admission cannot consult a V6 run that does not exist.
            admission = SessionAdmission(store=self.store, snapshot=admitted, request=request, runtime=None,
                                         session_authority=self.session_authority, clock=self.clock)
            if not admission.session_current(request):
                raise CalendarUnavailable("HOLD")
            self._record(session_id, epoch_id, "PROVISION_ATTEMPTED")
            status, receipt = self.provider.provision(config)
            if (status != _READY or type(receipt) is not dict or type(receipt.get("policy_revision")) is not int
                    or receipt["policy_revision"] < 1):
                raise CalendarUnavailable("HOLD")
            prepared, revision = True, receipt["policy_revision"]
            self._record(session_id, epoch_id, "PREPARED", revision=revision)
            runtime = self.provider.runtime(config, revision)
            admission.runtime = runtime
            if not admission.session_current(request):
                raise CalendarUnavailable("HOLD")
            self._record(session_id, epoch_id, "START_ATTEMPTED", revision=revision)
            if runtime.start_once() != "STARTED":
                raise CalendarUnavailable("HOLD")
            self._record(session_id, epoch_id, "RUNNING", revision=revision)
            def resolve(req):
                if req != request:
                    raise CalendarUnavailable("DENIED")
                return intent

            def fresh(req):
                if not admission.authorize_under_lock(req):
                    return False
                evidence = runtime.google.busy(snapshot["calendar_id"], snapshot["professional_id"], snapshot["unit_id"],
                                               selected.start, selected.end)
                return (selected in _available((selected,), evidence, snapshot, config["service_id"], self.clock())
                        and admission.authorize_under_lock(req))

            candidate = CalendarWriteCandidate(runtime.authority.grant(), transport=runtime.google, clock=self.clock,
                prewrite_check=lambda value: value == intent and admission.authorize_under_lock(request))
            calendar = V6CalendarCandidateAdapter(candidate, resolve,
                lease_check=runtime.ledger.provider_lease_active_under_lock, enabled=True)
            self._record(session_id, epoch_id, "EXECUTE_ATTEMPTED", revision=revision)
            # A real durable outer lease supplies the original gate's evidence.
            with runtime.ledger.provider_lease(request) as lease:
                valid = runtime.ledger.provider_lease_active_under_lock(request, lease)
                outcome = execute(request, runtime.gate(valid), admission=admission,
                                  ledger=runtime.ledger, calendar=calendar, fresh_slot_precheck=fresh)
            if outcome is not Outcome.CONFIRMED:
                raise CalendarUnavailable("HOLD")
            finish_attempted = True
            final = self.store.finish_booking_once(session_id, outcome="CONFIRMED", provider_id=intent.event_id,
                                                   event_ref=_hash([epoch_id, "booking_verified"]))
            if type(final) is not dict or final.get("status") != "RECORDED":
                raise CalendarUnavailable("HOLD")
            confirmed = True
            result.update(status="CONFIRMED", event_id=intent.event_id)
        except Exception:
            if claimed and not finish_attempted:
                try:
                    self.store.finish_booking_once(session_id, outcome="PENDING_RECONCILIATION",
                                                   event_ref=_hash([epoch_id, "booking_unknown"]))
                except Exception:
                    pass
        finally:
            journal_ok = True
            if prepared:
                try:
                    self._record(session_id, epoch_id, "STOP_ATTEMPTED", revision=revision)
                except Exception:
                    journal_ok = False
                try:
                    result["stop_status"] = self.provider.stop(config, revision)
                except Exception:
                    result["stop_status"] = "V7_STOP_UNKNOWN_PRIVATE_REVIEW"
            closed = confirmed and result.get("stop_status") == _CLOSED and journal_ok
            try:
                self._record(session_id, epoch_id, "CLOSED" if closed else "HOLD", revision=revision,
                             outcome="CONFIRMED" if closed else "PENDING_RECONCILIATION")
            except Exception:
                closed = False
            if not closed:
                result["status"] = "HOLD"
        return result

    def refresh_if_eligible(self, session_id):
        """One original OAuth refresh per durable encrypted credential version.

        Consent is never renewed. Near-expiry credentials wait until the
        original >=2-minute-expired rule allows refresh with every run CLOSED.
        """
        if not self.enabled:
            return {"status": "DISABLED"}
        epoch_id = None
        try:
            session = self.store.snapshot(session_id)
            if (not session or not self.provider.matches(session)
                    or not self.clock() < _at(session["expires_at"])):
                return {"status": "DENIED"}
            evidence = self.provider.refresh_eligibility()
            if evidence.get("status") != "ELIGIBLE":
                return evidence
            version = evidence["credential_version"]
            if type(version) is not str or not _HEX.fullmatch(version):
                raise CalendarUnavailable("HOLD")
            epoch_id = "v8refresh-" + _hash([session_id, version])[:32]
            claimed = self.store.claim_epoch(session_id, epoch_id=epoch_id, purpose="REFRESH", config=evidence)
            if type(claimed) is not dict or claimed.get("status") != "CLAIMED":
                return {"status": "HOLD", "epoch_id": epoch_id}
            self._record(session_id, epoch_id, "REFRESH_ATTEMPTED")
            status = self.provider.refresh_once(evidence)
            known = status == "V6_REFRESH_STORED_VERIFIED_NO_CREATE"
            self._record(session_id, epoch_id, "CLOSED" if known else "HOLD", outcome="REFRESHED" if known else "UNKNOWN")
            return dict(status="REFRESHED" if known else "HOLD", epoch_id=epoch_id,
                        consent_until=evidence["consent_until"])
        except CalendarUnavailable as exc:
            return {"status": "HOLD" if epoch_id else exc.status}
        except Exception:
            return {"status": "HOLD" if epoch_id else "REFRESH_UNAVAILABLE"}
