"""Owner composition hook for native changes and briefing receipts.

All ports are injected. Import and default-OFF methods do no I/O. The original
session inbox remains the only ingress; this hook verifies the signed packet
and its committed bytes before handing it to a native coordinator. CREATE
tokens and unrelated delivery receipts remain with the original worker.
"""
from datetime import datetime,timezone

from .v8_booking_origin import BookingOrigin
from .v8_booking_changes import CurrentBooking,TERMINAL,digest,instant,iso
from .v8_booking_change_protocol import inspect_incoming
from .v8_session_briefing import BookingPosition,BriefingDelivery,valid_position


def utcnow():return datetime.now(timezone.utc)


class NativeWorkflows:
    def __init__(self,*,origin_loader,change_coordinator,change_store,briefing_store=None,
            auth,read_auth,app_secret,digest_key,clock=utcnow,enabled=False):
        self.origin_loader,self.change_coordinator=origin_loader,change_coordinator
        self.change_store,self.briefing_store=change_store,briefing_store
        self.auth,self.read_auth,self.enabled=auth,read_auth,enabled
        self.app_secret,self.digest_key,self.clock=app_secret,digest_key,clock

    def _readable(self):
        return self.enabled is True and self.read_auth() is True

    def _writable(self):
        return self._readable() and self.auth() is True

    def position(self,origin):
        """Baseline is stable when a request opens or is declined at revision 0.

        Pending is a separate eligibility bit and deliberately excluded from
        the stable state digest. A missing projection is accepted only after
        checking that there is no own operation history or pending operation.
        The briefing coordinator revalidates this under the shared book lock.
        """
        if self.enabled is not True:return None
        try:
            if not self._readable() or type(origin) is not BookingOrigin:return None
            current=self.change_store.current_verified(origin)
            if current is None:
                if (self.change_store.operations_for_session(origin.session_id,limit=1)
                        or self.change_store.pending_for_session(origin.session_id) is not None):return None
                revision,starts,ends,active,pending=0,origin.starts_at,origin.ends_at,True,False
                etag,fingerprint,source=None,None,None
            else:
                if (type(current) is not CurrentBooking
                        or (current.origin_sha256,current.session_id,current.booking_id,current.calendar_id,current.event_id)
                        !=(origin.origin_sha256,origin.session_id,origin.booking_id,origin.calendar_id,origin.event_id)):
                    return None
                revision,starts,ends,active,pending=(current.revision,current.starts_at,current.ends_at,
                    current.active,current.pending_change)
                etag,fingerprint,source=(None,None,None) if revision==0 else (
                    current.etag,current.provider_intent_sha256,current.source_change_id)
            state=dict(domain='nexus-v8-booking-position-v1',origin_sha256=origin.origin_sha256,
                revision=revision,starts_at=iso(starts),ends_at=iso(ends),active=active,
                etag=etag,provider_intent_sha256=fingerprint)
            if revision>0:state['source_change_id']=source
            value=BookingPosition(origin.origin_sha256,revision,instant(starts),instant(ends),
                active,pending,digest(state),etag,fingerprint)
            return value if valid_position(origin,value) else None
        except Exception:return None

    def status_notice(self,origin):
        position=self.position(origin)
        if position is None:return None
        return dict(version=1,origin_sha256=position.origin_sha256,
            booking_revision=position.booking_revision,
            state='CANCELLED' if not position.active else 'PENDING_CHANGE' if position.pending_change else 'ACTIVE',
            starts_at=iso(position.starts_at),ends_at=iso(position.ends_at),state_sha256=position.state_sha256)

    def _parse(self,snapshot,row):
        if type(snapshot) is not dict or type(row) is not dict:raise PermissionError('Exact inbox row required')
        raw=bytes(row['raw']);signature=row['signature']
        if not 0<len(raw)<=32768:raise PermissionError('Bounded original packet required')
        matched=None;recipient=None
        for sender in dict.fromkeys((snapshot['patient_sender'],snapshot['professional_sender'])):
            try:
                event=inspect_incoming(raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,
                    clinic_id=snapshot['clinic_id'],phone_id=snapshot['phone_id'],sender=sender,now=self.clock())
            except PermissionError:continue
            if event['event_digest']!=row['event_digest']:raise PermissionError('Original inbox identity changed')
            matched,recipient=event,sender
            break
        if matched is None:raise PermissionError('Authenticated native event required')
        return raw,signature,matched,recipient

    def intercept(self,snapshot,row):
        """None delegates to CREATE; native results carry status, event and kind.

        A valid NXS8C packet is intercepted even when new changes are disabled,
        preventing the old worker from answering it with historical BOOKED.
        Authenticated legacy tokens/text/receipts remain entirely untouched.
        """
        if self.enabled is not True:return None
        event=None;native=False
        try:
            if not self._readable():return None
            raw,signature,event,recipient=self._parse(snapshot,row)
            native=event['kind'] in ('REQUEST_CANCEL','REQUEST_RESCHEDULE','ACTION')
            briefing_route=change_route=None
            if event['kind']=='STATUS':
                args=dict(clinic_id=snapshot['clinic_id'],recipient=recipient,phone_id=snapshot['phone_id'])
                change_route=self.change_store.receipt_route(event['provider_event_id'],**args)
                if self.briefing_store is not None:
                    briefing_route=self.briefing_store.receipt_route(event['provider_event_id'],**args)
                if change_route is None and briefing_route is None:return None
                if (change_route is not None and briefing_route is not None
                        or (change_route or briefing_route)!=snapshot['session_id']):
                    return dict(status='NATIVE_RECEIPT_ROUTE_CONFLICT',event=event,kind='NATIVE_RECEIPT')
                native=True
            if not native:return None
            if not self.change_store.has_original_input(snapshot['session_id'],raw=raw,signature=signature,
                    event_digest=event['event_digest']):
                return dict(status='ORIGINAL_INBOX_REQUIRED',event=event,kind='NATIVE_CHANGE')
            if event['kind']=='STATUS':
                if change_route is not None:
                    origin=self.origin_loader(snapshot['session_id'])
                    if type(origin) is not BookingOrigin:
                        return dict(status='ORIGIN_UNVERIFIED',event=event,kind='CHANGE_RECEIPT')
                    result=self.change_store.record_receipt(origin,raw,signature)
                    return dict(status=result['status'],event=event,kind='CHANGE_RECEIPT')
                if event['status']=='sent':
                    return dict(status='PROVIDER_ACCEPTED',event=event,kind='BRIEFING_RECEIPT')
                def verify_status(candidate,candidate_signature):
                    # The receipt store independently calls this verifier and
                    # matches committed raw bytes before recording delivery.
                    parsed=inspect_incoming(candidate,candidate_signature,app_secret=self.app_secret,
                        digest_key=self.digest_key,clinic_id=snapshot['clinic_id'],phone_id=snapshot['phone_id'],
                        sender=recipient,now=self.clock())
                    if parsed!=event or parsed['kind']!='STATUS':raise PermissionError('Exact delivery event required')
                    return BriefingDelivery(snapshot['clinic_id'],recipient,snapshot['phone_id'],
                        parsed['provider_event_id'],parsed['event_digest'],parsed['status'],instant(parsed['timestamp']))
                status=self.briefing_store.process_receipt(raw,signature,
                    source_session_id=snapshot['session_id'],verify_status=verify_status)
                return dict(status=status,event=event,kind='BRIEFING_RECEIPT')
            if not self._writable():return dict(status='DISABLED',event=event,kind='NATIVE_CHANGE')
            result=self.change_coordinator.receive(snapshot['session_id'],raw,signature)
            return dict(status=result['status'],event=event,kind='NATIVE_CHANGE')
        except Exception:
            return dict(status='NATIVE_INPUT_UNAVAILABLE',event=event,kind='NATIVE_CHANGE') if native else None

    def tick_booking(self,session_id):
        if self.enabled is not True:return {'status':'DISABLED'}
        try:
            if not self._writable():return {'status':'DISABLED'}
            operations=self.change_store.operations_for_session(session_id,limit=20)
            if not operations:return {'status':'TICKED','results':[]}
            # The owner store orders newest first. Never dispatch an old final
            # notice after a newer request has superseded it, even if a crash
            # left that historical notice unplanned.
            operation=operations[0];intent=operation['intent'];change_id=intent['change_id']
            origin=self.origin_loader(session_id)
            if type(origin) is not BookingOrigin:return {'status':'ORIGIN_UNVERIFIED'}
            current=self.change_store.current_verified(origin)
            if (type(current) is not CurrentBooking or (intent['session_id'],intent['origin_sha256'],intent['booking_id'])
                    !=(origin.session_id,origin.origin_sha256,origin.booking_id)):
                return {'status':'CURRENT_OPERATION_UNVERIFIED'}
            if current.pending_change:
                if (self.change_store.pending_for_session(session_id)!=operation
                        or operation['phase'] in TERMINAL or intent['booking_revision']!=current.revision):
                    return {'status':'CURRENT_OPERATION_UNVERIFIED'}
            elif operation['phase']=='APPLIED':
                if (current.source_change_id!=change_id or current.revision!=intent['booking_revision']+1):
                    return {'status':'CURRENT_OPERATION_UNVERIFIED'}
            elif operation['phase'] not in TERMINAL or intent['booking_revision']!=current.revision:
                return {'status':'CURRENT_OPERATION_UNVERIFIED'}
            if not self._writable():return {'status':'DISABLED'}
            if operation['phase'] in ('ATTEMPTED','UNKNOWN') and intent.get('kind')!='RESCHEDULE':
                result={'status':'UNKNOWN_REQUIRES_REVIEW'}
            else:result=self.change_coordinator.tick(change_id)
            return {'status':'TICKED','results':[dict(change_id=change_id,**result)]}
        except Exception:return {'status':'NATIVE_TICK_UNAVAILABLE'}
