"""Single explicit operator-supervised journal step, disabled by default.

No scheduler, identity, approval, credential persistence, sender or retry.
Caller supplies the exact durable journal locator. Session/policy checks are
local snapshots, not a lease on concurrent revocation or provider requests.
"""
from .family_role_policy import role_allowed
from contextlib import closing
from datetime import datetime, timedelta
import re
import hmac
from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
from .family_calendar_provider_pg import FamilyCalendarProviderPG
from .family_calendar_write_pg import _decode
from .family_current_read_authority_pg import CurrentOperatorReadAuthority
from .family_pilot_pg import _read_offer


class SupervisedCalendarWorker:
    def __init__(self, *, composition, authority, enabled=False):
        if (enabled is not True or type(composition) is not FamilyCalendarPilotComposition
                or composition._enabled is not True or type(authority) is not CurrentOperatorReadAuthority):
            raise ValueError('Explicit supervised worker required')
        provider=composition._provider
        callback=composition._adapter._authority
        if (type(provider) is not FamilyCalendarProviderPG or provider.enabled is not True
                or getattr(provider,'_current_read_authority',None) is not authority
                or provider.connect!=authority._store._connect
                or getattr(callback,'__self__',None) is not provider
                or getattr(callback,'__func__',None) is not FamilyCalendarProviderPG.write_authority):
            raise ValueError('Shared protected authority required')
        self._composition,self._provider,self._authority=composition,provider,authority

    def __repr__(self): return 'SupervisedCalendarWorker(<protected session>)'

    def refresh_before_offer(self, *, clinic_id, still_active):
        """One READ after an offer turn rolled back, never a seeded snapshot."""
        if clinic_id!=self._authority._binding[1] or not callable(still_active):
            raise PermissionError('Supervised offer refresh unavailable')
        if still_active() is not True:raise PermissionError('Supervisor unavailable')
        with self._provider.connect() as conn, closing(conn.cursor()) as cur:
            config,_,_=self._provider._config(cur,clinic_id)
            start=min(s.start-timedelta(minutes=config.service.buffer_before_minutes) for s in config.slots)
            end=max(s.start+timedelta(minutes=config.service.duration_minutes+
                config.service.buffer_after_minutes) for s in config.slots)
            cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
            if not start<end or end<=now or end-start>timedelta(days=46):
                raise PermissionError('Approved offer interval unavailable')
        # refresh reauthenticates current session/configuration before and after
        # the real READ, closes SQL around I/O, and validates the resulting scope.
        return self._provider.refresh(clinic_id,None,start,end,still_active=still_active)

    def _selected(self, clinic_id, contact_digest, offer_id, evidence_id=None, selection_event_digest=None):
        # The common authority and DB transaction are closed before refresh.
        with self._provider(clinic_id,contact_digest) as scope:
            with self._provider.connect() as conn, closing(conn.cursor()) as cur:
                scope.begin(cur)
                config,_,_=self._provider._config(cur,clinic_id)
                cur.execute('''SELECT s.stage,s.selected_slot,s.offer_snapshot,
                    x.slot_id,x.selected_at,c.role,c.consent_confirmed,x.selection_event_digest
                    FROM nexus_family_pilot_sessions s
                    JOIN nexus_family_calendar_selections x
                    ON x.clinic_id=s.clinic_id AND x.contact_digest=s.contact_digest
                    JOIN nexus_family_pilot_contacts c
                    ON c.clinic_id=s.clinic_id AND c.contact_digest=s.contact_digest
                    WHERE s.clinic_id=%s AND s.contact_digest=%s AND x.offer_id=%s''',
                    (clinic_id,contact_digest,offer_id))
                row=cur.fetchone()
                cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
                if row is None or len(row)!=8: raise ValueError()
                stage,selected,raw,slot_id,selected_at,role,consent,selection_event=row
                if isinstance(selected_at,str): selected_at=datetime.fromisoformat(selected_at)
                offer=_read_offer({'offer_snapshot':raw},clinic_id,contact_digest,now)
                if (stage!='confirm' or consent is not True or role not in ('PAI','ESPOSA','MAE','IRMA')
                        or offer is None or offer['id']!=offer_id or selected!=slot_id
                        or selected_at.tzinfo is None or selected_at.utcoffset() is None
                        or datetime.fromisoformat(offer['selected_at'])!=selected_at
                        or not datetime.fromisoformat(offer['created'])<=selected_at<=now
                        or (selection_event_digest is not None and selection_event!=selection_event_digest)): raise ValueError()
                slot=next((s for s in config.slots if s.slot_id==slot_id),None)
                if slot is None: raise ValueError()
                binding=_decode(offer['calendar_bindings'][slot_id])
                if binding!=scope._template(config,slot,binding.availability_ref): raise ValueError()
                if evidence_id is not None:
                    cur.execute('''SELECT query_started_at FROM nexus_family_calendar_evidence
                        WHERE clinic_id=%s AND evidence_id=%s''',(clinic_id,evidence_id))
                    evidence=cur.fetchone()
                    if evidence is None: raise ValueError()
                    started=evidence[0]
                    if isinstance(started,str): started=datetime.fromisoformat(started)
                    if not selected_at<started<=now: raise ValueError()
                start=min(s.start-timedelta(minutes=config.service.buffer_before_minutes) for s in config.slots)
                end=max(s.start+timedelta(minutes=config.service.duration_minutes+
                    config.service.buffer_after_minutes) for s in config.slots)
                if not start<end or end<=now or end-start>timedelta(days=46): raise ValueError()
                return config,raw,slot_id,selected_at,start,end

    def refresh_after_selection(self, *, clinic_id, contact_digest, offer_id, selection_event_digest=None, still_active=None):
        """Explicit one-shot READ for an existing selected offer; no retry."""
        if (clinic_id!=self._authority._binding[1] or type(contact_digest) is not str
                or not re.fullmatch('[0-9a-f]{64}',contact_digest)
                or type(offer_id) is not str or not re.fullmatch('[A-F0-9]{32}',offer_id)
                or (still_active is not None and not callable(still_active))
                or (selection_event_digest is not None and (type(selection_event_digest) is not str
                    or not re.fullmatch('[0-9a-f]{64}',selection_event_digest)))):
            raise PermissionError('Supervised refresh unavailable')
        try:
            before=self._selected(clinic_id,contact_digest,offer_id,selection_event_digest=selection_event_digest)
            # refresh authenticates before/after and releases its transactions
            # around the existing session-bound Google READ.
            evidence=self._provider.refresh(clinic_id,None,before[4],before[5],still_active=still_active)
            after=self._selected(clinic_id,contact_digest,offer_id,evidence,selection_event_digest)
            if before!=after: raise ValueError()
            return evidence
        except Exception:
            # An evidence INSERT may have succeeded before an uncertain ACK.
            raise PermissionError('Supervised refresh unavailable; reconcile privately') from None

    def recover_selection(self, *, clinic_id, contact_digest, event_digest, choice, digest_key):
        """Recover the exact still-current selection for an authenticated replay."""
        from .family_pilot_pg import _offer_code
        try:
            if (clinic_id!=self._authority._binding[1] or type(contact_digest) is not str
                    or not re.fullmatch('[0-9a-f]{64}',contact_digest) or type(event_digest) is not str
                    or not re.fullmatch('[0-9a-f]{64}',event_digest) or type(choice) is not str
                    or type(digest_key) is not bytes or len(digest_key)<32):raise ValueError()
            with self._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._provider._config(cur,clinic_id)
                cur.execute('''SELECT offer_id FROM nexus_family_calendar_selections
                    WHERE clinic_id=%s AND contact_digest=%s AND selection_event_digest=%s''',
                    (clinic_id,contact_digest,event_digest))
                row=cur.fetchone()
                if row is None or cur.fetchone() is not None:raise ValueError()
            offer_id=row[0]
            _,raw,slot,_,_,_=self._selected(clinic_id,contact_digest,offer_id,selection_event_digest=event_digest)
            offer=_read_offer({'offer_snapshot':raw},clinic_id,contact_digest,self._provider_clock())
            if offer is None or not hmac.compare_digest(choice,_offer_code(offer,slot,'select',digest_key)):
                raise ValueError()
            return clinic_id,contact_digest,offer_id,event_digest
        except Exception:
            raise PermissionError('Selection recovery unavailable; reconcile privately') from None

    def _provider_clock(self):
        return self._authority._clock()

    def selection_prompt(self, *, clinic_id, contact_digest, offer_id, selection_event_digest,
                         evidence_id, still_active, release, expected_role=None):
        """Revalidate current selected availability and release only its held prompt."""
        if not callable(still_active) or type(release) is not bool:raise PermissionError('Selection prompt unavailable')
        try:
            with self._provider(clinic_id,contact_digest) as scope:
                with self._provider.connect() as conn, closing(conn.cursor()) as cur:
                    scope.begin(cur)
                    self._provider._config(cur,clinic_id)
                    cur.execute('''SELECT s.stage,s.selected_slot,s.offer_snapshot,x.slot_id,x.selected_at,
                        x.selection_event_digest,c.role,c.consent_confirmed,e.delivery_state,e.reply_text,e.reply_payload
                        FROM nexus_family_pilot_sessions s
                        JOIN nexus_family_calendar_selections x ON x.clinic_id=s.clinic_id AND x.contact_digest=s.contact_digest
                        JOIN nexus_family_pilot_contacts c ON c.clinic_id=s.clinic_id AND c.contact_digest=s.contact_digest
                        JOIN nexus_family_pilot_events e ON e.clinic_id=x.clinic_id AND e.sender_digest=x.contact_digest
                            AND e.event_digest=x.selection_event_digest
                        WHERE s.clinic_id=%s AND s.contact_digest=%s AND x.offer_id=%s FOR UPDATE OF e''',
                        (clinic_id,contact_digest,offer_id))
                    row=cur.fetchone()
                    if row is None or cur.fetchone() is not None:raise ValueError()
                    stage,slot,raw,chosen,selected,event,role,consent,state,reply,payload=row
                    if isinstance(selected,str):selected=datetime.fromisoformat(selected)
                    c,_,evidence,started,_,now=scope._load(cur)
                    offer=_read_offer({'offer_snapshot':raw},clinic_id,contact_digest,now)
                    if (still_active() is not True or stage!='confirm' or slot!=chosen or event!=selection_event_digest
                            or not role_allowed(role) or (expected_role is not None and role!=expected_role) or consent is not True or offer is None or offer['id']!=offer_id
                            or datetime.fromisoformat(offer['selected_at'])!=selected or not selected<started<=now
                            or evidence!=evidence_id or state not in (('none','queued') if release else ('attempted',))
                            or not reply or payload is None):raise ValueError()
                    if not any(binding.slot_id==slot for _,binding in scope.options(cur)):raise ValueError()
                    if release and state=='none':
                        cur.execute('''UPDATE nexus_family_pilot_events SET delivery_state='queued'
                            WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s AND delivery_state='none' ''',
                            (clinic_id,selection_event_digest,contact_digest))
                        if cur.rowcount!=1:raise ValueError()
                    if still_active() is not True:raise ValueError()
            return True
        except Exception:
            raise PermissionError('Selection prompt unavailable; reconcile privately') from None

    def run_once(self, *, clinic_id, operation_id):
        if clinic_id!=self._authority._binding[1]:
            raise PermissionError('Supervised worker unavailable')
        try:
            # Fresh cursor-bound session/policy check before journal access.
            # The journal repeats it under common authority at claim/prewrite.
            with self._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._provider._config(cur,clinic_id)
            return self._composition.process_staged(clinic_id=clinic_id,operation_id=operation_id)
        except Exception:
            raise PermissionError('Supervised worker unavailable; reconcile privately') from None
