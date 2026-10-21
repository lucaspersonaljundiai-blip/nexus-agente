"""Application boundary for authenticated, durable LOCAL-pilot scheduling.

All confirmations are LOCAL simulations; no Google writes or outbound messages.
"""
from dataclasses import asdict
from datetime import date, datetime

from .cascade import CascadeEngine
from .cascade_outbox import OutboxRetryPolicy
from .durable_agenda import DurableAgenda
from .preference_polls import PreferencePolls
from .integrity import inspect_agenda, LocalIntegrityError
from .booking_bridge import BookingBridge
from .advance_bridge import AdvanceBridge
from .cancel_bridge import CancelBridge
from .operational_safety import OperationalSafety
from .incident_review import IncidentInbox
from .review_attestation import ReviewAttestationLedger
from .google_readonly import CalendarReadOnlyError
from .google_gate import GoogleReadOnlyRefresh


class SchedulingService:
    def __init__(self, db_path, refresh, *, retry_policy: OutboxRetryPolicy | None = None,
                 confirmation_bridge: BookingBridge | None = None,
                 advance_bridge: AdvanceBridge | None = None,
                 cancel_bridge: CancelBridge | None = None,
                 hold_uncertain_delivery: bool = False):
        """Optional retry bounds for a future transport worker; still local only."""
        self.db_path = db_path
        self.refresh = refresh
        if type(hold_uncertain_delivery) is not bool:
            raise TypeError('Invalid uncertain delivery policy')
        self.retry_policy = retry_policy
        self.hold_uncertain_delivery = hold_uncertain_delivery
        if confirmation_bridge is not None and type(confirmation_bridge) is not BookingBridge:
            raise TypeError('An explicit offline BookingBridge is required')
        self.confirmation_bridge = confirmation_bridge
        if advance_bridge is not None and type(advance_bridge) is not AdvanceBridge:
            raise TypeError('An explicit offline AdvanceBridge is required')
        self.advance_bridge = advance_bridge
        if cancel_bridge is not None and type(cancel_bridge) is not CancelBridge:
            raise TypeError('An explicit offline CancelBridge is required')
        self.cancel_bridge = cancel_bridge

    def execute(self, identity, action, payload, *, now):
        if identity.role not in {'operator', 'clinic_admin'}:
            raise PermissionError('Scheduling permission required')
        if not isinstance(payload, dict):
            raise ValueError('Object required')
        # Reject cross-clinic protected commands BEFORE opening the requested
        # clinic DB. Otherwise an unknown tenant could leak a storage error.
        bridge_actions={
            'confirm_':self.confirmation_bridge,
            'advance_':self.advance_bridge,
            'cancel_':self.cancel_bridge,
        }
        for prefix,bridge in bridge_actions.items():
            if action.startswith(prefix) and bridge is not None and identity.clinic_id != bridge.clinic:
                raise PermissionError('Clinic authorization mismatch')
        safety=OperationalSafety(self.db_path,identity.clinic_id)
        # Register a persistent per-clinic Google requirement, including after
        # restart; absent/incorrect Google wiring must not bypass the stop.
        if isinstance(self.refresh,GoogleReadOnlyRefresh):
            safety.require_calendar_revalidation()
        if action in {'incident_queue','incident_ack','incident_audit'}:
            inbox=IncidentInbox(self.db_path,identity.clinic_id)
            if action=='incident_queue':
                if set(payload)-{'include_resolved','limit'}:
                    raise ValueError('Unexpected incident filters')
                return inbox.list(include_resolved=payload.get('include_resolved',False),
                                  limit=payload.get('limit',30))
            if action=='incident_audit':
                if set(payload)!={'pause_sequence'}:
                    raise ValueError('Pause sequence required')
                return inbox.audit(pause_sequence=payload['pause_sequence'])
            if identity.role!='clinic_admin':
                raise PermissionError('Administrator permission required')
            if set(payload)!={'pause_sequence','review_acknowledged'} or payload['review_acknowledged'] is not True:
                raise ValueError('Administrator acknowledgement required')
            return inbox.acknowledge(pause_sequence=payload['pause_sequence'],now=now)
        if action in {'safety_status','safety_history','safety_pause','safety_resume',
                      'safety_held_handoffs','safety_discard_handoff','safety_review_queue','safety_review_evidence',
                      'safety_review_checklist','safety_record_review_check'}:
            if action == 'safety_status':
                if payload: raise ValueError('Unexpected safety status fields')
                return safety.status()
            if action == 'safety_history':
                if set(payload)-{'limit'}: raise ValueError('Unexpected safety history fields')
                return {'events':safety.history(limit=payload.get('limit',20)), 'demo_only':True}
            if identity.role != 'clinic_admin':
                raise PermissionError('Administrator permission required')
            if action == 'safety_held_handoffs':
                if set(payload)-{'limit'}: raise ValueError('Unexpected handoff review fields')
                return safety.held_handoffs(limit=payload.get('limit',30))
            if action == 'safety_review_queue':
                if set(payload)-{'limit'}: raise ValueError('Unexpected reconciliation fields')
                return safety.review_queue(limit=payload.get('limit',30))
            if action == 'safety_review_evidence':
                if set(payload)!={'case_ref'}:
                    raise ValueError('Only an opaque case reference is accepted')
                bridges=(self.confirmation_bridge,self.advance_bridge,self.cancel_bridge)
                configured=next((bridge for bridge in bridges
                                 if bridge is not None and bridge.clinic==identity.clinic_id),
                                None)
                return safety.review_evidence(payload['case_ref'],
                    mock_saga=configured.saga if configured is not None else None)
            if action == 'safety_review_checklist':
                if set(payload)!={'case_ref'}:
                    raise ValueError('Only an opaque case reference is accepted')
                return ReviewAttestationLedger(
                    self.db_path,identity.clinic_id).status(payload['case_ref'])
            if action == 'safety_record_review_check':
                if (set(payload)-{'case_ref','check_code','evidence_sha256',
                                 'review_acknowledged'} or
                    not {'case_ref','check_code','review_acknowledged'}<=set(payload)):
                    raise ValueError('Explicit check reference and acknowledgement required')
                return ReviewAttestationLedger(
                    self.db_path,identity.clinic_id).record(
                        payload['case_ref'],payload['check_code'],
                        evidence_sha256=payload.get('evidence_sha256'),
                        actor_credential_id=identity.credential_id,
                        review_acknowledged=payload['review_acknowledged'],now=now)
            if action == 'safety_discard_handoff':
                if set(payload)!={'offer_id','review_acknowledged'}:
                    raise ValueError('Explicit handoff review required')
                return safety.discard_held_handoff(payload['offer_id'],
                    review_acknowledged=payload['review_acknowledged'],now=now)
            if action == 'safety_pause':
                if set(payload)!={'reason'}: raise ValueError('Reason code required')
                return safety.pause(reason=payload['reason'],now=now)
            if set(payload)!={'review_acknowledged'}:
                raise ValueError('Review acknowledgement required')
            return safety.resume(now=now,review_acknowledged=payload['review_acknowledged'],
                                 calendar_refresh=self.refresh)
        # Diagnostics and operation status remain available while paused.
        read_only={'integrity','outbox_status','confirm_status','advance_status',
                   'cancel_status'}
        if action not in read_only:
            safety.guard(now=now)
        try:
            return self._execute_unchecked(identity,action,payload,now=now)
        except CalendarReadOnlyError:
            safety.pause(reason='calendar_unavailable',now=now)
            raise
        except LocalIntegrityError:
            safety.pause(reason='integrity_issue',now=now)
            raise

    def _execute_unchecked(self, identity, action, payload, *, now):
        if identity.role not in {'operator', 'clinic_admin'}:
            raise PermissionError('Scheduling permission required')
        if not isinstance(payload, dict):
            raise ValueError('Object required')
        cancel_fields = {
            'cancel_reserve': {'booking_id','request_id'},
            'cancel_finish': {'request_id'},
            'cancel_status': {'request_id'},
            'cancel_recover': set(),
        }
        if action in cancel_fields:
            bridge=self.cancel_bridge
            if bridge is None:
                raise ValueError('Protected mock cancellation is not enabled')
            if identity.clinic_id != bridge.clinic:
                raise PermissionError('Clinic authorization mismatch')
            if set(payload)!=cancel_fields[action]:
                raise ValueError('Unexpected cancellation fields')
            if action=='cancel_reserve':
                progress=bridge.stage(payload['booking_id'],payload['request_id'],now=now)
            elif action=='cancel_finish':
                progress=bridge.process(payload['request_id'])
            elif action=='cancel_status':
                progress=bridge.status(payload['request_id'])
            else:
                return {'requests':[asdict(x) for x in bridge.recover()],
                        'demo_only':True,'google_written':False,'messages_sent':0}
            return asdict(progress)

        # Advance operations are explicitly enabled only by a mock bridge.
        # No HTTP route is published; nothing calls Google/WhatsApp.
        advance_fields = {
            'advance_reserve': {'offer_id','option_id','request_id'},
            'advance_finish': {'request_id'},
            'advance_status': {'request_id'},
            'advance_recover': set(),
        }
        if action in advance_fields:
            bridge=self.advance_bridge
            if bridge is None:
                raise ValueError('Protected mock advancement is not enabled')
            if identity.clinic_id!=bridge.clinic:
                raise PermissionError('Clinic authorization mismatch')
            if set(payload)!=advance_fields[action]:
                raise ValueError('Unexpected advancement fields')
            if action=='advance_reserve':
                progress=bridge.stage(payload['offer_id'],payload['option_id'],
                                      payload['request_id'],now=now)
            elif action=='advance_finish':
                progress=bridge.process(payload['request_id'])
            elif action=='advance_status':
                progress=bridge.status(payload['request_id'])
            else:
                return {'requests':[asdict(x) for x in bridge.recover()],
                        'demo_only':True,'google_written':False,'messages_sent':0}
            return asdict(progress)

        # Explicitly opt-in to the OFFLINE staged-confirmation workflow.
        # These methods are deliberately NOT exposed by scheduling_server.py.
        staged_fields = {
            'confirm_request': {'offer_id','option_id','request_id'},
            'confirm_reserve': {'offer_id','option_id','request_id'},
            'confirm_finish': {'request_id'},
            'confirm_status': {'request_id'},
            'confirm_recover': set(),
        }
        if action in staged_fields:
            bridge = self.confirmation_bridge
            if bridge is None:
                raise ValueError('Staged local confirmation is not enabled')
            if identity.clinic_id != bridge.clinic:
                raise PermissionError('Clinic authorization mismatch')
            if set(payload) != staged_fields[action]:
                raise ValueError('Unexpected fields for staged confirmation')
            if action == 'confirm_request':
                progress=bridge.request(payload['offer_id'],payload['option_id'],
                                        payload['request_id'],now=now)
            elif action == 'confirm_reserve':
                progress=bridge.stage(payload['offer_id'],payload['option_id'],
                                      payload['request_id'],now=now)
            elif action == 'confirm_finish':
                progress=bridge.process(payload['request_id'])
            elif action == 'confirm_status':
                progress=bridge.status(payload['request_id'])
            else:
                return {'requests':[asdict(x) for x in bridge.recover()],
                        'demo_only':True,'google_written':False,'messages_sent':0}
            return asdict(progress)

        fields = {'begin': {'patient'}, 'filters': {'patient', 'mode'}, 'options': {'patient', 'day', 'time'},
                  'click': {'patient', 'offer_id', 'option_id'},
                  'decline': {'patient', 'offer_id'},
                  'cancel': {'booking_id'}, 'cascade': set(), 'retry_vacancy': {'slot_id'},
                  'outbox_status': set(), 'integrity': set(),
                  'outbox_claim': {'max_items','lease_seconds'},
                  'outbox_ack': {'offer_id','claim_token'},
                  'outbox_preflight': {'offer_id','claim_token'},
                  'outbox_release': {'offer_id','claim_token'}}
        if action not in fields or set(payload) - fields[action]:
            raise ValueError('Unsupported action or fields')

        # Protected flows must never fall through to the historic local-only
        # click/cancel methods. In particular, a local-only cancellation would
        # free a slot without cancelling the linked external mock event.
        if action in {'click','cancel'} and (
            self.advance_bridge is not None or self.confirmation_bridge is not None
            or self.cancel_bridge is not None
        ):
            raise ValueError('Protected workflow enabled: local-only booking mutations disabled')

        agenda = DurableAgenda.open(self.db_path, identity.clinic_id)
        refresh = lambda stamp: self.refresh(agenda, stamp)
        cascade = CascadeEngine(agenda, refresh=refresh, retry_policy=self.retry_policy,
                                hold_uncertain_delivery=self.hold_uncertain_delivery)
        polls = PreferencePolls(agenda, refresh=refresh)

        with agenda.lock:
            if action in {'cancel', 'cascade', 'retry_vacancy', 'outbox_status', 'outbox_claim',
                          'outbox_ack','outbox_release','outbox_preflight','integrity'}:
                if action == 'integrity':
                    return inspect_agenda(agenda)
                if action == 'cancel':
                    booking_id = payload.get('booking_id')
                    if not isinstance(booking_id, str) or not booking_id or len(booking_id)>128:
                        raise ValueError('Valid booking ID required')
                    if booking_id not in agenda.bookings:
                        raise LookupError('Booking unavailable')
                    response = cascade.cancel(booking_id, now=now)
                elif action == 'retry_vacancy':
                    slot_id = payload.get('slot_id')
                    if not isinstance(slot_id,str) or not slot_id or len(slot_id)>128:
                        raise ValueError('Valid vacancy required')
                    response = cascade.retry_exhausted(slot_id, now=now)
                elif action == 'outbox_status':
                    return {'counts':cascade.outbox_status(now=now),
                            'demo_only':True,'messages_sent':0,'google_written':False}
                elif action == 'outbox_claim':
                    claims=cascade.claim_outbox(now=now,
                        max_items=payload.get('max_items',10),
                        lease_seconds=payload.get('lease_seconds',120))
                    return {'handoffs':[asdict(x) for x in claims],
                            'demo_only':True,'messages_sent':0,'google_written':False}
                elif action in {'outbox_ack','outbox_release','outbox_preflight','integrity'}:
                    offer_id,claim_token=payload.get('offer_id'),payload.get('claim_token')
                    if action == 'outbox_ack':
                        return cascade.acknowledge_handoff(offer_id,claim_token,now=now)
                    if action == 'outbox_preflight':
                        return cascade.preflight_handoff(offer_id,claim_token,now=now)
                    return cascade.release_handoff(offer_id,claim_token,now=now)
                else:
                    response = cascade.tick(now=now)
                result = asdict(response)
                # Queued proposals are never presented as messages delivered.
                return result

            patient = payload.get('patient')
            if not isinstance(patient, str) or not patient or len(patient)>128:
                raise ValueError('Patient reference required')
            if patient not in agenda.patients:
                raise LookupError('Patient not available in this clinic')
            if action == 'begin':
                result = asdict(polls.begin(patient, now=now))
            elif action == 'filters':
                result = asdict(polls.filters(patient, mode=payload.get('mode'), now=now))
            elif action == 'options':
                day, time = payload.get('day'), payload.get('time')
                if day is not None:
                    if not isinstance(day, str):
                        raise ValueError('Invalid day')
                    day = date.fromisoformat(day)
                if time is not None:
                    if not isinstance(time, str) or len(time)!=5:
                        raise ValueError('Invalid time')
                    datetime.strptime(time, '%H:%M')
                result = asdict(polls.choose(patient, now=now, day=day, time=time))
            else:
                offer_id, option = payload.get('offer_id'), payload.get('option_id')
                if not isinstance(offer_id, str) or (action == 'click' and not isinstance(option, str)):
                    raise ValueError('Offer and option required')
                offer = agenda.offers.get(offer_id)
                if offer is None or offer.patient_token != patient:
                    raise LookupError('Offer unavailable')
                if action == 'click' and option not in offer.option_ids:
                    raise ValueError('Option not offered')
                cascade_result = cascade.respond(offer_id, option, now=now)
                result = cascade_result.decision
                if result['status'] in {'confirmed','already_confirmed'}:
                    result['status'] = 'local_' + result['status']
                result['cascade_prepared_count'] = len(cascade_result.newly_prepared)
            result.update(demo_only=True, google_written=False, messages_sent=0)
            return result
