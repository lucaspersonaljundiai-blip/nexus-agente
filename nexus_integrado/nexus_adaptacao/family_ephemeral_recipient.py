"""Optional one-operation, process-local recipient handoff. Default off.

Only the signed WSGI host may call capture after an acknowledged ingest. No
sender is persisted or returned. The explicitly injected same-process supervisor
must schedule deadline cleanup, then call dispatch after the webhook returns.
No threads, queue, scheduler, credentials or network calls are created here.
Python memory erasure and instantaneous revocation are not guaranteed.
"""
from datetime import datetime,timedelta
from threading import Lock
import os
import re
import hashlib
import hmac
from .family_role_policy import role_allowed
from .family_pilot_pg import _parse,_digest
from .family_supervised_calendar_worker import SupervisedCalendarWorker
from .integration_envelope import inspect_signed_webhook


class EphemeralRecipientHandoff:
    def __init__(self, *, worker, schedule_expiry, clock, can_execute=None, enabled=False):
        if (enabled is not True or type(worker) is not SupervisedCalendarWorker
                or not callable(schedule_expiry) or not callable(clock)
                or (can_execute is not None and not callable(can_execute))):
            raise ValueError('Explicit same-process supervisor required')
        self._worker,self._schedule,self._clock=worker,schedule_expiry,clock
        self._pid=os.getpid();self._lock=Lock();self._entry=None
        self._can_execute=can_execute if can_execute is not None else lambda:True

    def __repr__(self):return 'EphemeralRecipientHandoff(<redacted>)'

    def _check_process(self):
        if os.getpid()!=self._pid:
            # Do not use an inherited lock after fork. Drop the inherited value
            # even if a timer closure still holds the entry object.
            if self._entry is not None:self._entry['sender']=None
            self._entry=None
            raise PermissionError('Recipient handoff unavailable')

    def _current(self,entry,state):
        # Verify the immutable journal/contact/event link and current operator
        # authority before CREATE and again before the existing sender claim.
        if entry.get('kind')=='cancellation':
            return self._worker._composition._cancel.current(entry,state)
        from contextlib import closing
        with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
            self._worker._provider._config(cur,entry['clinic'])
            cur.execute('''SELECT j.contact_digest,(j.binding_json::jsonb->>'source_event_digest'),j.state,
                c.role,c.consent_confirmed FROM nexus_family_calendar_writes j
                JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                AND c.contact_digest=j.contact_digest
                WHERE j.clinic_id=%s AND j.operation_id=%s''',
                (entry['clinic'],entry['operation']))
            if (not role_allowed(entry['role']) or
                    cur.fetchone()!=(entry['contact'],entry['event'],state,entry['role'],True)):
                raise PermissionError('Recipient handoff unavailable')

    def _clear(self, entry):
        # Do not claim that Python physically erases previous string copies.
        entry['sender']=None
        if self._entry is entry:self._entry=None
        timer=entry.get('timer')
        if timer is not None:timer.cancel()

    def cancel(self):
        self._check_process()
        with self._lock:
            if self._entry is not None:self._clear(self._entry)

    def permits_write(self):
        self._check_process()
        with self._lock:
            entry=self._entry
            return bool(entry is not None and entry.get('kind','confirmation') in ('confirmation','cancellation') and entry['running'] and
                        self._can_execute() is True and self._clock()<entry['deadline'])

    def capture(self, *, raw, turn, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Called synchronously ONLY after signed/routed ingest has committed.

        Scheduler must register nonblocking expiry in this same process; no
        worker, provider, DB, sender or thread is started during capture.
        """
        self._check_process()
        verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
        if verified.get('clinic_id')!=clinic_id:raise PermissionError('Recipient handoff unavailable')
        if type(turn) is not dict:raise PermissionError('Recipient handoff unavailable')
        meta=turn.get('_private_cancel') or turn.get('_private_staged')
        cancellation=turn.get('_private_cancel') is not None
        if cancellation and self._worker._composition._cancel is None:
            raise PermissionError('Cancellation unavailable')
        if (turn.get('new') is not True or turn.get('reply') is not None or
                type(meta) is not tuple or len(meta)!=6 or type(digest_key) is not bytes or len(digest_key)<32):
            raise PermissionError('Recipient handoff unavailable')
        clinic,contact,event_id,operation_id,raw_deadline,role=meta
        event=_parse(raw,phone_id=phone_id)
        if (event['kind']!='message' or event.get('input_kind')!='button_reply' or not role_allowed(role)
                or clinic!=clinic_id or clinic!=self._worker._authority._binding[1]
                or type(operation_id) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',operation_id)
                or event_id!=turn.get('event_digest')
                or event_id!=_digest(digest_key,'family_pilot_event',clinic,event['kind'],event['provider_id'],event.get('status',''))
                or contact!=_digest(digest_key,'family_contact',clinic,event['sender'])):
            raise PermissionError('Recipient handoff unavailable')
        now=self._clock();offer_expiry=datetime.fromisoformat(raw_deadline)
        session_expiry=self._worker._authority._context.expires_at
        if (now.tzinfo is None or now.utcoffset() is None or offer_expiry.tzinfo is None
                or offer_expiry.utcoffset() is None or session_expiry.tzinfo is None
                or session_expiry.utcoffset() is None):raise PermissionError('Recipient handoff unavailable')
        deadline=min(offer_expiry,session_expiry,now+timedelta(seconds=60))
        if not now<deadline or self._can_execute() is not True:raise PermissionError('Recipient handoff unavailable')
        entry={'kind':'cancellation' if cancellation else 'confirmation','clinic':clinic,'contact':contact,'event':event_id,'operation':operation_id,
               'role':role,'sender':event['sender'],'deadline':deadline,'running':False,'timer':None}
        self._retain(entry)

    def _retain(self,entry):
        deadline=entry['deadline']
        with self._lock:
            if self._entry is not None:
                if self._clock()>=self._entry['deadline']:self._clear(self._entry)
                else:raise PermissionError('Recipient handoff unavailable')
            self._entry=entry
        def expire():
            with self._lock:
                if self._entry is entry:self._clear(entry)
        try:
            timer=self._schedule(deadline,expire)
            if not callable(getattr(timer,'cancel',None)):raise ValueError()
            with self._lock:
                if self._entry is not entry or self._clock()>=deadline:
                    timer.cancel()
                    if self._entry is entry:self._clear(entry)
                    raise ValueError()
                entry['timer']=timer
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Recipient handoff unavailable') from None

    def capture_selection(self, *, raw, selection, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Retain a signed selection recipient only for its held prompt."""
        import json
        from contextlib import closing
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or type(selection) is not tuple or len(selection)!=4
                    or event.get('kind')!='message' or event.get('input_kind') not in ('list_reply','button_reply')):raise ValueError()
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            event_id=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            recovered=self._worker.recover_selection(clinic_id=clinic_id,contact_digest=contact,
                event_digest=event_id,choice=event['body'],digest_key=digest_key)
            if recovered!=selection:raise ValueError()
            clinic,contact,offer_id,event_id=selection
            with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._worker._provider._config(cur,clinic)
                cur.execute('''SELECT c.role,c.consent_confirmed,e.delivery_state FROM nexus_family_pilot_contacts c
                    JOIN nexus_family_pilot_events e ON e.clinic_id=c.clinic_id AND e.sender_digest=c.contact_digest
                    WHERE c.clinic_id=%s AND c.contact_digest=%s AND e.event_digest=%s''',(clinic,contact,event_id))
                row=cur.fetchone()
                if (row is None or len(row)!=3 or not role_allowed(row[0]) or row[1] is not True
                        or row[2] not in ('none','queued') or cur.fetchone() is not None):raise ValueError()
            _,raw_offer,_,_,_,_=self._worker._selected(clinic,contact,offer_id,selection_event_digest=event_id)
            expiry=datetime.fromisoformat(json.loads(raw_offer)['expires']);now=self._clock()
            deadline=min(expiry,self._worker._authority._context.expires_at,now+timedelta(seconds=60))
            if not now<deadline or self._can_execute() is not True:raise ValueError()
            self._retain({'kind':'selection','clinic':clinic,'contact':contact,'event':event_id,'operation':offer_id,
                'role':row[0],'sender':event['sender'],'deadline':deadline,'running':False,'timer':None})
        except Exception:
            raise PermissionError('Selection handoff unavailable; reconcile privately') from None

    def dispatch_pending_once(self, *, send_env):
        """Supervisor invokes explicitly after the webhook has returned."""
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is None:raise PermissionError('Recipient handoff unavailable')
            clinic,event,operation=entry['clinic'],entry['event'],entry['operation']
        return self.dispatch_once(clinic_id=clinic,event_id=event,operation_id=operation,send_env=send_env)

    def queue_task(self, *, send_env):
        """Bind a queue item to this exact retained entry, not a later one."""
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is not None and self._clock()>=entry['deadline']:
                self._clear(entry);entry=None
            if entry is None:
                raise PermissionError('Recipient handoff unavailable')
            clinic,event,operation=entry['clinic'],entry['event'],entry['operation']
        def run():
            self._check_process()
            with self._lock:
                if self._entry is not entry:raise PermissionError('Recipient handoff unavailable')
            if entry.get('kind')=='selection':return self.dispatch_selection_once(entry,send_env=send_env)
            if entry.get('kind')=='professional_notice':return self.dispatch_professional_notice_once(entry,send_env=send_env)
            return self.dispatch_once(clinic_id=clinic,event_id=event,operation_id=operation,send_env=send_env)
        def cleanup():
            self._check_process()
            with self._lock:
                if self._entry is entry:self._clear(entry)
        return run,cleanup

    def dispatch_selection_once(self,entry,*,send_env):
        """Refresh and validate before releasing and sending the held prompt."""
        self._check_process()
        with self._lock:
            if (self._entry is not entry or entry.get('kind')!='selection' or entry['running']
                    or self._clock()>=entry['deadline']):raise PermissionError('Selection handoff unavailable')
            entry['running']=True
        def active():
            with self._lock:
                return (self._entry is entry and self._can_execute() is True
                        and self._clock()<entry['deadline'])
        try:
            if not role_allowed(entry['role'],send_env):raise PermissionError('Recipient role unavailable')
            clinic,contact,offer,event=(entry['clinic'],entry['contact'],entry['operation'],entry['event'])
            evidence=self._worker.refresh_after_selection(clinic_id=clinic,contact_digest=contact,
                offer_id=offer,selection_event_digest=event,still_active=active)
            self._worker.selection_prompt(clinic_id=clinic,contact_digest=contact,offer_id=offer,
                selection_event_digest=event,evidence_id=evidence,still_active=active,release=True,expected_role=entry['role'])
            with self._lock:
                if self._entry is not entry or self._clock()>=entry['deadline'] or self._can_execute() is not True:
                    raise PermissionError('Selection handoff unavailable')
                sender=entry['sender'];self._clear(entry)
            from .family_pilot_send_once import send_prepared_reply_once
            def pre_http():
                def current():return self._can_execute() is True and self._clock()<entry['deadline']
                if not current():return False
                return self._worker.selection_prompt(clinic_id=clinic,contact_digest=contact,offer_id=offer,
                    selection_event_digest=event,evidence_id=evidence,still_active=current,release=False,expected_role=entry['role'])
            return send_prepared_reply_once(send_env,clinic_id=clinic,sender=sender,event_digest=event,
                                            pre_http_check=pre_http)
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Selection handoff unavailable; reconcile privately') from None

    def recover_redelivery(self, *, raw, clinic_id, digest_key, phone_id, signature, app_secret, routes):
        """Reacquire only a still-staged exact confirmation from a signed replay.

        This read does not start work. Attempted/unknown/applied journals and
        previously claimed sends require separate reconciliation, never replay.
        """
        from contextlib import closing
        from .family_calendar_write_pg import _decode
        from .family_pilot_pg import _read_offer, _offer_code
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or clinic_id!=self._worker._authority._binding[1]
                    or type(digest_key) is not bytes or len(digest_key)<32
                    or event.get('kind')!='message' or event.get('input_kind')!='button_reply'):
                raise ValueError()
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            event_id=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._worker._provider._config(cur,clinic_id)
                cur.execute('''SELECT j.binding_json,j.state,b.confirmation_offer_snapshot,
                    e.delivery_state,e.reply_text,e.reply_payload,c.role,c.consent_confirmed
                    FROM nexus_family_calendar_writes j
                    JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
                      AND b.contact_digest=j.contact_digest AND b.slot_id=j.slot_id
                      AND b.confirmation_event_digest=(j.binding_json::jsonb->>'source_event_digest')
                    JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
                      AND e.event_digest=(j.binding_json::jsonb->>'source_event_digest') AND e.sender_digest=j.contact_digest
                    JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                      AND c.contact_digest=j.contact_digest
                    WHERE j.clinic_id=%s AND (j.binding_json::jsonb->>'source_event_digest')=%s AND j.contact_digest=%s''',
                    (clinic_id,event_id,contact))
                row=cur.fetchone()
                if row is None or cur.fetchone() is not None:raise ValueError()
            raw_binding,state,raw_offer,delivery,reply,payload,role,consent=row
            binding=_decode(raw_binding)
            now=self._clock();offer=_read_offer({'offer_snapshot':raw_offer},clinic_id,contact,now)
            if (state!='staged' or (delivery,reply,payload,consent)!=('none','',None,True) or not role_allowed(role)
                    or offer is None or binding.intent.clinic_id!=clinic_id
                    or binding.contact_digest!=contact or binding.source_event_digest!=event_id
                    or hashlib.sha256(raw_offer.encode()).hexdigest()!=binding.offer_sha256
                    or not hmac.compare_digest(event['body'],_offer_code(offer,binding.slot_id,'confirm',digest_key))):
                raise ValueError()
            turn={'new':True,'reply':None,'event_digest':event_id,
                '_private_staged':(clinic_id,contact,event_id,binding.intent.operation_id,offer['expires'],role)}
            self.capture(raw=raw,turn=turn,clinic_id=clinic_id,digest_key=digest_key,phone_id=phone_id,
                signature=signature,app_secret=app_secret,routes=routes)
        except Exception:
            raise PermissionError('Redelivery unavailable; reconcile privately') from None

    def _professional_notice_recovery_proof(self, *, clinic, contact, event, button,
                                            digest_key, send_env):
        """Current proof for a first notice, never authority to repeat a send."""
        from contextlib import closing
        import json
        from .family_calendar_write_pg import _decode, _CONFIRMATION
        from .family_pilot_pg import _offer_code, _read_offer
        from .family_cancel_integration_pg import FamilyCancelIntegrationPG
        from .family_pilot_window import locked_current_window
        from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction
        from .family_professional_notice import booking_notice_request_id, NOTICE_TEXT
        from . import operator_whatsapp_send as operator
        if (send_env.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED')!='1'
                or send_env.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED')!='1'
                or self._can_execute() is not True):raise PermissionError()
        change=self._worker._composition._cancel
        if (type(change) is not FamilyCancelIntegrationPG or change.provider is not self._worker._provider
                or change.factory is not self._worker._composition._adapter._candidate
                or change.run_window_required is not True):raise PermissionError()
        config=operator._config(send_env)
        if (config['clinic']!=clinic or config['key']!=digest_key
                or _digest(digest_key,'family_contact',clinic,config['recipient'])==contact):raise PermissionError()
        with change.provider(clinic,contact) as scope:
            with change.provider.connect() as conn, closing(conn.cursor()) as cur:
                scope.begin(cur)
                change.provider._config(cur,clinic)
                cur.execute('''SELECT j.binding_json,j.state,j.event_id,j.etag,
                    b.confirmation_offer_snapshot,e.delivery_state,e.reply_text,e.reply_payload,
                    c.role,c.consent_confirmed,j.operation_id,e.recorded_at
                    FROM nexus_family_calendar_writes j
                    JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
                      AND b.slot_id=j.slot_id AND b.contact_digest=j.contact_digest
                      AND b.confirmation_event_digest=(j.binding_json::jsonb->>'source_event_digest')
                    JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
                      AND e.event_digest=(j.binding_json::jsonb->>'source_event_digest') AND e.sender_digest=j.contact_digest
                    JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                      AND c.contact_digest=j.contact_digest
                    JOIN nexus_family_reply_refs r ON r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
                    WHERE j.clinic_id=%s AND (j.binding_json::jsonb->>'source_event_digest')=%s AND j.contact_digest=%s''',
                    (clinic,event,contact))
                row=cur.fetchone()
                if row is None or cur.fetchone() is not None:raise PermissionError()
                binding=_decode(row[0]);intent=binding.intent
                cur.execute('SELECT CLOCK_TIMESTAMP()');now=cur.fetchone()[0]
                offer=_read_offer({'offer_snapshot':row[4]},clinic,contact,now)
                if (offer is None or intent.operation!='create' or row[1:3]!=('applied',intent.event_id)
                        or type(row[3]) is not str or not row[3]
                        or row[5:8]!=('accepted',_CONFIRMATION,None) or row[9] is not True
                        or not role_allowed(row[8],send_env)
                        or (intent.clinic_id,intent.operation_id,binding.contact_digest,binding.source_event_digest)
                           !=(clinic,row[10],contact,event)
                        or hashlib.sha256(row[4].encode()).hexdigest()!=binding.offer_sha256
                        or not hmac.compare_digest(button,_offer_code(offer,binding.slot_id,'confirm',digest_key))):
                    raise PermissionError()
                # Existing snapshot proves original CREATE provenance and the
                # active, unmodified booking with no pending change.
                snapshot,current=change._snapshot(cur,clinic,contact)
                if current!=binding:raise PermissionError()
                snapshot=json.loads(snapshot)
                window=locked_current_window(cur,clinic)
                run=dict(run_id=window['run_id'],opens_at=window['opens_at'].isoformat(),
                         closes_at=window['closes_at'].isoformat())
                if (window['duration_seconds']!=7200 or not window['run_id'] or snapshot.get('run')!=run
                        or not window['opens_at']<=row[11]<window['closes_at']
                        or not window['opens_at']<=window['database_now']<window['closes_at']):
                    raise PermissionError()
                holds=read_occupancy_v3_in_transaction(cur,clinic_id=clinic,
                    professional_id=intent.professional_id,enabled=True)
                own=[h for h in holds if h.occupancy.booking==intent.booking_id]
                origin=json.loads(snapshot['origin'])
                if (len(own)!=1 or own[0].lane!='create'
                        or own[0].occupancy.occupancy_digest()!=origin['occupancy_digest']):raise PermissionError()
                request=booking_notice_request_id(clinic,intent.operation_id)
                _,recipient,payload=operator._validate({'request_id':request,'to':config['recipient'],
                    'text':NOTICE_TEXT},config)
                expiry=min(datetime.fromisoformat(offer['expires']),window['closes_at'],
                           self._worker._authority._context.expires_at)
                # The policy read may block; use the DB clock again afterwards.
                policy,credential=change.factory.check_ready(operation='create',require_execution=False)
                expiry=min(expiry,policy.valid_until,credential.expires_at)
                cur.execute('SELECT CLOCK_TIMESTAMP()');fresh=cur.fetchone()[0]
                if not now<=fresh<expiry or self._can_execute() is not True:raise PermissionError()
        return (intent.operation_id,row[8],expiry,run['run_id'],run['opens_at'],run['closes_at'],recipient,payload)

    def recover_professional_notice(self, *, raw, clinic_id, digest_key, phone_id,
                                    signature, app_secret, routes, send_env):
        """Retain only an unattempted notice from an exact signed redelivery.

        Explicit opt-in, still-live original confirmation only. This does not
        guarantee redelivery after Meta already received an earlier ACK.
        """
        from .family_professional_notice import booking_notice_request_id
        from . import operator_whatsapp_send as operator
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            parsed=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or clinic_id!=self._worker._authority._binding[1]
                    or type(digest_key) is not bytes or len(digest_key)<32
                    or parsed.get('kind')!='message' or parsed.get('input_kind')!='button_reply'):raise PermissionError()
            args=dict(clinic=clinic_id,contact=_digest(digest_key,'family_contact',clinic_id,parsed['sender']),
                event=_digest(digest_key,'family_pilot_event',clinic_id,parsed['kind'],parsed['provider_id'],parsed.get('status','')),
                button=parsed['body'],digest_key=digest_key)
            proof=self._professional_notice_recovery_proof(**args,send_env=send_env)
            config=operator._config(send_env)
            if operator.status(config,booking_notice_request_id(clinic_id,proof[0]))['state']!='not_attempted':
                raise PermissionError()
            now=self._clock();deadline=min(proof[2],now+timedelta(seconds=60))
            if not now<deadline or self._can_execute() is not True:raise PermissionError()
            self._retain(dict(kind='professional_notice',clinic=clinic_id,contact=args['contact'],event=args['event'],
                operation=proof[0],role=proof[1],sender=None,deadline=deadline,running=False,timer=None,
                notice_args=args,notice_proof=proof))
        except Exception:
            raise PermissionError('Professional notice recovery unavailable; reconcile privately') from None

    def dispatch_professional_notice_once(self,entry,*,send_env):
        """Existing queue dispatch: no Calendar worker or patient sender."""
        from .family_professional_notice import booking_notice_request_id, notify_applied_booking
        from . import operator_whatsapp_send as operator
        self._check_process()
        with self._lock:
            if (self._entry is not entry or entry.get('kind')!='professional_notice' or entry['running']
                    or self._clock()>=entry['deadline']):raise PermissionError('Notice handoff unavailable')
            entry['running']=True
        def current():
            self._check_process()
            with self._lock:
                if (self._entry is not entry or self._clock()>=entry['deadline']
                        or self._can_execute() is not True):return False
            proof=self._professional_notice_recovery_proof(**entry['notice_args'],send_env=send_env)
            with self._lock:
                return (self._entry is entry and self._can_execute() is True and self._clock()<entry['deadline']
                        and proof==entry['notice_proof'])
        try:
            if not current():raise PermissionError('Notice authority unavailable')
            config=operator._config(send_env)
            if operator.status(config,booking_notice_request_id(entry['clinic'],entry['operation']))['state']!='not_attempted':
                raise PermissionError('Notice already attempted; reconcile privately')
            # send_once owns the durable UNIQUE claim. The post-claim guard
            # repeats proof, but must not reject that same new attempted row.
            return notify_applied_booking(send_env,clinic_id=entry['clinic'],operation_id=entry['operation'],
                source_event_digest=entry['event'],contact_digest=entry['contact'],current_authority=current)
        finally:
            with self._lock:
                if self._entry is entry:self._clear(entry)

    def completed_confirmation(self, *, raw, clinic_id, digest_key, phone_id,
                               signature, app_secret, routes, send_env):
        """Read-only ACK proof for an exact signed, durably completed CREATE.

        No capture, queue, worker, provider call, claim or replay. The original
        offer may have expired: its stored confirmation HMAC proves identity,
        not authority to create a new booking. All uncertain states fail closed.
        """
        from contextlib import closing
        import json
        from .family_calendar_write_pg import _decode, _CONFIRMATION
        from .family_pilot_pg import _offer_code
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            if (verified.get('clinic_id')!=clinic_id or clinic_id!=self._worker._authority._binding[1]
                    or type(digest_key) is not bytes or len(digest_key)<32
                    or event.get('kind')!='message' or event.get('input_kind')!='button_reply'
                    or self._can_execute() is not True):return False
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            source=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            with self._worker._provider.connect() as conn, closing(conn.cursor()) as cur:
                self._worker._provider._config(cur,clinic_id)
                cur.execute('''SELECT j.binding_json,j.state,j.event_id,j.etag,
                    b.confirmation_offer_snapshot,e.delivery_state,e.reply_text,e.reply_payload,
                    c.role,c.consent_confirmed,j.operation_id
                    FROM nexus_family_calendar_writes j
                    JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
                      AND b.slot_id=j.slot_id AND b.contact_digest=j.contact_digest
                      AND b.confirmation_event_digest=(j.binding_json::jsonb->>'source_event_digest')
                    JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
                      AND e.event_digest=(j.binding_json::jsonb->>'source_event_digest') AND e.sender_digest=j.contact_digest
                    JOIN nexus_family_pilot_contacts c ON c.clinic_id=j.clinic_id
                      AND c.contact_digest=j.contact_digest
                    JOIN nexus_family_reply_refs r ON r.clinic_id=e.clinic_id AND r.event_digest=e.event_digest
                    WHERE j.clinic_id=%s AND (j.binding_json::jsonb->>'source_event_digest')=%s AND j.contact_digest=%s''',
                    (clinic_id,source,contact))
                row=cur.fetchone()
                if row is None or cur.fetchone() is not None:return False
                binding=_decode(row[0]);offer=json.loads(row[4])
                if (row[1:3]!=('applied',binding.intent.event_id) or type(row[3]) is not str or not row[3]
                        or row[5:8]!=('accepted',_CONFIRMATION,None) or row[9] is not True
                        or not role_allowed(row[8],send_env)
                        or (binding.intent.clinic_id,binding.intent.operation_id,binding.contact_digest,binding.source_event_digest)
                           !=(clinic_id,row[10],contact,source)
                        or hashlib.sha256(row[4].encode()).hexdigest()!=binding.offer_sha256
                        or offer.get('clinic')!=clinic_id or offer.get('contact')!=contact
                        or not hmac.compare_digest(event['body'],_offer_code(offer,binding.slot_id,'confirm',digest_key))):
                    return False
            if send_env.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED')=='1':
                from .family_professional_notice import booking_notice_request_id, NOTICE_TEXT
                from . import operator_whatsapp_send as operator
                config=operator._config(send_env)
                if config['clinic']!=clinic_id:return False
                request_id=booking_notice_request_id(clinic_id,row[10])
                _,recipient,payload=operator._validate({'request_id':request_id,'to':config['recipient'],
                    'text':NOTICE_TEXT},config)
                with operator._connect(config) as conn, conn.cursor() as cur:
                    cur.execute('''SELECT recipient_digest,payload_digest FROM nexus_operator_whatsapp_attempts
                        WHERE clinic_id=%s AND request_id=%s''',(clinic_id,request_id))
                    if cur.fetchone()!=(recipient,payload):return False
                status=operator.status(config,request_id)
                if (status.get('provider_accepted') is not True
                        or status.get('state') not in ('accepted','delivered','read')):return False
            return self._can_execute() is True
        except Exception:
            return False

    def completed_change(self, *, raw, clinic_id, digest_key, phone_id,
                         signature, app_secret, routes, send_env):
        """Read-only ACK for the exact signed completed CANCEL/RESCHEDULE."""
        from .family_cancel_integration_pg import FamilyCancelIntegrationPG
        self._check_process()
        try:
            verified=inspect_signed_webhook(raw,signature,app_secret=app_secret,clinic_phone_ids=routes)
            event=_parse(raw,phone_id=phone_id)
            change=self._worker._composition._cancel
            if (verified.get('clinic_id')!=clinic_id or clinic_id!=self._worker._authority._binding[1]
                    or type(digest_key) is not bytes or len(digest_key)<32
                    or event.get('kind')!='message' or event.get('input_kind')!='button_reply'
                    or type(change) is not FamilyCancelIntegrationPG or change.provider is not self._worker._provider
                    or self._can_execute() is not True):return False
            contact=_digest(digest_key,'family_contact',clinic_id,event['sender'])
            source=_digest(digest_key,'family_pilot_event',clinic_id,event['kind'],event['provider_id'],event.get('status',''))
            complete=change.completed_confirmation(clinic=clinic_id,contact=contact,event=source,
                button=event['body'],digest_key=digest_key,send_env=send_env)
            return complete is True and self._can_execute() is True
        except Exception:
            return False

    def dispatch_once(self, *, clinic_id, event_id, operation_id, send_env):
        """Supervisor calls only after webhook completion, in the SAME process.

        No automatic repeat on any failure. Existing sender owns the durable
        claim, exact digest, consent and role checks and uncertainty handling.
        """
        self._check_process()
        with self._lock:
            entry=self._entry
            if entry is None:raise PermissionError('Recipient handoff unavailable')
            if self._clock()>=entry['deadline']:
                self._clear(entry);raise PermissionError('Recipient handoff unavailable')
            if (entry['running'] or (clinic_id,event_id,operation_id)!=
                    (entry['clinic'],entry['event'],entry['operation'])):
                raise PermissionError('Recipient handoff unavailable')
            entry['running']=True
        try:
            if (self._can_execute() is not True or not role_allowed(entry['role'],send_env)):
                raise PermissionError('Recipient handoff unavailable')
            self._current(entry,'staged')
            if entry.get('kind')=='cancellation':
                progress=self._worker._composition._cancel.run_once(clinic=clinic_id,
                    contact=entry['contact'],operation=operation_id)
            else:
                progress=self._worker.run_once(clinic_id=clinic_id,operation_id=operation_id)
            if (progress.state!='applied' or progress.persisted is not True
                    or progress.confirmation_queued is not True):
                raise PermissionError('Recipient handoff unavailable')
            # Recheck the operator's session/policy after the potentially slow
            # provider call; sender separately rechecks contact consent & digest.
            self._current(entry,'applied')
            with self._lock:
                if (self._entry is not entry or self._clock()>=entry['deadline'] or entry['sender'] is None
                        or self._can_execute() is not True):
                    raise PermissionError('Recipient handoff unavailable')
                sender=entry['sender']
                self._clear(entry)  # consume before sender claim/HTTP
            from .family_pilot_send_once import send_prepared_reply_once
            def pre_http():
                if self._can_execute() is not True or self._clock()>=entry['deadline']:return False
                self._current(entry,'applied')
                return self._can_execute() is True and self._clock()<entry['deadline']
            result=send_prepared_reply_once(send_env,clinic_id=clinic_id,sender=sender,event_digest=event_id,
                                            pre_http_check=pre_http)
            # CREATE only: cancellation has its own journal and is never
            # announced as a new booking. Both professional gates default OFF.
            if (entry.get('kind','confirmation')=='confirmation' and
                    send_env.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED')=='1'):
                # Provider acceptance and durable receipt correlation are both
                # required before announcing the completed patient sequence.
                # The consumed handoff stays closed on uncertain outcomes.
                if (result.get('meta_accepted') is not True or
                        result.get('receipt_link_persisted') is not True):
                    return dict(result,professional_notice={
                        'state':'reconciliation_required','retry_allowed':False,
                        'external_attempts_this_call':0})
                from .family_professional_notice import notify_applied_booking
                def current_authority():
                    return pre_http() is True
                try:
                    notice=notify_applied_booking(send_env,clinic_id=clinic_id,
                        operation_id=operation_id,source_event_digest=event_id,
                        contact_digest=entry['contact'],current_authority=current_authority)
                except Exception:
                    # The patient result remains factual even when the separate
                    # professional channel fails. Never replay either send.
                    notice={'state':'reconciliation_required','retry_allowed':False}
                result=dict(result,professional_notice=notice)
            return result
        except Exception:
            with self._lock:
                if self._entry is entry:self._clear(entry)
            raise PermissionError('Recipient handoff unavailable; reconcile privately') from None

